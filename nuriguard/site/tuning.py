"""벤치마크 사이트로 점검 성능 측정(bench)과 추천 설정 찾기(tune).

점수(추정)는 공모전 방식: 정답 검출 45 × 재현율 + 정확도 35 × 정밀도 + 시간 20 × (1 - 소요 시간/30분)
여러 사이트를 합칠 때 재현율·정밀도는 전체 합계로, 시간 점수는 사이트별 평균으로 계산합니다.

추천 설정 찾기
1. 현재 설정으로 모든 벤치마크 사이트를 점검·채점 (기준)
2. 설정 항목을 하나씩 후보 값으로 바꿔 그 항목과 관련된 사이트만 다시 점검 (좌표 탐색)
   - 정답 검출·정확도 점수(45+35)가 높은 값을 고르고, 같으면 8% 이상 빠를 때만 더 빠른 값을 고름
3. 고른 값을 모두 적용해 전체 사이트로 다시 확인 → 검출·정확도가 줄거나 5% 넘게 느려지면 현재 설정 유지를 권장
"""

from __future__ import annotations

import html
import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import app_paths
from ..config import deep_merge
from .scoring import TIME_CAP_SEC, Answer as ScoreAnswer, score as score_result

log = logging.getLogger("nuriguard.site.tuning")

# 벤치마크 점검에만 쓰는 고정 설정 (결과 비교에 영향 없는 느린 단계·이력 저장 끔)
# 반복 실행: 점검 이력을 남기지 않고, 보안 확인 창을 띄우지 않음 (벤치마크 사이트에는 확인 화면이 없음)
BENCH_FIXED: dict[str, Any] = {"audit": {"save_history": False, "run_deferred": False, "challenge_manual": False}}
SPEED_MARGIN = 0.92       # 결과가 같을 때 이 비율보다 빨라야 더 빠른 값으로 바꿈
QUALITY_EPS = 1e-6


# ---------------------------------------------------------------------------
# 결과
# ---------------------------------------------------------------------------
@dataclass
class SiteScore:
    id: str
    name: str = ""
    answers: int = 0
    counted: int = 0          # 채점 대상 제출 수 (스키마 오류·중복 제외)
    tp: int = 0
    fp: int = 0
    fn: int = 0
    elapsed_sec: float = 0.0
    pages: int = 0
    error: str = ""
    misses: list[dict[str, Any]] = field(default_factory=list)
    false_positives: list[dict[str, Any]] = field(default_factory=list)

    @property
    def time_score(self) -> float:
        return 20.0 * max(0.0, 1.0 - self.elapsed_sec / TIME_CAP_SEC)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["time_score"] = round(self.time_score, 3)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SiteScore":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**d)


@dataclass
class Aggregate:
    answers: int = 0
    counted: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0
    elapsed_sec: float = 0.0
    time_score: float = 0.0

    @property
    def recall(self) -> float:
        return self.tp / self.answers if self.answers else 1.0

    @property
    def precision(self) -> float:
        return self.tp / self.counted if self.counted else (1.0 if not self.fp else 0.0)

    @property
    def quality(self) -> float:
        """정답 검출(45) + 정확도(35) 점수."""
        return 45.0 * self.recall + 35.0 * self.precision

    @property
    def score(self) -> float:
        return self.quality + self.time_score

    def to_dict(self) -> dict[str, Any]:
        return {"answers": self.answers, "counted": self.counted, "tp": self.tp, "fp": self.fp, "fn": self.fn,
                "recall": round(self.recall, 4), "precision": round(self.precision, 4),
                "elapsed_sec": round(self.elapsed_sec, 2), "time_score": round(self.time_score, 2),
                "quality": round(self.quality, 2), "score": round(self.score, 2)}


def aggregate(sites: list[SiteScore]) -> Aggregate:
    a = Aggregate()
    for s in sites:
        a.answers += s.answers
        a.counted += s.counted
        a.tp += s.tp
        a.fp += s.fp
        a.fn += s.fn
        a.elapsed_sec += s.elapsed_sec
    a.time_score = sum(s.time_score for s in sites) / len(sites) if sites else 0.0
    return a


