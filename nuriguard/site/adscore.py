"""'이 문구가 불법광고인가' 판정기 (요소 단위).

은닉·난독화 기법이 쓰였다는 사실만으로는 불법광고가 아닙니다 (예: 접근성용 '본문 바로가기',
닫힌 메뉴, '（주）' 같은 전각 괄호). 그래서 요소 탐지기는 기법을 찾은 뒤 해당 문구가
실제 불법광고인지 이 판정기로 확인합니다.

1. 키워드 사전 분석 (정규화·자모 조합·전각/동형 문자 치환 후, 정상 맥락 감쇠)
2. 사용자가 추가한 텍스트 탐지기 플러그인 점수 (선택)
3. 애매한 경우(gray) 표시 → 점검이 끝난 뒤 sLLM 으로 일괄 재확인 (모델이 있을 때)

맥락(context)별 기준
- hidden     : 숨겨진 문구 (은닉 자체가 강한 의심 신호라 기준이 낮음)
- obfuscated : 자모 분해·닮은꼴 문자로 변형된 문구
- visible    : 화면에 그대로 보이는 문구 (추가 유형 '노출 광고' 용, 기준이 높음)
- attribute / comment / ocr : 속성값, HTML 주석, 이미지 OCR 텍스트
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.keywords import AD, KeywordMatcher

log = logging.getLogger("nuriguard.site.adscore")

DEFAULT_THRESHOLDS = {
    "hidden": 0.22,
    "obfuscated": 0.22,
    "visible": 0.5,
    "attribute": 0.3,
    "comment": 0.3,
    "ocr": 0.25,
    "link": 0.3,
}
SOURCE_OF_CONTEXT = {
    "hidden": "hidden",
    "obfuscated": "plain",
    "visible": "visible",
    "attribute": "attribute",
    "comment": "comment",
    "ocr": "ocr",
    "link": "plain",
}


@dataclass
class AdVerdict:
    score: float
    is_ad: bool
    category: str | None = None
    terms: list[str] = field(default_factory=list)
    ad_terms: list[str] = field(default_factory=list)
    benign: list[str] = field(default_factory=list)
    gray: bool = False
    reason: str = ""
    llm: float | None = None
    strong_contact: bool = False

    def describe(self) -> str:
        parts = []
        if self.terms:
            parts.append("키워드: " + ", ".join(self.terms[:6]))
        if self.ad_terms:
            parts.append("광고 신호: " + ", ".join(self.ad_terms[:4]))
        if self.benign:
            parts.append("정상 맥락: " + ", ".join(self.benign[:3]))
        if self.llm is not None:
            parts.append(f"sLLM {self.llm:.2f}")
        return " / ".join(parts)


class AdScorer:
    """문구 단위 불법광고 판정 (스레드 안전, 결과 캐시)."""

    def __init__(
        self,
        matcher: KeywordMatcher,
        thresholds: dict[str, float] | None = None,
        gray_margin: float = 0.12,
        extra_scorers: list[tuple[str, float, Callable[[str], float]]] | None = None,
    ) -> None:
        self.matcher = matcher
        self.thresholds = dict(DEFAULT_THRESHOLDS)
        self.thresholds.update(thresholds or {})
        self.gray_margin = float(gray_margin)
        self.extra_scorers = list(extra_scorers or [])
        self._cache: dict[tuple[str, str], AdVerdict] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_config(cls, config: Any, services: Any, extra_scorers: list | None = None) -> "AdScorer":
        th = dict(config.get("audit.ad_thresholds", {}) or {})
        return cls(
            services.keywords,
            thresholds={k: float(v) for k, v in th.items()},
            gray_margin=float(config.get("audit.gray_margin", 0.12)),
            extra_scorers=extra_scorers,
        )

    def threshold(self, context: str) -> float:
        return float(self.thresholds.get(context, self.thresholds["hidden"]))

    def assess(self, text: str, context: str = "hidden") -> AdVerdict:
        text = (text or "").strip()
        key = (text[:4000], context)
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            return hit
        verdict = self._assess(text, context)
        with self._lock:
            if len(self._cache) > 50000:
                self._cache.clear()
            self._cache[key] = verdict
        return verdict

    def _assess(self, text: str, context: str) -> AdVerdict:
        if len(text) < 2:
            return AdVerdict(0.0, False, reason="문구 없음")
        source = SOURCE_OF_CONTEXT.get(context, "plain")
        a = self.matcher.analyze_texts([(text[:4000], source, "", "")], source_weights={source: 1.0})
        score = float(a.score)
        category = a.category
        terms = a.top_terms(8)
        ad_terms = [h.term for h in a.ad_hits]
        benign = list(a.benign_terms)
        # 사용자 텍스트 탐지기 (noisy-OR)
        extra_notes = []
        for name, weight, fn in self.extra_scorers:
            try:
                s = float(fn(text))
            except Exception as exc:  # pragma: no cover - 플러그인 오류는 무시
                log.debug("텍스트 탐지기 %s 오류: %s", name, exc)
                continue
            if s > 0:
                score = 1.0 - (1.0 - score) * (1.0 - max(0.0, min(1.0, s * weight)))
                extra_notes.append(f"{name} {s:.2f}")
        th = self.threshold(context)
        is_ad = score >= th and category is not None
        # 강한 연락 채널(텔레그램 ID, 가입코드 등) + 유형 키워드(약한 것 포함) → 광고
        if not is_ad and a.strong_contact and a.hits and context != "visible":
            is_ad = True
            score = max(score, th)
        # 숨기거나 변형한 문구에 강한 연락 채널 + 광고 신호 2개 이상 → 유형 키워드가 없어도 광고 (기타)
        if not is_ad and a.strong_contact and len(ad_terms) >= 2 and context in ("hidden", "obfuscated", "comment", "attribute"):
            is_ad = True
            score = max(score, th)
            category = category or "other"
        gray = False
        if not is_ad:
            if score >= max(0.05, th - self.gray_margin):
                gray = True
            elif len(ad_terms) >= 2 and a.strong_contact:
                gray = True
            # 정상 맥락 표현이 여럿(3개 이상)인데 연락 채널이 없으면 재확인 후보에서 뺌
            # (도박 예방·신고 안내 같은 문구 - 사이트 공통 팝업이면 모든 페이지에 반복되어 한 번의 오판이 크게 번짐)
            if gray and not a.strong_contact and len(set(benign)) >= 3:
                gray = False
        reason = ""
        if is_ad:
            reason = f"불법광고 문구 (점수 {score:.2f})"
        elif gray:
            reason = f"불법광고 의심 (점수 {score:.2f}, 재확인 필요)"
        if extra_notes:
            reason += " / " + ", ".join(extra_notes)
        return AdVerdict(
            score=round(score, 4), is_ad=is_ad, category=category if (is_ad or gray) else None,
            terms=terms, ad_terms=ad_terms, benign=benign, gray=gray, reason=reason,
            strong_contact=a.strong_contact,
        )

    # 기법 판단용 보조 ------------------------------------------------------
    def evasion_terms(self, text: str, baseline_mode: str) -> set[str]:
        """전체 정규화에서만 나타나는 키워드 (baseline_mode: no_jamo / basic)."""
        full = self.matcher.match_terms(text, "full")
        base = self.matcher.match_terms(text, baseline_mode)
        return {t for t in full - base}

    def is_category_term(self, term: str) -> bool:
        for e in self.matcher.entries:
            if e.term == term:
                return e.category != AD and not e.benign
        return True
