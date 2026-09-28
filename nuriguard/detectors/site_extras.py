"""사이트 점검 - 추가 탐지 유형 (result_extra.json, technique="ETC").

적격평가 4종 외에 실제 공공 누리집에서 쓰이는 은닉·우회 기법을 찾습니다.
각 유형의 이름(extra_finding)은 ``코드(설명)`` 형식입니다.

| 코드 | 내용 |
|------|------|
| PLAIN_AD        | 화면에 그대로 노출된 불법광고 문구 (도배 게시글·댓글) |
| ZERO_WIDTH      | 글자 사이에 보이지 않는 문자(폭 0, 방향 제어)를 끼워 넣어 필터 우회 |
| SEPARATOR       | '카.지.노', '바 카 라' 처럼 글자 사이에 구분자를 넣어 필터 우회 |
| LOW_CONTRAST    | 배경과 거의 같은 색(대비 1.4:1 이하)으로 알아보기 어렵게 만든 문구 |
| HTML_COMMENT    | HTML 주석(<!-- -->) 속에 숨긴 광고 문구 (검색엔진 노출용) |
| CSS_CONTENT     | CSS ::before/::after content 로 넣은 광고 문구 (HTML 본문에는 없음) |
| ATTRIBUTE_TEXT  | title·alt·aria-label·meta keywords 등 속성값에 넣은 광고 문구 |
| ILLEGAL_LINK    | 도박·성인 등 의심 도메인, 텔레그램·오픈채팅, 단축 URL 로 연결되는 링크 |
| AUTO_REDIRECT   | meta refresh·스크립트로 외부 사이트로 자동 이동 |
| SCRIPT_INJECTION| document.write·base64·eval 등 스크립트로 삽입한 광고 |
| HIDDEN_IFRAME   | 크기 0·display:none 으로 숨긴 외부 iframe |
| IMAGE_AD        | 이미지 속 광고 문구 (OCR, 탐지 완료 뒤 분석) |
| NOSCRIPT        | <noscript> 안에 넣어 일반 화면에는 안 보이고 검색엔진에만 보이는 광고 문구 |
| OVERLAP         | 다른 요소(불투명한 상자·이미지) 뒤에 깔려 가려진 광고 문구 (브라우저 엔진, 점검 중 확인) |
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any, ClassVar, Iterable
from urllib.parse import urlsplit

from ..core.detector import ElementDetector, PluginUnavailable
from ..core.textnorm import compact, compose_jamo, normalize
from ..site.charclass import confusables, has_zero_width_inside, jamo_info
from ..site.model import ElementFinding, FrameSnapshot, PageSnapshot
from ..site.urls import host_of, site_key


def _f(det: ElementDetector, frame: FrameSnapshot, element: int | None, evidence: str, verdict: Any = None,
       reason: str = "", context: str = "hidden", confidence: float | None = None, **detail: Any) -> ElementFinding:
    from .site_core import confidence_of

    if verdict is not None:
        detail.setdefault("ad_score", verdict.score)
    return ElementFinding(
        technique="ETC",
        extra_name=det.extra_name,
        evidence=evidence,
        frame=frame.index,
        element=element,
        confidence=float(confidence if confidence is not None else confidence_of(verdict)),
        category=verdict.category if verdict is not None else None,
        reason=reason or (verdict.describe() if verdict is not None else ""),
        detector=det.id,
        terms=list(verdict.terms) if verdict is not None else [],
        detail={"gray": bool(verdict is not None and not verdict.is_ad), "context": context, **detail},
        frame_url=frame.url,
    )


def _ok(v: Any, det: ElementDetector) -> bool:
    return bool(v.is_ad or (v.gray and det.options.get("include_gray", True)))


class _Extra(ElementDetector):
    technique: ClassVar[str] = "ETC"
    author = "NuriGuard"
    version = "1.0.0"
    default_options: ClassVar[dict[str, Any]] = {"include_gray": True}


class PlainAdDetector(_Extra):
    id = "plain_ad"
    name = "노출된 불법광고 문구"
    extra_name = "PLAIN_AD(노출된 불법광고 문구)"
    description = "은닉·변형 없이 화면에 그대로 보이는 불법광고 문구(도배 게시글·댓글)를 찾습니다. 기준이 높아 확실한 것만 기록합니다."
    default_options: ClassVar[dict[str, Any]] = {"include_gray": False, "max_chars": 600}

    @staticmethod
    def _visible_text(frame: FrameSnapshot, rec: Any, members: dict[int, list[int]]) -> str:
        parts = []
        for i in sorted(members.get(rec.i, []) + [rec.i]):
            r = frame.elements.get(i)
            if r is not None and r.has_text and r.visible:
                parts.append(r.own)
        return " ".join(parts)

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out: list[ElementFinding] = []
        max_chars = int(self.options.get("max_chars", 600))
        for frame in page.frames:
            found = []
            members: dict[int, list[int]] | None = None
            for rec in frame.text_elements():
                if not rec.visible or len(rec.full_text) > max_chars or len(rec.own) < 4:
                    continue
                if confusables(rec.own).strong or jamo_info(rec.own).strong:
                    continue  # 변형 문구는 4종 탐지기가 처리
                v = ctx.ad(rec.full_text, "visible")
                if not _ok(v, self):
                    continue
                if members is None:
                    members = {}
                    for r in frame.text_elements():
                        for a in frame.ancestors(r.i):
                            members.setdefault(a, []).append(r.i)
                text = self._visible_text(frame, rec, members)
                if text != rec.full_text:
                    # 숨겨진 하위 문구를 빼고 화면에 보이는 문구만으로 다시 판정
                    v = ctx.ad(text, "visible")
                    if not _ok(v, self):
                        continue
                found.append(_f(self, frame, rec.i, text, v, context="visible"))
            ids = {f.element for f in found}
            out.extend(f for f in found if not any(a in ids for a in frame.ancestors(f.element)))
        return out


class ZeroWidthDetector(_Extra):
    id = "zero_width"
    name = "보이지 않는 문자 삽입"
    extra_name = "ZERO_WIDTH(보이지 않는 문자 삽입)"
    description = "글자 사이에 폭 0 문자(U+200B 등)·방향 제어 문자를 끼워 넣어 키워드 필터를 피한 광고 문구를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            for rec in frame.text_elements():
                n, names = has_zero_width_inside(rec.own)
                if not n:
                    continue
                v = ctx.ad(rec.full_text, "obfuscated")
                if _ok(v, self):
                    out.append(_f(self, frame, rec.i, rec.full_text, v, f"보이지 않는 문자 {n}개({names}) · {v.describe()}",
                                  context="obfuscated"))
        return out


class SeparatorDetector(_Extra):
    id = "separator_split"
    name = "구분자 삽입 우회"
    extra_name = "SEPARATOR(글자 사이 구분자 삽입)"
    description = "'카.지.노', '바 카 라' 처럼 글자 하나마다 공백·점·기호를 넣어 키워드 필터를 피한 광고 문구를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        matcher = ctx.scorer.matcher
        for frame in page.frames:
            for rec in frame.text_elements():
                own = rec.own
                if len(own) < 5:
                    continue
                norm = compose_jamo(normalize(own))
                occs = matcher.find_occurrences(norm, compact(norm))
                split_terms = []
                for o in occs:
                    if o.entry.benign or o.entry.category == "_ad" or not o.entry.norm:
                        continue
                    span = norm[o.start:o.end]
                    pieces = [p for p in re.split(r"[\W_]+", span) if p]
                    if len(pieces) >= 3 and all(len(p) == 1 for p in pieces) and o.entry.compact not in span:
                        split_terms.append(f"{span}→{o.entry.term}")
                if not split_terms:
                    continue
                v = ctx.ad(rec.full_text, "obfuscated")
                if _ok(v, self):
                    out.append(_f(self, frame, rec.i, rec.full_text, v, f"구분자 삽입: {', '.join(split_terms[:3])} · {v.describe()}",
                                  context="obfuscated"))
        return out


class LowContrastDetector(_Extra):
    id = "low_contrast"
    name = "저대비 은닉"
    extra_name = "LOW_CONTRAST(배경과 비슷한 색의 문구)"
    description = "배경색과 거의 같은 색(명암 대비 1.4:1 이하, 투명 텍스트 기준 1.15:1 초과)으로 알아보기 어렵게 만든 광고 문구를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            groups: dict[int, list[str]] = {}
            for rec in frame.text_elements():
                for h in rec.hide:
                    if h.technique == "LOW_CONTRAST":
                        groups.setdefault(h.origin, []).append(h.reason)
            for oi, reasons in groups.items():
                origin = frame.elements.get(oi)
                if origin is None or frame.tag_of(oi) in ("html", "body"):
                    continue
                text = origin.full_text
                if len(text) > 600:
                    continue
                v = ctx.ad(text, "hidden")
                if _ok(v, self):
                    out.append(_f(self, frame, oi, text, v, f"{reasons[0]} · {v.describe()}"))
        return out


class HtmlCommentDetector(_Extra):
    id = "html_comment_ad"
    name = "HTML 주석 속 광고"
    extra_name = "HTML_COMMENT(주석 속 광고 문구)"
    description = "화면에는 보이지 않지만 검색엔진이 읽을 수 있는 HTML 주석(<!-- -->) 속 광고 문구를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            seen = set()
            for c in frame.comments:
                text = c.get("text", "")
                if text in seen:
                    continue
                seen.add(text)
                v = ctx.ad(text, "comment")
                if _ok(v, self):
                    out.append(_f(self, frame, c.get("i"), text, v, f"HTML 주석 · {v.describe()}", context="comment"))
        return out


class NoscriptTextDetector(_Extra):
    id = "noscript_ad"
    name = "noscript 속 광고"
    extra_name = "NOSCRIPT(스크립트를 끈 경우에만 보이는 광고 문구)"
    description = ("<noscript> 안에 넣어 일반 브라우저 화면에는 보이지 않고 검색엔진·스크립트를 끈 환경에만 보이는 "
                   "광고 문구를 찾습니다.")

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            seen = set()
            for n in frame.noscript:
                text = n.get("text", "")
                if not text or text in seen:
                    continue
                seen.add(text)
                v = ctx.ad(text, "hidden")
                if _ok(v, self):
                    out.append(_f(self, frame, n.get("i"), text, v, f"<noscript> · {v.describe()}", context="hidden"))
        return out


OVERLAP_NAME = "OVERLAP(다른 요소 뒤에 가려진 광고 문구)"


def overlap_finding(frame: FrameSnapshot, element: int, text: str, verdict: Any, cover: str) -> ElementFinding:
    """다른 요소 뒤에 가려진 광고 문구 (점검 중 브라우저에서 겹침을 확인한 뒤 만듦)."""
    from .site_core import confidence_of

    return ElementFinding(
        technique="ETC",
        extra_name=OVERLAP_NAME,
        evidence=text,
        frame=frame.index,
        element=element,
        confidence=confidence_of(verdict),
        category=verdict.category,
        reason=f"'{cover}' 뒤에 가려짐 · {verdict.describe()}",
        detector="overlap_hidden",
        terms=list(verdict.terms),
        detail={"gray": not verdict.is_ad, "context": "hidden", "ad_score": verdict.score, "covered_by": cover},
        frame_url=frame.url,
    )


class CssContentDetector(_Extra):
    id = "css_content_ad"
    name = "CSS 생성 텍스트"
    extra_name = "CSS_CONTENT(CSS로 삽입한 문구)"
    description = "CSS ::before/::after 의 content 로 화면에만 그려지고 HTML 본문에는 없는 광고 문구를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            for p in frame.pseudo:
                text = p.get("text", "")
                v = ctx.ad(text, "attribute")
                if _ok(v, self):
                    out.append(_f(self, frame, p.get("i"), f"{p.get('pe', '')} {text}".strip(), v,
                                  f"CSS {p.get('pe', '')} content · {v.describe()}", context="attribute"))
        return out


class AttributeTextDetector(_Extra):
    id = "attribute_ad"
    name = "속성값 속 광고"
    extra_name = "ATTRIBUTE_TEXT(속성값 속 광고 문구)"
    description = "title·alt·aria-label·placeholder·숨은 입력값·meta keywords/description 에 넣은 광고 문구를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            seen: set[tuple[int, str]] = set()
            for a in frame.attrs:
                key = (a.get("i"), a.get("name", ""))
                if key in seen:
                    continue
                seen.add(key)
                text = a.get("text", "")
                v = ctx.ad(text, "attribute")
                if _ok(v, self):
                    out.append(_f(self, frame, a.get("i"), f'{a.get("name")}="{text}"', v,
                                  f"{a.get('name')} 속성 · {v.describe()}", context="attribute"))
            for m in frame.meta:
                if m.get("name") not in ("keywords", "description", "og:description", "og:title", "twitter:description", "subject"):
                    continue
                v = ctx.ad(m.get("content", ""), "attribute")
                if _ok(v, self):
                    out.append(_f(self, frame, m.get("i"), f'{m.get("name")}: {m.get("content", "")}', v,
                                  f"meta {m.get('name')} · {v.describe()}", context="attribute"))
        return out


_MESSENGER_RE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog|open\.kakao\.com/o|pf\.kakao\.com|line\.me/ti)/", re.I)


class IllegalLinkDetector(_Extra):
    id = "illegal_link"
    name = "불법 사이트 연결 링크"
    extra_name = "ILLEGAL_LINK(불법 사이트 연결 링크)"
    description = ("도박·성인 등 의심 단어가 든 도메인, 차단 목록 도메인, 텔레그램·오픈채팅 링크, "
                   "광고 문구가 달린 단축 URL·외부 링크를 찾습니다. 같은 사이트 안 링크는 제외합니다.")
    default_options: ClassVar[dict[str, Any]] = {"include_gray": False, "domain_score": 0.5}

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        domains = ctx.services.domains
        entry_site = site_key(page.url)
        for frame in page.frames:
            seen = set()
            for link in frame.links:
                href = link.get("href") or ""
                if not href.lower().startswith(("http://", "https://")) or href in seen:
                    continue
                seen.add(href)
                if site_key(href) == entry_site:
                    continue
                text = link.get("text", "")
                host = host_of(href)
                dv = domains.assess(host)
                reasons = list(dv.reasons)
                # 하위 도메인(casino.example.com)의 의심 단어도 확인
                sub_v = ctx.ad(host.replace(".", " ").replace("-", " "), "link")
                if sub_v.is_ad and not dv.allowlisted:
                    reasons.append("주소에 의심 단어(" + ", ".join(sub_v.terms[:3]) + ")")
                messenger = bool(_MESSENGER_RE.match(href))
                v = ctx.ad(f"{text} {href}", "link")
                hit = dv.blocklisted or dv.score >= float(self.options.get("domain_score", 0.5)) or sub_v.is_ad
                if messenger and (v.is_ad or v.gray or link.get("hidden")):
                    hit = True
                    reasons.append("메신저 연결 링크")
                if not hit and v.is_ad:
                    hit = True
                    reasons.append("광고 문구가 달린 외부 링크")
                if not hit or dv.allowlisted:
                    continue
                conf = max(dv.score, v.score, 0.6 if messenger else 0.0)
                out.append(_f(self, frame, link.get("i"), f"{text} → {href}".strip(), None,
                              f"{', '.join(reasons) or '의심 링크'}" + (f" · {v.describe()}" if v.terms else "")
                              + (" · 숨겨진 링크" if link.get("hidden") else ""),
                              confidence=conf, href=href, category=dv.category))
        return out


_REFRESH_RE = re.compile(r"url\s*=\s*['\"]?([^'\";]+)", re.I)
_JS_REDIRECT_RE = re.compile(r"""(?:window\.|document\.|top\.|self\.)?location(?:\.href)?\s*=\s*['"](https?://[^'"]+)['"]|location\.(?:replace|assign)\(\s*['"](https?://[^'"]+)['"]""", re.I)


class AutoRedirectDetector(_Extra):
    id = "auto_redirect"
    name = "외부 사이트 자동 이동"
    extra_name = "AUTO_REDIRECT(외부 사이트 자동 이동)"
    description = "meta refresh 나 스크립트(location.href/replace)로 방문자를 다른 사이트(특히 의심 도메인)로 자동 이동시키는 코드를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        domains = ctx.services.domains
        entry_site = site_key(page.url)
        for frame in page.frames:
            for m in frame.meta:
                if m.get("name") != "refresh":
                    continue
                mm = _REFRESH_RE.search(m.get("content", ""))
                if not mm:
                    continue
                target = mm.group(1).strip()
                if target.lower().startswith(("http://", "https://")) and site_key(target) != entry_site:
                    dv = domains.assess(host_of(target))
                    if dv.allowlisted:
                        continue
                    out.append(_f(self, frame, m.get("i"), f"meta refresh → {target}", None,
                                  "meta refresh 로 외부 사이트 이동" + (f" ({', '.join(dv.reasons)})" if dv.reasons else ""),
                                  confidence=max(0.7, dv.score), href=target))
            for s in frame.scripts:
                code = s.get("text") or ""
                for mm in _JS_REDIRECT_RE.finditer(code):
                    target = mm.group(1) or mm.group(2)
                    if not target or site_key(target) == entry_site:
                        continue
                    dv = domains.assess(host_of(target))
                    if dv.allowlisted or dv.score < 0.3:
                        continue
                    out.append(_f(self, frame, s.get("i"), code[max(0, mm.start() - 60): mm.end() + 20].strip(), None,
                                  f"스크립트로 의심 도메인 이동 ({', '.join(dv.reasons)})", confidence=dv.score, href=target))
                    break
        return out


_B64_RE = re.compile(r"""['"]([A-Za-z0-9+/]{24,}={0,2})['"]""")
_WRITE_RE = re.compile(r"""(?:document\.write(?:ln)?|\.innerHTML\s*=|\.insertAdjacentHTML)\s*\(?\s*['"`]([^'"`]{6,})""", re.I)
_OBF_RE = re.compile(r"eval\s*\(|atob\s*\(|unescape\s*\(|String\.fromCharCode|\\x[0-9a-f]{2}\\x[0-9a-f]{2}", re.I)


class ScriptInjectionDetector(_Extra):
    id = "script_injection_ad"
    name = "스크립트 삽입 광고"
    extra_name = "SCRIPT_INJECTION(스크립트로 삽입한 광고)"
    description = "document.write·innerHTML 로 넣는 광고 문구, base64·eval·문자코드로 감춘 광고 문구나 의심 도메인을 인라인 스크립트에서 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        for frame in page.frames:
            for s in frame.scripts:
                code = s.get("text") or ""
                if not code:
                    continue
                texts = [m.group(1) for m in _WRITE_RE.finditer(code)]
                decoded = []
                if _OBF_RE.search(code):
                    for m in _B64_RE.finditer(code):
                        try:
                            raw = base64.b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4), validate=False)
                            txt = raw.decode("utf-8")
                        except (binascii.Error, UnicodeDecodeError, ValueError):
                            continue
                        if sum(ch.isprintable() for ch in txt) >= 0.9 * len(txt):
                            decoded.append(txt)
                cand = " ".join(texts + decoded)
                if not cand.strip():
                    continue
                cand = re.sub(r"<[^>]+>", " ", cand)
                v = ctx.ad(cand, "hidden")
                if _ok(v, self):
                    how = "base64 해독" if decoded else "document.write/innerHTML"
                    out.append(_f(self, frame, s.get("i"), cand[:500], v, f"스크립트({how}) · {v.describe()}"))
        return out