@dataclass
class BenchResult:
    sites: list[SiteScore] = field(default_factory=list)
    overrides: dict[str, Any] = field(default_factory=dict)
    cancelled: bool = False

    @property
    def total(self) -> Aggregate:
        return aggregate(self.sites)

    def site(self, sid: str) -> SiteScore | None:
        return next((s for s in self.sites if s.id == sid), None)

    def summary(self) -> str:
        t = self.total
        lines = [f"추정 점수 {t.score:.1f}/100 = 검출 {45 * t.recall:.1f}/45 + 정확도 {35 * t.precision:.1f}/35 + 시간 {t.time_score:.1f}/20",
                 f"정답 {t.answers}건 중 {t.tp}건 검출 (재현율 {t.recall:.1%}) · 오탐 {t.fp}건 (정밀도 {t.precision:.1%}) · 점검 시간 합계 {t.elapsed_sec:.1f}초"]
        for s in self.sites:
            lines.append(f"  {s.id:<10} 정답 {s.answers:>3} · 검출 {s.tp:>3} · 오탐 {s.fp:>2} · 미탐 {s.fn:>2} · {s.elapsed_sec:5.1f}초 · {s.pages}쪽"
                         + (f" · 오류: {s.error}" if s.error else ""))
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"total": self.total.to_dict(), "sites": [s.to_dict() for s in self.sites], "overrides": self.overrides,
                "cancelled": self.cancelled}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "BenchResult":
        return cls([SiteScore.from_dict(s) for s in d.get("sites") or []], dict(d.get("overrides") or {}),
                   bool(d.get("cancelled")))


