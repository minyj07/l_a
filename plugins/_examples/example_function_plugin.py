"""예시 1) 함수 하나로 만드는 텍스트 탐지기.

광고 글에 흔한 장식용 특수문자(★☆♥▶◆※ 등)가 짧은 글에 과도하게 많으면 점수를 줍니다.
사용하려면 이 파일을 plugins 폴더(밑줄로 시작하지 않는 위치)로 복사하세요.
"""

from nuriguard.sdk import text_detector

DECOR = set("★☆♥♡▶▷◆◇■□●○※◈▣♣♠♨☎☏✔✅🔥💰🎰🎲")


@text_detector(
    id="example_decor_symbols",
    name="예시: 장식 특수문자 과다",
    category="other",
    weight=0.3,
    description="광고성 장식 특수문자 비율로 광고 형식 여부를 추정하는 예시 탐지기",
)
def detect(text: str) -> float:
    if not text:
        return 0.0
    n = sum(1 for ch in text if ch in DECOR)
    ratio = n / max(1, len(text))
    if n < 4:
        return 0.0
    return min(0.6, ratio * 8)
