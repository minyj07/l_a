"""불법광고 유형(카테고리) 정의.

탐지기는 아래 ID 중 하나를 ``category`` 로 반환합니다. 목록에 없는 문자열을 반환해도
동작하지만(표시 이름은 ID 그대로), 가능하면 아래 ID를 사용해 주세요.
"""

from __future__ import annotations

CATEGORY_LABELS: dict[str, str] = {
    "gambling": "불법 도박",
    "adult": "음란·성매매",
    "loan": "불법 대출·현금화",
    "drug": "마약류",
    "medicine": "불법 의약품",
    "fraud": "위조·불법거래·투자사기",
    "other": "기타 불법광고",
}

CATEGORY_IDS: tuple[str, ...] = tuple(CATEGORY_LABELS)

# 판정 결과 표시용
VERDICT_ILLEGAL = "불법광고"
VERDICT_NORMAL = "정상"
VERDICT_ERROR = "오류"


def category_label(category: str | None) -> str:
    if not category:
        return "-"
    return CATEGORY_LABELS.get(category, category)
