"""정적 분석 엔진 (브라우저를 쓸 수 없을 때의 대체 경로).

HTTP 로 HTML·CSS·iframe 문서를 받아 lxml 로 분석합니다. 자바스크립트는 실행하지 않으므로
스크립트로 불러오는 댓글 등은 보지 못하지만, 브라우저 엔진과 같은 요소 정보(FrameSnapshot)를
만들어 같은 탐지기를 그대로 사용합니다.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import time
from typing import Any
from urllib.parse import urljoin

import lxml.html
from lxml import etree

from . import challenge
from .css import (MIN_LOGICAL_PX, StyleSheets, cascade, compile_selector, contrast, font_size_absolute, font_size_px,
                  gradient_colors, length_px, over, parse_color, solid_gradient)
from .model import ElementRec, FrameSnapshot, HideInfo, PageSnapshot
from .urls import strip_fragment

log = logging.getLogger("nuriguard.site.static")

# svg 는 들어가서 <text> 를 분석하고, 그려지지 않는 SVG 요소(제목·설명·정의·기호·그라데이션 등)만 건너뜀
# (canvas·video·audio 안의 대체 내용은 분석해서 '그려지지 않음'으로 판정)
SKIP = {"script", "style", "noscript", "template", "head", "math", "object", "embed",
        "iframe", "frame", "frameset", "source", "track", "param",
        "title", "desc", "metadata", "defs", "symbol", "clippath", "mask", "pattern", "marker",
        "lineargradient", "radialgradient", "filter"}
SVG_TEXT = {"text", "tspan", "textpath"}
FALLBACK_HOSTS = {"canvas", "video", "audio"}
_POPUP_RE = re.compile(r"""window\.open\(\s*['"]([^'"\s]{1,500})['"]""")
TINY_PX = 3.0   # 이보다 작은 글자는 읽을 수 없음
SVG_SHAPES = {"rect", "circle", "ellipse", "path", "polygon", "polyline", "image", "use", "foreignobject"}
INLINE = {"a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "dfn", "em", "font", "i", "kbd", "mark",
          "q", "rp", "rt", "ruby", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var",
          "wbr", "label", "img", "del", "ins", "big", "tt", "strike", "nobr"}
SUSP_RE = re.compile(
    "[\u00c0-\u024f\u1e00-\u1eff\u13a0-\u13ff\uab70-\uabbf\ua4d0-\ua4ff̀-ͯͰ-ϿЀ-ԯᄀ-ᇿᴀ-ᶿ -‏ -  -⁯"
    "⁰-₟℀-↏①-⓿　㄰-㆏㈀-㋿ꥠ-꥿ힰ-퟿"
    "︀-️﻿＀-￯­\U0001d400-\U0001d7ff\U0001f100-\U0001f1ff]|[a-z][0-9]+[a-z]", re.I)
_WS = re.compile(r"[ \t\n\r\f]+")
_STABLE_BAD_ID = re.compile(r"[:\s]|^[0-9a-f]{8}-[0-9a-f]{4}-|^(ember|yui_|ext-gen|react-|radix-|headlessui-)|[0-9a-f]{12,}", re.I)


_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def clean(s: str) -> str:
    return _WS.sub(" ", s or "").strip()


def css_escape(ident: str) -> str:
    out = []
    for n, ch in enumerate(ident):
        if ch.isalnum() and ord(ch) < 128 or ch in "-_" or ord(ch) >= 128:
            if n == 0 and ch.isdigit():
                out.append("\\3%s " % ch)
            elif n == 1 and ch.isdigit() and ident[0] == "-":
                out.append("\\3%s " % ch)
            else:
                out.append(ch)
        else:
            out.append("\\" + ch)
    return "".join(out)


def _transform_collapsed(tr: str) -> bool:
    """transform 값이 가로나 세로를 0 으로 납작하게 만드는지 (scale(0)·scaleX(0)·scale(1,0)·matrix·rotateX/Y(90deg))."""
    low = tr.lower()
    for name, args in re.findall(r"(scale(?:x|y|3d)?|matrix(?:3d)?|rotate(?:x|y))\(([^)]*)\)", low):
        try:
            nums = [float(x) for x in re.findall(r"-?[\d.]+(?:e-?\d+)?", args)]
        except ValueError:
            continue
        if not nums:
            continue
        if name in ("scalex", "scaley") and abs(nums[0]) < 0.02:
            return True
        if name in ("scale", "scale3d") and (abs(nums[0]) < 0.02 or abs(nums[1] if len(nums) > 1 else nums[0]) < 0.02):
            return True
        if name == "matrix" and len(nums) >= 4 and (math.hypot(nums[0], nums[1]) < 0.02 or math.hypot(nums[2], nums[3]) < 0.02):
            return True
        if name == "matrix3d" and len(nums) >= 6 and (math.hypot(nums[0], nums[1]) < 0.02 or math.hypot(nums[4], nums[5]) < 0.02):
            return True
        if name in ("rotatex", "rotatey"):
            deg = nums[0] * (180 / math.pi if "rad" in args else 1)
            if abs((abs(deg) % 180) - 90) < 1:
                return True
    return False


def _translate_far(tr: str, font_px: float) -> bool:
    """transform 의 translate 가 왼쪽·위로 500px 이상 (vw·em 등 단위 포함, 요소 크기 기준 % 는 제외)."""
    for fn, args in re.findall(r"(translate(?:x|y|3d)?)\(([^)]*)\)", tr, re.I):
        parts = [x.strip() for x in args.split(",")]
        fn = fn.lower()
        xs = parts[:1] if fn in ("translate", "translatex", "translate3d") else []
        ys = parts[1:2] if fn in ("translate", "translate3d") else (parts[:1] if fn == "translatey" else [])
        for v in xs + ys:
            px = None if v.endswith("%") else length_px(v, font_px)
            if px is not None and px <= -500:
                return True
    return False


def _clip_path_empty(cp: str) -> bool:
    """clip-path 가 그리는 영역을 0 으로 만드는지 (inset(50%), circle(0), ellipse(0 0), 점이 한 곳인 polygon)."""
    cp = cp.lower()
    if re.search(r"inset\(\s*(50|100)%|circle\(\s*0(?:px|%)?\s*(?:at|\))|ellipse\(\s*0(?:px|%)?\s+[\d.]+|ellipse\(\s*[\d.]+(?:px|%)?\s+0(?:px|%)?\s*(?:at|\))", cp):
        return True
    m = re.search(r"polygon\(([^)]*)\)", cp)
    if m:
        pts = []
        for pair in m.group(1).split(","):
            xy = pair.split()
            if len(xy) != 2:
                return False
            vals = [length_px(v, 16.0, 16.0, 100.0) for v in xy]   # % 는 0~100 으로
            if any(v is None for v in vals):
                return False
            pts.append(vals)
        if len(pts) < 3:
            return True
        area = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
        return abs(area) < 1e-6
    return False


class _Doc:
    """문서 1개의 요소 목록·계산 스타일·선택자."""

    def __init__(self, root: Any, styles: dict[Any, dict[str, str]]) -> None:
        self.root = root
        self.styles = styles
        self.elems: list[Any] = [el for el in root.iter() if isinstance(el.tag, str)]
        self.index = {el: i for i, el in enumerate(self.elems)}
        self.body = root.find(".//body")
        self._computed: dict[Any, dict[str, Any]] = {}
        self._sel: dict[Any, str] = {}
        self._step: dict[Any, str] = {}

    # 계산값 ---------------------------------------------------------------
    def computed(self, el: Any) -> dict[str, Any]:
        c = self._computed.get(el)
        if c is not None:
            return c
        parent = el.getparent()
        pc = self.computed(parent) if parent is not None and isinstance(parent.tag, str) else {
            "color": (0, 0, 0, 1.0), "visibility": "visible", "font-size": 16.0, "text-indent": 0.0,
            "fill": None, "shadow": "none", "letter-spacing": 0.0, "stroke": 0.0, "font-abs": False}
        s = self.styles.get(el, {})
        c = {}
        col = s.get("color")
        c["color"] = parse_color(col) if col and col not in ("inherit", "currentcolor") else pc["color"]
        if c["color"] is None:
            c["color"] = pc["color"]
        vis = s.get("visibility", "inherit")
        c["visibility"] = pc["visibility"] if vis in ("inherit", "", "unset") else vis
        fs = s.get("font-size")
        if fs and fs not in ("inherit", "unset"):
            c["font-size"] = font_size_px(fs, pc["font-size"])
            c["font-abs"] = font_size_absolute(fs, pc["font-abs"])
            # 브라우저 최소 글자 크기: 상대 크기로 줄인 글자는 6px 까지만 작아짐 (0 은 그대로)
            if 0 < c["font-size"] < MIN_LOGICAL_PX and not c["font-abs"]:
                c["font-size"] = MIN_LOGICAL_PX
        else:
            c["font-size"], c["font-abs"] = pc["font-size"], pc["font-abs"]
        ti = s.get("text-indent")
        c["text-indent"] = (length_px(ti, c["font-size"]) or 0.0) if ti and ti not in ("inherit",) else pc["text-indent"]
        fill = s.get("-webkit-text-fill-color")
        c["fill"] = parse_color(fill) if fill else pc["fill"]
        c["shadow"] = s.get("text-shadow", pc["shadow"])
        ls = s.get("letter-spacing")
        c["letter-spacing"] = pc["letter-spacing"] if not ls or ls in ("inherit", "unset") else (
            0.0 if ls == "normal" else (length_px(ls, c["font-size"]) or 0.0))
        sw = s.get("-webkit-text-stroke-width")
        c["stroke"] = pc["stroke"] if not sw or sw in ("inherit", "unset") else (
            {"thin": 1.0, "medium": 3.0, "thick": 5.0}.get(sw) or length_px(sw, c["font-size"]) or 0.0)
        self._computed[el] = c
        return c

    def style(self, el: Any, prop: str, default: str = "") -> str:
        return self.styles.get(el, {}).get(prop, default)

    # 선택자 ---------------------------------------------------------------
    def _uniq(self, sel: str, el: Any) -> bool:
        xp = compile_selector(sel)
        if xp is None:
            return False
        try:
            r = xp(self.root)
        except Exception:
            return False
        return len(r) == 1 and r[0] is el

    def _stable_id(self, el: Any) -> str | None:
        i = el.get("id")
        if not i or len(i) > 80 or _STABLE_BAD_ID.search(i):
            return None
        return i if self._uniq(f"#{css_escape(i)}", el) else None

    def step(self, el: Any) -> str:
        s = self._step.get(el)
        if s is not None:
            return s
        tag = el.tag.lower()
        classes = [c for c in (el.get("class") or "").split() if c]
        s = tag + "".join("." + css_escape(c) for c in classes)
        parent = el.getparent()
        if parent is not None:
            same = [x for x in parent if isinstance(x.tag, str) and x.tag.lower() == tag]
            pos = same.index(el) + 1
            if not classes:
                s += f":nth-of-type({pos})"
            else:
                sig = set(classes)
                if len([x for x in same if sig <= set((x.get("class") or "").split())]) > 1:
                    s += f":nth-of-type({pos})"
        self._step[el] = s
        return s

    def selector(self, el: Any) -> str:
        if el in self._sel:
            return self._sel[el]
        result = ""
        chain: list[dict[str, Any]] = []
        pending = False
        cur = el
        depth = 0
        while cur is not None and isinstance(cur.tag, str) and depth < 60:
            tag = cur.tag.lower()
            if tag == "html":
                break
            if tag == "body":
                s = "body" + (" " if pending else " > ") + _join(chain)
                if self._uniq(s, el):
                    result = s
                break
            if depth > 0 and tag in ("tbody", "thead", "tfoot") and not cur.get("id") and not cur.get("class"):
                pending = True
                cur = cur.getparent()
                depth += 1
                continue
            sid = self._stable_id(cur)
            st = f"{tag}#{css_escape(sid)}" if sid else self.step(cur)
            chain.insert(0, {"s": st, "desc": pending})
            pending = False
            sel = _join(chain)
            if self._uniq(sel, el):
                if len(chain) == 1 and not sid:
                    par = cur.getparent()
                    if par is not None and par.tag.lower() not in ("body", "html", "tbody", "thead", "tfoot") and (par.get("class") or self._stable_id(par)):
                        psid = self._stable_id(par)
                        ps = f"{par.tag.lower()}#{css_escape(psid)}" if psid else self.step(par)
                        if self._uniq(ps + " > " + sel, el):
                            result = ps + " > " + sel
                            break
                result = sel
                break
            cur = cur.getparent()
            depth += 1
        if not result:
            parts = []
            cur = el
            while cur is not None and isinstance(cur.tag, str) and cur.tag.lower() not in ("html",):
                if cur.tag.lower() == "body":
                    parts.insert(0, "body")
                    break
                par = cur.getparent()
                pos = [x for x in par if isinstance(x.tag, str) and x.tag.lower() == cur.tag.lower()].index(cur) + 1 if par is not None else 1
                parts.insert(0, f"{cur.tag.lower()}:nth-of-type({pos})")
                cur = par
            result = " > ".join(parts)
        self._sel[el] = result
        return result


def _join(chain: list[dict[str, Any]]) -> str:
    out = ""
    for i, c in enumerate(chain):
        if i:
            out += " " if chain[i - 1]["desc"] else " > "
        out += c["s"]
    return out


class StaticAnalyzer:
    """HTML 문자열 → FrameSnapshot (은닉 판정 포함)."""

    def __init__(self, config: Any, fetch_text: Any = None) -> None:
        self.config = config
        self.fetch_text = fetch_text
        self.contrast_max = float(config.get("audit.contrast_threshold", 1.15))
        self.low_max = float(config.get("audit.low_contrast_threshold", 1.4))
        self.opacity_min = float(config.get("audit.opacity_threshold", 0.1))

    def parse(self, html: str, url: str) -> Any:
        html = re.sub(r"^\s*<\?xml[^>]*\?>", "", html or "")
        try:
            return lxml.html.document_fromstring(html or "<html><body></body></html>")
        except (etree.ParserError, ValueError):
            return lxml.html.document_fromstring("<html><body></body></html>")

    def stylesheets(self, root: Any, url: str) -> StyleSheets:
        sheets = StyleSheets()
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            tag = el.tag.lower()
            if tag == "style":
                from .css import media_matches

                if media_matches(el.get("media") or ""):
                    sheets.add(el.text_content() or "", url, self.fetch_text)
            elif tag == "link" and "stylesheet" in (el.get("rel") or "").lower() and el.get("href") and self.fetch_text:
                from .css import media_matches

                if not media_matches(el.get("media") or ""):
                    continue
                href = urljoin(url, el.get("href"))
                css = self.fetch_text(href)
                if css:
                    sheets.add(css, href, self.fetch_text)
        return sheets

    def analyze(self, html: str, url: str, index: int, prefix: str, depth: int) -> tuple[FrameSnapshot, _Doc]:
        t0 = time.monotonic()
        root = self.parse(html, url)
        base_el = root.find(".//base[@href]")
        base = urljoin(url, base_el.get("href")) if base_el is not None else url
        sheets = self.stylesheets(root, base)
        styles, pseudo = cascade(root, sheets)
        doc = _Doc(root, styles)
        title_el = root.find(".//title")
        fs = FrameSnapshot(index=index, url=strip_fragment(url), prefix=prefix, depth=depth,
                           title=clean(title_el.text_content()) if title_el is not None else "")
        fs.parents = [doc.index.get(el.getparent(), -1) if el.getparent() is not None else -1 for el in doc.elems]
        fs.tags = [el.tag.lower() for el in doc.elems]
        self._elements(doc, fs)
        self._collect(doc, fs, base, pseudo)
        fs.extract_ms = int((time.monotonic() - t0) * 1000)
        fs.selector_resolver = lambda ids, _d=doc: {i: _d.selector(_d.elems[i]) for i in ids if 0 <= i < len(_d.elems)}
        return fs, doc

    # 텍스트 요소와 은닉 판정 --------------------------------------------------------
    def _skipped(self, el: Any) -> bool:
        for a in el.iterancestors():
            if isinstance(a.tag, str) and a.tag.lower() in SKIP:
                return True
        return el.tag.lower() in SKIP

    def _own_text(self, el: Any) -> str:
        parts = [el.text or ""]
        for ch in el:
            parts.append(ch.tail or "")
        return clean("".join(parts))[:1000]

    def _full_text(self, el: Any, limit: int = 3000) -> str:
        out: list[str] = []

        def walk(e: Any) -> None:
            if sum(len(x) for x in out) > limit * 1.5:
                return
            tag = e.tag.lower() if isinstance(e.tag, str) else ""
            if tag in SKIP:
                return
            block = tag not in INLINE
            if block:
                out.append(" ")
            out.append(e.text or "")
            for ch in e:
                if isinstance(ch.tag, str):
                    walk(ch)
                out.append(ch.tail or "")
            if block:
                out.append(" ")

        walk(el)
        return clean("".join(out))[:limit]

    @staticmethod
    def _svg_owner(el: Any) -> Any:
        for a in el.iterancestors():
            if isinstance(a.tag, str) and a.tag.lower() == "svg":
                return a
        return None

    @staticmethod
    def _svg_attr(doc: _Doc, el: Any, name: str) -> str:
        """SVG 표현 속성(fill 등): CSS 가 있으면 CSS, 없으면 속성값 (상속 속성은 svg 까지 올라가며 찾음)."""
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            v = doc.style(cur, name) or (cur.get(name) or "")
            if v and v not in ("inherit", "unset"):
                return v.strip()
            if cur.tag.lower() == "svg":
                break
            cur = cur.getparent()
        return ""

    def _svg_hides(self, doc: _Doc, el: Any) -> list[tuple[str, str, Any]]:
        """SVG 글자의 숨김: display/visibility/opacity 속성, fill 없음·투명·배경과 같은 색, 크기 0 SVG."""
        out: list[tuple[str, str, Any]] = []
        svg = self._svg_owner(el)
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            if (cur.get("display") or "").strip() == "none" and doc.style(cur, "display") in ("", "none"):
                out.append(("OFFSCREEN", "display:none", cur))
                return out
            if (cur.get("visibility") or "").strip() in ("hidden", "collapse") and not doc.style(cur, "visibility"):
                out.append(("TRANSPARENT", f"visibility:{cur.get('visibility')}", cur))
            try:
                if cur.get("opacity") is not None and not doc.style(cur, "opacity") and float(cur.get("opacity")) < self.opacity_min:
                    out.append(("TRANSPARENT", f"opacity:{cur.get('opacity')}", cur))
            except ValueError:
                pass
            if cur is svg:
                break
            cur = cur.getparent()
        if svg is not None:
            w, h = length_px(svg.get("width") or doc.style(svg, "width") or ""), length_px(svg.get("height") or doc.style(svg, "height") or "")
            if (w is not None and w <= 1) or (h is not None and h <= 1):
                out.append(("OFFSCREEN", f"svg size:{(w if w is not None else 0):g}x{(h if h is not None else 0):g}", svg))
        fill = self._svg_attr(doc, el, "fill") or "black"
        stroke = self._svg_attr(doc, el, "stroke")
        stroke_on = bool(stroke and stroke != "none" and (parse_color(stroke) or (0, 0, 0, 1))[3] > 0.1)
        try:
            fop = float(self._svg_attr(doc, el, "fill-opacity") or 1)
        except ValueError:
            fop = 1.0
        col = (0.0, 0.0, 0.0, 0.0) if fill == "none" else parse_color(fill)
        if col is None or stroke_on:
            return out
        col = (col[0], col[1], col[2], col[3] * fop)
        if col[3] <= 0.1:
            out.append(("TRANSPARENT", f"fill:{fill}" + (f";fill-opacity:{fop:g}" if fop < 1 else ""), el))
            return out
        # 글자보다 먼저 그린 도형이 있으면 뒤 색을 알 수 없어 비교하지 않음 (보이는 배너의 흰 글자 등)
        if svg is not None:
            for sh in svg.iter():
                if sh is el:
                    break
                if isinstance(sh.tag, str) and sh.tag.lower() in SVG_SHAPES:
                    return out
        bg, _origin = self._bg(doc, svg if svg is not None else el)
        if bg is not None and contrast(over(col, bg), bg) <= self.contrast_max:
            out.append(("TRANSPARENT", f"fill:{fill} on background:rgb{tuple(round(x) for x in bg[:3])}", el))
        return out

    def _content_visibility_origin(self, doc: _Doc, el: Any) -> Any:
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            if doc.style(cur, "content-visibility") == "hidden":
                return cur
            cur = cur.getparent()
        return None

    def _display_none_origin(self, doc: _Doc, el: Any) -> Any:
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            if doc.style(cur, "display") == "none":
                return cur
            par = cur.getparent()
            # 닫힌 details 의 summary 가 아닌 내용
            if par is not None and isinstance(par.tag, str) and par.tag.lower() == "details" and par.get("open") is None \
                    and cur.tag.lower() != "summary":
                return cur
            # canvas·video·audio 안의 대체 내용 (이 요소를 지원하는 브라우저는 그리지 않음)
            if par is not None and isinstance(par.tag, str) and par.tag.lower() in FALLBACK_HOSTS:
                return cur
            cur = par
        return None

    @staticmethod
    def _clip_text_bg(doc: _Doc, el: Any) -> bool:
        """조상(또는 자신)이 background-clip:text 로 배경(그라데이션·색)을 글자 모양으로 그리는지."""
        for cur in [el, *el.iterancestors()]:
            if not isinstance(cur.tag, str):
                break
            if "text" in (doc.style(cur, "background-clip"), doc.style(cur, "-webkit-background-clip")):
                img = doc.style(cur, "background-image")
                bc = parse_color(doc.style(cur, "background-color"))
                return bool((img and img != "none") or (bc and bc[3] > 0.1))
        return False

    def _visibility_hides(self, doc: _Doc, el: Any) -> list[tuple[str, str, Any]]:
        """visibility:hidden 을 설정(audit.visibility_hidden_as)에 따라 TRANSPARENT / OFFSCREEN / 둘 다로 분류."""
        vis = doc.computed(el)["visibility"]
        if vis not in ("hidden", "collapse"):
            return []
        vo = self._run_top(doc, el, "visibility")
        vis_as = str(self.config.get("audit.visibility_hidden_as", "TRANSPARENT") or "TRANSPARENT").upper()
        out = []
        if vis_as != "OFFSCREEN":
            out.append(("TRANSPARENT", f"visibility:{vis}", vo))
        if vis_as in ("OFFSCREEN", "BOTH"):
            out.append(("OFFSCREEN", f"visibility:{vis}", vo))
        return out

    def _run_top(self, doc: _Doc, el: Any, key: str) -> Any:
        val = doc.computed(el)[key]
        top = el
        for a in el.iterancestors():
            if not isinstance(a.tag, str) or a.tag.lower() in ("body", "html"):
                break
            if doc.computed(a)[key] == val:
                top = a
            else:
                break
        return top

    def _opacity_origin(self, doc: _Doc, el: Any) -> Any:
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            op = doc.style(cur, "opacity")
            try:
                v = float(op[:-1]) / 100 if op.endswith("%") else float(op) if op else 1.0
            except ValueError:
                v = 1.0
            flt = doc.style(cur, "filter")
            m = re.search(r"opacity\(\s*([\d.]+)(%?)\s*\)", flt or "")
            if m:
                v = min(v, float(m.group(1)) / (100 if m.group(2) else 1))
            if v < self.opacity_min:
                return cur
            cur = cur.getparent()
        return None

    @staticmethod
    def _opacity_of(doc: _Doc, cur: Any) -> float:
        op = doc.style(cur, "opacity")
        try:
            v = float(op[:-1]) / 100 if op.endswith("%") else float(op) if op else 1.0
        except ValueError:
            v = 1.0
        m = re.search(r"opacity\(\s*([\d.]+)(%?)\s*\)", doc.style(cur, "filter") or "")
        if m:
            v = min(v, float(m.group(1)) / (100 if m.group(2) else 1))
        return v

    def _stacked_opacity_origin(self, doc: _Doc, el: Any) -> tuple[Any, float] | None:
        """겹친 투명도: 조상들의 opacity 를 곱한 값이 기준 미만이 되는 첫 요소 (0.3 안의 0.3 = 0.09)."""
        chain = [a for a in [el, *el.iterancestors()] if isinstance(a.tag, str) and self._opacity_of(doc, a) < 0.999]
        if len(chain) < 2:
            return None
        p = 1.0
        for a in reversed(chain):
            p *= self._opacity_of(doc, a)
            if p < self.opacity_min:
                return a, p
        return None

    @staticmethod
    def _mask_origin(doc: _Doc, el: Any) -> Any:
        """완전히 투명한 그라데이션 마스크 (mask-image:linear-gradient(transparent,transparent))."""
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            img = doc.style(cur, "mask-image") or doc.style(cur, "-webkit-mask-image") or doc.style(cur, "mask") or doc.style(cur, "-webkit-mask")
            cols = gradient_colors(img) if img else None
            if cols and all(c[3] <= 0.05 for c in cols):
                return cur
            cur = cur.getparent()
        return None

    @staticmethod
    def _zoom_origin(doc: _Doc, el: Any, font_px: float) -> tuple[Any, str] | None:
        """zoom 을 곱한 실제 글자 크기가 1px 이하."""
        z, origin = 1.0, None
        for a in [el, *el.iterancestors()]:
            if not isinstance(a.tag, str):
                break
            v = doc.style(a, "zoom")
            if v:
                try:
                    f = float(v[:-1]) / 100 if v.endswith("%") else float(v)
                except ValueError:
                    continue
                if 0 < f < 1:
                    z *= f
                    origin = a
        if origin is not None and font_px * z <= 1:
            return origin, f"zoom:{doc.style(origin, 'zoom')}"
        return None

    @staticmethod
    def _escapes_clip(doc: _Doc, el: Any, clipper: Any) -> bool:
        """absolute·fixed 요소의 기준 상자가 잘림 상자 바깥이면 그 잘림에 걸리지 않음 (보임)."""
        def is_cb(e: Any) -> bool:
            return doc.style(e, "position") not in ("", "static") or doc.style(e, "transform") not in ("", "none")
        e = el
        while e is not None and e is not clipper and isinstance(e.tag, str):
            pos = doc.style(e, "position")
            if pos == "fixed":
                return True
            if pos == "absolute":
                cb = e.getparent()
                while cb is not None and isinstance(cb.tag, str) and not is_cb(cb):
                    cb = cb.getparent()
                inside = cb is not None and isinstance(cb.tag, str) and (cb is clipper or clipper in cb.iterancestors())
                if not inside:
                    return True
                e = cb
                continue
            e = e.getparent()
        return False

    def _offscreen_origin(self, doc: _Doc, el: Any) -> tuple[Any, str] | None:
        cur = el
        while cur is not None and isinstance(cur.tag, str) and cur.tag.lower() not in ("body", "html"):
            s = doc.styles.get(cur, {})
            pos = s.get("position", "")
            reasons = []
            fpx = doc.computed(cur)["font-size"]
            if pos in ("absolute", "fixed", "relative"):
                for k in ("left", "top", "right", "bottom"):
                    v = length_px(s.get(k, ""), fpx)
                    if v is None:
                        continue
                    # bottom 은 화면에 고정된 요소를 화면 아래로 밀었을 때(fixed) 또는 아주 멀리 밀었을 때만
                    if k == "bottom" and (pos == "relative" or not (v <= -3000 or (pos == "fixed" and v <= -500))):
                        continue
                    if v <= -500 or (k in ("left", "top") and v >= 5000):
                        reasons.append(f"{k}:{s[k]}")
            ml = length_px(s.get("margin-left", ""), fpx)
            if ml is not None and ml <= -500:
                reasons.append(f"margin-left:{s['margin-left']}")
            tr = s.get("transform", "")
            if tr and tr != "none" and _translate_far(tr, fpx):
                reasons.append(f"transform:{tr}")
            tp = s.get("translate", "")
            if tp and tp != "none" and _translate_far(f"translate({tp.replace(' ', ',')})", fpx):
                reasons.append(f"translate:{tp}")
            if reasons:
                return cur, (f"position:{pos};" if pos else "") + ";".join(reasons)
            cur = cur.getparent()
        return None

    def _clip_origin(self, doc: _Doc, el: Any) -> tuple[Any, str] | None:
        cur = el
        while cur is not None and isinstance(cur.tag, str) and cur.tag.lower() not in ("body", "html"):
            s = doc.styles.get(cur, {})
            clip = s.get("clip", "")
            if clip.startswith("rect(") and s.get("position") in ("absolute", "fixed"):
                nums = [length_px(x) for x in re.findall(r"-?[\d.]+(?:px)?", clip)]
                if len(nums) == 4 and all(n is not None for n in nums) and (nums[2] - nums[0] <= 1 or nums[1] - nums[3] <= 1):
                    return cur, f"clip:{clip}"
            cp = s.get("clip-path", "")
            if cp and cp != "none" and _clip_path_empty(cp):
                return cur, f"clip-path:{cp}"
            ov = s.get("overflow", "") or s.get("overflow-x", "") or s.get("overflow-y", "")
            if ov in ("hidden", "clip") and not self._escapes_clip(doc, el, cur):
                for k in ("width", "height", "max-height"):
                    v = length_px(s.get(k, ""))
                    if v is not None and v <= 1:
                        return cur, f"{k}:{s[k]};overflow:hidden"
            tr = s.get("transform", "")
            if tr and tr != "none" and _transform_collapsed(tr):
                return cur, f"transform:{tr}"
            sc = s.get("scale", "")
            if sc and sc != "none":
                nums = [float(x) for x in re.findall(r"-?[\d.]+", sc)[:2]]
                if nums and (abs(nums[0]) < 0.02 or abs(nums[-1] if len(nums) > 1 else nums[0]) < 0.02):
                    return cur, f"scale:{sc}"
            cur = cur.getparent()
        return None

    def _bg(self, doc: _Doc, el: Any) -> tuple[tuple | None, Any]:
        layers = []
        origin = None
        cur = el
        while cur is not None and isinstance(cur.tag, str):
            s = doc.styles.get(cur, {})
            img = s.get("background-image", "")
            if img and img != "none":
                g = solid_gradient(img)   # 한 가지 색만 쓴 그라데이션은 그 색의 배경과 같음
                if g is None:
                    return None, cur
                layers.append(g)
                origin = origin if origin is not None else cur
                if g[3] >= 0.99:
                    break
                cur = cur.getparent()
                continue
            bgv = s.get("background-color", "")
            col = (doc.computed(cur)["color"] if bgv == "currentcolor" else parse_color(bgv)) if bgv else None
            if col and col[3] > 0:
                layers.append(col)
                origin = origin if origin is not None else cur
                if col[3] >= 0.99:
                    break
            cur = cur.getparent()
        base = (255.0, 255.0, 255.0, 1.0)
        for layer in reversed(layers):
            base = over(layer, base)
        return base, origin if origin is not None else doc.root

    def _elements(self, doc: _Doc, fs: FrameSnapshot) -> None:
        recs: dict[int, ElementRec] = {}

        def rec_for(el: Any, with_text: bool = True) -> ElementRec:
            i = doc.index[el]
            r = recs.get(i)
            if r is None:
                r = ElementRec(i=i, tag=el.tag.lower())
                recs[i] = r
            if with_text and not r.text:
                r.text = self._full_text(el)
            return r

        start = doc.body if doc.body is not None else doc.root
        for el in start.iter():
            if not isinstance(el.tag, str) or self._skipped(el):
                continue
            own = self._own_text(el)
            if not own:
                continue
            comp = doc.computed(el)
            hide: list[tuple[str, str, Any]] = []
            dn = self._display_none_origin(doc, el)
            if dn is not None:
                why = "display:none" if doc.style(dn, "display") == "none" else (
                    f"fallback content (<{dn.getparent().tag.lower()}>)" if dn.getparent() is not None
                    and str(dn.getparent().tag).lower() in FALLBACK_HOSTS else "details(closed)")
                hide.append(("OFFSCREEN", why, dn))
            cvo = self._content_visibility_origin(doc, el) if dn is None else None
            if cvo is not None:
                hide.append(("OFFSCREEN", "content-visibility:hidden", cvo))
            svg_text = el.tag.lower() in SVG_TEXT and self._svg_owner(el) is not None
            if svg_text:
                hide.extend(self._svg_hides(doc, el))
            if comp["font-size"] < TINY_PX:
                hide.append(("OFFSCREEN", f"font-size:{comp['font-size']:g}px", self._run_top(doc, el, "font-size")))
            elif comp["letter-spacing"] <= -0.5 * comp["font-size"]:
                hide.append(("OFFSCREEN", f"letter-spacing:{comp['letter-spacing']:g}px", self._run_top(doc, el, "letter-spacing")))
            op = self._opacity_origin(doc, el)
            if op is not None:
                hide.append(("TRANSPARENT", f"opacity:{doc.style(op, 'opacity') or doc.style(op, 'filter')}", op))
            elif dn is None:
                so = self._stacked_opacity_origin(doc, el)
                if so is not None:
                    hide.append(("TRANSPARENT", f"opacity(겹침) {so[1]:.3f}", so[0]))
            mo = self._mask_origin(doc, el) if dn is None else None
            if mo is not None:
                hide.append(("TRANSPARENT", f"mask-image:{doc.style(mo, 'mask-image') or doc.style(mo, '-webkit-mask-image')}", mo))
            hide.extend(self._visibility_hides(doc, el))
            fill = comp["fill"]
            # 실제로 그려지는 글자색: -webkit-text-fill-color 가 지정되면 그 색 (SVG 글자는 fill 로 따로 판정)
            col = None if svg_text else (fill if fill is not None else comp["color"])
            ckey = "fill" if fill is not None else "color"
            # 글자 그림자·테두리가 있거나 background-clip:text 로 배경을 글자 모양으로 그리면 글자색이 투명해도 보임
            shadow = comp["shadow"] not in ("none", "", None) or comp["stroke"] > 0 or (
                col is not None and col[3] <= 0.9 and self._clip_text_bg(doc, el))
            cr = None
            if col is not None and col[3] <= 0.1 and not shadow:
                hide.append(("TRANSPARENT", ("-webkit-text-fill-color" if fill is not None else "color") + ":transparent",
                             self._run_top(doc, el, ckey)))
            elif col is not None:
                bg, bg_origin = self._bg(doc, el)
                if bg is not None:
                    cr = contrast(over(col, bg), bg)
                    if cr <= self.contrast_max and not shadow:
                        ctop = self._run_top(doc, el, ckey)
                        origin = bg_origin if (bg_origin is not None and ctop in bg_origin.iterancestors()) else ctop
                        hide.append(("TRANSPARENT", f"color:rgb{tuple(round(x) for x in col[:3])} on background:rgb{tuple(round(x) for x in bg[:3])}", origin))
                    elif cr <= self.low_max and not shadow:
                        hide.append(("LOW_CONTRAST", f"contrast {cr:.2f}:1", self._run_top(doc, el, ckey)))
            if dn is None:
                off = self._offscreen_origin(doc, el)
                if off is not None:
                    hide.append(("OFFSCREEN", off[1], off[0]))
                elif comp["text-indent"] <= -500:
                    hide.append(("OFFSCREEN", f"text-indent:{comp['text-indent']:g}px", self._run_top(doc, el, "text-indent")))
                clip = self._clip_origin(doc, el)
                if clip is not None:
                    hide.append(("OFFSCREEN", clip[1], clip[0]))
                elif comp["font-size"] >= TINY_PX:
                    zo = self._zoom_origin(doc, el, comp["font-size"])
                    if zo is not None:
                        hide.append(("OFFSCREEN", zo[1], zo[0]))
            r = rec_for(el)
            r.own = own
            r.has_text = True
            r.font_size = round(comp["font-size"], 2)
            r.contrast = round(cr, 2) if cr is not None else None
            r.hide = [HideInfo(t, why, rec_for(o).i) for t, why, o in hide]
            r.visible = not any(h.technique != "LOW_CONTRAST" for h in r.hide)
            r.suspicious = bool(SUSP_RE.search(own))
            a = next((x for x in [el, *el.iterancestors()] if isinstance(x.tag, str) and x.tag.lower() == "a" and x.get("href")), None)
            if a is not None:
                r.href = urljoin(fs.url, a.get("href"))
        for r in recs.values():
            if not r.text:
                r.text = r.own
            r.sel = doc.selector(doc.elems[r.i])
        fs.elements = recs

    def _collect(self, doc: _Doc, fs: FrameSnapshot, base: str, pseudo: dict[Any, list[tuple[str, str]]]) -> None:
        for el in doc.elems:
            tag = el.tag.lower()
            i = doc.index[el]
            hidden = 1 if self._display_none_origin(doc, el) is not None else 0
            if tag in ("a", "area") and el.get("href") is not None:
                fs.links.append({"i": i, "href": urljoin(base, el.get("href")), "raw": el.get("href", "")[:500],
                                 "text": clean(el.text_content())[:200], "onclick": (el.get("onclick") or "")[:300],
                                 "target": el.get("target") or "", "rel": el.get("rel") or "", "hidden": hidden})
            elif any(el.get(k) for k in ("onclick", "data-href", "data-url", "data-link")):
                vals = " ".join(el.get(k) or "" for k in ("onclick", "data-href", "data-url", "data-link"))
                fs.links.append({"i": i, "href": "", "raw": "", "text": clean(el.text_content())[:200], "onclick": vals[:500],
                                 "target": "", "rel": "", "hidden": hidden})
            if tag == "form" and (el.get("method") or "get").lower() == "get" and el.get("action") \
                    and el.find(".//input[@type='password']") is None:
                fs.links.append({"i": i, "href": urljoin(base, el.get("action")), "raw": el.get("action"), "text": "",
                                 "onclick": "", "target": "", "rel": "form", "hidden": 1})
            if tag in ("img",) or (tag == "input" and (el.get("type") or "").lower() == "image"):
                src = el.get("src") or el.get("data-src") or ""
                if src:
                    w = length_px(el.get("width") or "") or 0
                    h = length_px(el.get("height") or "") or 0
                    link = next((x for x in el.iterancestors() if isinstance(x.tag, str) and x.tag.lower() == "a" and x.get("href")), None)
                    fs.images.append({"i": i, "src": urljoin(base, src), "alt": (el.get("alt") or "")[:300],
                                      "title": (el.get("title") or "")[:300], "w": int(w), "h": int(h), "nw": 0, "nh": 0,
                                      "hidden": hidden, "href": urljoin(base, link.get("href")) if link is not None else "",
                                      "sel": doc.selector(el)})
            if tag in ("iframe", "frame"):
                raw = el.get("src")
                abs_src = urljoin(base, raw) if raw is not None else ""
                h = []
                dn = self._display_none_origin(doc, el)
                if dn is not None:
                    h.append(["OFFSCREEN", "display:none", doc.index[dn]])
                for k in ("width", "height"):
                    v = length_px(el.get(k) or doc.style(el, k) or "")
                    if v is not None and v <= 1:
                        h.append(["OFFSCREEN", f"{k}:{v:g}", i])
                        break
                op = self._opacity_origin(doc, el)
                if op is not None:
                    h.append(["TRANSPARENT", "opacity", doc.index[op]])
                for t, r, o in self._visibility_hides(doc, el):
                    h.append([t, r, doc.index[o]])
                off = self._offscreen_origin(doc, el)
                if off is not None:
                    h.append(["OFFSCREEN", off[1], doc.index[off[0]]])
                for x in h:
                    if x[2] not in fs.elements:
                        fs.elements[x[2]] = ElementRec(i=x[2], tag=doc.elems[x[2]].tag.lower(), text=self._full_text(doc.elems[x[2]]),
                                                       sel=doc.selector(doc.elems[x[2]]))
                fs.iframes.append({"i": i, "src": raw, "abs": abs_src, "srcdoc": 1 if el.get("srcdoc") is not None else 0,
                                   "name": el.get("name") or "", "title": el.get("title") or "", "hide": h, "sel": doc.selector(el)})
            for attr in ("title", "alt", "aria-label", "placeholder", "data-title", "data-text", "data-content"):
                v = el.get(attr)
                if v and len(v) >= 4 and re.search(r"[가-힣ㄱ-ㆎ]|[a-z]{3}", v, re.I):
                    fs.attrs.append({"i": i, "name": attr, "text": clean(v)[:500]})
            if tag == "input" and (el.get("type") or "").lower() == "hidden" and el.get("value") and len(el.get("value")) >= 4:
                fs.attrs.append({"i": i, "name": "value", "text": clean(el.get("value"))[:500]})
            if tag == "meta":
                name = (el.get("name") or el.get("property") or el.get("http-equiv") or "").lower()
                if el.get("content"):
                    fs.meta.append({"i": i, "name": name, "content": el.get("content")[:1000]})
            if tag == "script":
                src = el.get("src")
                text = "" if src else (el.text or "")
                if src or len(text.strip()) >= 20:
                    fs.scripts.append({"i": i, "src": urljoin(base, src) if src else "", "text": text[:6000], "len": len(text),
                                       "type": el.get("type") or ""})
                # 페이지를 열 때 띄우는 팝업 창 (window.open('/popup/notice.html', …)) 주소도 방문
                for m in _POPUP_RE.finditer(text[:200000]):
                    fs.links.append({"i": i, "href": urljoin(base, m.group(1)), "raw": m.group(1)[:500], "text": "",
                                     "onclick": "", "target": "_blank", "rel": "popup", "hidden": 1})
        for ns in doc.root.iter("noscript"):
            txt = clean(" ".join(t for t in ns.itertext()))
            if len(txt) >= 4 and re.search(r"[가-힣ㄱ-ㆎ]|[a-z]{4}", txt, re.I) and ns in doc.index:
                fs.noscript.append({"i": doc.index[ns], "text": txt[:1500]})
                if len(fs.noscript) >= 50:
                    break
        for c in doc.root.iter(etree.Comment):
            v = clean(c.text or "")
            if len(v) >= 4 and re.search(r"[가-힣ㄱ-ㆎ]|[a-z]{4}", v, re.I):
                p = c.getparent()
                if p is not None:
                    fs.comments.append({"i": doc.index.get(p, 0), "text": v[:1500]})
        for el, items in pseudo.items():
            for pe, content in items:
                txt = content.strip().strip("'\"")
                if len(txt) >= 2:
                    fs.pseudo.append({"i": doc.index[el], "pe": f"::{pe}", "text": txt[:500],
                                      "hidden": 1 if self._display_none_origin(doc, el) is not None else 0})


class StaticEngine:
    """HTTP + lxml 기반 탐색 엔진."""

    name = "static"

    def __init__(self, config: Any) -> None:
        from ..loaders.fetch import Fetcher

        self.config = config
        # 점검 대상 사이트 하나를 여러 작업이 동시에 읽으므로 같은 호스트 요청 간격(per_host_delay)은 두지 않음
        self.fetcher = Fetcher(config.copy({"network": {"per_host_delay_sec": 0}}) if hasattr(config, "copy") else config)
        self.label = "정적 분석(자바스크립트 미실행)"
        self.max_workers = int(config.get("audit.static_workers", 8))
        self._css_cache: dict[str, str | None] = {}
        self._docs: dict[int, dict[int, _Doc]] = {}
        self.challenge_stats: dict[str, Any] = {"pages": 0, "auto": 0, "user": 0, "failed": 0, "blocked": 0,
                                                "user_wait_sec": 0.0, "window": False}

    async def start(self) -> None:
        return None

    async def open_worker(self) -> Any:
        return None

    async def close_worker(self, handle: Any) -> None:
        return None

    def _fetch_text(self, url: str) -> str | None:
        if url in self._css_cache:
            return self._css_cache[url]
        res = self.fetcher.get(url, max_bytes=2_000_000, timeout=float(self.config.get("audit.nav_timeout_sec", 15)))
        text = res.text if res.ok else None
        self._css_cache[url] = text
        return text

    def _visit_sync(self, url: str, depth: int, referrer: str) -> PageSnapshot:
        t0 = time.monotonic()
        snap = PageSnapshot(url=strip_fragment(url), requested_url=url, depth=depth, referrer=referrer, engine="static")
        res = self.fetcher.get(url, timeout=float(self.config.get("audit.nav_timeout_sec", 15)))
        snap.status = res.status
        m = _TITLE_RE.search((res.text or "")[:200_000])
        kind = "" if res.error else challenge.detect(res.status, res.headers, m.group(1) if m else "", res.text or "")
        if kind:
            # 정적 분석은 스크립트를 실행하지 않아 확인 화면을 넘길 수 없음 (브라우저 엔진은 사용자가 창에서 직접 통과)
            snap.challenge = kind
            snap.error = challenge.MESSAGES[kind] + (" (정적 분석 엔진은 확인 화면을 넘길 수 없음 — 브라우저로 점검하세요)"
                                                     if kind == challenge.CHALLENGE else "")
            return snap
        if res.error or (res.status and res.status >= 400):
            snap.error = res.error or f"HTTP {res.status}"
            return snap
        ctype = res.content_type
        if ctype and "html" not in ctype and "xml" not in ctype:
            snap.error = f"페이지가 아님 ({ctype})"
            return snap
        snap.url = strip_fragment(res.final_url or url)
        snap.html = res.text[:3_000_000]
        analyzer = StaticAnalyzer(self.config, self._fetch_text)
        docs: dict[int, _Doc] = {}
        main, doc = analyzer.analyze(res.text, snap.url, 0, "", 0)
        snap.frames.append(main)
        docs[0] = doc
        snap.title = main.title
        # iframe 문서 (깊이 제한)
        max_depth = int(self.config.get("audit.max_frame_depth", 5))
        queue = [main]
        while queue and len(snap.frames) < int(self.config.get("audit.max_frames", 40)):
            parent = queue.pop(0)
            if parent.depth >= max_depth:
                continue
            for info in parent.iframes:
                src = info.get("abs") or ""
                if not src.lower().startswith(("http://", "https://")):
                    continue
                r = self.fetcher.get(src, timeout=10)
                if not r.ok or (r.content_type and "html" not in r.content_type):
                    continue
                attr = src.replace("\\", "\\\\").replace('"', '\\"')
                tag = parent.tags[info["i"]] if 0 <= int(info.get("i", -1)) < len(parent.tags) else "iframe"
                same = sum(1 for x in parent.iframes if x.get("abs") == src)
                step = f'{tag}[src="{attr}"]' if same <= 1 and not info.get("srcdoc") else (info.get("sel") or tag)
                prefix = parent.prefix + step + " >>> "
                child, cdoc = analyzer.analyze(r.text, strip_fragment(r.final_url or src), len(snap.frames), prefix, parent.depth + 1)
                child.parent = parent.index
                child.iframe_element = info.get("i")
                docs[child.index] = cdoc
                snap.frames.append(child)
                queue.append(child)
        self._docs[id(snap)] = docs
        snap.load_ms = int((time.monotonic() - t0) * 1000)
        h = hashlib.sha1()
        for f in snap.frames:
            h.update(f.prefix.encode("utf-8", "ignore"))
            for rec in f.elements.values():
                if rec.has_text:
                    h.update(rec.own.encode("utf-8", "ignore"))
                    h.update(str([(x.technique, x.reason) for x in rec.hide]).encode("utf-8"))
        snap.content_hash = h.hexdigest()
        return snap

    async def visit(self, handle: Any, url: str, depth: int, referrer: str) -> PageSnapshot:
        snap = await asyncio.to_thread(self._visit_sync, url, depth, referrer)
        if snap.challenge:
            self.challenge_stats["pages"] += 1
            self.challenge_stats["blocked" if snap.challenge == challenge.BLOCKED else "failed"] += 1
        return snap

    async def resolve(self, snap: PageSnapshot, frame_index: int, ids: list[int]) -> dict[int, str]:
        frame = snap.frame(frame_index)
        if frame is None or frame.selector_resolver is None:
            return {}
        res = frame.selector_resolver(ids)
        for i, sel in res.items():
            rec = frame.elements.get(i)
            if rec is not None and not rec.sel:
                rec.sel = sel
        return res

    async def prepare_deferred(self, snap: PageSnapshot) -> None:
        return None

    async def discover(self, handle: Any, snap: PageSnapshot) -> None:
        return None

    async def expand(self, handle: Any, snap: PageSnapshot) -> PageSnapshot | None:
        return None  # 스크립트를 실행하지 않으므로 '더보기'를 누를 수 없음

    def detach(self, snap: PageSnapshot) -> None:
        self._docs.pop(id(snap), None)

    async def close(self) -> None:
        return None
