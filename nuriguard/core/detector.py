"""탐지 알고리즘(플러그인) 인터페이스.

플러그인 종류
-------------
``Detector``  (kind=page)
    페이지 전체(:class:`PageContent`)를 보고 0~1 점수를 반환합니다.
    ``phase`` 가 ``static`` 이면 OCR 전에, ``final`` 이면 OCR 등 보강 후에 실행됩니다.

``TextDetector``  (kind=text)
    텍스트만 보고 판단하는 알고리즘. ``detect_text(text, ctx)`` 만 구현하면
    본문/숨김/OCR 등 모든 텍스트에 자동 적용됩니다. (OCR 로 새 텍스트가 생기면 재실행)

``Verifier``  (kind=verifier)
    1차 결합 점수가 애매한 구간일 때만 호출되는 재검증기 (예: sLLM).
    ``verify(page, prelim, ctx)`` 가 반환한 확률을 1차 점수와 섞어 최종 점수를 만듭니다.

``Enricher``  (kind=enricher)
    페이지 정보를 보강하는 단계 (예: 이미지 OCR → 텍스트 추가).

``ElementDetector``  (kind=element)
    사이트 점검(진입 URL 1개 → 하위 페이지·게시글·댓글·iframe 탐색)에서 요소 단위로
    은닉·우회 기법을 찾는 탐지기. 결과는 ``result.json``(4종) / ``result_extra.json``(추가 유형)에 기록됩니다.
    ``detect_page(page, ctx)`` 가 :class:`nuriguard.site.model.ElementFinding` 목록을 반환합니다.

가장 간단한 플러그인 예시::

    from nuriguard.sdk import text_detector

    @text_detector(id="my_keywords", name="나의 키워드 탐지기", category="gambling")
    def detect(text: str) -> float:
        return 0.9 if "바카라" in text else 0.0
"""

from __future__ import annotations

import copy
import inspect
import math
import re
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Iterable

from .models import (
    DEFAULT_TEXT_SOURCES,
    AggregateResult,
    DetectorResult,
    Finding,
    PageContent,
    SegmentSource,
)

if TYPE_CHECKING:  # pragma: no cover
    from ..site.model import ElementFinding, ElementRec, FrameSnapshot, PageSnapshot
    from .context import DetectionContext, SetupEnv

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,63}$")


class PluginKind(str, Enum):
    PAGE = "page"
    TEXT = "text"
    VERIFIER = "verifier"
    ENRICHER = "enricher"
    ELEMENT = "element"


PLUGIN_KIND_LABELS = {
    "page": "페이지 탐지기",
    "text": "텍스트 탐지기",
    "verifier": "재검증기",
    "enricher": "보강 단계",
    "element": "요소 탐지기(사이트 점검)",
}


class Phase(str, Enum):
    STATIC = "static"  # OCR 등 보강 전
    FINAL = "final"    # 보강 후


class PluginUnavailable(Exception):
    """setup() 에서 필요한 모델/라이브러리가 없을 때 발생시키면 해당 플러그인은 비활성 처리."""


