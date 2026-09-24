"""키워드 사전 탐지기: 불법광고 표현 + 광고 유도 신호 + 정상 맥락 감쇠."""

from __future__ import annotations

from typing import Any, ClassVar

from ..core.categories import category_label
from ..core.detector import Phase, PluginKind, TextDetector
from ..core.keywords import DEFAULT_SOURCE_WEIGHTS
from ..core.models import SOURCE_LABELS, DetectorResult, Finding, PageContent

TIER_LABELS = {"strong": "강함", "medium": "중간", "weak": "약함", "pattern": "패턴"}


class KeywordDetector(TextDetector):
    id = "keyword"
    name = "불법광고 키워드 사전"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "도박·성매매·불법대출·마약·불법의약품·위조/사기 키워드를 난독화(띄어쓰기, 기호, 자모분리, 전각문자 등) "
        "해제 후 찾고, 텔레그램/가입코드 등 광고 유도 신호로 가중합니다. '예방·단속·캠페인' 같은 정상 맥락이 "
        "주변에 있으면 점수를 낮춥니다. 사전은 resources/keywords 및 data/keywords 의 YAML 파일입니다."
    )
    kind: ClassVar[PluginKind] = PluginKind.TEXT
    phase: ClassVar[Phase] = Phase.FINAL
    default_weight = 0.9
    cost = "low"
    default_options: ClassVar[dict[str, Any]] = {"source_weights": dict(DEFAULT_SOURCE_WEIGHTS), "max_findings": 8}
    option_help: ClassVar[dict[str, str]] = {
        "source_weights": "텍스트 출처별 점수 배율 (숨김 영역·클로킹은 가중)",
        "max_findings": "결과에 남길 키워드 근거 수",
    }

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        matcher = ctx.services.keywords
        analysis = matcher.analyze_page(page, self.allowed_sources(), self.options.get("source_weights"))
        ctx.shared["keyword_analysis"] = analysis
        findings: list[Finding] = []
        for hit in analysis.hits[: int(self.options.get("max_findings", 8))]:
            if hit.effective < 0.05:
                continue
            src = SOURCE_LABELS.get(hit.source, hit.source)
            benign = f" (정상 맥락: {', '.join(hit.benign_terms[:3])})" if hit.benign_terms else ""
            findings.append(
                Finding(
                    detector=self.id,
                    category=hit.category,
                    score=round(hit.effective, 3),
                    message=f"[{src}] '{hit.term}' {category_label(hit.category)} 키워드({TIER_LABELS.get(hit.tier, hit.tier)})"
                    + (f" ×{hit.count}" if hit.count > 1 else "")
                    + benign,
                    evidence=hit.snippet,
                    source=hit.source,
                    locator=hit.locator,
                    technique=hit.technique,
                )
            )
        if analysis.ad_hits and analysis.hits:
            terms = ", ".join(h.term for h in analysis.ad_hits[:5])
            top = analysis.ad_hits[0]
            findings.append(
                Finding(
                    detector=self.id,
                    category=analysis.category or "other",
                    score=round(min(0.8, top.weight), 3),
                    message=f"광고 유도 신호: {terms}",
                    evidence=top.snippet,
                    source=top.source,
                    locator=top.locator,
                )
            )
        return DetectorResult(
            detector=self.id,
            score=analysis.score,
            category=analysis.category,
            category_scores=dict(analysis.category_scores),
            findings=findings,
            meta={
                "terms": analysis.top_terms(10),
                "ad_signals": [h.term for h in analysis.ad_hits[:10]],
                "benign_terms": analysis.benign_terms[:10],
                "strong_contact": analysis.strong_contact,
            },
        )
