"""문자 단위 판별: 닮은꼴 문자(동형 이의자), 한글 자모 분해, 보이지 않는 문자, 구분자 삽입."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# 한글 호환 자모
_CONS = "ㄱㄲㄳㄴㄵㄶㄷㄸㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅃㅄㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_CHO = set("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
_VOW = set("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")
_VOWEL_LOOKALIKE = set("rlI1|")

# 조합형(첫가끝) 자모 - 글꼴에서는 한 음절처럼 보이지만 문자열은 분해되어 있음
_CONJOINING_RE = re.compile(r"[ᄀ-ᇿꥠ-꥿ힰ-퟿]")
# 반각 자모
_HALFWIDTH_JAMO_RE = re.compile(r"[ﾠ-ￜ]")

# 전각 영숫자 / 기호 (한중일 문장에서 흔히 쓰는 괄호·쉼표 등은 제외)
_FW_ALNUM_RE = re.compile(r"[０-９Ａ-Ｚａ-ｚ]")
_FW_COMMON = set("（），：；？！～［］｛｝＂＇｜　")
_FW_SYMBOL_RE = re.compile(r"[！-／：-＠［-｀｛-～]")
_CYRILLIC_RE = re.compile(r"[Ѐ-ԯ]")
_GREEK_RE = re.compile(r"[Ͱ-Ͽ]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_MATH_RE = re.compile(r"[\U0001d400-\U0001d7ff]")
_ENCLOSED_RE = re.compile(r"[①-⓿\U0001f100-\U0001f1ff]")
_MODIFIER_RE = re.compile(r"[ᴀ-ᶿʰ-˿⁰-₟ꜰ-ꟿ]")
_LETTERLIKE_RE = re.compile(r"[℀-⅏]")
# 라틴 문자처럼 생긴 체로키·리수 문자
_LATIN_LIKE_RE = re.compile(r"[\u13a0-\u13ff\uab70-\uabbf\ua4d0-\ua4ff]")
# 원·괄호 한글 (㉸ = 원 안의 '카', ㈜ = (주)) - 그 자체로는 흔해서 정규화로 키워드가 드러날 때만 위장으로 봄
_ENCLOSED_HANGUL_RE = re.compile(r"[\u3200-\u321e\u3260-\u327e]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+")
_LEET_WORD_RE = re.compile(r"(?i)\b[a-z]*[a-z][0-9@$][a-z0-9@$]*[a-z][a-z0-9]*\b")

# 보이지 않는 문자
ZERO_WIDTH = "​‌‍⁠⁡⁢⁣⁤﻿­᠎͏"
# 한글 채움 문자: 빈칸처럼 그려지지만 글자로 취급돼 공백 필터를 피함 (카ㅤ지ㅤ노)
ZERO_WIDTH += "ㅤﾠᅟᅠ"
_ZW_RE = re.compile("[" + ZERO_WIDTH + "]")
_BIDI_RE = re.compile(r"[‪-‮⁦-⁩‎‏]")

# 글자 사이 구분자 삽입: '카.지.노', '카 지 노', '바-카-라'
_SEP_CHUNK_RE = re.compile(r"(?:[가-힣A-Za-z0-9](?:\s*[.\-_·•*~/|,:;^+=]\s*|\s)){2,}[가-힣A-Za-z0-9]")


@dataclass
class ConfusableInfo:
    fullwidth_alnum: int = 0
    fullwidth_symbol: int = 0
    cyrillic: int = 0
    greek: int = 0
    math: int = 0
    enclosed: int = 0
    modifier: int = 0
    letterlike: int = 0
    latin_like: int = 0          # 라틴 문자처럼 생긴 체로키·리수 문자
    accented: int = 0            # 악센트 붙은 라틴 문자 (한글 문장 속, mégà)
    accented_words: int = 0      # 악센트 문자가 2개 이상 섞인 영단어 (mégà, cásínó - Café·Pokémon 은 해당 없음)
    enclosed_hangul: int = 0     # 원·괄호 한글 (㉸지노)
    vowel_lookalike: int = 0
    leet_words: int = 0
    samples: list[str] = field(default_factory=list)

    @property
    def strong(self) -> bool:
        """그 자체로 닮은꼴 위장으로 볼 수 있는 문자가 있는지."""
        return bool(self.fullwidth_alnum or self.cyrillic or self.greek or self.math or self.enclosed
                    or self.modifier or self.letterlike or self.vowel_lookalike or self.latin_like or self.accented_words)

    @property
    def any(self) -> bool:
        # 악센트 문자·원 한글은 외국어·회사명((주))에 흔하므로 정규화해야 키워드가 드러날 때만 위장 (strong 아님)
        return self.strong or bool(self.fullwidth_symbol or self.leet_words or self.accented or self.enclosed_hangul)

    def describe(self) -> str:
        parts = []
        for name, label in (("fullwidth_alnum", "전각 영숫자"), ("fullwidth_symbol", "전각 기호"),
                            ("cyrillic", "키릴 문자"), ("greek", "그리스 문자"), ("math", "수학 영숫자"),
                            ("enclosed", "원·사각 문자"), ("modifier", "위첨자·소형 문자"),
                            ("letterlike", "문자형 기호"), ("latin_like", "라틴 문자 닮은 체로키·리수 문자"),
                            ("accented", "악센트 붙은 라틴 문자"), ("enclosed_hangul", "원·괄호 한글"),
                            ("vowel_lookalike", "모음 대용 영문"),
                            ("leet_words", "숫자 섞은 영단어")):
            n = getattr(self, name)
            if n:
                parts.append(f"{label} {n}")
        s = ", ".join(parts)
        if self.samples:
            s += " (예: " + " ".join(self.samples[:6]) + ")"
        return s


def _mixed_script_letters(text: str, rx: re.Pattern[str]) -> int:
    """키릴/그리스 문자가 라틴·한글과 섞여 쓰였는지 (순수 러시아어/그리스어 문장은 제외)."""
    found = rx.findall(text)
    if not found:
        return 0
    letters = [c for c in text if c.isalpha()]
    foreign = len(found)
    other = sum(1 for c in letters if _LATIN_RE.match(c) or "가" <= c <= "힣" or c in _CONS or c in _VOW)
    # 외국 문자가 대부분인 문장(실제 외국어)은 제외
    if other == 0 or foreign / max(1, len(letters)) > 0.6:
        return 0
    return foreign


def confusables(text: str) -> ConfusableInfo:
    info = ConfusableInfo()
    if not text:
        return info
    samples: list[str] = []

    def note(chars: list[str]) -> None:
        for c in chars:
            if c not in samples and len(samples) < 12:
                samples.append(c)

    fa = _FW_ALNUM_RE.findall(text)
    info.fullwidth_alnum = len(fa)
    note(fa)
    fs = [c for c in _FW_SYMBOL_RE.findall(text) if c not in _FW_COMMON]
    info.fullwidth_symbol = len(fs)
    note(fs)
    info.cyrillic = _mixed_script_letters(text, _CYRILLIC_RE)
    if info.cyrillic:
        note(_CYRILLIC_RE.findall(text))
    info.greek = _mixed_script_letters(text, _GREEK_RE)
    if info.greek:
        note(_GREEK_RE.findall(text))
    # 체로키·리수 문자는 국내 누리집에 실제 문장으로 쓰일 일이 없으므로 섞인 비율과 관계없이 셈
    ll = _LATIN_LIKE_RE.findall(text)
    info.latin_like = len(ll)
    note(ll)
    from ..core.textnorm import ACCENTED

    acc = [c for c in text if ord(c) in ACCENTED]
    # 한글 문장 속에 섞인 경우만 (프랑스어·베트남어 문장 자체는 제외)
    if acc and any("가" <= c <= "힣" for c in text):
        info.accented = len(acc)
        info.accented_words = sum(1 for w in _LATIN_WORD_RE.findall(text) if sum(ord(c) in ACCENTED for c in w) >= 2)
        note(acc)
    eh = _ENCLOSED_HANGUL_RE.findall(text)
    info.enclosed_hangul = len(eh)
    note(eh)
    for attr, rx in (("math", _MATH_RE), ("enclosed", _ENCLOSED_RE), ("modifier", _MODIFIER_RE), ("letterlike", _LETTERLIKE_RE)):
        found = rx.findall(text)
        if attr == "letterlike":
            # ℃, №, ™ 같은 일반 기호는 제외하고 글자처럼 보이는 것만
            found = [c for c in found if unicodedata.category(c).startswith("L")]
        if attr == "enclosed":
            # ①②③ 같은 번호 매기기는 흔하므로 원문자 '영문'만
            found = [c for c in found if unicodedata.name(c, "").find("LATIN") >= 0 or unicodedata.name(c, "").find("REGIONAL") >= 0]
        setattr(info, attr, len(found))
        note(found)
    # 'ㅋr지노' 처럼 자음 자모 뒤에 모음 대신 영문 r/l/I/1/| 사용, '0l벤트' 처럼 자음 대신 숫자 사용
    vl = 0
    for i in range(len(text) - 1):
        if text[i] in _CHO and text[i + 1] in _VOWEL_LOOKALIKE:
            vl += 1
            note([text[i] + text[i + 1]])
        elif text[i] in "07" and (i == 0 or not text[i - 1].isdigit()) and (
                text[i + 1] in _VOW or (text[i + 1] in _VOWEL_LOOKALIKE and i + 2 < len(text) and "가" <= text[i + 2] <= "힣")):
            vl += 1
            note([text[i:i + 3]])
    info.vowel_lookalike = vl
    lw = [w for w in _LEET_WORD_RE.findall(text) if not w.isdigit() and not re.fullmatch(r"(?i)[a-z]+\d+", w)]
    info.leet_words = len(lw)
    note(lw[:3])
    info.samples = samples
    return info


@dataclass
class JamoInfo:
    cv_pairs: int = 0          # 자음 자모 + 모음 자모 (분해된 음절)
    conjoining: int = 0        # 조합형 자모 문자 수
    halfwidth: int = 0         # 반각 자모 문자 수
    samples: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.cv_pairs or self.conjoining >= 2 or self.halfwidth >= 2)

    @property
    def strong(self) -> bool:
        return self.cv_pairs >= 2 or self.conjoining >= 2 or self.halfwidth >= 2

    def describe(self) -> str:
        parts = []
        if self.cv_pairs:
            parts.append(f"분해된 음절 {self.cv_pairs}개")
        if self.conjoining:
            parts.append(f"조합형 자모 {self.conjoining}자")
        if self.halfwidth:
            parts.append(f"반각 자모 {self.halfwidth}자")
        s = ", ".join(parts)
        if self.samples:
            s += " (예: " + " ".join(self.samples[:5]) + ")"
        return s


def jamo_info(text: str) -> JamoInfo:
    info = JamoInfo()
    if not text:
        return info
    from ..core.textnorm import join_jamo_runs

    text = join_jamo_runs(text)  # ㅋ ㅏ ㅈ ㅣ 처럼 띄어 쓴 자모도 분해 음절로 셈
    samples: list[str] = []
    i, n = 0, len(text)
    while i < n - 1:
        if text[i] in _CHO and text[i + 1] in _VOW:
            info.cv_pairs += 1
            if len(samples) < 6:
                samples.append(text[i:i + 2])
            i += 2
            continue
        i += 1
    info.conjoining = len(_CONJOINING_RE.findall(text))
    info.halfwidth = len(_HALFWIDTH_JAMO_RE.findall(text))
    info.samples = samples
    return info


def has_zero_width_inside(text: str) -> tuple[int, str]:
    """글자 사이에 끼워 넣은 보이지 않는 문자 수와 설명."""
    count = 0
    names: set[str] = set()
    for m in _ZW_RE.finditer(text):
        s = m.start()
        if 0 < s < len(text) - 1 and text[s - 1].strip() and text[s + 1].strip():
            count += 1
            names.add(f"U+{ord(m.group()):04X}")
    bidi = _BIDI_RE.findall(text)
    if bidi:
        count += len(bidi)
        names.update(f"U+{ord(c):04X}" for c in bidi)
    return count, ", ".join(sorted(names))


def separated_chunks(text: str) -> list[str]:
    """글자 하나씩 구분자로 떼어 쓴 구간 (예: '카.지.노', '바 카 라')."""
    out = []
    for m in _SEP_CHUNK_RE.finditer(text):
        chunk = m.group()
        letters = re.findall(r"[가-힣A-Za-z0-9]", chunk)
        pieces = [p for p in re.split(r"[\s.\-_·•*~/|,:;^+=]+", chunk) if p]
        if len(letters) >= 3 and all(len(p) == 1 for p in pieces):
            out.append(chunk)
    return out