class PluginBase:
    """모든 플러그인의 공통 메타데이터와 수명주기."""

    id: ClassVar[str] = ""
    name: ClassVar[str] = ""
    version: ClassVar[str] = "0.1.0"
    author: ClassVar[str] = ""
    description: ClassVar[str] = ""
    kind: ClassVar[PluginKind] = PluginKind.PAGE
    default_enabled: ClassVar[bool] = True
    default_weight: ClassVar[float] = 1.0
    # 실행 비용 (low / medium / high) - 표시 및 시간 예산 판단용
    cost: ClassVar[str] = "low"
    # 기본 옵션 (GUI 에서 편집 가능)
    default_options: ClassVar[dict[str, Any]] = {}
    option_help: ClassVar[dict[str, str]] = {}
    # 필요한 파이썬 모듈 이름 (표시용)
    requires: ClassVar[tuple[str, ...]] = ()
    # detect() 가 여러 스레드에서 동시에 호출돼도 안전한지. False 면 엔진이 잠금을 걸어 순차 실행
    thread_safe: ClassVar[bool] = True

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        opts = copy.deepcopy(dict(self.default_options))
        if options:
            opts.update(options)
        self.options: dict[str, Any] = opts
        self.unavailable_reason: str = ""

    # 수명주기 -------------------------------------------------------------
    def setup(self, env: "SetupEnv") -> None:
        """모델 로드 등 무거운 초기화. 사용 불가 시 PluginUnavailable 을 발생."""

    def close(self) -> None:
        """자원 해제."""

    # 편의 --------------------------------------------------------------
    @classmethod
    def display_name(cls) -> str:
        return cls.name or cls.id

    @classmethod
    def meta(cls) -> dict[str, Any]:
        return {
            "id": cls.id,
            "name": cls.display_name(),
            "version": cls.version,
            "author": cls.author,
            "description": cls.description,
            "kind": cls.kind.value,
            "default_enabled": cls.default_enabled,
            "default_weight": cls.default_weight,
            "cost": cls.cost,
            "default_options": copy.deepcopy(dict(cls.default_options)),
            "requires": list(cls.requires),
        }

    def __repr__(self) -> str:  # pragma: no cover
        return f"<{type(self).__name__} id={self.id!r}>"


class Detector(PluginBase):
    """페이지 단위 탐지기."""

    kind: ClassVar[PluginKind] = PluginKind.PAGE
    phase: ClassVar[Phase] = Phase.STATIC

    def detect(self, page: PageContent, ctx: "DetectionContext") -> Any:
        """0~1 점수 또는 DetectorResult 를 반환 (float/tuple/dict 도 허용)."""
        raise NotImplementedError


class TextDetector(Detector):
    """텍스트 기반 탐지기. ``detect_text`` 만 구현하면 됩니다."""

    kind: ClassVar[PluginKind] = PluginKind.TEXT
    phase: ClassVar[Phase] = Phase.FINAL
    # 검사할 텍스트 소스 (None = 기본 전체)
    sources: ClassVar[tuple[SegmentSource, ...] | None] = None
    # True 면 소스별(본문/숨김/OCR...)로 따로 호출하고 최대값 사용, False 면 전체를 한 번에 호출
    per_source: ClassVar[bool] = False
    # 소스별 점수 배율 (per_source=True 일 때)
    source_weights: ClassVar[dict[str, float]] = {}
    # 한 번에 넘길 최대 글자 수
    max_chars: ClassVar[int] = 20000

    def detect_text(self, text: str, ctx: "DetectionContext") -> Any:
        raise NotImplementedError

    def allowed_sources(self) -> tuple[SegmentSource, ...]:
        return tuple(self.sources) if self.sources else DEFAULT_TEXT_SOURCES

    def detect(self, page: PageContent, ctx: "DetectionContext") -> DetectorResult:
        sources = self.allowed_sources()
        if not self.per_source:
            text = page.text(sources)[: self.max_chars]
            if not text.strip():
                return DetectorResult(detector=self.id, score=0.0)
            return coerce_result(self.id, self.detect_text(text, ctx))

        best = DetectorResult(detector=self.id, score=0.0)
        findings: list[Finding] = []
        cat_scores: dict[str, float] = {}
        for source in sources:
            text = page.text([source])[: self.max_chars]
            if not text.strip():
                continue
            res = coerce_result(self.id, self.detect_text(text, ctx))
            weight = float(self.source_weights.get(source.value, 1.0))
            score = clamp01(res.score * weight)
            for f in res.findings:
                if not f.source:
                    f.source = source.value
            findings.extend(res.findings)
            if res.category:
                cat_scores[res.category] = max(cat_scores.get(res.category, 0.0), score)
            if score > best.score:
                best = DetectorResult(detector=self.id, score=score, category=res.category, meta=res.meta)
        best.findings = findings
        best.category_scores = cat_scores
        return best