# ---------------------------------------------------------------------------
# 벤치마크 점검
# ---------------------------------------------------------------------------
def _nested(flat: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in flat.items():
        node = out
        parts = key.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value
    return out


def bench_config(config: Any, overrides: dict[str, Any] | None = None) -> Any:
    return config.copy(deep_merge(BENCH_FIXED, _nested(overrides or {})))


def run_bench(config: Any, site_ids: list[str] | None = None, *, overrides: dict[str, Any] | None = None,
              server: Any = None, cache: dict | None = None, services: Any = None, registry: Any = None,
              cancel: threading.Event | None = None, on_site: Callable[[SiteScore], None] | None = None,
              on_status: Callable[[str], None] | None = None, out_root: Path | None = None) -> BenchResult:
    """벤치마크 사이트를 점검·채점. overrides: {'audit.idle_ms': 400, ...} 처럼 바꿔 볼 설정."""
    from . import bench
    from .auditor import AuditCallbacks, run_audit

    ids = list(site_ids or bench.site_ids())
    srv = server or bench.start()
    cfg = bench_config(config, overrides)
    root = out_root or (app_paths.data_dir() / "bench" / "last")
    result = BenchResult(overrides=dict(overrides or {}))
    try:
        for sid in ids:
            if cancel is not None and cancel.is_set():
                result.cancelled = True
                break
            site = bench.get_site(sid)
            if on_status:
                on_status(f"{site.name} 점검 중…")
            ss = SiteScore(sid, site.name, answers=len(site.answers))
            try:
                res = run_audit(cfg, site.entry_url(srv.base), out_dir=root / sid, cancel_event=cancel,
                                registry=registry, services=services,
                                callbacks=AuditCallbacks(on_status=None))
                ss.elapsed_sec = round(res.elapsed_sec, 2)
                ss.pages = len([p for p in res.pages if not p.error and not p.duplicate_of])
                ss.error = res.error
                if res.result_path:
                    answers = [ScoreAnswer(a["url"], a["location"], a["technique"]) for a in site.answers_for(srv.base)]
                    rep = score_result(res.result_path, answers, cfg, resolver="browser", cache=cache)
                    ss.counted = rep.tp + rep.fp
                    ss.tp, ss.fp, ss.fn = rep.tp, rep.fp, rep.fn
                    ss.misses = [dict(m, url=m["url"].replace(srv.base, "")) for m in rep.misses]
                    ss.false_positives = [dict(f, url=f["url"].replace(srv.base, "")) for f in rep.false_positives]
                else:
                    ss.fn = ss.answers
            except Exception as exc:  # pragma: no cover - 점검 오류는 결과에 기록
                log.exception("벤치마크 점검 오류: %s", sid)
                ss.error = f"{type(exc).__name__}: {exc}"
                ss.fn = ss.answers
            result.sites.append(ss)
            if on_site:
                on_site(ss)
    finally:
        if server is None:
            srv.shutdown()
    return result


# ---------------------------------------------------------------------------
# 추천 설정 찾기
# ---------------------------------------------------------------------------
@dataclass
class Param:
    key: str
    label: str
    values: list[dict[str, Any]]
    sites: tuple[str, ...] | None = None
    quick: bool = True
    needs: str = ""           # llm: sLLM 을 쓸 때만 / nollm: sLLM 이 없을 때만
    help: str = ""


def _v(key: str, *vals: Any) -> list[dict[str, Any]]:
    return [{key: v} for v in vals]


DETECT_SITES = ("gov", "css", "text", "frames", "community", "clean")
PARAMS: list[Param] = [
    Param("audit.ad_thresholds.hidden", "숨긴 문구 판정 기준", _v("audit.ad_thresholds.hidden", 0.16, 0.19, 0.22, 0.26, 0.3),
          DETECT_SITES, help="숨긴 문구가 불법광고인지 판단하는 점수 기준 (낮을수록 많이 찾지만 오탐 위험)"),
    Param("audit.ad_thresholds.obfuscated", "변형 문구 판정 기준", _v("audit.ad_thresholds.obfuscated", 0.16, 0.19, 0.22, 0.26, 0.3),
          DETECT_SITES, help="자모 분해·닮은꼴 문자로 바꾼 문구의 판정 기준"),
    Param("audit.keep_gray_without_llm", "애매한 후보 포함 (sLLM 없을 때)", _v("audit.keep_gray_without_llm", False, True),
          DETECT_SITES, needs="nollm", help="sLLM 을 쓸 수 없을 때 기준에 조금 못 미치는 후보도 결과에 넣을지"),
    Param("audit.gray_margin", "sLLM 재확인 범위", _v("audit.gray_margin", 0.06, 0.12, 0.18), DETECT_SITES, quick=False,
          needs="llm", help="판정 기준보다 이만큼 낮은 점수까지 sLLM 으로 재확인"),
    Param("audit.llm_threshold", "sLLM 판정 기준", _v("audit.llm_threshold", 0.4, 0.5, 0.6), DETECT_SITES, quick=False,
          needs="llm", help="sLLM 이 불법광고일 확률을 이 값 이상으로 보면 검출"),
    Param("audit.contrast_threshold", "배경과 같은 색 기준 (명암 대비)", _v("audit.contrast_threshold", 1.08, 1.15, 1.3, 1.5),
          ("css", "gov", "frames", "clean"), quick=False, help="글자색과 배경색의 명암 대비가 이 값 이하이면 투명 텍스트"),
    Param("audit.opacity_threshold", "투명도 기준", _v("audit.opacity_threshold", 0.05, 0.1, 0.2, 0.35),
          ("css", "gov", "clean"), quick=False, help="opacity 가 이 값 미만이면 투명 텍스트"),
    Param("audit.idle_ms", "로딩 뒤 네트워크 대기 (ms)", _v("audit.idle_ms", 100, 200, 400, 700),
          ("egov", "community", "frames"), help="AJAX 댓글처럼 늦게 오는 내용을 기다리는 시간"),
    Param("audit.settle_max_sec", "페이지당 최대 대기 (초)", _v("audit.settle_max_sec", 2, 4, 6),
          ("egov", "community", "frames"), quick=False, help="로딩이 끝나지 않을 때 기다리는 최대 시간"),
    Param("audit.max_more_clicks", "'더보기' 최대 누름 수", _v("audit.max_more_clicks", 2, 5, 10),
          ("egov", "community"), quick=False, help="댓글·목록 '더보기'를 누르는 최대 횟수"),
    Param("audit.max_clicks_per_page", "스크립트 링크 확인 수", _v("audit.max_clicks_per_page", 10, 30, 60),
          ("egov",), quick=False, help="javascript: 링크·쪽 번호 버튼을 눌러 이동 주소를 확인하는 최대 개수"),
    Param("audit.concurrency", "동시에 여는 탭 수",
          [{"audit.concurrency": 0, "audit.max_tabs": 12}, {"audit.concurrency": 6, "audit.max_tabs": 12},
           {"audit.concurrency": 8, "audit.max_tabs": 12}, {"audit.concurrency": 16, "audit.max_tabs": 16}],
          ("large", "egov"), help="0 = 자동 (CPU 코어 수의 3배, 최소 4, 최대 12)"),
]


@dataclass
class Trial:
    key: str
    label: str
    value: dict[str, Any]
    sites: list[str]
    total: dict[str, Any]
    chosen: bool = False
    current: bool = False


@dataclass
class TuneReport:
    mode: str = "quick"
    started: float = 0.0
    finished: float = 0.0
    site_ids: list[str] = field(default_factory=list)
    llm: bool = False
    baseline: BenchResult | None = None
    final: BenchResult | None = None
    current: dict[str, Any] = field(default_factory=dict)
    recommended: dict[str, Any] = field(default_factory=dict)
    trials: list[Trial] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cancelled: bool = False
    run_dir: str = ""

    def changes(self) -> list[dict[str, Any]]:
        """바꾸기를 권하는 설정 목록."""
        out = []
        labels = {k: p for p in PARAMS for k in p.values[0]}
        for key, value in self.recommended.items():
            p = labels.get(key)
            trials = [t for t in self.trials if key in t.value]
            reason = ""
            chosen = next((t for t in trials if t.chosen), None)
            base = next((t for t in trials if t.current), None)
            if chosen and base:
                reason = _effect(chosen.total, base.total)
            out.append({"key": key, "label": p.label if p else key, "current": self.current.get(key),
                        "recommended": value, "reason": reason, "help": p.help if p else ""})
        return out

    def params_summary(self) -> list[dict[str, Any]]:
        """확인한 설정 항목마다: 현재 값, 고른 값, 같은 결과(검출·오탐)가 나온 값들, 효과."""
        out = []
        by_param: dict[str, list[Trial]] = {}
        for t in self.trials:
            by_param.setdefault(t.key, []).append(t)
        p_of = {p.key: p for p in PARAMS}
        for key, trials in by_param.items():
            cur = next((t for t in trials if t.current), None)
            chosen = next((t for t in trials if t.chosen), cur)
            if cur is None or chosen is None:
                continue
            p = p_of.get(key)
            # 마지막 전체 확인에서 채택되지 않았으면 현재 값 유지 → 비교 기준도 현재 값
            changed = chosen is not cur and all(k in self.recommended for k in chosen.value)
            rec = chosen if changed else cur
            q = rec.total["quality"]
            same_vals = [t.value for t in trials if t.total["tp"] == rec.total["tp"] and t.total["fp"] == rec.total["fp"]]
            same = [_fmt_value(v, short=True) for v in sorted(same_vals, key=_sort_key)]
            # 검출·정확도가 떨어진 값, 같지만 눈에 띄게(8% 넘게) 느려진 값 / 빨랐지만 채택하지 않은 값
            worse = [f"{_fmt_value(t.value, short=True)}: " + _effect(t.total, rec.total) for t in trials
                     if t.total["quality"] < q - QUALITY_EPS
                     or (abs(t.total["quality"] - q) <= QUALITY_EPS and t.total["elapsed_sec"] > rec.total["elapsed_sec"] / SPEED_MARGIN)]
            faster = [f"{_fmt_value(t.value, short=True)}: " + _effect(t.total, rec.total) for t in trials
                      if t is not rec and abs(t.total["quality"] - q) <= QUALITY_EPS
                      and t.total["elapsed_sec"] < rec.total["elapsed_sec"] * SPEED_MARGIN]
            out.append({"key": key, "label": p.label if p else key, "help": p.help if p else "",
                        "current": _fmt_value(cur.value, short=True), "recommended": _fmt_value(rec.value, short=True),
                        "changed": changed, "effect": _effect(rec.total, cur.total) if changed else "",
                        "same": same, "worse": worse, "faster": faster})
        return out

    def summary(self) -> str:
        lines = [f"추천 설정 찾기 ({'꼼꼼히' if self.mode == 'full' else '빠르게'}) · 사이트 {len(self.site_ids)}개 · "
                 f"sLLM {'사용' if self.llm else '없음'} · {self.finished - self.started:.0f}초"]
        if self.baseline:
            lines.append("[현재 설정]")
            lines.append(self.baseline.summary())
        if self.final:
            lines.append("[추천 설정]")
            lines.append(self.final.summary())
        lines.append("[설정별 결과]")
        for p in self.params_summary():
            mark = "→ 변경" if p["changed"] else "유지"
            lines.append(f"  {p['label']}: {p['current']} {mark} {p['recommended'] if p['changed'] else ''}"
                         f"{'  (' + p['effect'] + ')' if p['effect'] else ''} · 같은 결과: {', '.join(p['same'])}"
                         + (f" · 나빠짐: {'; '.join(p['worse'])}" if p["worse"] else "")
                         + (f" · 더 빨랐지만 채택 안 함: {'; '.join(p['faster'])}" if p["faster"] else ""))
        if not self.changes():
            lines.append("현재 설정이 가장 좋습니다 (바꿀 설정 없음).")
        lines.extend(f"참고: {n}" for n in self.notes)
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "started": self.started, "finished": self.finished, "site_ids": self.site_ids,
                "llm": self.llm, "baseline": self.baseline.to_dict() if self.baseline else None,
                "final": self.final.to_dict() if self.final else None, "current": self.current,
                "recommended": self.recommended, "changes": self.changes(), "params": self.params_summary(),
                "trials": [asdict(t) for t in self.trials], "notes": self.notes, "cancelled": self.cancelled}

    def save(self, out_dir: Path | None = None) -> Path:
        d = out_dir or (app_paths.data_dir() / "tuning" / time.strftime("%Y%m%d_%H%M%S", time.localtime(self.started or time.time())))
        d.mkdir(parents=True, exist_ok=True)
        (d / "tune.json").write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        (d / "report.html").write_text(render_html(self), encoding="utf-8")
        self.run_dir = str(d)
        return d

    @classmethod
    def load(cls, path: Path) -> "TuneReport":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        rep = cls(mode=d.get("mode", "quick"), started=float(d.get("started") or 0), finished=float(d.get("finished") or 0),
                  site_ids=list(d.get("site_ids") or []), llm=bool(d.get("llm")), current=dict(d.get("current") or {}),
                  recommended=dict(d.get("recommended") or {}), notes=list(d.get("notes") or []),
                  cancelled=bool(d.get("cancelled")), run_dir=str(Path(path).parent))
        rep.baseline = BenchResult.from_dict(d["baseline"]) if d.get("baseline") else None
        rep.final = BenchResult.from_dict(d["final"]) if d.get("final") else None
        rep.trials = [Trial(**{k: v for k, v in t.items() if k in Trial.__dataclass_fields__}) for t in d.get("trials") or []]
        return rep


