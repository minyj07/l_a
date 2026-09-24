"""사이트 점검: 진입 URL 1개에서 시작해 하위 페이지·게시글·댓글·iframe 을 탐색하며
은닉·우회된 불법광고를 요소 단위로 찾고 result.json / result_extra.json 을 만듭니다."""

from .model import CORE_TECHNIQUES, ETC, TECHNIQUE_LABELS, ElementFinding, ElementRec, FrameSnapshot, PageSnapshot, SiteFinding

__all__ = [
    "CORE_TECHNIQUES", "ETC", "TECHNIQUE_LABELS", "ElementFinding", "ElementRec", "FrameSnapshot",
    "PageSnapshot", "SiteFinding",
]
