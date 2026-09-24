"""스크립트 분석 탐지기: 삽입된 스크립트의 위험 신호를 찾습니다.

- 검색엔진 유입(document.referrer)이나 봇 여부(userAgent)에 따라 다른 사이트로 보내는 클로킹
- 외부(비허용) 도메인으로의 자동 이동
- 난독화 코드 실행 (eval + 디코딩 함수, _0x 변수 패턴, 긴 이스케이프 문자열)
- document.write 로 숨긴 링크/iframe 을 동적으로 삽입
- 의심 도메인의 외부 스크립트 로드

정상 사이트의 압축(minify)된 라이브러리 코드와 구분하기 위해 단일 신호의 점수는 중간 수준이며,
여러 신호가 겹칠 때 높아집니다.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ..core.detector import Detector, Phase
from ..core.domains import host_of, registrable_domain
from ..core.models import DetectorResult, Finding, PageContent

REFERRER_RE = re.compile(r"document\.referrer", re.I)
SEARCH_ENGINE_RE = re.compile(r"google|naver|daum|bing|yahoo|zum|nate|search", re.I)
UA_RE = re.compile(r"navigator\.userAgent", re.I)
BOT_RE = re.compile(r"bot|spider|crawl|slurp|yeti|daumoa|bingpreview", re.I)
LOCATION_RE = re.compile(
    r"""(?:window\.|top\.|self\.|document\.)?location(?:\.href)?\s*=\s*['"]([^'"]+)['"]"""
    r"""|location\.(?:replace|assign)\s*\(\s*['"]([^'"]+)['"]""",
    re.I,
)
EVAL_RE = re.compile(r"\beval\s*\(", re.I)
DECODE_RE = re.compile(r"\batob\s*\(|\bunescape\s*\(|fromCharCode|decodeURIComponent\s*\(\s*escape", re.I)
OBF_VAR_RE = re.compile(r"_0x[0-9a-f]{4,}", re.I)
CHARCODE_LIST_RE = re.compile(r"fromCharCode\s*\(\s*(?:\d+\s*,\s*){20,}", re.I)
HEX_ESC_RE = re.compile(r"(?:\\x[0-9a-f]{2}){20,}|(?:\\u00[0-9a-f]{2}){20,}", re.I)
BASE64_RE = re.compile(r"['\"]([A-Za-z0-9+/]{300,}={0,2})['\"]")
DOCWRITE_RE = re.compile(r"document\.write(?:ln)?\s*\(", re.I)
DOCWRITE_SUSPICIOUS_RE = re.compile(
    r"document\.write(?:ln)?\s*\([^;]{0,400}?(?:<a\s|<iframe|display\s*:\s*none|left\s*:\s*-\d{3,}|font-size\s*:\s*0)",
    re.I | re.S,
)
CREATE_EL_RE = re.compile(r"createElement\s*\(\s*['\"](script|iframe)['\"]\s*\)", re.I)
URL_RE = re.compile(r"https?://[^\s'\"<>)]+", re.I)


class ScriptInjectionDetector(Detector):
    id = "script_injection"
    name = "스크립트 삽입·클로킹 분석"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "인라인 스크립트와 외부 스크립트 주소를 분석해 검색유입 기반 리다이렉트(클로킹), 외부 자동 이동, "
        "난독화 코드 실행, document.write 를 이용한 숨김 링크 삽입, 의심 도메인 스크립트 로드를 찾습니다."
    )
    phase: ClassVar[Phase] = Phase.STATIC
    default_weight = 0.8
    cost = "low"
    default_options: ClassVar[dict[str, Any]] = {"fetch_same_site_js": False, "max_js_fetch": 5}
    option_help: ClassVar[dict[str, str]] = {
        "fetch_same_site_js": "같은 사이트의 외부 .js 파일까지 받아 분석 (해킹으로 기존 js 에 코드가 추가된 경우 탐지, 느려짐)",
    }

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        domains = ctx.services.domains
        site = registrable_domain(page.host)
        indicators: list[tuple[float, str, str, str, str | None]] = []  # (score, msg, evidence, locator, category)

        contents: list[tuple[str, str]] = [(s.content, s.locator) for s in page.scripts if s.content]
        if self.options.get("fetch_same_site_js") and not ctx.time_up(2.0):
            n = 0
            for s in page.scripts:
                if not s.src or n >= int(self.options.get("max_js_fetch", 5)):
                    continue
                if registrable_domain(host_of(s.src)) != site:
                    continue
                res = ctx.services.fetcher.get(s.src, max_bytes=800_000, timeout=5)
                n += 1
                if res.ok and res.text:
                    contents.append((res.text, s.src))

        for code, locator in contents:
            self._analyze_code(code, locator, site, domains, indicators)

        for s in page.scripts:
            if not s.src:
                continue
            h = host_of(s.src)
            if not h or registrable_domain(h) == site:
                continue
            v = domains.assess(h)
            if v.allowlisted or v.score < 0.25:
                continue
            indicators.append((min(0.9, 0.35 + 0.55 * v.score), f"의심 도메인의 외부 스크립트 로드: {h}",
                               s.src[:150], s.locator, v.category))

        indicators.sort(key=lambda x: -x[0])
        prod = 1.0
        findings: list[Finding] = []
        cat_scores: dict[str, float] = {}
        for s, msg, ev, loc, cat in indicators[:4]:
            prod *= 1.0 - s
            if cat:
                cat_scores[cat] = max(cat_scores.get(cat, 0.0), s)
            findings.append(Finding(detector=self.id, category=cat or "other", score=round(s, 3), message=msg,
                                    evidence=ev, source="script", locator=loc))
        score = min(0.97, 1.0 - prod) if indicators else 0.0
        category = max(cat_scores.items(), key=lambda kv: kv[1])[0] if cat_scores else ("other" if score else None)
        return DetectorResult(detector=self.id, score=score, category=category, findings=findings,
                              category_scores=cat_scores, meta={"indicators": len(indicators)})

    # ------------------------------------------------------------------
    def _analyze_code(self, code: str, locator: str, site: str, domains: Any,
                      out: list[tuple[float, str, str, str, str | None]]) -> None:
        if len(code) > 2_000_000:
            code = code[:2_000_000]
        external_targets: list[tuple[str, Any]] = []
        for m in LOCATION_RE.finditer(code):
            url = m.group(1) or m.group(2) or ""
            h = host_of(url)
            if h and registrable_domain(h) != site:
                v = domains.assess(h)
                if not v.allowlisted:
                    external_targets.append((url, v))
        has_ref = bool(REFERRER_RE.search(code)) and bool(SEARCH_ENGINE_RE.search(code))
        has_ua_bot = bool(UA_RE.search(code)) and bool(BOT_RE.search(code))
        if has_ref and (external_targets or LOCATION_RE.search(code)):
            url, v = external_targets[0] if external_targets else ("", None)
            out.append((0.85, "검색엔진 유입 방문자만 다른 사이트로 보내는 스크립트 (클로킹 리다이렉트)",
                        url[:150] or _snip(code, REFERRER_RE), locator, getattr(v, "category", None)))
        elif external_targets:
            url, v = max(external_targets, key=lambda x: x[1].score)
            out.append((min(0.9, 0.35 + 0.55 * v.score), f"외부 사이트로 자동 이동하는 스크립트: {host_of(url)}",
                        url[:150], locator, v.category))
        if has_ua_bot and (DOCWRITE_RE.search(code) or LOCATION_RE.search(code)):
            out.append((0.6, "검색봇 여부에 따라 내용을 바꾸는 스크립트 (클로킹 의심)", _snip(code, UA_RE), locator, None))
        if DOCWRITE_SUSPICIOUS_RE.search(code):
            m = DOCWRITE_SUSPICIOUS_RE.search(code)
            out.append((0.55, "document.write 로 링크/iframe/숨김 영역을 동적으로 삽입", code[m.start(): m.start() + 150] if m else "",
                        locator, None))
        if EVAL_RE.search(code) and DECODE_RE.search(code):
            out.append((0.45, "디코딩 후 eval 로 실행하는 난독화 코드", _snip(code, EVAL_RE), locator, None))
        obf = len(OBF_VAR_RE.findall(code[:300000]))
        if obf >= 15:
            out.append((0.45, f"자동 난독화 도구 패턴(_0x 변수 {obf}개)", _snip(code, OBF_VAR_RE), locator, None))
        if CHARCODE_LIST_RE.search(code):
            out.append((0.4, "긴 문자코드 배열로 문자열을 숨긴 코드", _snip(code, CHARCODE_LIST_RE), locator, None))
        if HEX_ESC_RE.search(code):
            out.append((0.3, "긴 16진수 이스케이프 문자열", _snip(code, HEX_ESC_RE), locator, None))
        if BASE64_RE.search(code) and DECODE_RE.search(code):
            out.append((0.3, "긴 base64 문자열을 디코딩하는 코드", _snip(code, BASE64_RE), locator, None))
        for m in CREATE_EL_RE.finditer(code):
            window = code[m.end(): m.end() + 400]
            for u in URL_RE.findall(window):
                h = host_of(u)
                if h and registrable_domain(h) != site:
                    v = domains.assess(h)
                    if not v.allowlisted and v.score >= 0.2:
                        out.append((min(0.85, 0.3 + 0.55 * v.score), f"동적으로 외부 {m.group(1)} 삽입: {h}", u[:150], locator, v.category))
                        break


def _snip(code: str, rx: re.Pattern[str], width: int = 60) -> str:
    m = rx.search(code)
    if not m:
        return ""
    s = max(0, m.start() - width)
    return code[s: m.end() + width].replace("\n", " ")[:200]
