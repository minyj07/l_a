"""예시 2) 클래스로 만드는 페이지 탐지기 (옵션·초기화·근거 반환 포함).

게시글 본문 영역 안에 외부 사이트 링크가 비정상적으로 많은지 확인합니다.
"""

from nuriguard.sdk import Detector, DetectorResult, Finding, Phase


class ExternalLinkBurstDetector(Detector):
    id = "example_external_link_burst"
    name = "예시: 본문 외부 링크 과다"
    version = "0.1.0"
    author = "예시 작성자"
    description = "본문(content/board/view 영역) 안 외부 링크 수가 기준보다 많으면 점수를 줍니다."
    phase = Phase.STATIC          # OCR 전에 실행 (HTML 구조만 사용)
    default_weight = 0.4
    default_enabled = True
    cost = "low"
    default_options = {"min_links": 5, "content_markers": ["content", "board", "view", "article", "bbs"]}
    option_help = {"min_links": "점수를 주기 시작하는 외부 링크 수"}

    def setup(self, env):
        # 무거운 초기화(모델 로드 등)는 여기서. 사용할 수 없으면 PluginUnavailable 발생
        self.markers = [m.lower() for m in self.options["content_markers"]]

    def detect(self, page, ctx):
        links = [
            l for l in page.links
            if l.is_external and not l.hidden and any(m in l.locator.lower() for m in self.markers)
        ]
        hosts = sorted({l.host for l in links})
        n = len(links)
        if n < int(self.options["min_links"]):
            return 0.0
        score = min(0.8, 0.1 * n)
        return DetectorResult(
            detector=self.id,
            score=score,
            category="other",
            findings=[Finding(self.id, "other", score, f"본문 영역 외부 링크 {n}개", evidence=", ".join(hosts[:5]))],
        )
