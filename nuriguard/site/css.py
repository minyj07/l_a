"""정적 분석용 간이 CSS 계산기 (브라우저를 쓸 수 없을 때).

- <style>, <link rel=stylesheet>, @import, style 속성을 읽어 선택자 우선순위(명시도)·!important·
  순서에 따라 요소별 지정값을 계산하고, 상속 속성(color, visibility, font-size, text-indent 등)을 반영합니다.
- @media 는 데스크톱 화면(가로 1920px) 기준으로 평가합니다.
- CSS 변수(--이름, var())는 상속을 따라 풀고, 옛 표현 속성(<font color>, bgcolor, <body text>)도 반영합니다.
- 레이아웃 계산은 하지 않으므로 '화면 밖' 판정은 선언값(left:-9999px 등) 기준입니다.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("nuriguard.site.css")

try:
    from cssselect import HTMLTranslator, SelectorError

    _TR: Any = HTMLTranslator()
except Exception:  # pragma: no cover
    _TR = None
    SelectorError = Exception  # type: ignore[misc,assignment]

from lxml import etree

RELEVANT = {
    "display", "visibility", "opacity", "color", "background", "background-color", "background-image",
    "font-size", "font", "position", "left", "top", "right", "bottom", "text-indent", "clip", "clip-path",
    "transform", "width", "height", "max-height", "max-width", "overflow", "overflow-x", "overflow-y",
    "filter", "-webkit-text-fill-color", "margin-left", "margin-top", "content", "text-shadow",
    "content-visibility", "fill", "fill-opacity", "stroke",
    "scale", "translate", "rotate", "zoom", "mask-image", "-webkit-mask-image", "mask", "-webkit-mask",
}
INHERITED = {"color", "visibility", "font-size", "text-indent", "-webkit-text-fill-color", "text-shadow"}

NAMED = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255),
    "yellow": (255, 255, 0), "gray": (128, 128, 128), "grey": (128, 128, 128), "silver": (192, 192, 192),
    "whitesmoke": (245, 245, 245), "snow": (255, 250, 250), "ivory": (255, 255, 240), "navy": (0, 0, 128),
    "maroon": (128, 0, 0), "purple": (128, 0, 128), "orange": (255, 165, 0), "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211), "gainsboro": (220, 220, 220), "ghostwhite": (248, 248, 255),
    "aliceblue": (240, 248, 255), "floralwhite": (255, 250, 240), "linen": (250, 240, 230),
    "beige": (245, 245, 220), "mintcream": (245, 255, 250), "honeydew": (240, 255, 240),
    "azure": (240, 255, 255), "seashell": (255, 245, 238), "oldlace": (253, 245, 230),
    "darkgray": (169, 169, 169), "darkgrey": (169, 169, 169), "dimgray": (105, 105, 105),
}
_FONT_KEYWORDS = {"xx-small": 9, "x-small": 10, "small": 13, "medium": 16, "large": 18, "x-large": 24,
                  "xx-large": 32, "xxx-large": 48}
_LEN_RE = re.compile(r"^(-?\d*\.?\d+)(px|pt|em|rem|%|vw|vh|cm|mm|in|pc|ex|ch)?$")


def parse_color(value: str) -> tuple[float, float, float, float] | None:
    v = (value or "").strip().lower()
    if not v:
        return None
    if v == "transparent":
        return (0, 0, 0, 0.0)
    if v in NAMED:
        r, g, b = NAMED[v]
        return (r, g, b, 1.0)
    if re.fullmatch(r"[0-9a-f]{6}", v):   # 옛 표현 속성의 # 없는 색 (bgcolor=ffffff)
        v = "#" + v
    if v.startswith("#"):
        h = v[1:]
        try:
            if len(h) in (3, 4):
                r, g, b = (int(c * 2, 16) for c in h[:3])
                a = int(h[3] * 2, 16) / 255 if len(h) == 4 else 1.0
                return (r, g, b, a)
            if len(h) in (6, 8):
                r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
                a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
                return (r, g, b, a)
        except ValueError:
            return None
        return None
    m = re.match(r"rgba?\(\s*([\d.]+%?)[\s,]+([\d.]+%?)[\s,]+([\d.]+%?)(?:[\s,/]+([\d.]+%?))?\s*\)", v)
    if m:
        def ch(x: str) -> float:
            return float(x[:-1]) * 2.55 if x.endswith("%") else float(x)
        a = m.group(4)
        alpha = 1.0 if a is None else (float(a[:-1]) / 100 if a.endswith("%") else float(a))
        return (ch(m.group(1)), ch(m.group(2)), ch(m.group(3)), alpha)
    m = re.match(r"hsla?\(\s*([\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%(?:[\s,/]+([\d.]+%?))?\s*\)", v)
    if m:
        import colorsys

        h, s, l_ = float(m.group(1)) / 360, float(m.group(2)) / 100, float(m.group(3)) / 100
        r, g, b = colorsys.hls_to_rgb(h, l_, s)
        a = m.group(4)
        alpha = 1.0 if a is None else (float(a[:-1]) / 100 if a.endswith("%") else float(a))
        return (r * 255, g * 255, b * 255, alpha)
    return None


def over(fg: tuple, bg: tuple) -> tuple:
    a = fg[3] + bg[3] * (1 - fg[3])
    if a <= 0:
        return (0, 0, 0, 0)
    return tuple((fg[k] * fg[3] + bg[k] * bg[3] * (1 - fg[3])) / a for k in range(3)) + (a,)


def contrast(a: tuple, b: tuple) -> float:
    def lum(c: tuple) -> float:
        def f(v: float) -> float:
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def length_px(value: str, parent_px: float = 16.0, root_px: float = 16.0, axis_px: float = 1920.0) -> float | None:
    v = (value or "").strip().lower()
    if not v:
        return None
    if v in ("0", "0px"):
        return 0.0
    m = _LEN_RE.match(v)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or "px"
    if unit == "px":
        return num
    if unit == "pt":
        return num * 4 / 3
    if unit == "em":
        return num * parent_px
    if unit == "rem":
        return num * root_px
    if unit == "%":
        return num * axis_px / 100
    if unit == "vw":
        return num * 1920 / 100
    if unit == "vh":
        return num * 1080 / 100
    if unit in ("cm", "mm", "in", "pc"):
        return num * {"cm": 37.8, "mm": 3.78, "in": 96, "pc": 16}[unit]
    if unit in ("ex", "ch"):
        return num * parent_px * 0.5
    return None


def font_size_px(value: str, parent_px: float) -> float:
    v = (value or "").strip().lower()
    if v in _FONT_KEYWORDS:
        return float(_FONT_KEYWORDS[v])
    if v == "smaller":
        return parent_px / 1.2
    if v == "larger":
        return parent_px * 1.2
    if v.endswith("%"):
        try:
            return parent_px * float(v[:-1]) / 100
        except ValueError:
            return parent_px
    px = length_px(v, parent_px, 16.0, parent_px)
    return parent_px if px is None else px


def font_shorthand_size(value: str) -> str | None:
    """font 단축 속성에서 글자 크기 부분 (예: '0/0 a', 'bold 12px/1.5 sans-serif')."""
    for tok in (value or "").replace(",", " ").split():
        size = tok.split("/")[0]
        if _LEN_RE.match(size.lower()) or size.lower() in _FONT_KEYWORDS:
            return size
    return None


def specificity(sel: str) -> tuple[int, int, int]:
    s = re.sub(r"\[[^\]]*\]", "[x]", sel)
    s = re.sub(r"::?(before|after|first-line|first-letter|placeholder|selection|marker)", " ", s)
    ids = len(re.findall(r"#[\w\-\\]+", s))
    classes = len(re.findall(r"\.[\w\-\\]+", s)) + s.count("[x]") + len(re.findall(r":(?!:)[\w\-]+", s))
    tags = len(re.findall(r"(?:^|[\s>+~(])([a-zA-Z][\w\-]*)", s))
    return ids, classes, tags


def parse_declarations(block: str) -> dict[str, tuple[str, bool]]:
    out: dict[str, tuple[str, bool]] = {}
    for part in _split_top(block, ";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip()
        k = k if k.startswith("--") else k.lower()   # CSS 변수 이름은 대소문자 구분
        if not k:
            continue
        important = "!important" in v.lower()
        v = re.sub(r"!\s*important", "", v, flags=re.I).strip()
        if k.startswith("--") or "var(" in v.lower():
            # CSS 변수와 변수를 쓰는 값은 요소마다 변수를 푼 뒤 펼침 (expand_value)
            out[k] = (v, important)
            continue
        for k2, v2 in expand_value(k, v).items():
            if k2 == "background-image" and k == "background" and v2 == "none":
                out.setdefault(k2, (v2, important))
            else:
                out[k2] = (v2, important)
    return out


def expand_value(k: str, v: str) -> dict[str, str]:
    """축약 속성(background·font·overflow)을 개별 속성으로 펼침."""
    if k == "background":
        col = _background_color(v)
        out = {"background-color": col}
        if "url(" in v.lower() or "gradient(" in v.lower():
            out["background-image"] = v
        elif v.lower() in ("none", "transparent") or col:
            out["background-image"] = "none"
        return out
    if k == "font":
        size = font_shorthand_size(v)
        return {"font-size": size} if size is not None else {}
    if k == "overflow":
        parts = v.split() or [v]
        return {"overflow-x": parts[0], "overflow-y": parts[-1], "overflow": v}
    return {k: v}


_VAR_RE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*(?:\([^()]*\)[^()]*)*))?\)")


def resolve_vars(value: str, env: dict[str, str]) -> str:
    """var(--이름, 대체값) 을 변수 값으로 바꿈 (중첩은 3단계까지)."""
    for _ in range(3):
        if "var(" not in value:
            break
        value = _VAR_RE.sub(lambda m: env.get(m.group(1), (m.group(2) or "").strip()), value)
    return value.strip()


def gradient_colors(value: str) -> list[tuple[float, float, float, float]] | None:
    """그라데이션 이미지의 색 목록 (url() 이미지가 섞였거나 그라데이션이 아니면 None)."""
    low = (value or "").lower()
    if "url(" in low or "gradient(" not in low:
        return None
    cols = []
    for tok in re.findall(r"#[0-9a-f]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|\b[a-z]+\b", low):
        if tok in ("to", "at", "in", "deg", "turn", "circle", "ellipse", "closest", "farthest", "side", "corner"):
            continue
        c = parse_color(tok)
        if c is not None:
            cols.append(c)
    return cols or None


def solid_gradient(value: str) -> tuple[float, float, float, float] | None:
    """한 가지 색만 쓴 그라데이션이면 그 색 (linear-gradient(#fff,#fff))."""
    cols = gradient_colors(value)
    if not cols:
        return None
    c0 = cols[0]
    for c in cols:
        if max(abs(c[0] - c0[0]), abs(c[1] - c0[1]), abs(c[2] - c0[2]), abs(c[3] - c0[3]) * 255) > 8:
            return None
    return c0


def _background_color(v: str) -> str:
    low = v.lower()
    for tok in re.findall(r"#[0-9a-f]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|\b[a-z]+\b", low):
        if parse_color(tok) is not None and tok not in ("none", "repeat", "center", "top", "left", "no"):
            return tok
    return "transparent" if "url(" not in low and "gradient" not in low else ""


def _split_top(text: str, sep: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


def media_matches(query: str, width: int = 1920) -> bool:
    q = (query or "").strip().lower()
    if not q or q in ("all", "screen"):
        return True
    for alt in q.split(","):
        alt = alt.strip()
        if not alt:
            continue
        ok = True
        if re.search(r"\bprint\b|\bspeech\b", alt) and "not" not in alt:
            continue
        for feat, val in re.findall(r"\(\s*([a-z\-]+)\s*:\s*([^)]+)\)", alt):
            px = length_px(val.strip(), 16.0, 16.0)
            if feat == "min-width":
                ok &= px is not None and width >= px
            elif feat == "max-width":
                ok &= px is not None and width <= px
            elif feat in ("min-height",):
                ok &= px is not None and 1080 >= px
            elif feat in ("max-height",):
                ok &= px is not None and 1080 <= px
            elif feat == "orientation":
                ok &= val.strip() == "landscape"
            elif feat == "prefers-color-scheme":
                ok &= val.strip() == "light"
            elif feat == "prefers-reduced-motion":
                ok &= val.strip() == "no-preference"
            else:
                ok &= False
        if ok:
            return True
    return False


@dataclass
class Rule:
    selector: str
    specificity: tuple[int, int, int]
    order: int
    decls: dict[str, tuple[str, bool]]
    pseudo: str = ""


@dataclass
class StyleSheets:
    rules: list[Rule] = field(default_factory=list)
    _order: int = 0

    def add(self, css: str, base_url: str = "", fetch: Callable[[str], str | None] | None = None, depth: int = 0) -> None:
        css = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)
        i, n = 0, len(css)
        while i < n:
            while i < n and css[i] in " \t\r\n;}":
                i += 1
            if i >= n:
                break
            if css[i] == "@":
                m = re.match(r"@([\w-]+)", css[i:])
                name = m.group(1).lower() if m else ""
                brace = css.find("{", i)
                semi = css.find(";", i)
                if name in ("import", "charset", "namespace") or (semi != -1 and (brace == -1 or semi < brace)):
                    stmt = css[i:semi if semi != -1 else n]
                    if name == "import" and fetch is not None and depth < 3:
                        um = re.search(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)|['"]([^'"]+)['"]""", stmt)
                        media = re.sub(r"""@import\s+(url\([^)]*\)|['"][^'"]*['"])""", "", stmt).strip()
                        if um and media_matches(media):
                            from urllib.parse import urljoin

                            url = urljoin(base_url, um.group(1) or um.group(2))
                            sub = fetch(url)
                            if sub:
                                self.add(sub, url, fetch, depth + 1)
                    i = (semi + 1) if semi != -1 else n
                    continue
                if brace == -1:
                    break
                end = _match_brace(css, brace)
                inner = css[brace + 1:end]
                prelude = css[i + len(name) + 1:brace].strip()
                if name == "media":
                    if media_matches(prelude):
                        self.add(inner, base_url, fetch, depth)
                elif name in ("supports", "layer", "document", "container"):
                    self.add(inner, base_url, fetch, depth)
                i = end + 1
                continue
            brace = css.find("{", i)
            if brace == -1:
                break
            end = _match_brace(css, brace)
            selectors = css[i:brace].strip()
            decls = parse_declarations(css[brace + 1:end])
            i = end + 1
            if not selectors or not decls or not (set(decls) & RELEVANT):
                continue
            for sel in _split_top(selectors, ","):
                sel = sel.strip()
                if not sel:
                    continue
                pseudo = ""
                pm = re.search(r"::?(before|after)\s*$", sel, re.I)
                if pm:
                    pseudo = pm.group(1).lower()
                    sel = sel[: pm.start()].strip() or "*"
                if _INTERACTIVE_RE.search(sel) or _PSEUDO_ELEMENT_RE.search(sel):
                    continue  # 상호작용 상태(:hover 등)·기타 가상 요소 규칙은 기본 화면에 적용되지 않음
                self._order += 1
                self.rules.append(Rule(sel, specificity(sel), self._order, decls, pseudo))


def _match_brace(css: str, start: int) -> int:
    depth = 0
    for j in range(start, len(css)):
        c = css[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(css)


_INTERACTIVE_RE = re.compile(
    r":(hover|focus|active|visited|focus-within|focus-visible|target|checked|disabled|enabled|invalid|valid"
    r"|placeholder-shown|autofill|indeterminate|default|required|optional|read-only|read-write|fullscreen|modal)\b", re.I)
_PSEUDO_ELEMENT_RE = re.compile(r"::[\w-]+|:(first-line|first-letter|placeholder|selection|marker|backdrop|-webkit-[\w-]+|-moz-[\w-]+|-ms-[\w-]+)\b", re.I)

_XPATH_CACHE: dict[str, Any] = {}


def compile_selector(sel: str) -> Any:
    if sel in _XPATH_CACHE:
        return _XPATH_CACHE[sel]
    xp = None
    if _TR is not None:
        try:
            xp = etree.XPath(_TR.css_to_xpath(sel))
        except Exception:
            xp = None
    if len(_XPATH_CACHE) > 20000:
        _XPATH_CACHE.clear()
    _XPATH_CACHE[sel] = xp
    return xp


UA_RULES = """
[hidden], template, script, style, head, noscript, datalist, title { display: none; }
a[href] { color: #0000ee; }
input[type=hidden] { display: none; }
"""


def cascade(doc: Any, sheets: StyleSheets) -> tuple[dict[Any, dict[str, str]], dict[Any, list[tuple[str, str]]]]:
    """요소별 지정값 {요소: {속성: 값}} 과 ::before/::after content 목록."""
    ua = StyleSheets()
    ua.add(UA_RULES)
    matched: dict[Any, dict[str, tuple[tuple, str]]] = {}
    pseudo: dict[Any, list[tuple[str, str]]] = {}

    def apply(rule: Rule, origin_rank: int) -> None:
        xp = compile_selector(rule.selector)
        if xp is None:
            return
        try:
            els = xp(doc)
        except Exception:
            return
        for el in els:
            if not isinstance(el.tag, str):
                continue
            if rule.pseudo:
                c = rule.decls.get("content")
                if c and c[0] not in ("none", "normal", '""', "''"):
                    pseudo.setdefault(el, []).append((rule.pseudo, c[0]))
                continue
            d = matched.setdefault(el, {})
            for prop, (val, imp) in rule.decls.items():
                if prop not in RELEVANT and not prop.startswith("--"):
                    continue
                key = (1 if imp else 0, origin_rank, rule.specificity, rule.order)
                prev = d.get(prop)
                if prev is None or key >= prev[0]:
                    d[prop] = (key, val)

    for r in ua.rules:
        apply(r, 0)
    # 옛 표현 속성 (<font color>, bgcolor, <body text>) - 저자 CSS 어떤 규칙보다도 우선순위가 낮음
    hint_key = (0, 1, (0, 0, 0, 0), -1)
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        hints = {}
        if tag == "font" and el.get("color"):
            hints["color"] = el.get("color").strip()
        if tag == "body" and el.get("text"):
            hints["color"] = el.get("text").strip()
        if tag in ("body", "table", "tr", "td", "th") and el.get("bgcolor"):
            hints["background-color"] = el.get("bgcolor").strip()
        if hints:
            d = matched.setdefault(el, {})
            for prop, val in hints.items():
                if prop not in d or hint_key >= d[prop][0]:
                    d[prop] = (hint_key, val)
    for r in sheets.rules:
        apply(r, 1)
    # style 속성 (명시도 최고, !important 규칙보다는 낮음)
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        style = el.get("style")
        if not style:
            continue
        d = matched.setdefault(el, {})
        for prop, (val, imp) in parse_declarations(style).items():
            if prop not in RELEVANT and not prop.startswith("--"):
                continue
            key = (1 if imp else 0, 2, (1, 0, 0, 0), 0)
            prev = d.get(prop)
            if prev is None or key >= prev[0]:
                d[prop] = (key, val)
    styles = {el: {k: v[1] for k, v in d.items()} for el, d in matched.items()}
    _apply_vars(doc, styles)
    return styles, pseudo


def _apply_vars(doc: Any, styles: dict[Any, dict[str, str]]) -> None:
    """CSS 변수(상속됨)를 요소마다 풀어 var() 를 쓴 값을 바꾸고 축약 속성을 펼침. 변수 항목은 지움."""
    if not any(k.startswith("--") or "var(" in v for d in styles.values() for k, v in d.items()):
        return
    envs: dict[Any, dict[str, str]] = {}
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        parent = el.getparent()
        env = envs.get(parent, {}) if parent is not None else {}
        d = styles.get(el)
        if d:
            own = {k: v for k, v in d.items() if k.startswith("--")}
            if own:
                env = dict(env)
                for k, v in own.items():
                    env[k] = resolve_vars(v, env)
            for k in [k for k, v in d.items() if not k.startswith("--") and "var(" in v]:
                val = resolve_vars(d.pop(k), env)
                for k2, v2 in expand_value(k, val).items():
                    if k2 in RELEVANT:
                        d[k2] = v2
            for k in own:
                d.pop(k, None)
        envs[el] = env
