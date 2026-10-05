"""텍스트 정규화 / 난독화 해제 유틸리티.

불법광고는 필터를 피하려고 다음과 같은 변형을 자주 사용합니다.

- 공백·기호 삽입: ``카.지.노``, ``바 카 라``, ``토-토``
- 전각/특수 문자: ``ＣＡＳＩＮＯ``, ``①②``, 수학 기호 알파벳
- 자모 분리/유사 문자: ``ㅋr지노`` (r ≈ ㅏ), ``ㅂㅏㅋㅏㄹㅏ``
- 영문 leet 표기: ``c4sin0``, ``b3t``
- 키릴/그리스 문자 동형 이의자: ``саsinо`` (а, о 가 키릴 문자)
- 폭 0 문자(zero-width) 삽입

여기서는 탐지기가 공통으로 쓸 수 있는 정규화 함수를 제공합니다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

# ---------------------------------------------------------------------------
# 보이지 않는 문자 제거
# ---------------------------------------------------------------------------
_INVISIBLE_CHARS = (
    "­͏؜ᅟᅠ឴឵᠎"
    "​‌‍‎‏‪‫‬‭‮"
    "⁠⁡⁢⁣⁤⁦⁧⁨⁩⁪⁫⁬⁭⁮⁯"
    "ㅤ﻿ﾠ"
)
_INVISIBLE_TABLE = {ord(c): None for c in _INVISIBLE_CHARS}
# 제어문자(탭/개행 제외)
for _cp in list(range(0x00, 0x20)) + list(range(0x7F, 0xA0)):
    if _cp not in (0x09, 0x0A, 0x0D):
        _INVISIBLE_TABLE[_cp] = None

# ---------------------------------------------------------------------------
# 한글 호환 자모 보호 (NFKC 가 호환 자모를 조합형 자모로 바꾸는 것을 방지)
# ---------------------------------------------------------------------------
_JAMO_START, _JAMO_END = 0x3131, 0x318E
_PUA_BASE = 0xF0000  # Supplementary Private Use Area-A
_JAMO_PROTECT = {cp: chr(_PUA_BASE + cp - _JAMO_START) for cp in range(_JAMO_START, _JAMO_END + 1)}
_JAMO_RESTORE = {_PUA_BASE + cp - _JAMO_START: chr(cp) for cp in range(_JAMO_START, _JAMO_END + 1)}

# ---------------------------------------------------------------------------
# 동형 이의자(homoglyph) → 라틴 문자
# ---------------------------------------------------------------------------
_HOMOGLYPHS = {
    # Cyrillic
    "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o",
    "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "і": "i", "ї": "i",
    "ј": "j", "ԁ": "d", "ԛ": "q", "ԝ": "w", "ь": "b", "ɡ": "g", "ɑ": "a", "ʟ": "l",
    # Greek
    "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w", "γ": "y",
}
# 체로키·리수 문자 중 라틴 대문자와 똑같이 생긴 것 (유니코드 TR39 혼동 문자 기준, 소문자화한 형태도 포함)
_LATIN_LIKE_UPPER = {
    "Ꭺ": "a", "Ᏼ": "b", "Ꮯ": "c", "Ꭰ": "d", "Ꭼ": "e", "Ꮐ": "g", "Ꮋ": "h", "Ꭻ": "j", "Ꮶ": "k", "Ꮮ": "l",
    "Ꮇ": "m", "Ꮲ": "p", "Ꭱ": "r", "Ꮢ": "r", "Ꮪ": "s", "Ꮥ": "s", "Ꭲ": "t", "Ꮩ": "v", "Ꮃ": "w", "Ꮤ": "w",
    "Ꭹ": "y", "Ꮍ": "y", "Ꮓ": "z",
    "ꓮ": "a", "ꓐ": "b", "ꓚ": "c", "ꓓ": "d", "ꓰ": "e", "ꓝ": "f", "ꓖ": "g", "ꓧ": "h", "ꓲ": "i", "ꓙ": "j",
    "ꓗ": "k", "ꓡ": "l", "ꓟ": "m", "ꓠ": "n", "ꓳ": "o", "ꓑ": "p", "ꓣ": "r", "ꓢ": "s", "ꓔ": "t", "ꓴ": "u",
    "ꓦ": "v", "ꓪ": "w", "ꓫ": "x", "ꓬ": "y", "ꓜ": "z",
}
for _k, _v in _LATIN_LIKE_UPPER.items():
    _HOMOGLYPHS[_k] = _v
    _HOMOGLYPHS[_k.lower()] = _v   # 체로키 대문자는 소문자화하면 다른 코드값이 됨


def _accent_table() -> dict[int, str]:
    """악센트 붙은 라틴 문자 → 기본 문자 (é → e, Ǻ → a). 분해되지 않는 ø·đ·ł·ı 도 포함."""
    out: dict[int, str] = {}
    for start, end in ((0x00C0, 0x024F), (0x1E00, 0x1EFF)):
        for cp in range(start, end + 1):
            ch = chr(cp)
            d = unicodedata.normalize("NFD", ch)
            if len(d) > 1 and d[0].isascii() and d[0].isalpha() and all(unicodedata.category(x) == "Mn" for x in d[1:]):
                out[cp] = d[0].lower()
    for ch, base in {"ø": "o", "Ø": "o", "đ": "d", "Đ": "d", "ł": "l", "Ł": "l", "ı": "i", "ħ": "h", "ŧ": "t"}.items():
        out[ord(ch)] = base
    for cp in range(0x0300, 0x0370):   # 남은 결합 악센트 기호
        out[cp] = None  # type: ignore[assignment]
    return out


ACCENTED = {cp for cp, v in _accent_table().items() if v}
_HOMOGLYPH_TABLE = {ord(k): v for k, v in _HOMOGLYPHS.items()}
_HOMOGLYPH_TABLE.update(_accent_table())

# leet → 라틴 (영문 키워드 매칭 전용 변형에서만 사용)
_LEET_TABLE = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b",
    "@": "a", "$": "s", "!": "i", "|": "l",
})

_WS_RE = re.compile(r"[ \t\r\f\v  -   　]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)

# ---------------------------------------------------------------------------
# 한글 자모 조합
# ---------------------------------------------------------------------------
_CHOSEONG = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNGSEONG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONGSEONG = [
    "", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ",
    "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ", "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ",
]
_CHO_INDEX = {c: i for i, c in enumerate(_CHOSEONG)}
# 조합형(첫가끝) 자모 → 호환 자모. NFKC 뒤에도 남은(음절로 합쳐지지 않은) 것만 바꿈 (ᄏ ᅡ ᄌ ᅵ → ㅋ ㅏ ㅈ ㅣ)
_CONJOINING_TO_COMPAT = {0x1100 + i: c for i, c in enumerate(_CHOSEONG)}
_CONJOINING_TO_COMPAT.update({0x1161 + i: c for i, c in enumerate(_JUNGSEONG)})
_CONJOINING_TO_COMPAT.update({0x11A8 + i: c for i, c in enumerate(_JONGSEONG[1:])})
_JUNG_INDEX = {c: i for i, c in enumerate(_JUNGSEONG)}
_JONG_INDEX = {c: i for i, c in enumerate(_JONGSEONG) if c}
# 자음 자모 바로 뒤에서만 모음으로 해석하는 유사 문자
_VOWEL_LOOKALIKE = {"r": "ㅏ", "l": "ㅣ", "i": "ㅣ", "1": "ㅣ", "|": "ㅣ"}
# 모음 자모(또는 한글 문맥의 모음 대용 문자) 앞에서만 자음으로 해석하는 숫자 (0l벤트 → 이벤트)
_CONS_LOOKALIKE = {"0": "ㅇ", "7": "ㄱ"}
# 자모 사이에 끼운 공백·기호 (ㅋ ㅏ ㅈ ㅣ ㄴ ㅗ, ㅋ.ㅏ.ㅈ.ㅣ)
_JAMO_GAP_RE = re.compile(r"(?<=[\u3131-\u318e])[ \t.\-_·•*~|/,:;^+=]{1,3}(?=[\u3131-\u318e])")


_DIGIT_CONS_RE = re.compile(r"(?<![0-9])[07][lI1|r][가-힣]")


def join_jamo_runs(text: str) -> str:
    """자모 사이에 끼운 공백·기호를 없애 조합할 수 있게 함."""
    if not text or not any(_JAMO_START <= ord(c) <= _JAMO_END for c in text):
        return text
    return _JAMO_GAP_RE.sub("", text)


def strip_invisible(text: str) -> str:
    return text.translate(_INVISIBLE_TABLE)


def normalize(text: str) -> str:
    """탐지용 기본 정규화.

    - 보이지 않는 문자 제거
    - NFKC (전각→반각, 원문자→숫자 등). 단 한글 호환 자모는 보존하고, 음절로 합쳐지지 않은 조합형 자모는 호환 자모로
    - 소문자화, 동형 이의자 치환 (키릴·그리스·체로키·리수 문자, 악센트 붙은 라틴 문자 é → e)
    - 공백 정리
    """
    if not text:
        return ""
    t = text.translate(_INVISIBLE_TABLE)
    t = t.translate(_JAMO_PROTECT)
    t = unicodedata.normalize("NFKC", t)
    t = t.translate(_JAMO_RESTORE)
    t = t.translate(_CONJOINING_TO_COMPAT)
    t = t.lower().translate(_HOMOGLYPH_TABLE)
    t = _WS_RE.sub(" ", t)
    t = _MULTI_NL_RE.sub("\n\n", t)
    t = join_jamo_runs(t)
    return t.strip()


def normalize_basic(text: str) -> str:
    """전각·동형 문자 치환(NFKC) 없이 소문자화와 공백 정리만 한 텍스트.

    닮은꼴 글자 위장 여부를 판단할 때 '정규화해야만 드러나는 키워드'를 찾는 비교 기준으로 씁니다.
    """
    if not text:
        return ""
    t = text.translate(_INVISIBLE_TABLE).lower()
    t = _WS_RE.sub(" ", t)
    t = _MULTI_NL_RE.sub("\n\n", t)
    return t.strip()


def compose_jamo(text: str) -> str:
    """분리된 자모(및 유사 문자) 시퀀스를 음절로 조합.

    예) ``ㅋr지노`` → ``카지노``, ``ㅂㅏㅋㅏㄹㅏ`` → ``바카라``, ``ㅁㅓㄱㅌㅟ`` → ``먹튀``
    """
    if not text:
        return text
    # 빠른 경로: 호환 자모도, 자음 대용 숫자(0l벤트)도 없으면 그대로
    if not any(_JAMO_START <= ord(c) <= _JAMO_END for c in text) and not _DIGIT_CONS_RE.search(text):
        return text
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        cho = _CHO_INDEX.get(c)
        if cho is None and c in _CONS_LOOKALIKE and i + 1 < n:
            # 숫자 0/7 이 모음 자모 앞에 오거나, 모음 대용 문자 뒤에 한글이 이어지면 자음으로 해석
            nxt = text[i + 1]
            after = text[i + 2] if i + 2 < n else ""
            if nxt in _JUNG_INDEX or (nxt in _VOWEL_LOOKALIKE and after and ("가" <= after <= "힣" or _JAMO_START <= ord(after) <= _JAMO_END)):
                if not (i > 0 and text[i - 1].isdigit()):
                    cho = _CHO_INDEX[_CONS_LOOKALIKE[c]]
        if cho is not None and i + 1 < n:
            v_char = text[i + 1]
            v_char = _VOWEL_LOOKALIKE.get(v_char, v_char)
            jung = _JUNG_INDEX.get(v_char)
            if jung is not None:
                jong = 0
                consumed = 2
                if i + 2 < n:
                    t_char = text[i + 2]
                    t_idx = _JONG_INDEX.get(t_char)
                    if t_idx is not None:
                        # 다음 글자가 모음(또는 유사 모음)이면 받침이 아니라 다음 음절의 초성
                        nxt = text[i + 3] if i + 3 < n else ""
                        nxt = _VOWEL_LOOKALIKE.get(nxt, nxt) if nxt else ""
                        if not (nxt and nxt in _JUNG_INDEX):
                            jong = t_idx
                            consumed = 3
                out.append(chr(0xAC00 + (cho * 21 + jung) * 28 + jong))
                i += consumed
                continue
        out.append(c)
        i += 1
    return "".join(out)


@dataclass
class CompactText:
    """공백·기호를 제거한 텍스트와, 원래(정규화) 텍스트 위치로의 역매핑."""

    text: str
    index_map: list[int]
    source: str

    def span_to_source(self, start: int, end: int) -> tuple[int, int]:
        if not self.index_map:
            return 0, 0
        start = max(0, min(start, len(self.index_map) - 1))
        end = max(start + 1, min(end, len(self.index_map)))
        return self.index_map[start], self.index_map[end - 1] + 1

    def snippet(self, start: int, end: int, width: int = 40) -> str:
        s, e = self.span_to_source(start, end)
        return make_snippet(self.source, s, e, width)


def compact(normalized: str) -> CompactText:
    """정규화된 텍스트에서 글자/숫자 외 문자를 제거한 버전을 만든다."""
    pieces: list[str] = []
    index_map: list[int] = []
    for m in _WORD_RE.finditer(normalized):
        s, e = m.span()
        pieces.append(m.group())
        index_map.extend(range(s, e))
    return CompactText("".join(pieces), index_map, normalized)


def deleet(text: str) -> str:
    """영문 leet 표기를 되돌린 변형 (영문 키워드 매칭 전용)."""
    return text.translate(_LEET_TABLE)


def make_snippet(text: str, start: int, end: int, width: int = 40) -> str:
    s = max(0, start - width)
    e = min(len(text), end + width)
    prefix = "…" if s > 0 else ""
    suffix = "…" if e < len(text) else ""
    return prefix + text[s:e].replace("\n", " ") + suffix


@lru_cache(maxsize=4096)
def normalize_keyword(keyword: str) -> str:
    """사전 키워드를 텍스트와 같은 방식으로 정규화 (공백 유지)."""
    return compose_jamo(normalize(keyword))


@lru_cache(maxsize=4096)
def compact_keyword(keyword: str) -> str:
    return compact(normalize_keyword(keyword)).text


def is_hangul_syllable(ch: str) -> bool:
    return "가" <= ch <= "힣"


def hangul_ratio(text: str) -> float:
    if not text:
        return 0.0
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if is_hangul_syllable(c)) / len(letters)


def prepare(text: str) -> tuple[str, CompactText]:
    """탐지기용 표준 전처리: (정규화 텍스트, 압축 텍스트)"""
    norm = compose_jamo(normalize(text))
    return norm, compact(norm)
