"""탐지 파이프라인 전체에서 공유하는 데이터 모델.

플러그인 작성자는 주로 :class:`PageContent` (입력)와 :class:`DetectorResult`,
:class:`Finding` (출력)만 알면 됩니다.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable


class TargetKind(str, Enum):
    URL = "url"
    HTML_FILE = "html_file"
    IMAGE_FILE = "image_file"
    TEXT_FILE = "text_file"
    RAW_TEXT = "raw_text"


@dataclass
class Target:
    """탐지 대상 1건 (웹페이지 URL, 저장된 HTML, 이미지, 텍스트)."""

    kind: TargetKind
    location: str
    raw_text: str | None = None
    depth: int = 0
    parent: str | None = None
    # 검증(평가) 시 정답 정보
    label: int | None = None
    category: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def display(self) -> str:
        if self.kind == TargetKind.RAW_TEXT:
            text = (self.raw_text or "").replace("\n", " ")
            return self.location or (text[:60] + ("…" if len(text) > 60 else ""))
        return self.location

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "location": self.location,
            "depth": self.depth,
            "parent": self.parent,
            "label": self.label,
            "category": self.category,
        }


class SegmentSource(str, Enum):
    VISIBLE = "visible"        # 화면에 보이는 본문
    TITLE = "title"            # <title>
    META = "meta"              # meta description/keywords, og:*
    HIDDEN = "hidden"          # CSS/속성으로 숨겨진 영역
    COMMENT = "comment"        # HTML 주석
    ATTRIBUTE = "attribute"    # alt/title 등 속성 텍스트
    SCRIPT = "script"          # 스크립트 내 문자열
    OCR = "ocr"                # 이미지 OCR 결과
    CLOAKED = "cloaked"        # 검색봇에게만 노출되는 콘텐츠(클로킹)
    PLAIN = "plain"            # 텍스트 파일/직접 입력
    ATTACHMENT = "attachment"  # 첨부파일에서 추출한 텍스트


SOURCE_LABELS: dict[str, str] = {
    "visible": "본문",
    "title": "제목",
    "meta": "메타태그",
    "hidden": "숨김 영역",
    "comment": "HTML 주석",
    "attribute": "속성(alt 등)",
    "script": "스크립트",
    "ocr": "이미지 OCR",
    "cloaked": "클로킹(봇 전용)",
    "plain": "텍스트",
    "attachment": "첨부파일",
}

# 일반 텍스트 탐지기가 기본으로 검사하는 소스
DEFAULT_TEXT_SOURCES: tuple[SegmentSource, ...] = (
    SegmentSource.VISIBLE,
    SegmentSource.TITLE,
    SegmentSource.META,
    SegmentSource.HIDDEN,
    SegmentSource.COMMENT,
    SegmentSource.ATTRIBUTE,
    SegmentSource.SCRIPT,
    SegmentSource.OCR,
    SegmentSource.CLOAKED,
    SegmentSource.PLAIN,
    SegmentSource.ATTACHMENT,
)


@dataclass
class TextSegment:
    text: str
    source: SegmentSource
    locator: str = ""      # XPath, 이미지 URL 등 위치 정보
    technique: str = ""    # 숨김 기법 등 (예: "display:none")
    confidence: float = 1.0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "source": self.source.value,
            "locator": self.locator,
            "technique": self.technique,
            "confidence": self.confidence,
        }


@dataclass
class LinkInfo:
    href: str
    text: str
    host: str
    is_external: bool
    hidden: bool = False
    technique: str = ""
    locator: str = ""
    rel: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class ImageInfo:
    src: str
    alt: str = ""
    title: str = ""
    width: int | None = None
    height: int | None = None
    link_href: str | None = None
    link_external: bool = False
    hidden: bool = False
    technique: str = ""
    locator: str = ""
    from_css: bool = False
    data: bytes | None = None   # 로컬 파일/data URI 인 경우 미리 채워질 수 있음
    priority: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d.pop("data", None)
        if d["src"].startswith("data:"):
            d["src"] = d["src"][:48] + "…"
        return d


@dataclass
class ScriptInfo:
    src: str | None
    content: str
    locator: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"src": self.src, "content": self.content[:2000], "locator": self.locator}


@dataclass
class FrameInfo:
    src: str
    width: str = ""
    height: str = ""
    hidden: bool = False
    technique: str = ""
    is_external: bool = False
    locator: str = ""


@dataclass
class PageContent:
    """로더가 만들어 탐지기에 전달하는 정규화된 페이지 정보."""

    target: Target
    url: str
    host: str = ""
    status: int | None = None
    title: str = ""
    html: str = ""
    segments: list[TextSegment] = field(default_factory=list)
    links: list[LinkInfo] = field(default_factory=list)
    images: list[ImageInfo] = field(default_factory=list)
    scripts: list[ScriptInfo] = field(default_factory=list)
    frames: list[FrameInfo] = field(default_factory=list)
    meta_refresh: str | None = None
    redirect_chain: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    load_error: str | None = None
    insecure_ssl: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- 편의 메서드 -------------------------------------------------
    def iter_segments(self, sources: Iterable[SegmentSource] | None = None) -> Iterable[TextSegment]:
        if sources is None:
            yield from self.segments
            return
        allowed = set(sources)
        for seg in self.segments:
            if seg.source in allowed:
                yield seg

    def text(self, sources: Iterable[SegmentSource] | None = None, sep: str = "\n") -> str:
        """지정한 소스(기본: 전체)의 텍스트를 이어 붙여 반환."""
        return sep.join(s.text for s in self.iter_segments(sources) if s.text)

    def all_text(self) -> str:
        return self.text()

    def add_segment(self, text: str, source: SegmentSource, **kwargs: Any) -> TextSegment | None:
        text = (text or "").strip()
        if not text:
            return None
        seg = TextSegment(text=text, source=source, **kwargs)
        self.segments.append(seg)
        return seg

    def summary_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "host": self.host,
            "status": self.status,
            "title": self.title,
            "segments": len(self.segments),
            "links": len(self.links),
            "images": len(self.images),
            "scripts": len(self.scripts),
            "frames": len(self.frames),
            "load_error": self.load_error,
        }


@dataclass
class Finding:
    """탐지 근거 1건."""

    detector: str
    category: str
    score: float
    message: str
    evidence: str = ""
    source: str = ""
    locator: str = ""
    technique: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class DetectorResult:
    """탐지기 1개의 페이지 단위 결과.

    ``score`` 는 0~1 사이의 "불법광고일 가능성"입니다. 탐지기가 판단할 근거가
    없으면 0을 반환하면 됩니다.
    """

    detector: str
    score: float = 0.0
    category: str | None = None
    findings: list[Finding] = field(default_factory=list)
    category_scores: dict[str, float] = field(default_factory=dict)
    elapsed_ms: float = 0.0
    skipped: bool = False
    skip_reason: str = ""
    error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "detector": self.detector,
            "score": round(float(self.score), 4),
            "category": self.category,
            "category_scores": {k: round(float(v), 4) for k, v in self.category_scores.items()},
            "findings": [f.to_dict() for f in self.findings],
            "elapsed_ms": round(self.elapsed_ms, 1),
            "skipped": self.skipped,
            "skip_reason": self.skip_reason,
            "error": self.error,
            "meta": _jsonable(self.meta),
        }


@dataclass
class AggregateResult:
    score: float
    category: str | None
    category_scores: dict[str, float] = field(default_factory=dict)
    contributions: dict[str, float] = field(default_factory=dict)


@dataclass
class TargetResult:
    """대상 1건에 대한 최종 판정."""

    target: Target
    url: str
    is_illegal: bool = False
    score: float = 0.0
    category: str | None = None
    detector_results: dict[str, DetectorResult] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    stage_ms: dict[str, float] = field(default_factory=dict)
    skipped_stages: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None
    notes: list[str] = field(default_factory=list)
    title: str = ""
    page_summary: dict[str, Any] = field(default_factory=dict)
    prelim_score: float | None = None
    llm_probability: float | None = None

    @property
    def verdict_label(self) -> str:
        from .categories import VERDICT_ERROR, VERDICT_ILLEGAL, VERDICT_NORMAL

        if self.error:
            return VERDICT_ERROR
        return VERDICT_ILLEGAL if self.is_illegal else VERDICT_NORMAL

    def top_findings(self, n: int = 3) -> list[Finding]:
        return sorted(self.findings, key=lambda f: f.score, reverse=True)[:n]

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target.to_dict(),
            "url": self.url,
            "title": self.title,
            "is_illegal": self.is_illegal,
            "verdict": self.verdict_label,
            "score": round(float(self.score), 4),
            "prelim_score": None if self.prelim_score is None else round(self.prelim_score, 4),
            "llm_probability": None if self.llm_probability is None else round(self.llm_probability, 4),
            "category": self.category,
            "detectors": {k: v.to_dict() for k, v in self.detector_results.items()},
            "findings": [f.to_dict() for f in self.findings],
            "stage_ms": {k: round(v, 1) for k, v in self.stage_ms.items()},
            "skipped_stages": list(self.skipped_stages),
            "elapsed_ms": round(self.elapsed_ms, 1),
            "error": self.error,
            "notes": list(self.notes),
            "page": _jsonable(self.page_summary),
        }


def _jsonable(value: Any) -> Any:
    """JSON 직렬화가 가능한 형태로 변환 (dataclass/enum/set 등)."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return str(value)
