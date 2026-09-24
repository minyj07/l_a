"""숨김 콘텐츠 탐지기: '숨김 + 의심 내용' 조합을 찾습니다.

공공기관 누리집 해킹형 불법광고는 방문자 눈에는 안 보이게(display:none, 화면 밖 배치,
글자 크기 0, 배경색과 같은 글자색 등) 도박 사이트 링크를 대량 삽입하는 경우가 많습니다.
접근성용 숨김 텍스트(.blind)나 드롭다운 메뉴는 내용이 정상이므로 점수가 오르지 않습니다.
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..core.categories import category_label
from ..core.detector import Detector, Phase
from ..core.models import DetectorResult, Finding, PageContent, SegmentSource

SOFT_TECHNIQUES = {"input-hidden", "noscript", "template", "html-comment"}


def _noisy_or(values: list[float]) -> float:
    prod = 1.0
    for v in values:
        prod *= 1.0 - max(0.0, min(1.0, v))
    return 1.0 - prod


class HiddenContentDetector(Detector):
    id = "hidden_content"
    name = "숨김 콘텐츠 분석"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "CSS/속성으로 숨긴 영역, HTML 주석, noscript, 숨긴 iframe 안의 텍스트와 외부 링크를 분석합니다. "
        "숨김 영역에 불법광고 키워드가 있거나 의심 도메인 링크가 여러 개 있으면 높은 점수를 줍니다."
    )
    phase: ClassVar[Phase] = Phase.STATIC
    default_weight = 0.95
    cost = "low"
    default_options: ClassVar[dict[str, Any]] = {"min_suspicious_links": 3}

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        matcher = ctx.services.keywords
        domains = ctx.services.domains
        findings: list[Finding] = []
        parts: list[float] = []
        cat_scores: dict[str, float] = {}

        def add_cat(cat: str | None, s: float) -> None:
            if cat:
                cat_scores[cat] = max(cat_scores.get(cat, 0.0), s)

        # 1) 숨김 텍스트 + 주석 텍스트
        for seg in page.iter_segments([SegmentSource.HIDDEN, SegmentSource.COMMENT]):
            a = matcher.analyze_texts([(seg.text, "hidden", seg.locator, seg.technique)])
            if a.score < 0.3:
                continue
            soft = seg.technique in SOFT_TECHNIQUES or seg.source == SegmentSource.COMMENT
            s = min(0.97, a.score * (0.8 if soft else 1.0) + (0.0 if soft else 0.1))
            parts.append(s)
            add_cat(a.category, s)
            findings.append(
                Finding(
                    detector=self.id, category=a.category or "other", score=round(s, 3),
                    message=f"숨김 영역({seg.technique or seg.source.value})에 {category_label(a.category)} 표현: "
                    + ", ".join(a.top_terms(4)),
                    evidence=seg.text[:160], source=seg.source.value, locator=seg.locator, technique=seg.technique,
                )
            )

        # 2) 숨긴 외부 링크
        suspicious: list[tuple[float, Any, str | None, str]] = []
        weak_count = 0
        for link in page.links:
            if not (link.hidden and link.is_external):
                continue
            v = domains.assess(link.host)
            if v.allowlisted:
                continue
            anchor_score, anchor_cat = (0.0, None)
            if link.text:
                anchor_score, anchor_cat = matcher.quick_score(link.text)
            s = max(v.score, anchor_score * 0.9)
            cat = anchor_cat or v.category
            if s >= 0.2:
                reason = "; ".join(v.reasons[:2]) or (f"링크 문구 '{link.text[:20]}'" if anchor_score else "")
                suspicious.append((s, link, cat, reason))
            else:
                weak_count += 1
        if suspicious:
            suspicious.sort(key=lambda x: -x[0])
            n = len(suspicious)
            link_score = _noisy_or([0.3 + 0.6 * s for s, *_ in suspicious[:5]])
            min_links = int(self.options.get("min_suspicious_links", 3))
            if n >= 30:
                link_score = max(link_score, 0.93)
            elif n >= 10:
                link_score = max(link_score, 0.85)
            elif n >= min_links:
                link_score = max(link_score, 0.7)
            link_score = min(0.97, link_score)
            parts.append(link_score)
            top_s, top_link, top_cat, reason = suspicious[0]
            add_cat(top_cat or "other", link_score)
            hosts = sorted({l.host for _, l, _, _ in suspicious})
            findings.append(
                Finding(
                    detector=self.id, category=top_cat or "other", score=round(link_score, 3),
                    message=f"숨겨진 의심 외부 링크 {n}개 ({', '.join(hosts[:4])}{' 등' if len(hosts) > 4 else ''})",
                    evidence=f"{top_link.text[:40]} → {top_link.href[:120]} ({reason})",
                    source="hidden", locator=top_link.locator, technique=top_link.technique,
                )
            )
        if weak_count >= 5:
            s = min(0.3, 0.05 * weak_count)
            parts.append(s)
            findings.append(
                Finding(detector=self.id, category="other", score=round(s, 3),
                        message=f"숨겨진 외부 링크 {weak_count}개 (도메인 자체는 뚜렷한 의심 요소 없음)")
            )

        # 3) 숨긴/크기 0 iframe
        for fr in page.frames:
            if not (fr.hidden and fr.is_external):
                continue
            host = fr.src.split("/")[2] if "://" in fr.src else ""
            v = domains.assess(host)
            if v.allowlisted:
                continue
            s = min(0.9, 0.45 + 0.5 * v.score)
            parts.append(s)
            add_cat(v.category or "other", s)
            findings.append(
                Finding(
                    detector=self.id, category=v.category or "other", score=round(s, 3),
                    message=f"보이지 않는 외부 iframe ({fr.technique or 'hidden'})",
                    evidence=fr.src[:160], source="hidden", locator=fr.locator, technique=fr.technique,
                )
            )

        score = min(0.98, _noisy_or(parts))
        category = max(cat_scores.items(), key=lambda kv: kv[1])[0] if cat_scores else None
        return DetectorResult(
            detector=self.id, score=score, category=category, findings=findings, category_scores=cat_scores,
            meta={"hidden_segments": sum(1 for _ in page.iter_segments([SegmentSource.HIDDEN])),
                  "suspicious_hidden_links": len(suspicious)},
        )