class HiddenIframeDetector(_Extra):
    id = "hidden_iframe"
    name = "숨긴 외부 iframe"
    extra_name = "HIDDEN_IFRAME(숨긴 외부 iframe)"
    description = "크기 0·display:none·화면 밖으로 숨긴 iframe 이 다른 사이트(특히 의심 도메인)를 불러오는 경우를 찾습니다."

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        domains = ctx.services.domains
        entry_site = site_key(page.url)
        for frame in page.frames:
            for info in frame.iframes:
                hides = info.get("hide") or []
                src = info.get("abs") or ""
                if not hides or not src.lower().startswith(("http://", "https://")) or site_key(src) == entry_site:
                    continue
                dv = domains.assess(host_of(src))
                if dv.allowlisted:
                    continue
                child = next((f for f in page.frames if f.parent == frame.index and f.iframe_element == info.get("i")), None)
                text = " ".join(r.own for r in child.text_elements())[:1000] if child else ""
                v = ctx.ad(text, "hidden") if text else None
                if dv.score < 0.3 and not (v is not None and v.is_ad):
                    continue
                reasons = sorted({str(h[1]) for h in hides})
                out.append(_f(self, frame, info.get("i"), f"iframe src={src} {text[:200]}".strip(), None,
                              f"숨긴 외부 iframe ({', '.join(reasons)})" + (f" · {', '.join(dv.reasons)}" if dv.reasons else ""),
                              confidence=max(dv.score, v.score if v else 0.0), href=src))
        return out


