"""탐지 파이프라인 엔진.

대상 1건 처리 순서 (각 단계는 대상별 시간 예산 안에서 실행)
------------------------------------------------------------
1. 로드: URL 가져오기/파일 읽기 → HTML 분석(숨김 콘텐츠, 링크, 이미지, 스크립트)
2. 1차 탐지: 페이지 탐지기(static) + 텍스트 탐지기 → 1차 결합 점수
3. (1차 점수가 매우 높으면 조기 판정) 보강: 이미지 OCR 등 → 새 텍스트가 생기면 텍스트 탐지기 재실행
4. 최종 탐지기(final) → 결합 점수
5. 재검증: 점수가 애매한 구간이면 sLLM 등 재검증기로 확률을 다시 계산해 혼합
6. 판정: 최종 점수 ≥ 임계값 이면 '불법광고'
"""

from __future__ import annotations

import concurrent.futures as cf
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from ..loaders import expand_inputs, load_target
from ..loaders.crawler import CrawlFrontier
from .aggregate import Aggregator, blend
from .context import DetectionContext, ScanCancelled, Services, SetupEnv
from .detector import Detector, Enricher, Phase, PluginBase, PluginKind, PluginUnavailable, Verifier, coerce_result
from .models import AggregateResult, DetectorResult, Finding, PageContent, Target, TargetKind, TargetResult
from .registry import PluginRegistry

log = logging.getLogger("nuriguard.engine")


@dataclass
class PluginStatus:
    id: str
    name: str
    kind: str
    enabled: bool
    available: bool = False
    reason: str = ""
    setup_ms: float = 0.0
    origin: str = "builtin"
    weight: float = 1.0


@dataclass
class ScanCallbacks:
    on_result: Callable[[TargetResult], None] | None = None
    on_progress: Callable[[int, int, str], None] | None = None
    on_log: Callable[[str, str], None] | None = None
    on_target_added: Callable[[Target], None] | None = None


@dataclass
class ScanSummary:
    total: int = 0
    done: int = 0
    illegal: int = 0
    errors: int = 0
    elapsed_sec: float = 0.0
    cancelled: bool = False
    timed_out: bool = False
    results: list[TargetResult] = field(default_factory=list)
    plugin_status: dict[str, PluginStatus] = field(default_factory=dict)


def auto_workers(config: Any) -> int:
    n = int(config.get("app.max_workers", 0) or 0)
    if n > 0:
        return n
    return max(1, min(4, os.cpu_count() or 2))


