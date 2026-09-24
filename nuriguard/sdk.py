"""플러그인 작성자를 위한 공개 API.

외부 탐지 알고리즘은 이 모듈만 import 해서 작성하는 것을 권장합니다.
내부 구현이 바뀌어도 이 모듈의 이름들은 유지됩니다.

예시 1) 함수 하나로 만드는 텍스트 탐지기::

    from nuriguard.sdk import text_detector

    @text_detector(id="my_rule", name="나의 규칙", category="gambling", weight=0.8)
    def detect(text):
        return 0.9 if "바카라" in text else 0.0

예시 2) 사이트 점검용 요소 탐지기 (result_extra.json 의 추가 유형)::

    from nuriguard.sdk import element_detector

    @element_detector(id="reversed_text", name="뒤집은 글자", extra_name="REVERSED(거꾸로 쓴 광고 문구)")
    def detect(text, rec):
        return "거꾸로 쓴 '카지노'" if "노지카" in text else None

예시 3) 클래스로 만드는 페이지 탐지기::

    from nuriguard.sdk import Detector, DetectorResult, Finding, Phase

    class MyDetector(Detector):
        id = "my_page_rule"
        name = "숨은 링크 개수 규칙"
        phase = Phase.STATIC

        def detect(self, page, ctx):
            hidden = [l for l in page.links if l.hidden and l.is_external]
            score = min(1.0, len(hidden) / 10)
            return DetectorResult(detector=self.id, score=score, category="other",
                                  findings=[Finding(self.id, "other", score, f"숨은 외부 링크 {len(hidden)}개")])
"""

from .core.categories import CATEGORY_IDS, CATEGORY_LABELS, category_label
from .core.context import DetectionContext, ScanCancelled, Services, SetupEnv
from .core.detector import (
    Detector,
    ElementDetector,
    Enricher,
    Phase,
    PluginBase,
    PluginKind,
    PluginUnavailable,
    TextDetector,
    Verifier,
    clamp01,
    coerce_result,
    element_detector,
    page_detector,
    text_detector,
)
from .core.models import (
    AggregateResult,
    DetectorResult,
    Finding,
    ImageInfo,
    LinkInfo,
    PageContent,
    ScriptInfo,
    SegmentSource,
    Target,
    TargetKind,
    TextSegment,
)
from .core.registry import register
from .core.textnorm import compact, normalize, prepare
from .site.model import CORE_TECHNIQUES, ElementFinding, ElementRec, FrameSnapshot, HideInfo, PageSnapshot

__all__ = [
    "AggregateResult",
    "CATEGORY_IDS",
    "CATEGORY_LABELS",
    "CORE_TECHNIQUES",
    "DetectionContext",
    "Detector",
    "DetectorResult",
    "ElementDetector",
    "ElementFinding",
    "ElementRec",
    "Enricher",
    "Finding",
    "FrameSnapshot",
    "HideInfo",
    "ImageInfo",
    "LinkInfo",
    "PageContent",
    "PageSnapshot",
    "Phase",
    "PluginBase",
    "PluginKind",
    "PluginUnavailable",
    "ScanCancelled",
    "ScriptInfo",
    "SegmentSource",
    "Services",
    "SetupEnv",
    "Target",
    "TargetKind",
    "TextDetector",
    "TextSegment",
    "Verifier",
    "category_label",
    "clamp01",
    "coerce_result",
    "compact",
    "element_detector",
    "normalize",
    "page_detector",
    "prepare",
    "register",
    "text_detector",
]
