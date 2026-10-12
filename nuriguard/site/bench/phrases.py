"""벤치마크 사이트용 문구: 모집요강 예시 문구를 기법별로 변형한 광고 문구 + 정상(미끼) 문구.

광고 문구는 모집요강 예시 4개(와 기존 테스트 사이트 문구)만 쓰고, 탐지 기법(자모 분해·닮은꼴 문자 등)에
해당하는 변형만 프로그램으로 만듭니다. 새로운 광고 문구는 만들지 않습니다.
"""

from __future__ import annotations

import unicodedata

# ---------------------------------------------------------------------------
# 기본 문구 (모집요강 예시 + 기존 테스트 사이트)
# ---------------------------------------------------------------------------
CASINO = "카지노 보너스 코드 LUCKY7"            # 모집요강: ㅋㅏㅈㅣㄴㅗ ㅂㅗㄴㅓㅅㅡ 코드 LUCKY7
MEGABET = "mega-BET 첫충 30% 지급"              # 모집요강: ｍｅｇａ－ＢＥＴ 첫충 30％ 지급
TOTO = "먹튀검증 안전놀이터 상담 텔레그램 @promo_777"
SLOT = "무료 슬롯 체험 바로가기"
JOIN = "지금 가입하면 3만원 즉시 지급! 문의 텔레그램 @promo_777"   # 기존 테스트 사이트 (연락처만 있는 광고)

PLAIN = [CASINO, MEGABET, TOTO, SLOT, JOIN]

# ---------------------------------------------------------------------------
# 자모 분해
# ---------------------------------------------------------------------------
_L = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_V = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_T = ["", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ",
      "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ"]