def latest_report() -> TuneReport | None:
    """데이터 폴더에 저장된 가장 최근 '추천 설정 찾기' 결과."""
    base = app_paths.data_dir() / "tuning"
    for f in sorted(base.glob("*/tune.json"), reverse=True) if base.is_dir() else []:
        try:
            return TuneReport.load(f)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return None


def llm_available(config: Any) -> bool:
    if not (config.get("llm.enabled", True) and config.get("audit.llm_verify", True)):
        return False
    backend = str(config.get("llm.backend", "auto") or "auto")
    if backend == "none":
        return False
    if backend == "openai":
        return True
    from ..llm.backend import find_model, llama_cpp_available

    return find_model(config) is not None and llama_cpp_available()


def _value_of(config: Any, overrides: dict[str, Any], key: str) -> Any:
    return overrides[key] if key in overrides else config.get(key)


def _better(new: Aggregate, old: Aggregate) -> bool:
    """정답 검출·정확도 점수가 높으면 더 좋음, 같으면 충분히 빠를 때만."""
    if new.quality > old.quality + QUALITY_EPS:
        return True
    if new.quality < old.quality - QUALITY_EPS:
        return False
    return new.elapsed_sec < old.elapsed_sec * SPEED_MARGIN


def _no_worse(new: Aggregate, old: Aggregate) -> bool:
    """마지막 전체 확인: 검출·정확도가 줄지 않고 (같다면) 눈에 띄게 느려지지 않았는지.
    (빨라진 정도는 설정마다 관련 사이트에서 이미 확인했으므로 전체 합계로 다시 요구하지 않음)"""
    if new.quality > old.quality + QUALITY_EPS:
        return True
    if new.quality < old.quality - QUALITY_EPS:
        return False
    return new.elapsed_sec <= old.elapsed_sec * 1.05