class Verifier(PluginBase):
    """애매한 판정을 재검증하는 단계 (sLLM 등)."""

    kind: ClassVar[PluginKind] = PluginKind.VERIFIER
    default_options: ClassVar[dict[str, Any]] = {}

    def should_verify(self, prelim: AggregateResult, ctx: "DetectionContext") -> bool:
        lo, hi = ctx.config.get("llm.gray_zone", [0.15, 0.85])
        return float(lo) <= prelim.score <= float(hi)

    def verify(self, page: PageContent, prelim: AggregateResult, ctx: "DetectionContext") -> Any:
        raise NotImplementedError


class Enricher(PluginBase):
    """페이지 정보 보강 단계 (OCR 등). ``enrich`` 는 page.segments 에 텍스트를 추가합니다."""

    kind: ClassVar[PluginKind] = PluginKind.ENRICHER
    default_weight: ClassVar[float] = 0.0

    def enrich(self, page: PageContent, ctx: "DetectionContext") -> dict[str, Any] | None:
        raise NotImplementedError


class ElementDetector(PluginBase):
    """사이트 점검용 요소 탐지기.

    - ``technique``: 찾는 기법 코드. 적격평가 4종(HOMOGLYPH/JAMO/TRANSPARENT/OFFSCREEN)은
      result.json 에, ``ETC`` 는 ``extra_name`` 과 함께 result_extra.json 에 기록됩니다.
    - ``stage``: ``inline`` = 페이지를 방문하면서 실행 (탐지 시간에 포함),
      ``deferred`` = 모든 페이지 탐색·result.json 작성(탐지 완료) 뒤에 실행 (OCR 처럼 느린 추가 유형용)
    - ``detect_page(page, ctx)`` 는 ``ElementFinding`` 목록을 반환합니다.
      ``ctx.ad(text, context)`` 로 문구가 불법광고인지 판정할 수 있습니다.
    """

    kind: ClassVar[PluginKind] = PluginKind.ELEMENT
    technique: ClassVar[str] = "ETC"
    extra_name: ClassVar[str] = ""
    stage: ClassVar[str] = "inline"

    def detect_page(self, page: "PageSnapshot", ctx: Any) -> "Iterable[ElementFinding]":
        raise NotImplementedError

    @classmethod
    def meta(cls) -> dict[str, Any]:
        m = super().meta()
        m.update({"technique": cls.technique, "extra_name": cls.extra_name, "stage": cls.stage})
        return m


