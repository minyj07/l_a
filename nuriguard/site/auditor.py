"""사이트 점검 실행기.

진입 URL 1개 → 하위 페이지·게시글·댓글·iframe 을 탐색하며 요소 탐지기를 실행하고
result.json(적격평가 4종) / result_extra.json(추가 유형)을 만듭니다.

실행 순서
1. 탐지 시작: 시작 시각 기록, 요소 탐지기 준비, (있으면) sLLM 로드를 백그라운드로 시작
2. 탐색: 브라우저 탭 여러 개로 페이지를 동시에 열고, 페이지마다 탐지기 실행 → 위치(CSS 선택자) 계산
3. 애매한 후보만 sLLM 으로 일괄 재확인 (모델이 없으면 제외)
4. result.json / result_extra.json 작성 → '탐지 완료' (소요 시간 = 1~4)
5. (선택) OCR 같은 느린 추가 유형 분석 → result_extra.json 갱신
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import __version__, app_paths
from ..core.context import Services, SetupEnv
from ..core.detector import ElementDetector, PluginKind, PluginUnavailable
from ..core.registry import PluginRegistry
from .adscore import AdScorer, AdVerdict
from .model import CORE_TECHNIQUES, ETC, ElementFinding, PageSnapshot, SiteFinding
from .result import EXTRA_FILE, RESULT_FILE, assign_ids, dedupe, make_meta, output_dir, write_json, write_results, build_document
from .urls import alias_key, compare_key, date_step, in_scope, is_crawlable, normalize_link, urls_from_script

log = logging.getLogger("nuriguard.site")


# ---------------------------------------------------------------------------
# 콜백 / 결과
# ---------------------------------------------------------------------------
@dataclass
class PageReport:
    url: str
    title: str = ""
    status: int | None = None
    depth: int = 0
    elapsed_ms: int = 0
    frames: int = 0
    elements: int = 0
    findings: int = 0
    extra_findings: int = 0
    error: str = ""
    duplicate_of: str = ""
    referrer: str = ""


@dataclass
class AuditCallbacks:
    on_status: Callable[[str], None] | None = None
    on_page: Callable[[PageReport], None] | None = None
    on_finding: Callable[[SiteFinding], None] | None = None
    on_progress: Callable[[int, int, float], None] | None = None   # (방문, 대기, 경과초)
    on_phase: Callable[[str, dict], None] | None = None              # crawl/verify/done/extras/extras_done
    # 보안 확인(Cloudflare 등): challenge_opening(창 여는 중) / challenge(창에서 확인 기다림) / challenge_done(결과)
    on_challenge: Callable[[str, dict], None] | None = None


@dataclass
class AuditResult:
    entry_url: str
    started: float = 0.0
    finished: float = 0.0
    elapsed_sec: float = 0.0
    engine: str = ""
    findings: list[SiteFinding] = field(default_factory=list)
    extra_findings: list[SiteFinding] = field(default_factory=list)
    pages: list[PageReport] = field(default_factory=list)
    result_path: str = ""
    extra_path: str = ""
    run_dir: str = ""
    cancelled: bool = False
    timed_out: bool = False
    error: str = ""
    notes: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    plugin_status: dict[str, dict[str, Any]] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def summary_dict(self) -> dict[str, Any]:
        by_tech: dict[str, int] = {}
        for f in self.findings:
            by_tech[f.technique] = by_tech.get(f.technique, 0) + 1
        by_extra: dict[str, int] = {}
        for f in self.extra_findings:
            by_extra[f.extra_finding] = by_extra.get(f.extra_finding, 0) + 1
        return {
            "entry_url": self.entry_url,
            "engine": self.engine,
            "elapsed_sec": round(self.elapsed_sec, 2),
            "pages": len([p for p in self.pages if not p.error and not p.duplicate_of]),
            "pages_error": len([p for p in self.pages if p.error]),
            "findings": len(self.findings),
            "by_technique": by_tech,
            "extra_findings": len(self.extra_findings),
            "by_extra": by_extra,
            "result_path": self.result_path,
            "extra_path": self.extra_path,
            "cancelled": self.cancelled,
            "timed_out": self.timed_out,
            "error": self.error,
            "notes": self.notes,
            "stats": self.stats,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary_dict(),
            "meta": self.meta,
            "findings": [f.to_dict() for f in self.findings],
            "extra_findings": [f.to_dict() for f in self.extra_findings],
            "pages": [asdict(p) for p in self.pages],
            "plugin_status": self.plugin_status,
        }


# ---------------------------------------------------------------------------
# 탐지기에 전달되는 컨텍스트
# ---------------------------------------------------------------------------
class AuditContext:
    def __init__(self, config: Any, services: Services, scorer: AdScorer, page: PageSnapshot | None = None,
                 shared: dict[str, Any] | None = None, cancel_event: threading.Event | None = None,
                 deadline: float | None = None) -> None:
        self.config = config
        self.services = services
        self.scorer = scorer
        self.page = page
        self.log = logging.getLogger("nuriguard.site.plugin")
        self.shared = shared if shared is not None else {}
        self.cancel_event = cancel_event or threading.Event()
        self.deadline = deadline

    def ad(self, text: str, context: str = "hidden") -> AdVerdict:
        return self.scorer.assess(text, context)

    def remaining(self) -> float:
        return 1e9 if self.deadline is None else self.deadline - time.monotonic()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


def normalize_entry(url: str) -> str:
    url = (url or "").strip()
    if url and "://" not in url:
        url = "http://" + url
    return url


# ---------------------------------------------------------------------------
# 실행기
# ---------------------------------------------------------------------------
class SiteAuditor:
    def __init__(self, config: Any, registry: PluginRegistry | None = None, services: Services | None = None,
                 callbacks: AuditCallbacks | None = None, cancel_event: threading.Event | None = None,
                 only: set[str] | None = None, exclude: set[str] | None = None,
                 challenge_skip: threading.Event | None = None) -> None:
        self.config = config
        # 사용자가 보안 확인을 건너뛸 때 설정 (화면의 [건너뛰기])
        self.challenge_skip = challenge_skip or threading.Event()
        self.registry = registry or PluginRegistry(config).discover()
        self.services = services or Services(config)
        self._own_services = services is None
        self.cb = callbacks or AuditCallbacks()
        self.cancel_event = cancel_event or threading.Event()
        self.only = only
        self.exclude = exclude or set()
        self.inline: list[ElementDetector] = []
        self.deferred: list[ElementDetector] = []
        self.plugin_status: dict[str, dict[str, Any]] = {}
        self.scorer: AdScorer | None = None
        self.llm: Any = None
        self.shared: dict[str, Any] = {}

    # 콜백 헬퍼 ------------------------------------------------------------
    def _status(self, msg: str) -> None:
        log.info(msg)
        if self.cb.on_status:
            try:
                self.cb.on_status(msg)
            except Exception:  # pragma: no cover
                pass

    def _phase(self, name: str, info: dict | None = None) -> None:
        if self.cb.on_phase:
            try:
                self.cb.on_phase(name, info or {})
            except Exception:  # pragma: no cover
                pass

    # 준비 --------------------------------------------------------------
    def prepare(self) -> None:
        env = SetupEnv(config=self.config, services=self.services, log=log)
        self.inline, self.deferred = [], []
        for entry in self.registry.entries([PluginKind.ELEMENT]):
            cls = entry.cls
            if cls is None:
                continue
            enabled = self.registry.is_enabled(entry.id)
            if self.only is not None:
                enabled = entry.id in self.only
            if entry.id in self.exclude:
                enabled = False
            st = {"id": entry.id, "name": entry.name, "enabled": enabled, "available": False, "reason": "",
                  "technique": getattr(cls, "technique", ""), "stage": getattr(cls, "stage", "inline"), "origin": entry.origin}
            self.plugin_status[entry.id] = st
            if not enabled:
                st["reason"] = "사용 안 함"
                continue
            try:
                inst = self.registry.create(entry.id)
                inst.setup(env)
            except PluginUnavailable as exc:
                st["reason"] = str(exc)
                continue
            except Exception as exc:
                st["reason"] = f"초기화 오류: {type(exc).__name__}: {exc}"
                log.exception("요소 탐지기 '%s' 초기화 오류", entry.id)
                continue
            st["available"] = True
            if getattr(inst, "stage", "inline") == "deferred":
                self.deferred.append(inst)  # type: ignore[arg-type]
            else:
                self.inline.append(inst)  # type: ignore[arg-type]
        self.scorer = AdScorer.from_config(self.config, self.services, self._extra_text_scorers())
        if self.config.get("audit.llm_verify", True) and self.config.get("llm.enabled", True):
            from .verify import LlmTextVerifier

            self.llm = self.services.get("site_llm_verifier", lambda: LlmTextVerifier(self.config, self.services))
            self.llm.start_async()

    def _extra_text_scorers(self) -> list[tuple[str, float, Callable[[str], float]]]:
        """사용자가 추가한 텍스트 탐지기(플러그인 폴더)를 문구 판정에 함께 사용."""
        out = []
        if not self.config.get("audit.use_text_plugins", True):
            return out
        from ..core.context import DetectionContext

        env = SetupEnv(config=self.config, services=self.services, log=log)
        for entry in self.registry.entries([PluginKind.TEXT]):
            if entry.origin == "builtin" or entry.cls is None or not self.registry.is_enabled(entry.id):
                continue
            try:
                inst = self.registry.create(entry.id)
                inst.setup(env)
            except Exception as exc:
                log.info("텍스트 탐지기 %s 사용 불가: %s", entry.id, exc)
                continue
            weight = float(self.registry.weight(entry.id))
            services = self.services
            config = self.config

            def fn(text: str, _inst: Any = inst) -> float:
                ctx = DetectionContext(config, services, log)
                from ..core.detector import coerce_result

                return coerce_result(_inst.id, _inst.detect_text(text, ctx)).score

            out.append((entry.id, weight, fn))
        return out

    def close(self) -> None:
        for p in self.inline + self.deferred:
            try:
                p.close()
            except Exception:
                pass
        self.inline, self.deferred = [], []
        if self._own_services:
            self.services.close()

    # 페이지 분석 ---------------------------------------------------------
    def analyze(self, snap: PageSnapshot, plugins: list[ElementDetector] | None = None) -> list[ElementFinding]:
        assert self.scorer is not None
        ctx = AuditContext(self.config, self.services, self.scorer, snap, self.shared, self.cancel_event)
        found: list[ElementFinding] = []
        for p in plugins if plugins is not None else self.inline:
            t0 = time.monotonic()
            try:
                res = list(p.detect_page(snap, ctx) or [])
            except Exception:
                log.exception("요소 탐지기 '%s' 오류 (%s)", p.id, snap.url)
                continue
            st = self.plugin_status.get(p.id)
            if st is not None:
                st["ms"] = st.get("ms", 0.0) + (time.monotonic() - t0) * 1000
                st["found"] = st.get("found", 0) + len(res)
            for f in res:
                if not f.detector:
                    f.detector = p.id
                if f.technique == ETC and not f.extra_name:
                    f.extra_name = getattr(p, "extra_name", "") or p.id.upper()
                f.url = snap.url
                frame = snap.frame(f.frame)
                if frame is not None and not f.frame_url:
                    f.frame_url = frame.url
            found.extend(res)
        return found

    @staticmethod
    def missing_selectors(snap: PageSnapshot, findings: list[ElementFinding]) -> dict[int, list[int]]:
        need: dict[int, list[int]] = {}
        for f in findings:
            if f.location or f.element is None:
                continue
            frame = snap.frame(f.frame)
            if frame is None:
                continue
            rec = frame.elements.get(f.element)
            if rec is not None and rec.sel:
                continue
            need.setdefault(f.frame, []).append(f.element)
        return need

    @staticmethod
    def fill_locations(snap: PageSnapshot, findings: list[ElementFinding], resolved: dict[int, dict[int, str]]) -> list[ElementFinding]:
        out = []
        for f in findings:
            if not f.location:
                frame = snap.frame(f.frame)
                if frame is None or f.element is None:
                    continue
                rec = frame.elements.get(f.element)
                sel = (rec.sel if rec is not None and rec.sel else "") or resolved.get(f.frame, {}).get(f.element, "")
                if not sel:
                    continue
                f.location = frame.location_of(sel)
            out.append(f)
        return out

    # 실행 --------------------------------------------------------------
    def run(self, entry_url: str, out_dir: Path | None = None) -> AuditResult:
        entry = normalize_entry(entry_url)
        started = time.time()
        t0 = time.monotonic()
        result = AuditResult(entry_url=entry_url.strip() or entry, started=started)
        self._status("탐지 시작: " + entry)
        try:
            self.prepare()
        except Exception as exc:
            result.error = f"준비 실패: {exc}"
            log.exception("준비 실패")
            return result
        result.plugin_status = self.plugin_status
        budget = float(self.config.get("audit.time_budget_sec", 1200))
        deadline = t0 + budget if budget > 0 else None
        raw: list[ElementFinding] = []
        crawl = _Crawl(self, entry, deadline, result)
        engine = str(self.config.get("audit.engine", "auto") or "auto")
        try:
            asyncio.run(crawl.run(engine))
        except Exception as exc:
            log.exception("탐색 오류")
            result.error = f"탐색 오류: {type(exc).__name__}: {exc}"
        raw = crawl.findings
        result.engine = crawl.engine_label
        result.cancelled = self.cancel_event.is_set()
        result.timed_out = crawl.timed_out
        result.stats.update(crawl.stats)
        ch = crawl.stats.get("challenge") or {}
        missed = int(ch.get("failed", 0)) + int(ch.get("blocked", 0))
        if missed:
            result.notes.append(f"보안 확인(Cloudflare 등)을 통과하지 못해 {missed}쪽을 점검하지 못했습니다")

        # 애매한 후보 재확인
        self._phase("verify", {"candidates": sum(1 for f in raw if f.detail.get("gray"))})
        raw = self._verify_gray(raw, t0, deadline)

        # 결과 작성 = 탐지 완료
        core, extra = self._to_site_findings(raw, crawl.titles)
        assign_ids(core, extra)
        finished = time.time()
        result.finished = finished
        result.elapsed_sec = finished - started
        result.findings, result.extra_findings = core, extra
        result.meta = make_meta(result.entry_url, started, finished, self.config)
        out = out_dir or output_dir(self.config)
        try:
            write_extra = bool(self.config.get("audit.write_extra", True))
            rp, ep = write_results(Path(out), result.meta, core, extra if write_extra else None)
            result.result_path = str(rp)
            result.extra_path = str(ep) if ep else ""
        except OSError as exc:
            result.error = f"결과 파일 저장 실패: {exc}"
            log.exception("결과 파일 저장 실패")
        self._status(f"탐지 완료: {len(core)}건 (추가 유형 {len(extra)}건), {result.elapsed_sec:.1f}초")
        self._phase("done", result.summary_dict())

        # 느린 추가 유형 (탐지 완료 뒤)
        if self.deferred and self.config.get("audit.run_deferred", True) and not self.cancel_event.is_set():
            self._phase("extras", {})
            try:
                more = self._run_deferred(crawl.snapshots)
            except Exception:
                log.exception("추가 유형 분석 오류")
                more = []
            if more:
                _, extra2 = self._to_site_findings(more, crawl.titles)
                merged = dedupe(extra + extra2)
                assign_ids(core, merged)
                result.extra_findings = merged
                if result.extra_path:
                    try:
                        write_json(Path(result.extra_path), build_document(result.meta, merged))
                    except OSError:
                        log.exception("result_extra.json 갱신 실패")
                for f in merged[len(extra):]:
                    if self.cb.on_finding:
                        self.cb.on_finding(f)
            self._phase("extras_done", {"extra_findings": len(result.extra_findings)})
        # 점검 이력 (벤치마크·추천 설정 찾기처럼 반복 실행할 때는 남기지 않음)
        if self.config.get("audit.save_history", True):
            try:
                self._compare_previous(result)
            except Exception:
                log.exception("이전 점검 비교 실패")
            result.run_dir = str(self._save_history(result))
        return result

    def _compare_previous(self, result: AuditResult) -> None:
        """같은 사이트의 직전 점검과 비교: 신규/계속/재발 표시, 처리 상태·메모 이어받기 (result.json 에는 영향 없음)."""
        base = app_paths.data_dir() / "audits"
        if not base.is_dir():
            return
        key = compare_key(normalize_entry(result.entry_url))
        prev_dir, prev = None, None
        for f in sorted(base.glob("*/audit.json"), reverse=True):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if compare_key(normalize_entry(data.get("summary", {}).get("entry_url", ""))) == key:
                prev_dir, prev = f.parent, data
                break
        if prev is None:
            return

        def fkey(url: str, loc: str, tech: str, extra: str) -> tuple[str, str, str, str]:
            return compare_key(url), " ".join((loc or "").split()), tech, extra or ""

        prev_map = {fkey(d.get("url", ""), d.get("location", ""), d.get("technique", ""), d.get("extra_finding", "")): d
                    for d in list(prev.get("findings", [])) + list(prev.get("extra_findings", []))}
        seen = set()
        counts = {"new": 0, "existing": 0, "reappeared": 0}
        for f in list(result.findings) + list(result.extra_findings):
            k = fkey(f.url, f.location, f.technique, f.extra_finding)
            seen.add(k)
            p = prev_map.get(k)
            if p is None:
                f.detail["change"] = "new"
                counts["new"] += 1
            elif p.get("status") == "resolved":
                f.detail["change"] = "reappeared"   # 조치 완료로 표시했는데 다시 나타남
                f.memo = p.get("memo", "")
                counts["reappeared"] += 1
            else:
                f.detail["change"] = "existing"
                f.status = p.get("status", "new") or "new"
                f.memo = p.get("memo", "")
                counts["existing"] += 1
        gone = [d for k, d in prev_map.items() if k not in seen]
        result.stats["compare"] = {"previous_run": str(prev_dir), "previous_started": prev.get("meta", {}).get("started_at", ""),
                                   "gone": len(gone), **counts}

    # ------------------------------------------------------------------
    def _verify_gray(self, raw: list[ElementFinding], t0: float, deadline: float | None) -> list[ElementFinding]:
        gray = [f for f in raw if f.detail.get("gray")]
        if not gray:
            return raw
        keep_without_llm = bool(self.config.get("audit.keep_gray_without_llm", False))
        verdicts: dict[tuple[str, str], tuple[float, str | None]] = {}
        if self.llm is not None and not self.cancel_event.is_set():
            budget = float(self.config.get("audit.llm_budget_sec", 90))
            if deadline is not None:
                budget = min(budget, max(0.0, deadline - time.monotonic()))
            items = []
            seen = set()
            from ..core.textnorm import compose_jamo, normalize

            for f in gray:
                ctxname = _context_for(f)
                key = (f.evidence, ctxname)
                if key in seen:
                    continue
                seen.add(key)
                items.append((f.evidence, ctxname, compose_jamo(normalize(f.evidence))))
            self._status(f"애매한 후보 {len(items)}건 sLLM 재확인 중…")
            verdicts = self.llm.verify(items, budget)
        th = float(self.config.get("audit.llm_threshold", 0.5))
        out = []
        for f in raw:
            if not f.detail.get("gray"):
                out.append(f)
                continue
            v = verdicts.get((f.evidence, _context_for(f)))
            if v is not None:
                p, cat = v
                f.detail["llm"] = round(p, 3)
                if p >= th:
                    f.detail["gray"] = False
                    f.confidence = max(f.confidence, p)
                    f.category = f.category or cat
                    f.reason += f" · sLLM 확인 {p:.2f}"
                    out.append(f)
            elif keep_without_llm:
                out.append(f)
        return out

    def _to_site_findings(self, raw: list[ElementFinding], titles: dict[str, str]) -> tuple[list[SiteFinding], list[SiteFinding]]:
        max_ev = int(self.config.get("audit.evidence_max_chars", 1000))
        core: list[SiteFinding] = []
        extra: list[SiteFinding] = []
        for f in raw:
            if not f.location or not f.url:
                continue
            ev = " ".join((f.evidence or "").split())
            if len(ev) > max_ev:
                ev = ev[: max_ev - 1] + "…"
            sf = SiteFinding(
                id="", url=f.url, location=f.location, evidence_text=ev or "(텍스트 없음)",
                technique=f.technique if f.technique in CORE_TECHNIQUES else ETC,
                extra_finding=f.extra_name if f.technique not in CORE_TECHNIQUES else "",
                confidence=round(float(f.confidence), 4), category=f.category, reason=f.reason,
                detector=f.detector, terms=list(f.terms), frame_url=f.frame_url,
                page_title=titles.get(f.url, ""), detail=_jsonable(f.detail),
            )
            (core if sf.technique in CORE_TECHNIQUES else extra).append(sf)
        return dedupe(core), dedupe(extra)

    def _run_deferred(self, snapshots: list[PageSnapshot]) -> list[ElementFinding]:
        out: list[ElementFinding] = []
        budget = float(self.config.get("audit.deferred_budget_sec", 300))
        t0 = time.monotonic()
        for i, snap in enumerate(snapshots):
            if self.cancel_event.is_set() or time.monotonic() - t0 > budget:
                break
            self._status(f"추가 유형 분석 {i + 1}/{len(snapshots)}: {snap.url}")
            found = self.analyze(snap, self.deferred)
            out.extend(f for f in found if f.location and not f.detail.get("gray"))
        return out

    def _save_history(self, result: AuditResult) -> Path:
        """점검 이력 저장 (GUI 결과 관리용)."""
        try:
            stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(result.started or time.time()))
            d = app_paths.data_dir() / "audits" / stamp
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "audit.json", "w", encoding="utf-8") as fh:
                json.dump(result.to_dict(), fh, ensure_ascii=False, indent=1)
            if result.meta:
                write_json(d / RESULT_FILE, build_document(result.meta, result.findings))
                write_json(d / EXTRA_FILE, build_document(result.meta, result.extra_findings))
            return d
        except OSError:
            log.exception("점검 이력 저장 실패")
            return Path("")


def _context_for(f: ElementFinding) -> str:
    if f.technique in ("HOMOGLYPH", "JAMO"):
        return "obfuscated"
    if f.technique in ("TRANSPARENT", "OFFSCREEN"):
        return "hidden"
    return str(f.detail.get("context", "hidden"))


def _jsonable(d: dict[str, Any]) -> dict[str, Any]:
    try:
        json.dumps(d, ensure_ascii=False)
        return d
    except (TypeError, ValueError):
        return {k: str(v) for k, v in d.items()}


# ---------------------------------------------------------------------------
# 탐색 (async)
# ---------------------------------------------------------------------------
class _Crawl:
    def __init__(self, auditor: SiteAuditor, entry: str, deadline: float | None, result: AuditResult) -> None:
        self.a = auditor
        self.config = auditor.config
        self.entry = entry
        self.deadline = deadline
        self.result = result
        self.findings: list[ElementFinding] = []
        self.snapshots: list[PageSnapshot] = []
        self.titles: dict[str, str] = {}
        self.seen: set[str] = set()
        self.hashes: dict[tuple[str, str], str] = {}
        self.visited = 0
        self.timed_out = False
        self.engine_label = ""
        self.stats: dict[str, Any] = {}
        self.scope = str(self.config.get("audit.scope", "host") or "host")
        # 진입 주소가 다른 호스트로 이동(리다이렉트)하면 최종 주소도 탐색 범위에 넣음
        self.scope_urls: list[str] = [entry]
        self.max_pages = int(self.config.get("audit.max_pages", 3000))
        self.max_depth = int(self.config.get("audit.max_depth", 50))
        self.keep_snapshots = bool(auditor.deferred) and bool(self.config.get("audit.run_deferred", True))
        # 달력(이전 달·다음 달)처럼 날짜만 바뀌며 끝없이 이어지는 주소는 연속 N번까지만 따라감
        self.max_date_hops = int(self.config.get("audit.max_date_hops", 12) or 0)
        self.date_hops: dict[str, int] = {}
        self.stats["date_hops_skipped"] = 0

    def _in_scope(self, url: str) -> bool:
        return any(in_scope(url, base, self.scope) for base in self.scope_urls)

    def _time_up(self) -> bool:
        if self.deadline is not None and time.monotonic() >= self.deadline:
            self.timed_out = True
            return True
        return False

    async def run(self, engine: str) -> None:
        from .engines import open_engine

        eng = await open_engine(self.config, engine, self.a._status)
        self.engine_label = eng.label
        if hasattr(eng, "notify"):
            eng.notify = self._challenge_event
            eng.skip_event = self.a.challenge_skip
            eng.cancel_event = self.a.cancel_event
        self.a._phase("crawl", {"engine": eng.label})
        queue: asyncio.Queue = asyncio.Queue()
        self.seen.add(compare_key(self.entry))
        await queue.put((self.entry, 0, ""))
        # 페이지 대기(네트워크) 시간이 대부분이라 코어 수의 3배까지 탭을 열어도 빨라짐 (최대 max_tabs)
        # (벤치마크 추천 설정 찾기: 4코어 PC 에서 8탭 → 12탭이 16% 빠르고 결과는 같음)
        n_workers = max(1, int(self.config.get("audit.concurrency", 0) or 0) or max(4, 3 * (os.cpu_count() or 2)))
        n_workers = min(n_workers, eng.max_workers)
        t_start = time.monotonic()
        active = [0]
        # 사이트맵: 링크로 닿지 않는 페이지 보충 (링크 탐색 대기열이 비었을 때 이어서 방문)
        from collections import deque

        self.sitemap_queue: deque = deque()
        self.stats["sitemap_urls"] = 0
        self.stats["sitemap_visited"] = 0
        if self.config.get("audit.use_sitemap", True):
            active[0] += 1

            async def load_sitemap() -> None:
                from .sitemap import sitemap_urls

                try:
                    limit = int(self.config.get("audit.sitemap_max_urls", 2000))
                    urls = await asyncio.to_thread(sitemap_urls, self.entry, self.a.services.fetcher, limit)
                    n = 0
                    for u in urls:
                        c = normalize_link(u, self.entry)
                        if c and is_crawlable(c) and self._in_scope(c):
                            self.sitemap_queue.append(c)
                            n += 1
                    self.stats["sitemap_urls"] = n
                except Exception:
                    log.debug("사이트맵 읽기 실패", exc_info=True)
                finally:
                    active[0] -= 1

            asyncio.ensure_future(load_sitemap())

        def next_sitemap() -> tuple[str, int, str] | None:
            while self.sitemap_queue:
                u = self.sitemap_queue.popleft()
                key = compare_key(u)
                if key in self.seen:
                    continue
                self.seen.add(key)
                self.stats["sitemap_visited"] += 1
                return (u, 1, "sitemap")
            return None

        async def worker(k: int) -> None:
            handle = await eng.open_worker()
            try:
                while True:
                    # 보안 확인 때문에 창을 띄운 뒤에는 탭 수를 줄임 (남은 탭이 대기열을 이어서 처리)
                    limit = int(getattr(eng, "worker_limit", 0) or 0)
                    if limit and k >= limit:
                        return
                    try:
                        item = queue.get_nowait()
                        from_queue = True
                    except asyncio.QueueEmpty:
                        item = next_sitemap() if not (self.a.cancel_event.is_set() or self._time_up()) else None
                        from_queue = False
                        if item is None:
                            # 다른 탭이 아직 페이지를 처리 중이면 새 링크가 들어올 수 있으므로 잠시 대기
                            if active[0] == 0 or self.a.cancel_event.is_set() or self._time_up():
                                return
                            await asyncio.sleep(0.05)
                            continue
                    active[0] += 1
                    try:
                        if self.a.cancel_event.is_set() or self._time_up() or self.visited >= self.max_pages:
                            continue
                        await self._visit(eng, handle, queue, *item)
                    except Exception:
                        log.exception("페이지 처리 오류: %s", item[0])
                    finally:
                        active[0] -= 1
                        if from_queue:
                            queue.task_done()
                        if self.a.cb.on_progress:
                            try:
                                self.a.cb.on_progress(self.visited, queue.qsize(), time.monotonic() - t_start)
                            except Exception:
                                pass
            finally:
                await eng.close_worker(handle)

        try:
            await asyncio.gather(*(worker(k) for k in range(n_workers)))
        finally:
            await eng.close()
        self.stats.update({"visited": self.visited, "workers": n_workers, "engine": eng.label,
                           "crawl_sec": round(time.monotonic() - t_start, 2), "queued_left": queue.qsize()})
        ch = getattr(eng, "challenge_stats", None)
        if ch and ch.get("pages"):
            self.stats["challenge"] = dict(ch)

    def _challenge_event(self, kind: str, info: dict[str, Any]) -> None:
        """보안 확인 진행 안내. 사용자를 기다린 시간은 전체 시간 예산에서 빼 줌."""
        url = info.get("url", "")
        if kind == "challenge_opening":
            self.a._status(f"보안 확인 화면이 나와 브라우저 창을 여는 중… {url}")
        elif kind == "challenge":
            self.a._status(f"보안 확인 필요: 새로 열린 브라우저 창에서 확인을 마치면 이어서 점검합니다 "
                           f"(최대 {info.get('timeout', 0):.0f}초) · {url}")
        elif kind == "challenge_done":
            waited = float(info.get("waited", 0.0) or 0.0)
            if self.deadline is not None and waited > 0:
                self.deadline += waited
            if info.get("passed"):
                self.a._status(f"보안 확인 통과 ({waited:.0f}초) · 창이 보이는 브라우저로 이어서 점검합니다")
            else:
                self.a._status(f"보안 확인을 통과하지 못함 ({info.get('reason', '')}) · 확인이 필요한 페이지는 점검하지 못함으로 기록합니다")
        elif kind == "challenge_repeat":
            self.a._status("보안 확인을 마쳤는데도 사이트가 계속 확인을 요구합니다 · 더 묻지 않고 해당 페이지는 점검하지 못함으로 기록합니다 "
                           "(누리집 운영 기관에 점검 PC 접속 허용을 요청하세요)")
        if self.a.cb.on_challenge:
            try:
                self.a.cb.on_challenge(kind, info)
            except Exception:
                log.debug("보안 확인 콜백 실패", exc_info=True)

    async def _visit(self, eng: Any, handle: Any, queue: asyncio.Queue, url: str, depth: int, referrer: str) -> None:
        self.visited += 1
        t0 = time.monotonic()
        snap = await eng.visit(handle, url, depth, referrer)
        report = PageReport(url=snap.url or url, title=snap.title, status=snap.status, depth=depth,
                            referrer=referrer, error=snap.error)
        more_links: list[str] = []
        # 리다이렉트된 최종 주소도 방문 처리
        if snap.url:
            self.seen.add(compare_key(snap.url))
            if depth == 0 and not self._in_scope(snap.url):
                self.scope_urls.append(snap.url)
                log.info("진입 주소가 %s 로 이동해 탐색 범위에 추가", snap.url)
        if snap.frames:
            # 같은 페이지를 다른 주소(목록 상태 쿼리·index 파일)로 다시 연 경우만 중복으로 처리
            dkey = (alias_key(snap.url), snap.content_hash)
            dup = self.hashes.get(dkey)
            if dup and dup != snap.url and self.config.get("audit.dedupe_same_content", True):
                report.duplicate_of = dup
            else:
                self.hashes[dkey] = snap.url
                in_scope_page = self._in_scope(snap.url) or depth == 0
                if in_scope_page:
                    found = self.a.analyze(snap)
                    found = await self._overlap(eng, snap, found)
                    need = self.a.missing_selectors(snap, found)
                    resolved = {}
                    for fi, ids in need.items():
                        resolved[fi] = await eng.resolve(snap, fi, sorted(set(ids)))
                    if self.keep_snapshots:
                        await eng.prepare_deferred(snap)
                    found = self.a.fill_locations(snap, found, resolved)
                    self.findings.extend(found)
                    self.titles[snap.url] = snap.title
                    report.findings = sum(1 for f in found if f.technique in CORE_TECHNIQUES and not f.detail.get("gray"))
                    report.extra_findings = sum(1 for f in found if f.technique not in CORE_TECHNIQUES and not f.detail.get("gray"))
                    for f in found:
                        if not f.detail.get("gray") and self.a.cb.on_finding:
                            try:
                                self.a.cb.on_finding(_preview(f, snap.title))
                            except Exception:
                                pass
                    if self.keep_snapshots:
                        self.snapshots.append(_slim(snap))
                    # '더보기'·'이전 댓글'로 같은 페이지에 덧붙는 댓글·목록: 새로 생긴 요소만 추가로 분석
                    more_links = await self._expand(eng, handle, snap, report, found)
            report.frames = len(snap.frames)
            report.elements = sum(len(f.elements) for f in snap.frames)
            # 링크 수집 (스크립트 링크 클릭 탐색은 분석이 끝난 뒤 실행해 결과에 영향 없음)
            if not report.duplicate_of:
                try:
                    await eng.discover(handle, snap)
                except Exception:
                    log.debug("스크립트 링크 탐색 실패: %s", snap.url, exc_info=True)
            for link in self._links(snap) + more_links:
                key = compare_key(link)
                if key in self.seen:
                    continue
                self.seen.add(key)
                if self.max_date_hops and date_step(snap.url, link):
                    hops = self.date_hops.get(compare_key(snap.url), 0) + 1
                    if hops > self.max_date_hops:
                        self.stats["date_hops_skipped"] += 1
                        continue
                    self.date_hops[key] = hops
                if depth + 1 <= self.max_depth:
                    queue.put_nowait((link, depth + 1, snap.url))
        eng.detach(snap)
        report.elapsed_ms = int((time.monotonic() - t0) * 1000)
        self.result.pages.append(report)
        if self.a.cb.on_page:
            try:
                self.a.cb.on_page(report)
            except Exception:
                pass

    async def _overlap(self, eng: Any, snap: PageSnapshot, found: list[ElementFinding]) -> list[ElementFinding]:
        """화면에 보이는 것으로 계산됐지만 다른 요소 뒤에 가려진 광고 문구 → 추가 유형 OVERLAP.

        광고로 보이는(숨김 기준) 글만 브라우저에서 겹침을 확인하므로 거의 느려지지 않습니다."""
        check = getattr(eng, "occluded", None)
        scorer = self.a.scorer
        if check is None or scorer is None or not self.config.get("audit.check_overlap", True):
            return found
        from ..detectors.site_extras import overlap_finding

        th = scorer.threshold("hidden")
        taken = {(f.frame, f.element) for f in found if f.technique in CORE_TECHNIQUES}
        cands: dict[int, list[tuple[Any, Any]]] = {}
        for frame in snap.frames:
            for rec in frame.text_elements():
                if not rec.visible or len(rec.own) < 4 or len(rec.full_text) > 600 or (frame.index, rec.i) in taken:
                    continue
                if scorer.assess(rec.full_text, "visible").score < th:  # '노출 광고' 판정에서 이미 계산한 점수 (캐시)
                    continue
                v = scorer.assess(rec.full_text, "hidden")
                if v.is_ad:
                    cands.setdefault(frame.index, []).append((rec, v))
        if not cands:
            return found
        out = list(found)
        for fi, items in cands.items():
            frame = snap.frame(fi)
            try:
                covered = await check(snap, fi, [r.i for r, _ in items[:30]])
            except Exception:
                log.debug("겹침 확인 실패: %s", snap.url, exc_info=True)
                continue
            for rec, v in items:
                cover = covered.get(rec.i)
                if not cover or frame is None:
                    continue
                # 같은 요소의 '노출 광고'는 '가려진 광고'로 바꿔 기록
                out = [f for f in out if not (f.detector == "plain_ad" and f.frame == fi and f.element == rec.i)]
                ov = overlap_finding(frame, rec.i, rec.full_text, v, cover)
                ov.url = snap.url   # 탐지기 결과와 같이 페이지 주소를 붙임 (없으면 결과 파일에서 빠짐)
                out.append(ov)
        return out

    async def _expand(self, eng: Any, handle: Any, snap: PageSnapshot, report: PageReport,
                      first: list[ElementFinding]) -> list[str]:
        """'더보기'로 불러온 내용 분석 → 새로 생긴 링크 목록. (first: 이 페이지를 처음 분석한 결과)"""
        expand = getattr(eng, "expand", None)
        if expand is None or self.a.cancel_event.is_set() or self._time_up():
            return []
        try:
            more = await expand(handle, snap)
        except Exception:
            log.debug("더보기 불러오기 실패: %s", snap.url, exc_info=True)
            return []
        if more is None:
            return []
        try:
            if more.frames and more.frames[0].new_elements:
                main = more.frames[0]
                found = [f for f in self.a.analyze(more)
                         if f.frame == main.index and f.element is not None and f.element in main.new_elements]
                need = self.a.missing_selectors(more, found)
                resolved = {fi: await eng.resolve(more, fi, sorted(set(ids))) for fi, ids in need.items()}
                found = self.a.fill_locations(more, found, resolved)
                # 새 요소가 덧붙어 처음 선택자가 두 곳 이상을 가리키게 된 경우 다시 계산
                relocate = getattr(eng, "relocate", None)
                items = [(n, f.element, f.location) for n, f in enumerate(first)
                         if f.frame == main.index and f.element is not None and f.location and ">>>" not in f.location]
                if relocate is not None and items:
                    for n, sel in (await relocate(handle, items)).items():
                        first[n].detail["location_before_more"] = first[n].location
                        first[n].location = main.location_of(sel)
                for f in found:
                    f.detail["loaded_by_click"] = True
                    f.reason = f"'더보기'로 불러온 내용 · {f.reason}" if f.reason else "'더보기'로 불러온 내용"
                self.findings.extend(found)
                report.findings += sum(1 for f in found if f.technique in CORE_TECHNIQUES and not f.detail.get("gray"))
                report.extra_findings += sum(1 for f in found if f.technique not in CORE_TECHNIQUES and not f.detail.get("gray"))
                for f in found:
                    if not f.detail.get("gray") and self.a.cb.on_finding:
                        try:
                            self.a.cb.on_finding(_preview(f, snap.title))
                        except Exception:
                            pass
            return self._links(more)
        finally:
            eng.detach(more)

    def _links(self, snap: PageSnapshot) -> list[str]:
        out: list[str] = []
        for u in getattr(snap, "discovered", []) or []:
            c = normalize_link(u, snap.url)
            if c and is_crawlable(c) and self._in_scope(c):
                out.append(c)
        for frame in snap.frames:
            base = frame.url or snap.url
            for link in frame.links:
                cands = []
                href = link.get("href") or ""
                if href:
                    cands.append(normalize_link(href, base))
                if link.get("onclick"):
                    cands.extend(normalize_link(u, base) for u in urls_from_script(link.get("onclick", ""), base))
                raw = link.get("raw") or ""
                if raw.lower().startswith("javascript:"):
                    cands.extend(normalize_link(u, base) for u in urls_from_script(raw, base))
                for c in cands:
                    if c and is_crawlable(c) and self._in_scope(c):
                        out.append(c)
        return out


def _slim(snap: PageSnapshot) -> PageSnapshot:
    """탐지 완료 뒤 분석(OCR 등)에 필요한 정보(이미지·프레임 경로)만 남긴 가벼운 복사본."""
    from .model import FrameSnapshot

    frames = []
    for f in snap.frames:
        frames.append(FrameSnapshot(index=f.index, url=f.url, prefix=f.prefix, depth=f.depth, title=f.title,
                                    parent=f.parent, iframe_element=f.iframe_element, images=list(f.images)))
    return PageSnapshot(url=snap.url, requested_url=snap.requested_url, title=snap.title, status=snap.status,
                        frames=frames, depth=snap.depth, engine=snap.engine)


def _preview(f: ElementFinding, title: str) -> SiteFinding:
    return SiteFinding(
        id="", url=f.url, location=f.location, evidence_text=" ".join(f.evidence.split())[:1000],
        technique=f.technique if f.technique in CORE_TECHNIQUES else ETC,
        extra_finding=f.extra_name if f.technique not in CORE_TECHNIQUES else "",
        confidence=f.confidence, category=f.category, reason=f.reason, detector=f.detector,
        terms=list(f.terms), frame_url=f.frame_url, page_title=title, detail=_jsonable(f.detail),
    )


def run_audit(config: Any, entry_url: str, out_dir: Path | None = None, callbacks: AuditCallbacks | None = None,
              cancel_event: threading.Event | None = None, registry: PluginRegistry | None = None,
              services: Services | None = None, challenge_skip: threading.Event | None = None) -> AuditResult:
    auditor = SiteAuditor(config, registry=registry, services=services, callbacks=callbacks, cancel_event=cancel_event,
                          challenge_skip=challenge_skip)
    try:
        return auditor.run(entry_url, out_dir)
    finally:
        auditor.close()


def tool_version() -> str:
    return __version__
