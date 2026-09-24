"""HTML 분석: 보이는 텍스트와 숨겨진 콘텐츠를 분리하고 링크·이미지·스크립트를 추출.

숨김 판정 기법 (공공기관 누리집 불법광고 삽입에 흔히 쓰이는 방법)
------------------------------------------------------------------
- ``display:none`` / ``visibility:hidden`` / ``opacity:0``
- ``font-size:0`` (또는 2px 이하)
- ``height:0`` / ``width:0`` + ``overflow:hidden``, ``max-height:0``
- 화면 밖 배치: ``position:absolute; left:-9999px`` / ``text-indent:-9999px`` / 큰 음수 margin
- ``clip:rect(0,0,0,0)`` / ``clip-path:inset(100%)`` / ``transform:scale(0)``
- 글자색 = 배경색 (같은 요소 또는 조상에 명시된 배경색)
- ``hidden`` 속성, ``<noscript>``, ``<template>``, HTML 주석, 크기 0 인 iframe/marquee
- ``<style>`` 블록의 클래스/ID 규칙으로 숨긴 경우도 분석 (``@media`` 안의 반응형 규칙은 제외)

접근성용 숨김 텍스트(``.blind``, ``.sr-only`` 등)나 드롭다운 메뉴도 '숨김'으로 분류되지만,
숨김 자체가 아니라 '숨김 + 의심 내용' 조합을 탐지기가 판단합니다.
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import lxml.html
from lxml import etree

from ..core.domains import host_of, registrable_domain
from ..core.models import (
    FrameInfo,
    ImageInfo,
    LinkInfo,
    PageContent,
    ScriptInfo,
    SegmentSource,
    Target,
)

log = logging.getLogger("nuriguard.html")

try:  # cssselect 는 선택 사항 (없으면 <style> 규칙 분석 생략)
    from cssselect import GenericTranslator, SelectorError

    _CSS_TRANSLATOR: Any = GenericTranslator()
except Exception:  # pragma: no cover
    _CSS_TRANSLATOR = None
    SelectorError = Exception  # type: ignore[misc,assignment]

BLOCK_TAGS = {
    "p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "section",
    "article", "header", "footer", "nav", "ul", "ol", "table", "tbody", "thead", "dd", "dt", "dl",
    "blockquote", "pre", "form", "fieldset", "address", "figure", "figcaption", "main", "aside",
    "hr", "caption", "option", "legend", "summary", "details", "center",
}
SKIP_TEXT_TAGS = {"script", "style", "head", "svg", "math", "object", "embed", "iframe", "frame", "select"}
URL_IN_TEXT_RE = re.compile(r"https?://[^\s\"'<>()]+", re.IGNORECASE)
CSS_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.IGNORECASE)
JS_URL_ATTR_RE = re.compile(
    r"""(?:location(?:\.href)?\s*=|location\.(?:replace|assign)\s*\(|window\.open\s*\()\s*['"]([^'"]+)['"]""",
    re.IGNORECASE,
)
JS_STRING_RE = re.compile(r"""(["'`])((?:\\.|(?!\1)[^\\\n]){2,800})\1""")
XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_NUM_RE = re.compile(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|%|vw|vh|cm|mm|in)?")
HANGUL_RE = re.compile(r"[가-힣]")

RELEVANT_PROPS = {
    "display", "visibility", "opacity", "font-size", "height", "width", "max-height", "max-width",
    "overflow", "overflow-x", "overflow-y", "position", "left", "top", "right", "bottom",
    "text-indent", "clip", "clip-path", "transform", "color", "background", "background-color",
    "z-index", "margin-left", "margin-top", "line-height",
}

NAMED_COLORS = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 128, 0),
    "blue": (0, 0, 255), "yellow": (255, 255, 0), "gray": (128, 128, 128), "grey": (128, 128, 128),
    "silver": (192, 192, 192), "whitesmoke": (245, 245, 245), "snow": (255, 250, 250),
    "ivory": (255, 255, 240), "transparent": None,
}


# ---------------------------------------------------------------------------
# CSS 유틸
# ---------------------------------------------------------------------------
def parse_style(style: str | None) -> dict[str, str]:
    decls: dict[str, str] = {}
    if not style:
        return decls
    for part in style.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        if not k:
            continue
        v = v.replace("!important", "").strip().lower()
        decls[k] = v
    return decls


def _length(value: str) -> tuple[float, str] | None:
    m = _NUM_RE.search(value or "")
    if not m:
        return None
    try:
        return float(m.group(1)), (m.group(2) or "px")
    except ValueError:
        return None


def _is_zero_size(value: str | None) -> bool:
    if value is None:
        return False
    lv = _length(value)
    if lv is None:
        return False
    num, unit = lv
    if unit in ("px", "pt"):
        return num <= 1.0
    return num <= 0.0


def _is_offscreen(value: str | None) -> bool:
    if not value:
        return False
    lv = _length(value)
    if lv is None:
        return False
    num, unit = lv
    if unit in ("px", "pt"):
        return num <= -500 or num >= 5000
    if unit in ("em", "rem"):
        return num <= -30 or num >= 300
    if unit in ("%", "vw", "vh"):
        return num <= -100 or num >= 300
    return False


def parse_color(value: str | None) -> tuple[int, int, int] | None:
    if not value:
        return None
    v = value.strip().lower()
    if v in NAMED_COLORS:
        return NAMED_COLORS[v]
    m = re.search(r"#([0-9a-f]{3,8})\b", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            return tuple(int(c * 2, 16) for c in h[:3])  # type: ignore[return-value]
        if len(h) in (6, 8):
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    m = re.search(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?", v)
    if m:
        if m.group(4) is not None and float(m.group(4)) == 0:
            return None
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _color_close(a: tuple[int, int, int] | None, b: tuple[int, int, int] | None, tol: int = 12) -> bool:
    if a is None or b is None:
        return False
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _bg_from_decls(decls: dict[str, str]) -> tuple[int, int, int] | None:
    for key in ("background-color", "background"):
        c = parse_color(decls.get(key))
        if c is not None:
            return c
    return None


def hiding_technique(decls: dict[str, str]) -> str | None:
    """CSS 선언으로 요소가 확실히 안 보이면 기법 이름을 반환."""
    if not decls:
        return None
    if decls.get("display", "").startswith("none"):
        return "display:none"
    vis = decls.get("visibility", "")
    if vis.startswith(("hidden", "collapse")):
        return "visibility:hidden"
    op = decls.get("opacity")
    if op is not None:
        try:
            if float(op.rstrip("%")) <= (5 if op.endswith("%") else 0.05):
                return "opacity:0"
        except ValueError:
            pass
    fs = decls.get("font-size")
    if fs is not None:
        lv = _length(fs)
        if lv is not None:
            num, unit = lv
            if (unit in ("px", "pt") and num <= 2) or (unit in ("em", "rem", "%") and num <= (0.1 if unit != "%" else 10)):
                return "font-size:0"
    overflow = " ".join(decls.get(k, "") for k in ("overflow", "overflow-x", "overflow-y"))
    clipped = "hidden" in overflow or "clip" in overflow
    if clipped and (_is_zero_size(decls.get("height")) or _is_zero_size(decls.get("max-height"))):
        return "height:0"
    if clipped and (_is_zero_size(decls.get("width")) or _is_zero_size(decls.get("max-width"))):
        return "width:0"
    pos = decls.get("position", "")
    if pos.startswith(("absolute", "fixed", "relative")):
        for side in ("left", "top", "right", "bottom"):
            if _is_offscreen(decls.get(side)):
                return "offscreen"
    if _is_offscreen(decls.get("text-indent")):
        return "text-indent"
    if _is_offscreen(decls.get("margin-left")) or _is_offscreen(decls.get("margin-top")):
        return "margin-offscreen"
    clip = decls.get("clip", "")
    if clip.startswith("rect") and pos.startswith(("absolute", "fixed")):
        nums = re.findall(r"-?\d+", clip)
        if nums and all(abs(int(n)) <= 1 for n in nums):
            return "clip"
    cp = decls.get("clip-path", "")
    if re.search(r"inset\(\s*(50|100)%|circle\(\s*0|polygon\(\s*0\s+0\s*,\s*0\s+0", cp):
        return "clip-path"
    tf = decls.get("transform", "")
    if re.search(r"scale\(\s*0(\.0+)?\s*[,)]", tf) or re.search(r"translate[xy]?\(\s*-\d{4,}", tf):
        return "transform"
    color = parse_color(decls.get("color"))
    bg = _bg_from_decls(decls)
    if color is not None and bg is not None and _color_close(color, bg):
        return "same-color"
    return None


def extract_css_rules(css: str) -> list[tuple[str, dict[str, str]]]:
    """최상위 CSS 규칙만 추출 (@media 등 at-rule 블록은 반응형/인쇄용이므로 제외)."""
    css = re.sub(r"/\*.*?\*/", " ", css, flags=re.DOTALL)
    rules: list[tuple[str, dict[str, str]]] = []
    i, n = 0, len(css)
    while i < n:
        brace = css.find("{", i)
        if brace == -1:
            break
        selector = css[i:brace].strip()
        # 블록 끝 찾기
        depth, j = 1, brace + 1
        while j < n and depth:
            ch = css[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            j += 1
        body = css[brace + 1 : j - 1]
        i = j
        if selector.startswith("@") or "{" in body:
            continue
        # 세미콜론으로 끝난 at-rule (@import ...;) 이 selector 앞에 붙은 경우 정리
        if ";" in selector:
            selector = selector.rsplit(";", 1)[-1].strip()
        decls = {k: v for k, v in parse_style(body).items() if k in RELEVANT_PROPS}
        if selector and decls:
            rules.append((selector, decls))
    return rules


def _rule_is_interesting(decls: dict[str, str]) -> bool:
    if hiding_technique(decls):
        return True
    color = parse_color(decls.get("color"))
    if color is not None and (color == (255, 255, 255) or _color_close(color, _bg_from_decls(decls))):
        return True
    return False


# ---------------------------------------------------------------------------
# 파서
# ---------------------------------------------------------------------------
@dataclass
class _State:
    hidden: str | None = None          # 숨김 기법
    hidden_root: Any = None            # 숨김이 시작된 요소
    bg: tuple[int, int, int] | None = None
    bg_explicit: bool = False
    color: tuple[int, int, int] | None = None
    link: tuple[str, bool] | None = None   # (href, external)
    in_head: bool = False


@dataclass
class _HiddenBlock:
    technique: str
    locator: str
    parts: list[str] = field(default_factory=list)


def _clean_text(s: str | None) -> str:
    if not s:
        return ""
    return re.sub(r"[ \t\r\f\v ]+", " ", s)


def _abs_url(base: str, href: str) -> str:
    href = (href or "").strip()
    if not href:
        return ""
    try:
        return urljoin(base, href)
    except ValueError:
        return href


def _int_attr(value: str | None) -> int | None:
    if not value:
        return None
    m = re.match(r"\s*(\d+)", value)
    return int(m.group(1)) if m else None


def _decode_js_string(s: str) -> str:
    if "\\" not in s:
        return s
    try:
        return re.sub(
            r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})|\\(.)",
            lambda m: chr(int(m.group(1) or m.group(2), 16)) if (m.group(1) or m.group(2)) else m.group(3),
            s,
        )
    except (ValueError, OverflowError):
        return s


class HtmlAnalyzer:
    def __init__(self, config: Any = None, css_fetcher: Any = None) -> None:
        self.config = config
        self.css_fetcher = css_fetcher

    def _cfg(self, key: str, default: Any) -> Any:
        return self.config.get(key, default) if self.config is not None else default

    def parse(self, html: str, url: str, target: Target, page: PageContent | None = None) -> PageContent:
        page = page or PageContent(target=target, url=url)
        max_chars = int(self._cfg("html.max_html_chars", 3_000_000))
        if len(html) > max_chars:
            html = html[:max_chars]
            page.extra["html_truncated"] = True
        page.html = html
        html = XML_DECL_RE.sub("", html, count=1)
        if not html.strip():
            page.load_error = page.load_error or "빈 문서"
            return page
        try:
            doc = lxml.html.document_fromstring(html)
        except (etree.ParserError, ValueError) as exc:
            try:
                doc = lxml.html.fromstring(html.encode("utf-8", "replace"))
            except Exception:
                page.load_error = f"HTML 파싱 실패: {exc}"
                return page

        base = url
        for b in doc.iter("base"):
            if b.get("href"):
                base = _abs_url(url, b.get("href"))
                break
        page.host = page.host or host_of(url)
        # 로컬 파일은 canonical/og:url 로 원래 사이트 추정
        if not page.host:
            for el in doc.xpath('//link[@rel="canonical"]/@href | //meta[@property="og:url"]/@content'):
                h = host_of(str(el))
                if h:
                    page.host = h
                    page.extra["origin_host_from_meta"] = h
                    break
        site = registrable_domain(page.host)
        tree = doc.getroottree()

        # <style> 규칙 → 요소별 선언
        rule_decls: dict[Any, dict[str, str]] = {}
        css_texts = [s.text or "" for s in doc.iter("style")]
        if self._cfg("html.fetch_external_css", False) and self.css_fetcher is not None:
            css_texts.extend(self._external_css(doc, base, site))
        if self._cfg("html.analyze_style_rules", True) and _CSS_TRANSLATOR is not None:
            self._apply_css_rules(doc, css_texts, rule_decls)

        visible_parts: list[str] = []
        hidden_blocks: dict[int, _HiddenBlock] = {}
        soft_hidden: list[dict[str, str]] = []
        attr_texts: list[str] = []

        body_bg = None
        body = doc.find("body")
        if body is not None:
            body_bg = parse_color(body.get("bgcolor")) or _bg_from_decls(
                {**rule_decls.get(body, {}), **parse_style(body.get("style"))}
            )

        root_state = _State(bg=body_bg or (255, 255, 255), bg_explicit=body_bg is not None)
        stack: list[tuple[str, Any, _State]] = [("enter", doc, root_state)]

        def emit(text: str | None, st: _State) -> None:
            t = _clean_text(text)
            if not t.strip():
                return
            if st.hidden is not None:
                key = id(st.hidden_root)
                block = hidden_blocks.get(key)
                if block is None:
                    locator = ""
                    try:
                        locator = tree.getpath(st.hidden_root)
                    except (ValueError, TypeError):
                        pass
                    block = _HiddenBlock(technique=st.hidden, locator=locator)
                    hidden_blocks[key] = block
                block.parts.append(t)
            elif not st.in_head:
                visible_parts.append(t)

        while stack:
            action, el, st = stack.pop()
            if action == "tail":
                emit(el.tail, st)
                continue
            if action == "newline":
                if st.hidden is None and not st.in_head:
                    visible_parts.append("\n")
                continue
            tag = el.tag
            # 주석
            if tag is etree.Comment:
                text = (el.text or "").strip()
                if len(text) >= 4 and not text.lower().startswith(("[if", "<![endif")):
                    page.add_segment(text[:5000], SegmentSource.COMMENT, locator="comment", technique="html-comment")
                    for u in URL_IN_TEXT_RE.findall(text)[:50]:
                        h = host_of(u)
                        page.links.append(
                            LinkInfo(href=u, text="", host=h, is_external=registrable_domain(h) != site,
                                     hidden=True, technique="html-comment", locator="comment")
                        )
                stack.append(("tail", el, st))
                continue
            if not isinstance(tag, str):  # 처리 지시문 등
                stack.append(("tail", el, st))
                continue
            tag = tag.lower()
            attrs = el.attrib
            new = _State(
                hidden=st.hidden, hidden_root=st.hidden_root, bg=st.bg, bg_explicit=st.bg_explicit,
                color=st.color, link=st.link, in_head=st.in_head or tag == "head",
            )
            decls = dict(rule_decls.get(el, {}))
            if "style" in attrs:
                decls.update(parse_style(attrs.get("style")))
            # 색상 상속
            bg = _bg_from_decls(decls) or parse_color(attrs.get("bgcolor"))
            if bg is not None:
                new.bg, new.bg_explicit = bg, True
            if "background-image" in decls or "url(" in decls.get("background", ""):
                new.bg_explicit = True
                new.bg = None  # 배경 이미지가 있으면 글자색 비교 불가
            color = parse_color(decls.get("color")) or (parse_color(attrs.get("color")) if tag == "font" else None)
            if color is not None:
                new.color = color

            technique = None
            if new.hidden is None:
                technique = hiding_technique(decls)
                if technique is None:
                    if "hidden" in attrs and tag not in ("input",):
                        technique = "hidden-attr"
                    elif tag == "noscript":
                        technique = "noscript"
                    elif tag == "template":
                        technique = "template"
                    elif tag in ("marquee", "div", "span", "p") and (
                        _int_attr(attrs.get("width")) in (0, 1) or _int_attr(attrs.get("height")) in (0, 1)
                    ):
                        technique = "size-attr"
                    elif (
                        new.color is not None
                        and new.bg is not None
                        and _color_close(new.color, new.bg)
                        and (color is not None or bg is not None)
                        and new.bg_explicit
                    ):
                        technique = "same-color"
                if technique is None and color is not None and not new.bg_explicit and color == (255, 255, 255):
                    # 배경색 지정 없이 흰 글자 → 외부 CSS 배경이 있을 수 있어 '약한 숨김'으로 기록
                    soft_hidden.append({"locator": _safe_path(tree, el), "technique": "white-text"})
                if technique:
                    new.hidden = technique
                    new.hidden_root = el

            # --- 요소별 수집 ---
            if tag == "title" and not page.title:
                page.title = _clean_text(el.text_content()).strip()[:500]
                page.add_segment(page.title, SegmentSource.TITLE, locator="title")
            elif tag == "meta":
                self._handle_meta(el, page, base)
            elif tag in ("a", "area"):
                self._handle_link(el, page, base, site, new, tree)
                href = page.links[-1].href if page.links and page.links[-1].locator == _safe_path(tree, el) else None
                if href:
                    new.link = (href, page.links[-1].is_external)
            elif tag in ("img", "input", "source") or "background-image" in decls or "url(" in decls.get("background", ""):
                self._handle_image(el, tag, decls, page, base, site, new, tree)
            if tag in ("iframe", "frame", "embed", "object"):
                self._handle_frame(el, tag, decls, page, base, site, new, tree)
            if tag == "script":
                self._handle_script(el, page, base, tree)
                stack.append(("tail", el, st))
                continue
            if tag in ("style", "svg", "math"):
                stack.append(("tail", el, st))
                continue
            if tag == "input" and (attrs.get("type") or "").lower() == "hidden":
                val = (attrs.get("value") or "").strip()
                if len(val) >= 6 and not re.fullmatch(r"[\w\-=+/.:]+", val):
                    page.add_segment(val[:2000], SegmentSource.HIDDEN, locator=_safe_path(tree, el), technique="input-hidden")
            # 속성 텍스트 (alt, title)
            if not new.in_head:
                for a in ("alt", "title", "placeholder", "aria-label"):
                    v = (attrs.get(a) or "").strip()
                    if len(v) >= 2:
                        attr_texts.append(v)
            # onclick 등에 숨은 이동 주소
            for a in ("onclick", "onmouseover", "onload"):
                v = attrs.get(a)
                if v:
                    for u in JS_URL_ATTR_RE.findall(v):
                        full = _abs_url(base, u)
                        h = host_of(full)
                        if h:
                            page.links.append(
                                LinkInfo(href=full, text=_clean_text(el.text_content())[:200].strip(), host=h,
                                         is_external=registrable_domain(h) != site, hidden=new.hidden is not None,
                                         technique=f"{a}" + (f"+{new.hidden}" if new.hidden else ""),
                                         locator=_safe_path(tree, el))
                            )

            # 처리 순서: [줄바꿈] el.text → 자식들 → [줄바꿈] → el.tail  (스택이므로 역순으로 push)
            stack.append(("tail", el, st))
            if tag in SKIP_TEXT_TAGS and tag != "head":
                continue
            block = tag in BLOCK_TAGS
            if block and new.hidden is None and not new.in_head:
                visible_parts.append("\n")
            emit(el.text, new)
            if block:
                stack.append(("newline", el, new))
            for child in reversed(list(el)):
                stack.append(("enter", child, new))

        visible = "".join(visible_parts)
        visible = re.sub(r"[ \t]*\n[\s]*", "\n", visible).strip()
        if visible:
            page.add_segment(visible[:300000], SegmentSource.VISIBLE, locator="body")
        for block in hidden_blocks.values():
            text = re.sub(r"\s+", " ", " ".join(block.parts)).strip()
            if text:
                page.add_segment(text[:20000], SegmentSource.HIDDEN, locator=block.locator, technique=block.technique)
        if attr_texts:
            uniq = list(dict.fromkeys(attr_texts))
            page.add_segment("\n".join(uniq)[:20000], SegmentSource.ATTRIBUTE, locator="attributes")
        if soft_hidden:
            page.extra["soft_hidden"] = soft_hidden[:200]
        page.extra["hidden_block_count"] = len(hidden_blocks)
        return page

    # ------------------------------------------------------------------
    def _apply_css_rules(self, doc: Any, css_texts: list[str], rule_decls: dict[Any, dict[str, str]]) -> None:
        count = 0
        for css in css_texts:
            for selector_group, decls in extract_css_rules(css):
                if not _rule_is_interesting(decls):
                    continue
                for selector in selector_group.split(","):
                    selector = selector.strip()
                    if not selector or ":" in selector.replace("::", ":").split(" ")[-1] and re.search(
                        r":(hover|focus|active|visited|before|after|checked|target|focus-within)", selector
                    ):
                        continue
                    count += 1
                    if count > 3000:
                        return
                    try:
                        xpath = _CSS_TRANSLATOR.css_to_xpath(selector)
                        for el in doc.xpath(xpath):
                            rule_decls.setdefault(el, {}).update(decls)
                    except (SelectorError, etree.XPathError, ValueError, TypeError, NotImplementedError):
                        continue
                    except Exception:  # pragma: no cover - 방어적
                        continue

    def _external_css(self, doc: Any, base: str, site: str) -> list[str]:
        texts: list[str] = []
        limit = int(self._cfg("html.max_external_css", 3))
        for link in doc.xpath('//link[contains(translate(@rel,"STYLESHET","stylesheet"),"stylesheet")]/@href'):
            if len(texts) >= limit:
                break
            full = _abs_url(base, str(link))
            if registrable_domain(host_of(full)) != site:
                continue
            try:
                res = self.css_fetcher.get(full, max_bytes=500_000)
                if res.ok:
                    texts.append(res.text)
            except Exception:
                continue
        return texts

    def _handle_meta(self, el: Any, page: PageContent, base: str) -> None:
        name = (el.get("name") or el.get("property") or "").lower()
        content = (el.get("content") or "").strip()
        equiv = (el.get("http-equiv") or "").lower()
        if equiv == "refresh" and content:
            m = re.search(r"url\s*=\s*['\"]?([^'\";]+)", content, re.IGNORECASE)
            if m:
                page.meta_refresh = _abs_url(base, m.group(1).strip())
                d = re.match(r"\s*(\d+)", content)
                page.extra["meta_refresh_delay"] = int(d.group(1)) if d else 0
        if name in ("description", "keywords", "og:title", "og:description", "twitter:title", "twitter:description", "subject", "classification") and content:
            page.add_segment(content[:5000], SegmentSource.META, locator=f"meta[{name}]")

    def _handle_link(self, el: Any, page: PageContent, base: str, site: str, st: _State, tree: Any) -> None:
        href = (el.get("href") or "").strip()
        if not href or href.startswith("#") or href.lower().startswith(("javascript:", "mailto:", "tel:", "sms:", "data:")):
            m = JS_URL_ATTR_RE.search(href) if href.lower().startswith("javascript:") else None
            if not m:
                return
            href = m.group(1)
        full = _abs_url(base, href)
        h = host_of(full)
        external = bool(h) and registrable_domain(h) != site
        text = _clean_text(el.text_content()).strip()[:300]
        if not text:
            img = el.find(".//img")
            if img is not None:
                text = (img.get("alt") or img.get("title") or "").strip()[:300]
        page.links.append(
            LinkInfo(
                href=full, text=text, host=h, is_external=external, hidden=st.hidden is not None,
                technique=st.hidden or "", locator=_safe_path(tree, el), rel=(el.get("rel") or ""),
            )
        )

    def _handle_image(self, el: Any, tag: str, decls: dict[str, str], page: PageContent, base: str,
                      site: str, st: _State, tree: Any) -> None:
        srcs: list[tuple[str, bool]] = []
        if tag == "img":
            for a in ("src", "data-src", "data-original", "data-lazy-src", "data-url"):
                v = (el.get(a) or "").strip()
                if v and not v.startswith("data:image/gif;base64,R0lGOD"):  # 1px 자리표시자 제외
                    srcs.append((v, False))
                    break
            srcset = el.get("srcset") or el.get("data-srcset")
            if srcset and not srcs:
                srcs.append((srcset.split(",")[-1].strip().split(" ")[0], False))
        elif tag == "input" and (el.get("type") or "").lower() == "image" and el.get("src"):
            srcs.append((el.get("src"), False))
        elif tag == "source" and el.get("srcset"):
            srcs.append((el.get("srcset").split(",")[-1].strip().split(" ")[0], False))
        for prop in ("background-image", "background"):
            m = CSS_URL_RE.search(decls.get(prop, ""))
            if m:
                srcs.append((m.group(1), True))
        if not srcs:
            return
        link_href, link_ext = (st.link if st.link else (None, False))
        width = _int_attr(el.get("width")) or _px(decls.get("width"))
        height = _int_attr(el.get("height")) or _px(decls.get("height"))
        for src, from_css in srcs:
            src = src.strip()
            if src.startswith("data:"):
                full = src
            else:
                full = _abs_url(base, src)
            page.images.append(
                ImageInfo(
                    src=full, alt=(el.get("alt") or "").strip(), title=(el.get("title") or "").strip(),
                    width=width, height=height, link_href=link_href, link_external=bool(link_ext),
                    hidden=st.hidden is not None, technique=st.hidden or "", locator=_safe_path(tree, el),
                    from_css=from_css, data=_decode_data_uri(full) if full.startswith("data:") else None,
                )
            )

    def _handle_frame(self, el: Any, tag: str, decls: dict[str, str], page: PageContent, base: str,
                      site: str, st: _State, tree: Any) -> None:
        src = (el.get("src") or el.get("data") or "").strip()
        if not src:
            return
        full = _abs_url(base, src)
        h = host_of(full)
        w, hgt = el.get("width") or decls.get("width", ""), el.get("height") or decls.get("height", "")
        tiny = _int_attr(str(w)) in (0, 1) or _int_attr(str(hgt)) in (0, 1)
        page.frames.append(
            FrameInfo(
                src=full, width=str(w), height=str(hgt), hidden=st.hidden is not None or tiny,
                technique=st.hidden or ("size-0" if tiny else ""),
                is_external=bool(h) and registrable_domain(h) != registrable_domain(page.host),
                locator=_safe_path(tree, el),
            )
        )

    def _handle_script(self, el: Any, page: PageContent, base: str, tree: Any) -> None:
        src = el.get("src")
        content = el.text or ""
        stype = (el.get("type") or "").lower()
        if stype in ("application/ld+json", "application/json", "text/template", "text/x-template"):
            return
        page.scripts.append(
            ScriptInfo(src=_abs_url(base, src) if src else None, content=content[:200000], locator=_safe_path(tree, el))
        )
        if content and len(content) < 500000:
            strings = []
            for m in JS_STRING_RE.finditer(content):
                s = _decode_js_string(m.group(2))
                if HANGUL_RE.search(s) or "http" in s:
                    strings.append(s)
                if len(strings) >= 300:
                    break
            if strings:
                page.add_segment("\n".join(strings)[:20000], SegmentSource.SCRIPT, locator=_safe_path(tree, el))


def _px(value: str | None) -> int | None:
    lv = _length(value or "")
    if lv and lv[1] == "px":
        return int(lv[0])
    return None


def _safe_path(tree: Any, el: Any) -> str:
    try:
        return tree.getpath(el)
    except (ValueError, TypeError):
        return ""


def _decode_data_uri(uri: str) -> bytes | None:
    try:
        header, data = uri.split(",", 1)
    except ValueError:
        return None
    if ";base64" in header:
        try:
            return base64.b64decode(data, validate=False)
        except (ValueError, base64.binascii.Error):
            return None
    return unquote(data).encode("latin-1", "ignore")


def parse_html(html: str, url: str, target: Target, config: Any = None, css_fetcher: Any = None,
               page: PageContent | None = None) -> PageContent:
    return HtmlAnalyzer(config, css_fetcher).parse(html, url, target, page)


def same_host_links(page: PageContent) -> list[str]:
    """크롤링용: 같은 사이트의 보이는 링크 목록."""
    site = registrable_domain(page.host)
    out = []
    for link in page.links:
        if link.hidden or link.is_external:
            continue
        h = host_of(link.href)
        if h and registrable_domain(h) == site and urlsplit(link.href).scheme in ("http", "https"):
            out.append(link.href.split("#", 1)[0])
    return list(dict.fromkeys(out))