# ---------------------------------------------------------------------------
# 결과 변환
# ---------------------------------------------------------------------------
def clamp01(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(v):
        return 0.0
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def _findings_from(detector_id: str, category: str | None, score: float, value: Any) -> list[Finding]:
    items: Iterable[Any]
    if value is None:
        return []
    if isinstance(value, (str, Finding, dict)):
        items = [value]
    else:
        items = value
    out: list[Finding] = []
    for item in items:
        if isinstance(item, Finding):
            if not item.detector:
                item.detector = detector_id
            out.append(item)
        elif isinstance(item, dict):
            out.append(
                Finding(
                    detector=item.get("detector", detector_id),
                    category=item.get("category", category or "other"),
                    score=clamp01(item.get("score", score)),
                    message=str(item.get("message", "")),
                    evidence=str(item.get("evidence", "")),
                    source=str(item.get("source", "")),
                    locator=str(item.get("locator", "")),
                    technique=str(item.get("technique", "")),
                )
            )
        elif item is not None:
            out.append(
                Finding(detector=detector_id, category=category or "other", score=score, message=str(item))
            )
    return out


def coerce_result(detector_id: str, value: Any, default_category: str | None = None) -> DetectorResult:
    """플러그인이 반환한 다양한 형태를 DetectorResult 로 통일.

    허용 형태: None, bool, float, (score, category), (score, category, message|findings),
    dict(score=, category=, findings=|message=, evidence=), DetectorResult
    """
    if isinstance(value, DetectorResult):
        value.detector = value.detector or detector_id
        value.score = clamp01(value.score)
        if value.category is None and default_category and value.score > 0:
            value.category = default_category
        for f in value.findings:
            if not f.detector:
                f.detector = detector_id
        return value
    if value is None:
        return DetectorResult(detector=detector_id, score=0.0)
    if isinstance(value, bool):
        score = 1.0 if value else 0.0
        return DetectorResult(
            detector=detector_id,
            score=score,
            category=default_category if value else None,
            findings=_findings_from(detector_id, default_category, score, "탐지됨") if value else [],
        )
    if isinstance(value, (int, float)):
        score = clamp01(value)
        return DetectorResult(
            detector=detector_id,
            score=score,
            category=default_category if score > 0 else None,
        )
    if isinstance(value, tuple):
        score = clamp01(value[0] if len(value) > 0 else 0.0)
        category = value[1] if len(value) > 1 and value[1] else default_category
        findings = _findings_from(detector_id, category, score, value[2]) if len(value) > 2 else []
        return DetectorResult(detector=detector_id, score=score, category=category, findings=findings)
    if isinstance(value, dict):
        score = clamp01(value.get("score", 0.0))
        category = value.get("category") or default_category
        findings = _findings_from(detector_id, category, score, value.get("findings"))
        if not findings and (value.get("message") or value.get("evidence")):
            findings = [
                Finding(
                    detector=detector_id,
                    category=category or "other",
                    score=score,
                    message=str(value.get("message", "")),
                    evidence=str(value.get("evidence", "")),
                )
            ]
        return DetectorResult(
            detector=detector_id,
            score=score,
            category=category,
            findings=findings,
            category_scores={k: clamp01(v) for k, v in (value.get("category_scores") or {}).items()},
            meta=dict(value.get("meta") or {}),
        )
    raise TypeError(f"탐지기 '{detector_id}' 의 반환값 형식을 해석할 수 없습니다: {type(value).__name__}")


# ---------------------------------------------------------------------------
# 함수형 플러그인 데코레이터
# ---------------------------------------------------------------------------
def _call_flexible(fn: Callable[..., Any], *args: Any) -> Any:
    """fn(text) 또는 fn(text, ctx) 모두 지원."""
    try:
        params = [
            p
            for p in inspect.signature(fn).parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == p.VAR_POSITIONAL for p in inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        params, has_varargs = [], True
    if has_varargs or len(params) >= len(args):
        return fn(*args)
    return fn(*args[: max(1, len(params))])


def _make_class(base: type, fn: Callable[..., Any], attrs: dict[str, Any]) -> type:
    from .registry import register  # 순환 import 방지

    cls = type(f"{base.__name__}_{attrs['id']}", (base,), attrs)
    cls.__module__ = fn.__module__
    cls.__doc__ = fn.__doc__
    register(cls)
    fn.detector_class = cls  # type: ignore[attr-defined]
    return cls


def text_detector(
    id: str,
    name: str = "",
    *,
    category: str = "other",
    version: str = "0.1.0",
    author: str = "",
    description: str = "",
    weight: float = 1.0,
    enabled: bool = True,
    sources: Iterable[SegmentSource | str] | None = None,
    per_source: bool = False,
    cost: str = "low",
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """``fn(text) -> 점수`` 함수를 텍스트 탐지기로 등록하는 데코레이터."""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        src = tuple(SegmentSource(s) for s in sources) if sources else None

        def detect_text(self: TextDetector, text: str, ctx: Any) -> Any:
            return coerce_result(self.id, _call_flexible(fn, text, ctx), default_category=category)

        _make_class(
            TextDetector,
            fn,
            {
                "id": id,
                "name": name or id,
                "version": version,
                "author": author,
                "description": description or (fn.__doc__ or "").strip(),
                "default_weight": weight,
                "default_enabled": enabled,
                "sources": src,
                "per_source": per_source,
                "cost": cost,
                "detect_text": detect_text,
            },
        )
        return fn

    return deco


def page_detector(
    id: str,
    name: str = "",
    *,
    category: str = "other",
    version: str = "0.1.0",
    author: str = "",
    description: str = "",
    weight: float = 1.0,
    enabled: bool = True,
    phase: Phase | str = Phase.FINAL,
    cost: str = "low",
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """``fn(page) -> 점수`` 함수를 페이지 탐지기로 등록하는 데코레이터."""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        def detect(self: Detector, page: PageContent, ctx: Any) -> Any:
            return coerce_result(self.id, _call_flexible(fn, page, ctx), default_category=category)

        _make_class(
            Detector,
            fn,
            {
                "id": id,
                "name": name or id,
                "version": version,
                "author": author,
                "description": description or (fn.__doc__ or "").strip(),
                "default_weight": weight,
                "default_enabled": enabled,
                "phase": Phase(phase),
                "cost": cost,
                "detect": detect,
            },
        )
        return fn

    return deco


def element_detector(
    id: str,
    name: str = "",
    *,
    technique: str = "ETC",
    extra_name: str = "",
    context: str | None = "hidden",
    version: str = "0.1.0",
    author: str = "",
    description: str = "",
    enabled: bool = True,
    stage: str = "inline",
    cost: str = "low",
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """텍스트 요소마다 호출되는 ``fn(text, rec) -> bool | float | str | None`` 함수를 요소 탐지기로 등록.

    - 참/0.5 이상/문자열(판단 근거)을 반환하면 그 요소를 검출합니다.
    - ``context`` 를 지정하면(기본 hidden) 문구가 불법광고로 판정될 때만 검출합니다. None 이면 판정 생략.
    - ``technique="ETC"`` 이면 ``extra_name`` 이 result_extra.json 의 extra_finding 이 됩니다.

    예::

        @element_detector(id="reversed_text", name="뒤집은 글자", extra_name="REVERSED_TEXT")
        def detect(text, rec):
            return text[::-1] if "노지카" in text else None
    """

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        def detect_page(self: ElementDetector, page: Any, ctx: Any) -> list[Any]:
            from ..site.model import ElementFinding

            out = []
            for frame in page.frames:
                for rec in frame.text_elements():
                    text = rec.full_text
                    try:
                        res = _call_flexible(fn, text, rec)
                    except Exception as exc:  # 한 요소 오류로 전체가 멈추지 않도록
                        ctx.log.debug("%s: %s", self.id, exc)
                        continue
                    if res is None or res is False:
                        continue
                    if isinstance(res, (int, float)) and not isinstance(res, bool) and float(res) < 0.5:
                        continue
                    verdict = ctx.ad(text, context) if context else None
                    if verdict is not None and not (verdict.is_ad or verdict.gray):
                        continue
                    reason = res if isinstance(res, str) else (verdict.reason if verdict else "")
                    out.append(ElementFinding(
                        technique=self.technique, extra_name=self.extra_name, evidence=text,
                        frame=frame.index, element=rec.i, detector=self.id, reason=reason,
                        confidence=float(res) if isinstance(res, float) else (verdict.score if verdict else 1.0),
                        category=verdict.category if verdict else None,
                        terms=verdict.terms if verdict else [],
                        detail={"gray": bool(verdict and not verdict.is_ad)},
                    ))
            return out

        _make_class(
            ElementDetector,
            fn,
            {
                "id": id,
                "name": name or id,
                "version": version,
                "author": author,
                "description": description or (fn.__doc__ or "").strip(),
                "default_enabled": enabled,
                "technique": technique,
                "extra_name": extra_name or (id.upper() if technique == "ETC" else ""),
                "stage": stage,
                "cost": cost,
                "detect_page": detect_page,
            },
        )
        return fn

    return deco