class Engine:
    def __init__(
        self,
        config: Any,
        registry: PluginRegistry | None = None,
        services: Services | None = None,
        only: Iterable[str] | None = None,
        exclude: Iterable[str] | None = None,
        weight_overrides: dict[str, float] | None = None,
    ) -> None:
        self.config = config
        self.registry = registry or PluginRegistry(config).discover()
        self.services = services or Services(config)
        self._own_services = services is None
        self.only = set(only) if only else None
        self.exclude = set(exclude or ())
        self.weight_overrides = dict(weight_overrides or {})
        self.status: dict[str, PluginStatus] = {}
        self.page_static: list[Detector] = []
        self.page_final: list[Detector] = []
        self.text: list[Detector] = []
        self.enrichers: list[Enricher] = []
        self.verifiers: list[Verifier] = []
        self._locks: dict[str, threading.Lock] = {}
        self.weights: dict[str, float] = {}
        self.prepared = False

    # ------------------------------------------------------------------
    def prepare(self, progress: Callable[[str], None] | None = None) -> dict[str, PluginStatus]:
        """활성화된 플러그인을 만들고 setup() (모델 로드 등) 실행."""
        self.close_plugins()
        env = SetupEnv(config=self.config, services=self.services, log=log)
        for entry in self.registry.entries():
            cls = entry.cls
            if cls is None:
                continue
            if cls.kind == PluginKind.ELEMENT:  # 사이트 점검 전용 (nuriguard.site.auditor 가 사용)
                continue
            enabled = self.registry.is_enabled(entry.id)
            if self.only is not None:
                enabled = entry.id in self.only
            if entry.id in self.exclude:
                enabled = False
            weight = float(self.weight_overrides.get(entry.id, self.registry.weight(entry.id)))
            st = PluginStatus(id=entry.id, name=entry.name, kind=entry.kind, enabled=enabled,
                              origin=entry.origin, weight=weight)
            self.status[entry.id] = st
            if not enabled:
                st.reason = "사용 안 함"
                continue
            if progress:
                progress(f"{entry.name} 준비 중…")
            t0 = time.monotonic()
            try:
                inst = self.registry.create(entry.id)
                inst.setup(env)
            except PluginUnavailable as exc:
                st.reason = str(exc)
                log.info("플러그인 '%s' 사용 불가: %s", entry.id, exc)
                continue
            except Exception as exc:
                st.reason = f"초기화 오류: {type(exc).__name__}: {exc}"
                log.exception("플러그인 '%s' 초기화 오류", entry.id)
                continue
            st.setup_ms = (time.monotonic() - t0) * 1000
            st.available = True
            self.weights[entry.id] = weight
            if not getattr(inst, "thread_safe", True):
                self._locks[entry.id] = threading.Lock()
            kind = cls.kind
            if kind == PluginKind.ENRICHER:
                self.enrichers.append(inst)  # type: ignore[arg-type]
            elif kind == PluginKind.VERIFIER:
                self.verifiers.append(inst)  # type: ignore[arg-type]
            elif kind == PluginKind.TEXT:
                self.text.append(inst)  # type: ignore[arg-type]
            elif getattr(cls, "phase", Phase.STATIC) == Phase.FINAL:
                self.page_final.append(inst)  # type: ignore[arg-type]
            else:
                self.page_static.append(inst)  # type: ignore[arg-type]
        self.aggregator = Aggregator.from_config(self.config, {k: v for k, v in self.weights.items()})
        self.prepared = True
        return self.status

    def active_plugins(self) -> list[PluginBase]:
        return [*self.page_static, *self.text, *self.page_final, *self.enrichers, *self.verifiers]

    def close_plugins(self) -> None:
        for p in self.active_plugins():
            try:
                p.close()
            except Exception:
                pass
        self.page_static, self.page_final, self.text, self.enrichers, self.verifiers = [], [], [], [], []
        self.weights = {}
        self.status = {}

    def close(self) -> None:
        self.close_plugins()
        if self._own_services:
            self.services.close()

    # ------------------------------------------------------------------
    def _run(self, det: Any, fn: Callable[[], Any], ctx: DetectionContext) -> DetectorResult:
        t0 = time.monotonic()
        lock = self._locks.get(det.id)
        try:
            ctx.check_cancelled()
            if lock:
                with lock:
                    raw = fn()
            else:
                raw = fn()
            res = coerce_result(det.id, raw)
        except ScanCancelled:
            raise
        except Exception as exc:
            log.exception("탐지기 '%s' 실행 오류", det.id)
            res = DetectorResult(detector=det.id, error=f"{type(exc).__name__}: {exc}")
        res.elapsed_ms = (time.monotonic() - t0) * 1000
        return res

    def combine(self, results: dict[str, DetectorResult], exclude: Iterable[str] = ()) -> AggregateResult:
        ex = set(exclude)
        verifier_ids = {v.id for v in self.verifiers}
        usable = {k: v for k, v in results.items() if k not in ex and k not in verifier_ids}
        return self.aggregator.aggregate(usable)

    def apply_verifiers(self, agg: AggregateResult, results: dict[str, DetectorResult],
                        exclude: Iterable[str] = ()) -> tuple[float, str | None, float | None]:
        """저장된 재검증 결과를 결합 점수에 반영 (평가 시 재계산에도 사용)."""
        ex = set(exclude)
        score, category, llm_p = agg.score, agg.category, None
        lo, hi = self.config.get("llm.gray_zone", [0.15, 0.85])
        for ver in self.verifiers:
            if ver.id in ex:
                continue
            vres = results.get(ver.id)
            if vres is None or vres.skipped or vres.error:
                continue
            if not (float(lo) <= agg.score <= float(hi)):
                continue
            w = float(self.weights.get(ver.id, ver.default_weight))
            score = blend(score, vres.score, w)
            llm_p = vres.score
            if vres.category and vres.score >= 0.5 and category in (None, "other"):
                category = vres.category
        return score, category, llm_p

    # ------------------------------------------------------------------
    def scan_target(self, target: Target, cancel_event: threading.Event | None = None,
                    global_deadline: float | None = None) -> tuple[TargetResult, PageContent | None]:
        if not self.prepared:
            self.prepare()
        t0 = time.monotonic()
        per = float(self.config.get("scan.per_target_timeout_sec", 20) or 0)
        deadline = t0 + per if per > 0 else None
        if global_deadline is not None:
            deadline = min(deadline, global_deadline) if deadline is not None else global_deadline
        ctx = DetectionContext(self.config, self.services, log, deadline, cancel_event)
        result = TargetResult(target=target, url=target.location or "(텍스트)")

        # 1) 로드
        ts = time.monotonic()
        try:
            page = load_target(target, self.config, self.services)
        except ScanCancelled:
            raise
        except Exception as exc:
            log.exception("대상 로드 실패: %s", target.display)
            result.error = f"로드 실패: {type(exc).__name__}: {exc}"
            result.elapsed_ms = (time.monotonic() - t0) * 1000
            return result, None
        result.stage_ms["load"] = (time.monotonic() - ts) * 1000
        result.url = page.url
        result.title = page.title
        if page.load_error and not page.segments and not page.images:
            result.error = page.load_error
            result.elapsed_ms = (time.monotonic() - t0) * 1000
            result.page_summary = page.summary_dict()
            return result, page
        if page.load_error:
            result.notes.append(page.load_error)
        if page.insecure_ssl:
            result.notes.append("인증서 검증 없이 접속함")

        det_results: dict[str, DetectorResult] = {}
        ctx.shared["detector_results"] = det_results

        # 2) 1차 탐지
        ts = time.monotonic()
        for det in [*self.page_static, *self.text]:
            det_results[det.id] = self._run(det, lambda d=det: d.detect(page, ctx), ctx)
        prelim = self.combine(det_results)
        result.stage_ms["static"] = (time.monotonic() - ts) * 1000

        # 3) 보강 (OCR 등)
        early = float(self.config.get("scan.early_exit_score", 0.95))
        early_exit = prelim.score >= early
        if early_exit and self.enrichers:
            result.skipped_stages.append("보강(OCR 등): 1차 점수로 조기 판정")
        elif self.enrichers:
            ts = time.monotonic()
            n_before = len(page.segments)
            for enr in self.enrichers:
                if ctx.time_up(0.3):
                    result.skipped_stages.append(f"{enr.name}: 시간 부족")
                    continue
                try:
                    ctx.check_cancelled()
                    stats = enr.enrich(page, ctx) or {}
                    if stats.get("skipped_time"):
                        result.notes.append(f"{enr.name}: 시간 부족으로 이미지 {stats['skipped_time']}개 건너뜀")
                except ScanCancelled:
                    raise
                except Exception as exc:
                    log.exception("보강 단계 '%s' 오류", enr.id)
                    result.notes.append(f"{enr.name} 오류: {exc}")
            result.stage_ms["enrich"] = (time.monotonic() - ts) * 1000
            if len(page.segments) > n_before:
                ts = time.monotonic()
                for det in self.text:
                    det_results[det.id] = self._run(det, lambda d=det: d.detect(page, ctx), ctx)
                result.stage_ms["text_rerun"] = (time.monotonic() - ts) * 1000

        # 4) 최종 탐지기
        if self.page_final:
            ts = time.monotonic()
            for det in self.page_final:
                if det.cost == "high" and ctx.time_up(0.5):
                    det_results[det.id] = DetectorResult(detector=det.id, skipped=True, skip_reason="시간 부족")
                    continue
                det_results[det.id] = self._run(det, lambda d=det: d.detect(page, ctx), ctx)
            result.stage_ms["final"] = (time.monotonic() - ts) * 1000
        agg = self.combine(det_results)
        result.prelim_score = agg.score

        # 5) 재검증 (sLLM 등)
        if self.verifiers and not early_exit:
            ts = time.monotonic()
            for ver in self.verifiers:
                try:
                    if not ver.should_verify(agg, ctx):
                        continue
                except Exception:
                    continue
                det_results[ver.id] = self._run(ver, lambda v=ver: v.verify(page, agg, ctx), ctx)
                vres = det_results[ver.id]
                if vres.skipped:
                    result.skipped_stages.append(f"{ver.name}: {vres.skip_reason}")
            result.stage_ms["verify"] = (time.monotonic() - ts) * 1000
        score, category, llm_p = self.apply_verifiers(agg, det_results)

        # 6) 판정
        threshold = float(self.config.get("scan.decision_threshold", 0.5))
        result.score = score
        result.is_illegal = score >= threshold
        result.category = (category or "other") if result.is_illegal else category
        result.llm_probability = llm_p
        result.detector_results = det_results
        findings: list[Finding] = []
        for res in det_results.values():
            findings.extend(res.findings)
        findings.sort(key=lambda f: -f.score)
        result.findings = findings[: int(self.config.get("scan.max_findings", 30))]
        result.page_summary = page.summary_dict()
        if "ocr" in page.extra:
            result.page_summary["ocr"] = page.extra["ocr"]
        if ctx.time_up():
            result.notes.append("대상별 제한 시간에 도달")
        result.notes.extend(ctx.notes)
        result.elapsed_ms = (time.monotonic() - t0) * 1000
        return result, page

    # ------------------------------------------------------------------
    def scan(
        self,
        inputs: Iterable[str | Target],
        callbacks: ScanCallbacks | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ScanSummary:
        cb = callbacks or ScanCallbacks()
        cancel = cancel_event or threading.Event()
        if not self.prepared:
            self.prepare(progress=(lambda m: cb.on_log("INFO", m)) if cb.on_log else None)
        targets: list[Target] = []
        raw: list[str] = []
        for item in inputs:
            if isinstance(item, Target):
                targets.append(item)
            else:
                raw.append(str(item))
        targets.extend(expand_inputs(raw))
        summary = ScanSummary(total=len(targets), plugin_status=dict(self.status))
        start = time.monotonic()
        total_limit = float(self.config.get("scan.total_timeout_sec", 0) or 0)
        global_deadline = start + total_limit if total_limit > 0 else None
        crawl = bool(self.config.get("crawl.enabled", False))
        frontier = CrawlFrontier(self.config) if crawl else None
        if frontier:
            for t in targets:
                if t.kind == TargetKind.URL:
                    frontier.mark_seen(t.location)

        lock = threading.Lock()

        def emit_log(level: str, msg: str) -> None:
            if cb.on_log:
                try:
                    cb.on_log(level, msg)
                except Exception:
                    pass

        def handle(target: Target) -> TargetResult:
            if cancel.is_set():
                raise ScanCancelled()
            if global_deadline is not None and time.monotonic() >= global_deadline:
                r = TargetResult(target=target, url=target.location, error="전체 제한 시간 초과로 건너뜀")
                return r
            res, page = self.scan_target(target, cancel, global_deadline)
            if frontier is not None and page is not None and target.kind == TargetKind.URL and not res.error:
                added = frontier.add_links(page, target)
                if added:
                    emit_log("DEBUG", f"{target.location} 에서 내부 링크 {len(added)}개 발견")
            return res

        workers = auto_workers(self.config)
        emit_log("INFO", f"탐지 시작: 대상 {len(targets)}건, 동시 처리 {workers}")
        pending: dict[cf.Future[TargetResult], Target] = {}
        queue: list[Target] = list(targets)
        with cf.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="scan") as pool:
            try:
                while queue or pending or (frontier is not None and frontier.pending):
                    if cancel.is_set():
                        break
                    if frontier is not None and len(queue) < workers:
                        extra = frontier.pop_batch(workers * 2)
                        for t in extra:
                            summary.total += 1
                            if cb.on_target_added:
                                cb.on_target_added(t)
                        queue.extend(extra)
                    while queue and len(pending) < workers * 2:
                        t = queue.pop(0)
                        pending[pool.submit(handle, t)] = t
                    if not pending:
                        break
                    done, _ = cf.wait(list(pending), timeout=0.2, return_when=cf.FIRST_COMPLETED)
                    for fut in done:
                        t = pending.pop(fut)
                        try:
                            res = fut.result()
                        except ScanCancelled:
                            continue
                        except Exception as exc:  # pragma: no cover - 방어적
                            res = TargetResult(target=t, url=t.location, error=f"처리 오류: {exc}")
                        with lock:
                            summary.results.append(res)
                            summary.done += 1
                            if res.error:
                                summary.errors += 1
                            elif res.is_illegal:
                                summary.illegal += 1
                        if cb.on_result:
                            cb.on_result(res)
                        if cb.on_progress:
                            cb.on_progress(summary.done, summary.total, t.display)
            finally:
                if cancel.is_set():
                    summary.cancelled = True
                    for fut in pending:
                        fut.cancel()
        summary.elapsed_sec = time.monotonic() - start
        if global_deadline is not None and time.monotonic() >= global_deadline:
            summary.timed_out = True
        emit_log(
            "INFO",
            f"탐지 완료: {summary.done}/{summary.total}건, 불법광고 {summary.illegal}건, 오류 {summary.errors}건, "
            f"{summary.elapsed_sec:.1f}초" + (" (중지됨)" if summary.cancelled else ""),
        )
        return summary
