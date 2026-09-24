"""사이트 점검용 요소 탐지기 예시 (복사해서 plugins/ 에 넣으면 동작).

- 예시 1: 함수 하나 (@element_detector) - 거꾸로 쓴 광고 문구
- 예시 2: 클래스 (ElementDetector) - 본문에 글자로 적어 둔 의심 도메인 (링크가 아니라 텍스트)

technique 가 "ETC" 이면 결과는 result_extra.json 에 extra_finding 이름으로 기록됩니다.
4종 코드(HOMOGLYPH/JAMO/TRANSPARENT/OFFSCREEN)를 쓰면 result.json 에 기록되므로,
기본 탐지기를 개선한 버전을 만들 때는 같은 ID 로 넣어 교체하세요.
"""

import re

from nuriguard.sdk import ElementDetector, ElementFinding, element_detector


# 예시 1 ---------------------------------------------------------------------------
@element_detector(
    id="example_reversed_text",
    name="(예시) 거꾸로 쓴 광고 문구",
    extra_name="REVERSED_TEXT(거꾸로 쓴 광고 문구)",
    context=None,  # 아래에서 직접 판정하므로 기본 판정 생략
    enabled=False,  # 예시는 기본으로 꺼 둠 (탐지기 관리 탭에서 켤 수 있음)
)
def detect_reversed(text, rec):
    """문자열을 뒤집었을 때 불법광고 키워드가 나오면 검출."""
    reversed_text = text[::-1]
    for word in ("카지노", "바카라", "토토사이트"):
        if word in reversed_text and word not in text:
            return f"거꾸로 쓴 '{word}'"
    return None


# 예시 2 ---------------------------------------------------------------------------
DOMAIN_RE = re.compile(r"\b([a-z0-9-]{2,}\.(?:com|net|xyz|top|vip|me|io|kr|cc|bet|club|site|shop))\b", re.I)


class DomainTextDetector(ElementDetector):
    id = "example_domain_text"
    name = "(예시) 본문에 적은 의심 도메인"
    version = "0.1.0"
    author = "예시"
    description = "링크가 아닌 글자로 적어 둔 도메인 주소 중 도박·성인 등 의심 단어가 들어간 것을 찾습니다."
    technique = "ETC"
    extra_name = "DOMAIN_TEXT(본문에 적은 의심 도메인)"
    default_enabled = False
    cost = "low"

    def detect_page(self, page, ctx):
        out = []
        for frame in page.frames:                      # 메인 문서 + iframe 문서
            for rec in frame.text_elements():          # 직접 텍스트가 있는 요소
                for m in DOMAIN_RE.finditer(rec.own):
                    host = m.group(1)
                    verdict = ctx.ad(host.replace(".", " ").replace("-", " "), "link")
                    if verdict.is_ad:
                        out.append(ElementFinding(
                            technique=self.technique, extra_name=self.extra_name,
                            evidence=rec.full_text, frame=frame.index, element=rec.i,
                            reason=f"본문 속 도메인 {host} · {verdict.describe()}",
                            confidence=0.8,
                        ))
                        break
        return out