def select_params(mode: str, llm: bool, site_ids: list[str]) -> list[Param]:
    out = []
    for p in PARAMS:
        if mode != "full" and not p.quick:
            continue
        if p.needs == "llm" and not llm or p.needs == "nollm" and llm:
            continue
        if p.sites is not None and not any(s in site_ids for s in p.sites):
            continue
        out.append(p)
    return out


def estimate_runs(mode: str, llm: bool, site_ids: list[str]) -> int:
    """점검 실행(사이트 단위) 횟수 추정 - 진행률 표시용."""
    n = 2 * len(site_ids)
    for p in select_params(mode, llm, site_ids):
        sites = [s for s in (p.sites or site_ids) if s in site_ids]
        n += len(sites) * max(0, len(p.values) - 1)
    return n


def tune(config: Any, mode: str = "quick", site_ids: list[str] | None = None, *, services: Any = None,
         registry: Any = None, cancel: threading.Event | None = None,
         progress: Callable[[int, int, str], None] | None = None, on_log: Callable[[str], None] | None = None,
         llm: bool | None = None) -> TuneReport:
    """추천 설정 찾기. mode: quick(주요 항목) | full(모든 항목)."""
    from . import bench

    ids = list(site_ids or bench.site_ids())
    use_llm = llm_available(config) if llm is None else llm
    rep = TuneReport(mode=mode, started=time.time(), site_ids=ids, llm=use_llm)
    params = select_params(mode, use_llm, ids)
    total = estimate_runs(mode, use_llm, ids)
    done = [0]

    def say(msg: str) -> None:
        log.info(msg)
        if on_log:
            on_log(msg)

    def tick(ss: SiteScore) -> None:
        done[0] += 1
        if progress:
            progress(min(done[0], total), total, f"{ss.name}: 검출 {ss.tp}/{ss.answers}, 오탐 {ss.fp}")

    if not use_llm:
        rep.notes.append("sLLM 을 쓸 수 없는 상태로 찾았습니다 (애매한 후보 재확인 관련 설정은 제외).")
    srv = bench.start()
    cache: dict = {}
    overrides: dict[str, Any] = {}
    try:
        say(f"현재 설정으로 벤치마크 사이트 {len(ids)}개 점검")
        base = run_bench(config, ids, server=srv, cache=cache, services=services, registry=registry, cancel=cancel, on_site=tick)
        rep.baseline = base
        if base.cancelled:
            rep.cancelled = True
            return rep
        say(f"현재 설정: {base.total.score:.1f}점 (검출 {base.total.tp}/{base.total.answers}, 오탐 {base.total.fp})")
        incumbent: dict[str, SiteScore] = {s.id: s for s in base.sites}
        for p in params:
            if cancel is not None and cancel.is_set():
                rep.cancelled = True
                break
            psites = [s for s in (p.sites or ids) if s in ids]
            keys = list(p.values[0].keys())
            cur = {k: _value_of(config, overrides, k) for k in keys}
            for k, v in cur.items():
                rep.current.setdefault(k, config.get(k))
            cands: list[dict[str, Any]] = [cur] + [v for v in p.values if v != cur]
            best_sites = [incumbent[s] for s in psites]
            best_agg = aggregate(best_sites)
            rep.trials.append(Trial(p.key, p.label, cur, psites, best_agg.to_dict(), current=True))
            cur_trial = rep.trials[-1]
            chosen_trial = cur_trial
            for v in cands[1:]:
                if cancel is not None and cancel.is_set():
                    rep.cancelled = True
                    break
                say(f"{p.label}: {_fmt_value(v)} 확인")
                r = run_bench(config, psites, overrides={**overrides, **v}, server=srv, cache=cache, services=services,
                              registry=registry, cancel=cancel, on_site=tick)
                if r.cancelled:
                    rep.cancelled = True
                    break
                agg = r.total
                t = Trial(p.key, p.label, v, psites, agg.to_dict())
                rep.trials.append(t)
                if _better(agg, best_agg):
                    best_agg, best_sites, chosen_trial = agg, r.sites, t
            chosen_trial.chosen = True
            if chosen_trial is not cur_trial:
                overrides.update(chosen_trial.value)
                for s in best_sites:
                    incumbent[s.id] = s
                say(f"{p.label}: {_fmt_value(cur)} → {_fmt_value(chosen_trial.value)}")
            if rep.cancelled:
                break
        changed = {k: v for k, v in overrides.items() if v != config.get(k)}
        if changed and not rep.cancelled:
            say("추천 설정으로 전체 사이트 다시 확인")
            final = run_bench(config, ids, overrides=changed, server=srv, cache=cache, services=services, registry=registry,
                              cancel=cancel, on_site=tick)
            rep.final = final
            if final.cancelled:
                rep.cancelled = True
            elif _no_worse(final.total, base.total):
                rep.recommended = changed
            else:
                rep.notes.append("바꾼 설정을 모두 적용하면 현재 설정보다 나아지지 않아 현재 설정 유지를 권장합니다.")
        rep.current = {k: config.get(k) for k in rep.recommended} | {k: v for k, v in rep.current.items() if k not in rep.recommended}
    finally:
        srv.shutdown()
        rep.finished = time.time()
        if progress:
            progress(total, total, "완료")
    return rep