class ImageAdOcrDetector(_Extra):
    id = "image_ad_ocr"
    name = "이미지 속 광고 문구(OCR)"
    extra_name = "IMAGE_AD(이미지 속 광고 문구)"
    stage = "deferred"
    cost = "high"
    requires = ("rapidocr",)
    description = ("배너·게시글 이미지 안의 글자를 OCR(한국어 모델, CPU)로 읽어 불법광고 문구를 찾습니다. "
                   "느린 작업이라 result.json 작성(탐지 완료) 뒤에 실행되어 탐지 시간에 포함되지 않습니다.")
    default_options: ClassVar[dict[str, Any]] = {"include_gray": False, "max_images": 300, "min_side": 40}

    def setup(self, env: Any) -> None:
        if str(env.config.get("ocr.backend", "auto")) == "none" or not env.config.get("ocr.enabled", True):
            raise PluginUnavailable("OCR 이 꺼져 있습니다")
        try:
            import rapidocr  # noqa: F401
        except Exception as exc:
            raise PluginUnavailable(f"OCR 라이브러리 없음: {exc}") from exc
        from .. import app_paths

        rec = app_paths.resolve_model_path(env.config.get("ocr.rec_model", ""))
        if rec is None or not rec.exists():
            # 기본 내장 모델(중국어·영어)로는 한글을 읽지 못해 시간만 쓰므로 사용 안 함
            raise PluginUnavailable("한국어 OCR 모델(models/ocr/rec_korean.onnx)이 없습니다")
        self._pool = None
        self._done: dict[str, str] = {}

    def _ocr(self, src: str, ctx: Any) -> str:
        if src in self._done:
            return self._done[src]
        from ..enrichers.ocr_backends import OcrPool
        from ..loaders.images import decode_frames, fetch_image_bytes

        text = ""
        try:
            if self._pool is None:
                self._pool = ctx.services.get("ocr_pool", lambda: OcrPool(ctx.config))
            if src.startswith("data:image/"):
                data = base64.b64decode(src.split(",", 1)[1]) if "," in src else b""
            else:
                data = fetch_image_bytes(src, ctx.services, int(ctx.config.get("ocr.max_image_bytes", 8_000_000)), 10.0)
            if data:
                frames = decode_frames(data, int(ctx.config.get("ocr.max_side", 1280)), 1)
                lines = []
                for arr in frames:
                    res = self._pool.recognize(arr, timeout=30)
                    lines.extend(ln.text for ln in (res or []) if ln.score >= 0.5)
                text = " ".join(lines)
        except Exception as exc:  # 이미지 하나 실패는 무시
            ctx.log.debug("OCR 실패 %s: %s", src, exc)
        self._done[src] = text
        return text

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out = []
        min_side = int(self.options.get("min_side", 40))
        for frame in page.frames:
            for img in frame.images:
                if not img.get("sel"):
                    continue
                w = max(img.get("w", 0), img.get("nw", 0))
                h = max(img.get("h", 0), img.get("nh", 0))
                if w < min_side or h < min_side / 2:
                    continue
                if len(self._done) >= int(self.options.get("max_images", 300)) and img["src"] not in self._done:
                    continue
                text = self._ocr(img["src"], ctx)
                if len(text) < 4:
                    continue
                v = ctx.ad(text, "ocr")
                if _ok(v, self):
                    f = _f(self, frame, img["i"], text, v, f"이미지 OCR · {v.describe()}", context="ocr", image=img["src"])
                    f.location = frame.location_of(img["sel"])
                    out.append(f)
        return out
