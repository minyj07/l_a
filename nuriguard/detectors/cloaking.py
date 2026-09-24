"""클로킹 탐지기: 일반 방문자와 검색봇에게 다른 내용을 보여주는지 비교.

설정 ``network.cloaking_check`` 가 켜져 있을 때 로더가 검색봇/검색유입으로 한 번 더 요청해
차이를 ``page.extra['cloaking']`` 과 CLOAKED 텍스트로 남기며, 이 탐지기가 그 결과를 평가합니다.
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..core.detector import Detector, Phase
from ..core.models import DetectorResult, Finding, PageContent, SegmentSource


class CloakingDetector(Detector):
    id = "cloaking"
    name = "클로킹(봇 전용 콘텐츠) 비교"
    version = "1.0.0"
    author = "NuriGuard"
    description = "검색봇/검색유입으로 위장한 재요청 결과와 일반 요청 결과를 비교해, 봇에게만 보이는 불법광고나 리다이렉트를 찾습니다. (설정의 '클로킹 확인'을 켜야 동작)"
    phase: ClassVar[Phase] = Phase.STATIC
    default_weight = 0.9
    cost = "medium"

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        info = page.extra.get("cloaking")
        if not info:
            return DetectorResult(detector=self.id, score=0.0, skipped=True, skip_reason="클로킹 확인 비활성 또는 URL 아님")
        findings: list[Finding] = []
        parts: list[float] = []
        category = None
        cloaked = page.text([SegmentSource.CLOAKED])
        if cloaked:
            a = ctx.services.keywords.analyze_texts([(cloaked, "cloaked", "bot-view", "cloaking")])
            if a.score >= 0.3:
                s = min(0.97, 0.3 + 0.7 * a.score)
                parts.append(s)
                category = a.category
                findings.append(Finding(detector=self.id, category=a.category or "other", score=round(s, 3),
                                        message="검색봇에게만 보이는 불법광고 표현: " + ", ".join(a.top_terms(4)),
                                        evidence=cloaked[:160], source="cloaked"))
        if info.get("redirected_elsewhere"):
            parts.append(0.7)
            findings.append(Finding(detector=self.id, category=category or "other", score=0.7,
                                    message="검색봇으로 접속하면 다른 사이트로 이동", evidence=str(info.get("bot_final_url", ""))[:150]))
        if info.get("bot_only_links", 0) >= 5:
            s = min(0.6, 0.1 * info["bot_only_links"])
            parts.append(s)
            findings.append(Finding(detector=self.id, category=category or "other", score=round(s, 3),
                                    message=f"봇 요청에만 있는 링크 {info['bot_only_links']}개"))
        prod = 1.0
        for p in parts:
            prod *= 1.0 - p
        score = 1.0 - prod if parts else 0.0
        return DetectorResult(detector=self.id, score=score, category=category or ("other" if score else None),
                              findings=findings, meta=dict(info))