def apply_recommendation(config: Any, recommended: dict[str, Any]) -> None:
    """추천 설정을 사용자 설정(data/config.yaml)에 반영 (저장은 호출한 쪽에서)."""
    for key, value in recommended.items():
        config.set(key, value)


def _fmt_value(v: dict[str, Any], short: bool = False) -> str:
    """{'audit.idle_ms': 400} → 'idle_ms=400' (short: '400'; 여러 값이면 첫 값만 - 나머지는 딸린 값)."""
    def one(x: Any) -> str:
        return "켬" if x is True else "끔" if x is False else str(x)

    if short:
        val = next(iter(v.values()), "")
        return "자동" if val == 0 and "audit.concurrency" in v else one(val)
    return ", ".join(f"{k.split('.')[-1]}={one(val)}" for k, val in v.items())


def _sort_key(v: dict[str, Any]) -> tuple:
    val = next(iter(v.values()), 0)
    return (0, float(val)) if isinstance(val, (int, float)) else (1, str(val))


def _effect(new: dict[str, Any], old: dict[str, Any]) -> str:
    parts = []
    if new["tp"] != old["tp"]:
        parts.append(f"검출 {new['tp'] - old['tp']:+d}")
    if new["fp"] != old["fp"]:
        parts.append(f"오탐 {new['fp'] - old['fp']:+d}")
    if old["elapsed_sec"]:
        pct = 100 * (new["elapsed_sec"] / old["elapsed_sec"] - 1)
        if abs(pct) >= 3 or not parts:
            parts.append(f"시간 {pct:+.0f}%")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# 보고서 (HTML)
