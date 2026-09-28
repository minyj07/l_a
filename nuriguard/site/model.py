"""사이트 점검 데이터 모델.

브라우저(또는 정적 분석) 엔진이 만든 페이지 스냅샷과, 요소 탐지기가 돌려주는 검출 항목을 정의합니다.
요소 탐지기 플러그인 작성자는 :class:`PageSnapshot`, :class:`FrameSnapshot`, :class:`ElementRec`
(입력)와 :class:`ElementFinding` (출력)만 알면 됩니다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Iterator

# 적격평가 대상 4종 (result.json)
CORE_TECHNIQUES = ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")
ETC = "ETC"
TECHNIQUE_LABELS = {
    "HOMOGLYPH": "닮은꼴 글자 위장",
    "JAMO": "자모 분해",
    "TRANSPARENT": "투명 텍스트",
    "OFFSCREEN": "화면 밖 은닉",
    "ETC": "추가 유형",
}


@dataclass
class HideInfo:
    """요소가 화면에서 안 보이는 이유."""

    technique: str   # OFFSCREEN / TRANSPARENT / LOW_CONTRAST
    reason: str      # 예: "display:none", "opacity:0", "position:absolute;left:-9999px"
    origin: int      # 기법이 적용된 요소의 인덱스 (같은 프레임)


@dataclass
class ElementRec:
    """텍스트를 가진 요소(또는 은닉 기법이 적용된 요소) 1개."""

    i: int
    tag: str
    own: str = ""                  # 요소에 직접 들어 있는 텍스트 (원문, 공백만 정리)
    text: str = ""                 # 하위 요소 포함 전체 텍스트 (원문)
    sel: str | None = None         # 프레임 안에서의 고유 CSS 선택자 (없으면 필요할 때 계산)
    hide: list[HideInfo] = field(default_factory=list)
    visible: bool = True
    has_text: bool = False         # 직접 텍스트가 있는 요소인지
    suspicious: bool = False       # 의심 문자(키릴/전각/자모 등) 포함
    href: str = ""                 # 링크 안의 텍스트면 링크 주소
    font_size: float | None = None
    contrast: float | None = None

    @property
    def full_text(self) -> str:
        return self.text or self.own

    def hidden_by(self, technique: str) -> list[HideInfo]:
        return [h for h in self.hide if h.technique == technique]


@dataclass
class FrameSnapshot:
    """문서(메인 문서 또는 iframe) 1개의 추출 결과."""

    index: int
    url: str
    prefix: str = ""               # 'iframe[src="..."] >>> ' 형식의 상위 iframe 경로 (메인 문서는 "")
    depth: int = 0
    title: str = ""
    parent: int | None = None      # 상위 프레임 인덱스
    iframe_element: int | None = None  # 상위 프레임에서 이 iframe 요소의 인덱스
    elements: dict[int, ElementRec] = field(default_factory=dict)
    links: list[dict[str, Any]] = field(default_factory=list)
    images: list[dict[str, Any]] = field(default_factory=list)
    iframes: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    pseudo: list[dict[str, Any]] = field(default_factory=list)
    noscript: list[dict[str, Any]] = field(default_factory=list)   # <noscript> 안의 글 (스크립트를 끈 경우에만 보임)
    attrs: list[dict[str, Any]] = field(default_factory=list)
    meta: list[dict[str, Any]] = field(default_factory=list)
    scripts: list[dict[str, Any]] = field(default_factory=list)
    parents: list[int] = field(default_factory=list)   # 요소 인덱스 → 부모 인덱스 (-1: 없음)
    tags: list[str] = field(default_factory=list)      # 요소 인덱스 → 태그 이름
    truncated: bool = False
    extract_ms: int = 0
    # '더보기'로 새로 불러온 요소 인덱스 (다시 추출한 스냅샷에서만 사용, None 이면 구분 없음)
    new_elements: set[int] | None = None
    # 선택자가 없는 요소의 선택자를 계산하는 함수 (엔진이 설정)
    selector_resolver: Callable[[list[int]], dict[int, str]] | None = field(default=None, repr=False)

    def text_elements(self) -> Iterator[ElementRec]:
        for rec in self.elements.values():
            if rec.has_text:
                yield rec

    def element(self, i: int) -> ElementRec | None:
        return self.elements.get(i)

    def location_of(self, selector: str) -> str:
        return f"{self.prefix}{selector}" if selector else ""

    def parent_of(self, i: int) -> int:
        if 0 <= i < len(self.parents):
            return self.parents[i]
        return -1

    def tag_of(self, i: int) -> str:
        if 0 <= i < len(self.tags):
            return self.tags[i]
        rec = self.elements.get(i)
        return rec.tag if rec else ""

    def ancestors(self, i: int) -> Iterator[int]:
        seen = 0
        p = self.parent_of(i)
        while p >= 0 and seen < 200:
            yield p
            p = self.parent_of(p)
            seen += 1

    def is_ancestor(self, anc: int, i: int) -> bool:
        return any(a == anc for a in self.ancestors(i))

    def total_text_len(self) -> int:
        return sum(len(r.own) for r in self.text_elements())


@dataclass
class PageSnapshot:
    """페이지 1개(최상위 URL)와 그 안의 모든 프레임."""

    url: str                       # 결과에 기록할 페이지 URL (최종 URL, # 제거)
    requested_url: str = ""
    title: str = ""
    status: int | None = None
    frames: list[FrameSnapshot] = field(default_factory=list)
    html: str = ""                 # 메인 문서 원본 HTML (가능할 때)
    depth: int = 0
    referrer: str = ""
    load_ms: int = 0
    error: str = ""
    engine: str = "browser"
    content_hash: str = ""
    discovered: list[str] = field(default_factory=list)   # 스크립트 링크를 눌러 찾은 이동 주소
    challenge: str = ""            # 보안 확인 화면을 통과하지 못함: challenge(확인 화면) / blocked(접속 차단)
    challenge_passed: str = ""     # 보안 확인 화면을 통과함: auto(브라우저가 스스로) / user(사용자가 창에서 직접)

    @property
    def main(self) -> FrameSnapshot | None:
        return self.frames[0] if self.frames else None

    def frame(self, index: int) -> FrameSnapshot | None:
        for f in self.frames:
            if f.index == index:
                return f
        return None

    def iter_text(self) -> Iterable[tuple[FrameSnapshot, ElementRec]]:
        for f in self.frames:
            for rec in f.text_elements():
                yield f, rec


@dataclass
class ElementFinding:
    """요소 탐지기가 돌려주는 검출 1건.

    ``frame``/``element`` 로 요소를 가리키면 엔진이 CSS 선택자(location)를 채웁니다.
    직접 선택자를 알고 있으면 ``location`` 을 지정해도 됩니다.
    """

    technique: str                 # HOMOGLYPH / JAMO / TRANSPARENT / OFFSCREEN / ETC
    evidence: str                  # 검출 근거 원문 (정규화 전)
    frame: int = 0
    element: int | None = None
    location: str = ""
    extra_name: str = ""           # ETC 일 때 추가 유형 이름 (extra_finding)
    confidence: float = 1.0
    category: str | None = None    # gambling / adult / ...
    reason: str = ""               # 사람이 읽는 판단 근거
    detector: str = ""
    terms: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)
    url: str = ""                  # 엔진이 채움 (최상위 페이지 URL)
    frame_url: str = ""

    @property
    def is_core(self) -> bool:
        return self.technique in CORE_TECHNIQUES

    def key(self) -> tuple[str, str, str]:
        from .urls import compare_key

        tech = self.technique if self.technique != ETC else f"ETC:{self.extra_name}"
        return compare_key(self.url), " ".join(self.location.split()), tech

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SiteFinding:
    """최종 결과 1건 (result.json 항목 + 관리용 정보)."""

    id: str
    url: str
    location: str
    evidence_text: str
    technique: str
    extra_finding: str = ""
    is_violation: bool = True
    confidence: float = 1.0
    category: str | None = None
    reason: str = ""
    detector: str = ""
    terms: list[str] = field(default_factory=list)
    frame_url: str = ""
    page_title: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    # 관리 기능 (GUI 에서 사용)
    status: str = "new"            # new / confirmed / false_positive / resolved
    memo: str = ""

    def to_result(self) -> dict[str, Any]:
        d = {
            "id": self.id,
            "url": self.url,
            "is_violation": bool(self.is_violation),
            "location": self.location,
            "evidence_text": self.evidence_text,
            "technique": self.technique,
        }
        if self.technique == ETC:
            d["extra_finding"] = self.extra_finding or "ETC"
        return d

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SiteFinding":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


def element_from_js(r: dict[str, Any]) -> ElementRec:
    hide = [HideInfo(str(h[0]), str(h[1]), int(h[2])) for h in (r.get("hide") or [])]
    own = r.get("own")
    return ElementRec(
        i=int(r["i"]),
        tag=str(r.get("tag", "")),
        own=own or "",
        text=r.get("txt") or (own or ""),
        sel=r.get("sel"),
        hide=hide,
        visible=bool(r.get("vis", 1)) if own is not None else not hide,
        has_text=own is not None and bool(own),
        suspicious=bool(r.get("susp")),
        href=r.get("href") or "",
        font_size=r.get("fs"),
        contrast=r.get("cr"),
    )
