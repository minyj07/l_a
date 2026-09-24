"""외부 링크 평판 탐지기: 보이는 외부 링크, 리다이렉트, meta refresh 대상 도메인을 평가합니다.

(숨겨진 링크는 hidden_content 탐지기가 따로 평가하므로 여기서는 제외해 중복 가산을 피합니다.)
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..core.detector import Detector, Phase
from ..core.domains import host_of, registrable_domain
from ..core.models import DetectorResult, Finding, PageContent


class LinkReputationDetector(Detector):
    id = "link_reputation"
    name = "외부 링크·이동 평판"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "보이는 외부 링크, 이미지 배너 링크, 리다이렉트 최종 주소, meta refresh 이동 주소의 도메인을 "
        "차단목록·의심 최상위도메인(.xyz 등)·단축URL·도메인 내 의심 단어(casino, toto 등)와 링크 문구로 평가합니다."
    )
    phase: ClassVar[Phase] = Phase.STATIC
    default_weight = 0.8
    cost = "low"
    default_options: ClassVar[dict[str, Any]] = {"top_n": 5}

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        matcher = ctx.services.keywords
        domains = ctx.services.domains
        site = registrable_domain(page.host)
        findings: list[Finding] = []
        scored: list[tuple[float, str | None, str, str, str]] = []  # (score, cat, message, evidence, locator)

        seen_hosts: set[str] = set()
        for link in page.links:
            if link.hidden or not link.is_external or not link.host:
                continue
            v = domains.assess(link.host)
            if v.allowlisted:
                continue
            anchor_score, anchor_cat = (matcher.quick_score(link.text) if link.text else (0.0, None))
            s = max(v.score, anchor_score * 0.8)
            if s < 0.2:
                continue
            key = f"{link.host}|{int(anchor_score > 0.3)}"
            if key in seen_hosts:
                continue
            seen_hosts.add(key)
            reasons = list(v.reasons)
            if anchor_score >= 0.3:
                reasons.append(f"링크 문구 '{link.text[:30]}'")
            scored.append((s, anchor_cat or v.category, f"의심 외부 링크: {link.host} ({'; '.join(reasons[:3])})",
                           f"{link.text[:40]} → {link.href[:150]}", link.locator))

        for img in page.images:
            if img.link_href and img.link_external:
                h = host_of(img.link_href)
                v = domains.assess(h)
                if v.allowlisted or v.score < 0.2 or h in {x[2] for x in scored}:
                    continue
                scored.append((min(0.95, v.score + 0.1), v.category, f"배너 이미지가 의심 도메인으로 연결: {h}",
                               img.link_href[:150], img.locator))

        if page.meta_refresh:
            h = host_of(page.meta_refresh)
            if h and registrable_domain(h) != site:
                v = domains.assess(h)
                if not v.allowlisted:
                    # 공공기관 페이지가 즉시(0~2초) 외부 사이트로 이동시키는 것은 매우 이례적
                    delay = int(page.extra.get("meta_refresh_delay", 0) or 0)
                    base = 0.6 if delay <= 2 else 0.45
                    s = min(0.95, base + 0.45 * v.score)
                    scored.append((s, v.category, f"meta refresh 로 {delay}초 후 외부 사이트 자동 이동: {h}",
                                   page.meta_refresh[:150], "meta"))

        if page.redirect_chain:
            requested = host_of(page.target.location)
            final = host_of(page.url)
            if requested and final and registrable_domain(requested) != registrable_domain(final):
                v = domains.assess(final)
                if not v.allowlisted:
                    s = min(0.95, 0.35 + 0.6 * v.score)
                    scored.append((s, v.category, f"요청한 주소가 다른 사이트로 리다이렉트: {requested} → {final}",
                                   " → ".join(page.redirect_chain[-3:] + [page.url])[:200], "redirect"))

        cloak = page.extra.get("cloaking_redirect")
        if cloak:
            v = domains.assess(host_of(cloak))
            if not v.allowlisted:
                s = min(0.95, 0.6 + 0.35 * v.score)
                scored.append((s, v.category, "검색봇으로 접속하면 다른 사이트로 이동 (클로킹 리다이렉트)", cloak[:150], "cloaking"))

        scored.sort(key=lambda x: -x[0])
        prod = 1.0
        cat_scores: dict[str, float] = {}
        for s, cat, msg, ev, loc in scored[: int(self.options.get("top_n", 5))]:
            prod *= 1.0 - 0.85 * s
            if cat:
                cat_scores[cat] = max(cat_scores.get(cat, 0.0), s)
            findings.append(Finding(detector=self.id, category=cat or "other", score=round(s, 3), message=msg,
                                    evidence=ev, source="link", locator=loc))
        score = min(0.97, 1.0 - prod) if scored else 0.0
        category = max(cat_scores.items(), key=lambda kv: kv[1])[0] if cat_scores else ("other" if score else None)
        return DetectorResult(detector=self.id, score=score, category=category, findings=findings,
                              category_scores=cat_scores, meta={"suspicious_links": len(scored)})