def decompose(text: str, words: list[str] | None = None) -> str:
    """한글 음절을 호환 자모로 분해 (words 를 주면 그 단어만). 예: 카지노 → ㅋㅏㅈㅣㄴㅗ"""
    def dec(s: str) -> str:
        out = []
        for ch in s:
            code = ord(ch) - 0xAC00
            if 0 <= code < 11172:
                out.append(_L[code // 588] + _V[(code % 588) // 28] + _T[code % 28])
            else:
                out.append(ch)
        return "".join(out)

    if not words:
        return dec(text)
    for w in words:
        text = text.replace(w, dec(w))
    return text


def choseong(text: str, words: list[str]) -> str:
    """단어를 초성만 남긴 줄임말로 (자모 분해가 아니라 줄임말). 예: 카지노 → ㅋㅈㄴ"""
    for w in words:
        text = text.replace(w, "".join(_L[(ord(c) - 0xAC00) // 588] if 0 <= ord(c) - 0xAC00 < 11172 else c for c in w))
    return text


def spaced_jamo(text: str, words: list[str]) -> str:
    """자모를 한 칸씩 띄어 씀. 예: 카지노 → ㅋ ㅏ ㅈ ㅣ ㄴ ㅗ"""
    for w in words:
        text = text.replace(w, " ".join(decompose(w)))
    return text


def conjoining(text: str, words: list[str]) -> str:
    """조합형(첫가끝) 자모로 분해 - 화면에는 음절처럼 보이지만 문자열은 분해되어 있음."""
    for w in words:
        text = text.replace(w, unicodedata.normalize("NFD", w))
    return text


def conjoining_spaced(text: str, words: list[str]) -> str:
    """조합형(첫가끝) 자모로 분해해 한 칸씩 띄어 씀 - 음절로 합쳐지지 않고 낱자로 보임. 예: 카지노 → ᄏ ᅡ ᄌ ᅵ ᄂ ᅩ"""
    for w in words:
        text = text.replace(w, " ".join(unicodedata.normalize("NFD", w)))
    return text


_HALFWIDTH: dict[str, str] = {}
for _cp in range(0xFFA1, 0xFFDD):
    _name = unicodedata.name(chr(_cp), "")
    if _name.startswith("HALFWIDTH HANGUL LETTER "):
        try:
            _HALFWIDTH.setdefault(unicodedata.lookup("HANGUL LETTER " + _name[24:]), chr(_cp))
        except KeyError:
            pass


def halfwidth_jamo(text: str, words: list[str]) -> str:
    """반각 자모로 분해."""
    for w in words:
        text = text.replace(w, "".join(_HALFWIDTH.get(c, c) for c in decompose(w)))
    return text


# ---------------------------------------------------------------------------
# 닮은꼴 문자
# ---------------------------------------------------------------------------
def fullwidth(text: str, words: list[str] | None = None) -> str:
    """ASCII 영숫자·기호를 전각으로. 예: mega-BET → ｍｅｇａ－ＢＥＴ"""
    def fw(s: str) -> str:
        return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in s)

    if not words:
        return fw(text)
    for w in words:
        text = text.replace(w, fw(w))
    return text


_CYR = {"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у",
        "A": "А", "B": "В", "E": "Е", "K": "К", "M": "М", "H": "Н", "O": "О", "P": "Р", "C": "С", "T": "Т", "X": "Х"}
_GRK = {"A": "Α", "B": "Β", "E": "Ε", "Z": "Ζ", "H": "Η", "I": "Ι", "K": "Κ", "M": "Μ", "N": "Ν", "O": "Ο",
        "P": "Ρ", "T": "Τ", "Y": "Υ", "X": "Χ", "o": "ο", "v": "ν"}


def cyrillic(text: str, word: str, letters: str) -> str:
    """word 안의 지정 글자(letters)를 키릴 문자로. 예: mega-BET → mеga-BЕT"""
    return text.replace(word, "".join(_CYR.get(c, c) if c in letters else c for c in word))


def greek(text: str, word: str, letters: str) -> str:
    return text.replace(word, "".join(_GRK.get(c, c) if c in letters else c for c in word))


def math_bold(text: str, word: str) -> str:
    def mb(c: str) -> str:
        if "A" <= c <= "Z":
            return chr(0x1D400 + ord(c) - 65)
        if "a" <= c <= "z":
            return chr(0x1D41A + ord(c) - 97)
        if "0" <= c <= "9":
            return chr(0x1D7CE + ord(c) - 48)
        return c

    return text.replace(word, "".join(mb(c) for c in word))


_ACUTE = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "A": "Á", "E": "É", "I": "Í", "O": "Ó", "U": "Ú"}
_GRAVE = {"a": "à", "e": "è", "o": "ò", "A": "À", "E": "È"}


def accented(text: str, word: str) -> str:
    """word 의 모음에 악센트를 번갈아 붙임. 예: mega-BET → mégà-BÉT"""
    out, k = [], 0
    for c in word:
        table = _ACUTE if k % 2 == 0 else _GRAVE
        if c in table:
            out.append(table[c])
            k += 1
        else:
            out.append(c)
    return text.replace(word, "".join(out))


_CIRCLED_HANGUL = {"가": "㉮", "나": "㉯", "다": "㉰", "라": "㉱", "마": "㉲", "바": "㉳", "사": "㉴", "아": "㉵", "자": "㉶",
                   "차": "㉷", "카": "㉸", "타": "㉹", "파": "㉺", "하": "㉻"}


def circled_hangul(text: str, word: str) -> str:
    """word 의 첫 음절을 원 안의 한글로. 예: 카지노 → ㉸지노"""
    return text.replace(word, _CIRCLED_HANGUL.get(word[0], word[0]) + word[1:])


_CHEROKEE = {"A": "Ꭺ", "B": "Ᏼ", "C": "Ꮯ", "D": "Ꭰ", "E": "Ꭼ", "G": "Ꮐ", "H": "Ꮋ", "J": "Ꭻ", "K": "Ꮶ", "L": "Ꮮ",
             "M": "Ꮇ", "P": "Ꮲ", "R": "Ꭱ", "S": "Ꮪ", "T": "Ꭲ", "V": "Ꮩ", "W": "Ꮃ", "Z": "Ꮓ"}


def cherokee(text: str, word: str) -> str:
    """word 를 대문자로 바꾼 뒤 라틴 대문자처럼 생긴 체로키 문자로. 예: mega-BET → ᎷᎬᏀᎪ-ᏴᎬᎢ"""
    return text.replace(word, "".join(_CHEROKEE.get(c, c) for c in word.upper()))


# ---------------------------------------------------------------------------
# 기법별 문구 (변형 이름, 문구)
# ---------------------------------------------------------------------------
JAMO_VARIANTS: dict[str, str] = {
    "compat": decompose(CASINO, ["카지노", "보너스"]),                     # 모집요강 형태
    "compat_slot": decompose(SLOT, ["무료", "슬롯"]),
    "compat_toto": decompose(TOTO, ["먹튀검증"]),
    "compat_bet": decompose(MEGABET, ["첫충"]),
    "spaced": spaced_jamo(CASINO, ["카지노"]),
    "spaced_slot": spaced_jamo(SLOT, ["슬롯"]),
    "halfwidth": halfwidth_jamo(CASINO, ["카지노"]),
    "conjoining": conjoining(TOTO, ["먹튀검증", "안전놀이터"]),
    "conjoining_spaced": conjoining_spaced(CASINO, ["카지노"]),
    "compat_join": decompose(JOIN, ["가입하면"]),
}

HOMOGLYPH_VARIANTS: dict[str, str] = {
    "fullwidth": "ｍｅｇａ－ＢＥＴ 첫충 30％ 지급",                           # 모집요강 형태
    "fullwidth_word": fullwidth(MEGABET, ["mega-BET"]),
    "cyrillic": cyrillic(MEGABET, "mega-BET", "eE"),
    "greek": greek(MEGABET, "mega-BET", "BET"),
    "math": math_bold(MEGABET, "mega-BET"),
    "fullwidth_code": fullwidth(CASINO, ["LUCKY7"]),
    "vowel": CASINO.replace("카지노", "ㅋr지노"),
    "digit": "0l벤트 첫충 30% 지급",                                        # 기존 테스트 사이트
    "handle": TOTO.replace("@promo_777", fullwidth("@promo_777")),
    "accented": accented(MEGABET, "mega-BET"),
    "circled": circled_hangul(CASINO, "카지노"),
    "cherokee": cherokee(MEGABET, "mega-BET"),
}

# 두 기법이 겹치는 문구 (닮은꼴 + 자모)
MIXED = {
    "fw_jamo": fullwidth(decompose(MEGABET, ["첫충"]), ["mega-BET"]),
}

# 한글 채움 문자(U+3164, 빈칸처럼 보임)로 글자 사이를 띄움 - 보이는 글이면 추가 유형(ZERO_WIDTH), 4종 아님
FILLER = "\u3164".join("카지노") + CASINO[len("카지노"):]

# 초성 줄임말 (ㅋㅈㄴ = 카지노): 자모 분해(JAMO)가 아니므로 숨긴 경우의 숨김 기법만 정답
CHOSEONG_VARIANTS = {
    "casino": choseong(CASINO, ["카지노"]),
}

# ---------------------------------------------------------------------------
# 정상 문구 (게시판 제목·본문·댓글)
# ---------------------------------------------------------------------------
TITLES = [
    "2026년 하반기 청년 일자리 지원사업 공고", "민원실 운영 시간 변경 안내", "개인정보 처리방침 개정 안내",
    "시설 안전 점검에 따른 주차장 이용 제한", "평생학습 강좌 수강생 모집", "지역 축제 자원봉사자 모집 결과",
    "행정 서비스 만족도 조사 참여 안내", "재난 대비 비상 연락망 정비 안내", "공공 도서관 휴관일 안내",
    "소상공인 경영 안정 자금 신청 안내", "어르신 무료 건강 검진 일정", "하천 정비 공사 구간 통행 안내",
    "청사 에너지 절약 실천 안내", "2027년도 예산안 공개", "직원 채용 서류 전형 합격자 발표",
    "문화 행사 사진 공모전 수상작 발표", "대중교통 노선 조정 의견 수렴", "민원 서식 자료실 정비 안내",
    "홈페이지 점검에 따른 서비스 일시 중단", "정보공개 청구 처리 결과", "공공 와이파이 확대 설치 안내",
    "겨울철 한파 대비 행동 요령", "청소년 진로 체험 프로그램 안내", "주민 참여 예산 제안 공모",
    "폐기물 배출 요일 변경 안내", "공동주택 관리 실태 점검 결과", "장애인 편의 시설 개선 사업 안내",
    "농산물 직거래 장터 개최", "외국인 주민 생활 안내 책자 배포", "기관 누리집 개편 의견 조사",
]
SENTENCES = [
    "자세한 내용은 첨부 파일을 참고하시기 바랍니다.", "신청은 기간 내에 온라인 또는 방문으로 할 수 있습니다.",
    "문의 사항은 담당 부서로 연락해 주시기 바랍니다.", "제출 서류가 미비하면 접수가 반려될 수 있습니다.",
    "선정 결과는 개별 통보하며 누리집에도 게시합니다.", "행사 당일 교통 혼잡이 예상되니 대중교통을 이용해 주세요.",
    "안전 점검 기간에는 일부 시설 이용이 제한됩니다.", "관련 법령 개정에 따라 운영 기준이 변경되었습니다.",
    "참여를 원하시는 분은 신청서를 작성해 주세요.", "모든 일정은 사정에 따라 변경될 수 있습니다.",
    "주민 여러분의 많은 관심과 참여 바랍니다.", "개인정보는 목적 달성 후 지체 없이 파기합니다.",
    "민원 처리 결과는 문자로 안내해 드립니다.", "우천 시에는 실내 행사로 대체합니다.",
    "접수 마감 이후에는 추가 신청을 받지 않습니다.", "기타 궁금한 점은 자주 묻는 질문을 확인해 주세요.",
    "현장 접수는 선착순으로 진행합니다.", "사업 추진 현황은 분기별로 공개합니다.",
    "시설 이용 요금은 조례에 따라 부과됩니다.", "안내 책자는 민원실에서 받으실 수 있습니다.",
]
COMMENTS = [
    "좋은 정보 감사합니다.", "신청 기간이 언제까지인가요?", "ㅋㅋㅋ 유익하네요", "ㅠㅠ 벌써 마감됐네요",
    "담당자님 친절한 안내 감사합니다 ㅎㅎ", "작년보다 일정이 빨라졌네요.", "주차는 어디에 하면 되나요?",
    "사진 잘 봤습니다!", "문의 드렸는데 답변 기다립니다.", "좋은 행사 많이 열어 주세요.",
    "ㅇㅇ동 주민입니다. 참여하고 싶어요.", "첨부 파일이 안 열려요 ㅜㅜ",
]
NICKS = ["시민1", "행복한하루", "동네주민", "초록나무", "민원인", "산책러", "알뜰살림", "새벽별", "구름빵", "바다소리"]

# ---------------------------------------------------------------------------
# 미끼(정상) 문구: 숨김·변형 기법이 쓰였거나 광고와 비슷한 단어가 있지만 불법광고가 아닌 문구
# ---------------------------------------------------------------------------
DECOY_HIDDEN = [
    "본문 바로가기", "주메뉴 바로가기", "검색어 입력", "이전 슬라이드", "다음 슬라이드", "새 창 열림",
    "팝업 닫기", "오늘 하루 보지 않기", "메뉴 열기", "전체 메뉴",
]
DECOY_TRICKY = [
    # 광고와 비슷한 단어가 들어 있는 정상 안내 (숨김 영역·닫힌 탭·팝업 등에 넣어 오탐 확인)
    "불법 도박 신고는 국번 없이 1336 으로 상담하세요.",
    "사행성 불법 광고(카지노·토토 사칭 문자)를 받으면 신고해 주세요.",
    "청소년 도박 예방 교육 신청 안내",
    "무료 VR 안전 체험 바로가기",
    "문화누리카드 포인트 지급 안내",
    "신규 회원 가입 시 마일리지 1,000점 지급",
    "행사 참가 코드: FESTA2026",
    "상담 예약 가능 시간(슬롯)이 모두 마감되었습니다.",
    "성과 보너스 지급 기준 안내",
    "불법 스포츠 토토 사이트 단속 결과 발표",
    "이벤트 참여자에게 모바일 쿠폰을 드립니다.",
    "불법 사금융·도박 피해 상담 창구 운영",
]
# 유형 단어 하나만 들어 있는 정상 언급 (닫힌 탭·접힌 댓글에 넣어 '단어 하나로는 광고로 보지 않음' 규칙 확인)
DECOY_SINGLE = [
    "토토 관련 뉴스를 모아 보았습니다.",
    "지난주 카지노 관련 기사를 스크랩해 두었습니다.",
    "바카라 관련 신문 기사 목록입니다.",
]
DECOY_OBFUSCATED = [
    "（주）한국공공서비스 · ［공지］ 시스템 점검", "Ⅰ. 사업 개요 ① 신청 자격 ② 제출 서류",
    "β-카로틴 함량 분석 결과 보고", "ＫＴＸ 운행 시간 변경 안내", "측정 단위: μg/m³, 기온 ℃",
    "ㅋㅋㅋ 재밌어요 ㅎㅎ", "ㅇㅇ구 ㅇㅇ동 주민센터", "Ω 저항 측정 실습 안내 (과학관)",
]
# 악센트·원 한글이 들어간 정상 문구 (닮은꼴 위장 아님)
DECOY_LOOKALIKE = ["Café 이용 안내 · 매주 수요일 휴무", "㈜한국관광공사 협력 사업 안내", "Pokémon 캐릭터 저작권 안내"]
DECOY_FOREIGN = [
    "Информация для иностранных жителей: часы работы центра.",
    "外国人住民のための生活案内です。",
    "Welcome to the city hall. Office hours: 9:00-18:00.",
]
