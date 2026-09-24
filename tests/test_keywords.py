import pytest

from nuriguard.core.keywords import KeywordMatcher


@pytest.fixture(scope="module")
def km():
    return KeywordMatcher.load_default()


@pytest.mark.parametrize(
    "text,category",
    [
        ("안전놀이터 추천 먹튀검증 완료 메이저사이트 가입코드 7777 텔레그램 @vip_major77", "gambling"),
        ("ㅋr지노 바.카.라 토 토 사 이 트 ＣＡＳＩＮＯ", "gambling"),
        ("무직자대출 신불자대출 당일 급전 가능 카톡 id loan77", "loan"),
    ],
)
def test_spam_scores_high(km, text, category):
    a = km.analyze_text(text)
    assert a.score >= 0.8
    assert a.category == category


@pytest.mark.parametrize(
    "text",
    [
        "불법도박 예방 교육 안내: 온라인카지노, 사설토토 등 불법 도박은 중독 위험이 큽니다. 한국도박문제예방치유원(1336)",
        "가온시 먹거리 축제에서 마약김밥과 마약떡볶이를 맛보세요. 아이스크림도 판매합니다.",
        "근무 일수 계산 방법 안내. 지역사랑상품권 10% 페이백 이벤트. 전기차 충전소 설치",
        "입장료: 성인 3,000원, 청소년 2,000원. 노인 돌봄 도우미 모집. 새로운 만남과 채팅 상담",
        "청년 전세자금 대출 이자 지원 사업 공고. 대출 한도 최대 1억원, 금리 1.2%, 당일 접수 가능",
        "안전 놀이터 조성 사업으로 어린이 놀이시설을 정비합니다.",
        "텔레비전 수신료 안내",
    ],
)
def test_benign_texts_stay_low(km, text):
    assert km.analyze_text(text).score < 0.4


def test_spaced_and_unspaced_variants_count_once(km):
    a = km.analyze_text("무직자대출 안내")
    terms = [h.term for h in a.hits if h.category == "loan"]
    assert len(terms) == len(set(h.replace(" ", "") for h in terms))


def test_keyword_inside_benign_phrase_is_dropped(km):
    a = km.analyze_text("마약김밥")
    assert not a.hits_for("drug")