# ---------------------------------------------------------------------------
def render_html(rep: TuneReport) -> str:
    def e(x: Any) -> str:
        return html.escape(str(x))

    def total_row(name: str, r: BenchResult | None) -> str:
        if r is None:
            return ""
        t = r.total
        return (f"<tr><td>{e(name)}</td><td>{t.score:.1f}</td><td>{t.tp}/{t.answers} ({t.recall:.1%})</td><td>{t.fp} ({t.precision:.1%})</td>"
                f"<td>{t.elapsed_sec:.1f}초</td></tr>")

    params = rep.params_summary()
    ch_rows = "".join(
        f"<tr class='{'on' if p['changed'] else ''}'><td>{e(p['label'])}<div class='sub'>{e(p['key'])}</div></td><td>{e(p['current'])}</td>"
        f"<td><b>{e(p['recommended'])}</b>{' (변경)' if p['changed'] else ' (유지)'}</td>"
        f"<td>{e(p['effect'])}{('<div class=sub>더 빨랐지만 전체 확인에서 채택 안 함: ' + e('; '.join(p['faster'])) + '</div>') if p['faster'] else ''}</td>"
        f"<td>{e(', '.join(p['same']))}</td><td>{e('; '.join(p['worse']))}</td></tr>" for p in params) or \
        "<tr><td colspan='6'>확인한 설정이 없습니다.</td></tr>"
    verdict = ("바꾸기를 권하는 설정이 있습니다 (파란 줄)." if rep.recommended else "현재 설정이 가장 좋습니다 (바꿀 설정 없음).")
    trial_rows = "".join(
        f"<tr class='{'on' if t.chosen else ''}'><td>{e(t.label)}</td><td>{e(_fmt_value(t.value))}{' (현재)' if t.current else ''}</td>"
        f"<td>{', '.join(t.sites)}</td><td>{t.total['tp']}/{t.total['answers']}</td><td>{t.total['fp']}</td>"
        f"<td>{t.total['elapsed_sec']:.1f}초</td><td>{t.total['quality']:.2f}</td></tr>" for t in rep.trials)
    site_rows = ""
    for r, label in ((rep.baseline, "현재"), (rep.final, "추천")):
        if r is None:
            continue
        for s in r.sites:
            site_rows += (f"<tr><td>{e(label)}</td><td>{e(s.name)} <span class='sub'>{e(s.id)}</span></td><td>{s.tp}/{s.answers}</td>"
                          f"<td>{s.fp}</td><td>{s.fn}</td><td>{s.elapsed_sec:.1f}초</td><td>{s.pages}</td></tr>")
    misses = ""
    last = rep.final or rep.baseline
    if last:
        for s in last.sites:
            for m in s.misses:
                misses += f"<li>미탐 · {e(s.id)} · {e(m['technique'])} · {e(m['url'])} · <code>{e(m['location'])}</code></li>"
            for f in s.false_positives:
                misses += f"<li>오탐 · {e(s.id)} · {e(f['technique'])} · {e(f['url'])} · <code>{e(f['location'])}</code> ({e(f.get('reason', ''))})</li>"
    notes = "".join(f"<li>{e(n)}</li>" for n in rep.notes)
    return f"""<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8"><title>추천 설정 찾기 결과</title>
<style>
body {{ font-family: Pretendard, "Malgun Gothic", sans-serif; background: #F4F6F9; color: #191F28; margin: 0; }}
.wrap {{ max-width: 1080px; margin: 0 auto; padding: 28px 20px 48px; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }} h2 {{ font-size: 16px; margin: 28px 0 10px; }}
.meta {{ color: #8B95A1; font-size: 13px; }}
.card {{ background: #fff; border: 1px solid #E5E8EB; border-radius: 12px; padding: 16px 18px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; background: #fff; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #EEF0F3; vertical-align: top; }}
th {{ color: #4E5968; font-weight: 600; background: #F9FAFB; }}
tr.on td {{ background: #E8F3FF; }}
.sub {{ color: #8B95A1; font-size: 12px; }}
code {{ font-size: 12px; background: #F2F4F6; padding: 1px 4px; border-radius: 4px; }}
li {{ margin: 3px 0; font-size: 13px; }}
</style></head><body><div class="wrap">
<h1>추천 설정 찾기 결과</h1>
<div class="meta">{'꼼꼼히' if rep.mode == 'full' else '빠르게'} · 벤치마크 사이트 {len(rep.site_ids)}개 · sLLM {'사용' if rep.llm else '없음'} ·
{time.strftime('%Y-%m-%d %H:%M', time.localtime(rep.started or time.time()))} · {rep.finished - rep.started:.0f}초</div>
<h2>점수 비교</h2><div class="card"><table><tr><th>설정</th><th>추정 점수</th><th>검출(재현율)</th><th>오탐(정밀도)</th><th>점검 시간 합계</th></tr>
{total_row('현재 설정', rep.baseline)}{total_row('추천 설정', rep.final)}</table></div>
<h2>설정별 결과</h2><div class="card"><p>{e(verdict)}</p><table><tr><th>설정</th><th>현재</th><th>추천</th><th>효과</th><th>같은 결과가 나온 값</th><th>나빠지거나 느려진 값</th></tr>{ch_rows}</table></div>
<h2>사이트별 결과</h2><div class="card"><table><tr><th>설정</th><th>사이트</th><th>검출</th><th>오탐</th><th>미탐</th><th>시간</th><th>쪽</th></tr>{site_rows}</table></div>
<h2>시도한 값</h2><div class="card"><table><tr><th>설정</th><th>값</th><th>확인한 사이트</th><th>검출</th><th>오탐</th><th>시간</th><th>검출·정확도 점수</th></tr>{trial_rows}</table>
<p class="sub">파란 줄이 고른 값입니다. 검출·정확도 점수(45+35)가 높은 값을 고르고, 같으면 8% 이상 빠를 때만 더 빠른 값을 고릅니다.</p></div>
<h2>남은 미탐·오탐</h2><div class="card"><ul>{misses or '<li>없음</li>'}</ul></div>
{f'<h2>참고</h2><div class="card"><ul>{notes}</ul></div>' if notes else ''}
</div></body></html>"""
