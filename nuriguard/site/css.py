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
    "letter-spacing", "background-clip", "-webkit-background-clip", "-webkit-text-stroke-width",
    "animation", "animation-name", "animation-duration", "animation-delay", "animation-fill-mode",
    "animation-iteration-count", "inset", "-webkit-text-stroke",
}
INHERITED = {"color", "visibility", "font-size", "text-indent", "-webkit-text-fill-color", "text-shadow", "letter-spacing",
             "-webkit-text-stroke-width"}
# 대소문자를 그대로 두는 속성 값 (문자열·이름)
_CASE_KEEP = {"content", "animation", "animation-name"}

# CSS 색 이름 148개 (값은 Chromium 계산값)
NAMED = {
    "aliceblue": (240, 248, 255), "antiquewhite": (250, 235, 215), "aqua": (0, 255, 255),
    "aquamarine": (127, 255, 212), "azure": (240, 255, 255), "beige": (245, 245, 220), "bisque": (255, 228, 196),
    "black": (0, 0, 0), "blanchedalmond": (255, 235, 205), "blue": (0, 0, 255), "blueviolet": (138, 43, 226),
    "brown": (165, 42, 42), "burlywood": (222, 184, 135), "cadetblue": (95, 158, 160), "chartreuse": (127, 255, 0),
    "chocolate": (210, 105, 30), "coral": (255, 127, 80), "cornflowerblue": (100, 149, 237),
    "cornsilk": (255, 248, 220), "crimson": (220, 20, 60), "cyan": (0, 255, 255), "darkblue": (0, 0, 139),
    "darkcyan": (0, 139, 139), "darkgoldenrod": (184, 134, 11), "darkgray": (169, 169, 169),
    "darkgreen": (0, 100, 0), "darkgrey": (169, 169, 169), "darkkhaki": (189, 183, 107),
    "darkmagenta": (139, 0, 139), "darkolivegreen": (85, 107, 47), "darkorange": (255, 140, 0),
    "darkorchid": (153, 50, 204), "darkred": (139, 0, 0), "darksalmon": (233, 150, 122),
    "darkseagreen": (143, 188, 143), "darkslateblue": (72, 61, 139), "darkslategray": (47, 79, 79),
    "darkslategrey": (47, 79, 79), "darkturquoise": (0, 206, 209), "darkviolet": (148, 0, 211),
    "deeppink": (255, 20, 147), "deepskyblue": (0, 191, 255), "dimgray": (105, 105, 105), "dimgrey": (105, 105, 105),
    "dodgerblue": (30, 144, 255), "firebrick": (178, 34, 34), "floralwhite": (255, 250, 240),
    "forestgreen": (34, 139, 34), "fuchsia": (255, 0, 255), "gainsboro": (220, 220, 220),
    "ghostwhite": (248, 248, 255), "gold": (255, 215, 0), "goldenrod": (218, 165, 32), "gray": (128, 128, 128),
    "green": (0, 128, 0), "greenyellow": (173, 255, 47), "grey": (128, 128, 128), "honeydew": (240, 255, 240),
    "hotpink": (255, 105, 180), "indianred": (205, 92, 92), "indigo": (75, 0, 130), "ivory": (255, 255, 240),
    "khaki": (240, 230, 140), "lavender": (230, 230, 250), "lavenderblush": (255, 240, 245),
    "lawngreen": (124, 252, 0), "lemonchiffon": (255, 250, 205), "lightblue": (173, 216, 230),
    "lightcoral": (240, 128, 128), "lightcyan": (224, 255, 255), "lightgoldenrodyellow": (250, 250, 210),
    "lightgray": (211, 211, 211), "lightgreen": (144, 238, 144), "lightgrey": (211, 211, 211),
    "lightpink": (255, 182, 193), "lightsalmon": (255, 160, 122), "lightseagreen": (32, 178, 170),
    "lightskyblue": (135, 206, 250), "lightslategray": (119, 136, 153), "lightslategrey": (119, 136, 153),
    "lightsteelblue": (176, 196, 222), "lightyellow": (255, 255, 224), "lime": (0, 255, 0),
    "limegreen": (50, 205, 50), "linen": (250, 240, 230), "magenta": (255, 0, 255), "maroon": (128, 0, 0),
    "mediumaquamarine": (102, 205, 170), "mediumblue": (0, 0, 205), "mediumorchid": (186, 85, 211),
    "mediumpurple": (147, 112, 219), "mediumseagreen": (60, 179, 113), "mediumslateblue": (123, 104, 238),
    "mediumspringgreen": (0, 250, 154), "mediumturquoise": (72, 209, 204), "mediumvioletred": (199, 21, 133),
    "midnightblue": (25, 25, 112), "mintcream": (245, 255, 250), "mistyrose": (255, 228, 225),
    "moccasin": (255, 228, 181), "navajowhite": (255, 222, 173), "navy": (0, 0, 128), "oldlace": (253, 245, 230),
    "olive": (128, 128, 0), "olivedrab": (107, 142, 35), "orange": (255, 165, 0), "orangered": (255, 69, 0),
    "orchid": (218, 112, 214), "palegoldenrod": (238, 232, 170), "palegreen": (152, 251, 152),
    "paleturquoise": (175, 238, 238), "palevioletred": (219, 112, 147), "papayawhip": (255, 239, 213),
    "peachpuff": (255, 218, 185), "peru": (205, 133, 63), "pink": (255, 192, 203), "plum": (221, 160, 221),
    "powderblue": (176, 224, 230), "purple": (128, 0, 128), "rebeccapurple": (102, 51, 153), "red": (255, 0, 0),
    "rosybrown": (188, 143, 143), "royalblue": (65, 105, 225), "saddlebrown": (139, 69, 19),
    "salmon": (250, 128, 114), "sandybrown": (244, 164, 96), "seagreen": (46, 139, 87), "seashell": (255, 245, 238),
    "sienna": (160, 82, 45), "silver": (192, 192, 192), "skyblue": (135, 206, 235), "slateblue": (106, 90, 205),
    "slategray": (112, 128, 144), "slategrey": (112, 128, 144), "snow": (255, 250, 250),
    "springgreen": (0, 255, 127), "steelblue": (70, 130, 180), "tan": (210, 180, 140), "teal": (0, 128, 128),
    "thistle": (216, 191, 216), "tomato": (255, 99, 71), "turquoise": (64, 224, 208), "violet": (238, 130, 238),
    "wheat": (245, 222, 179), "white": (255, 255, 255), "whitesmoke": (245, 245, 245), "yellow": (255, 255, 0),
    "yellowgreen": (154, 205, 50),
}
# 시스템 색 (밝은 화면 기준 Chromium 값) - color: Canvas 처럼 배경과 같은 색으로 숨길 때
SYSTEM_COLORS = {
    "canvas": (255, 255, 255), "canvastext": (0, 0, 0), "linktext": (0, 0, 238), "visitedtext": (85, 26, 139),
    "activetext": (255, 0, 0), "buttonface": (239, 239, 239), "buttontext": (0, 0, 0), "buttonborder": (0, 0, 0),
    "field": (255, 255, 255), "fieldtext": (0, 0, 0), "highlighttext": (255, 255, 255), "selecteditem": (25, 103, 210),
    "selecteditemtext": (255, 255, 255), "mark": (255, 255, 0), "marktext": (0, 0, 0), "graytext": (128, 128, 128),
    "accentcolor": (0, 0, 0), "accentcolortext": (0, 0, 0),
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
    if v in NAMED or v in SYSTEM_COLORS:
        r, g, b = NAMED.get(v) or SYSTEM_COLORS[v]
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
    m = re.match(r"(lab|lch|oklab|oklch|color)\(\s*([^()]*)\)$", v)
    if m:
        return _modern_color(m.group(1), m.group(2))
    if v.startswith("color-mix(") and v.endswith(")"):
        return _color_mix(v[len("color-mix("):-1])
    return None


def _color_mix(body: str) -> tuple[float, float, float, float] | None:
    """color-mix(in srgb, white 70%, black) → 섞은 색 (색 공간과 관계없이 sRGB 로 어림)."""
    parts = [x.strip() for x in _split_top(body, ",")]
    if len(parts) != 3:
        return None
    cols, pcts = [], []
    for part in parts[1:]:
        m = re.match(r"(.*?)\s+([\d.]+)%$", part)
        col = parse_color(m.group(1) if m else part)
        if col is None:
            return None
        cols.append(col)
        pcts.append(float(m.group(2)) if m else None)
    p1, p2 = pcts
    if p1 is None and p2 is None:
        p1 = p2 = 50.0
    elif p1 is None:
        p1 = 100 - p2
    elif p2 is None:
        p2 = 100 - p1
    tot = (p1 or 0) + (p2 or 0)
    if tot <= 0:
        return None
    w1, w2 = p1 / tot, p2 / tot
    scale = min(1.0, tot / 100)
    a = (cols[0][3] * w1 + cols[1][3] * w2)
    if a <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    rgb = [(cols[0][k] * cols[0][3] * w1 + cols[1][k] * cols[1][3] * w2) / a for k in range(3)]
    return (rgb[0], rgb[1], rgb[2], a * scale)


# ---------------------------------------------------------------- lab()·oklch()·color() → sRGB
_XYZ65_TO_LIN = ((3.2409699419045226, -1.537383177570094, -0.4986107602930034),
                 (-0.9692436362808796, 1.8759675015077202, 0.04155505740717559),
                 (0.05563007969699366, -0.20397695888897652, 1.0569715142428786))
_D50_TO_D65 = ((0.9554734527042182, -0.023098536874261423, 0.0632593086610217),
               (-0.028369706963208136, 1.0099954580058226, 0.021041398966943008),
               (0.012314001688319899, -0.020507696433477912, 1.3303659366080753))
_P3_TO_XYZ65 = ((0.4865709486482162, 0.26566769316909306, 0.1982172852343625),
                (0.2289745640697488, 0.6917385218365064, 0.079286914093745),
                (0.0, 0.04511338185890264, 1.043944368900976))


def _mul(m: tuple, v: list[float]) -> list[float]:
    return [r[0] * v[0] + r[1] * v[1] + r[2] * v[2] for r in m]


def _encode(lin: list[float]) -> tuple[float, float, float]:
    def f(x: float) -> float:
        a = abs(x)
        y = 12.92 * a if a <= 0.0031308 else 1.055 * a ** (1 / 2.4) - 0.055
        return 255 * min(1.0, max(0.0, y if x >= 0 else -y))
    return f(lin[0]), f(lin[1]), f(lin[2])


def _decode(c: float) -> float:
    a = abs(c)
    y = a / 12.92 if a <= 0.04045 else ((a + 0.055) / 1.055) ** 2.4
    return y if c >= 0 else -y


def _modern_color(fn: str, body: str) -> tuple[float, float, float, float] | None:
    """lab()·lch()·oklab()·oklch()·color(display-p3 …) 를 sRGB 로 (색 대비 계산용, 범위 밖은 자름)."""
    import math

    main, _, alpha_s = body.partition("/")
    toks = main.split()
    space = ""
    if fn == "color":
        if not toks:
            return None
        space, toks = toks[0], toks[1:]
    if len(toks) != 3:
        return None

    def num(t: str, pct: float = 1.0) -> float:
        t = t.strip()
        if t == "none":
            return 0.0
        if t.endswith("%"):
            return float(t[:-1]) / 100 * pct
        for unit, k in (("deg", 1.0), ("grad", 0.9), ("rad", 180 / math.pi), ("turn", 360.0)):
            if t.endswith(unit):
                return float(t[: -len(unit)]) * k
        return float(t)

    try:
        a_t = alpha_s.strip()
        alpha = 1.0 if not a_t else num(a_t, 1.0)
        if fn in ("lab", "lch"):
            L = num(toks[0], 100.0)
            if fn == "lab":
                a, b = num(toks[1], 125.0), num(toks[2], 125.0)
            else:
                c, h = num(toks[1], 150.0), math.radians(num(toks[2]))
                a, b = c * math.cos(h), c * math.sin(h)
            k, e = 24389 / 27, 216 / 24389
            fy = (L + 16) / 116
            fx, fz = fy + a / 500, fy - b / 200
            xr = fx ** 3 if fx ** 3 > e else (116 * fx - 16) / k
            yr = fy ** 3 if L > k * e else L / k
            zr = fz ** 3 if fz ** 3 > e else (116 * fz - 16) / k
            xyz50 = [xr * 0.3457 / 0.3585, yr, zr * (1 - 0.3457 - 0.3585) / 0.3585]
            r, g, bl = _encode(_mul(_XYZ65_TO_LIN, _mul(_D50_TO_D65, xyz50)))
        elif fn in ("oklab", "oklch"):
            L = num(toks[0], 1.0)
            if fn == "oklab":
                a, b = num(toks[1], 0.4), num(toks[2], 0.4)
            else:
                c, h = num(toks[1], 0.4), math.radians(num(toks[2]))
                a, b = c * math.cos(h), c * math.sin(h)
            l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
            m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
            s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
            r, g, bl = _encode([4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
                                -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
                                -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_])
        else:
            vals = [num(t, 1.0) for t in toks]
            if space == "srgb-linear":
                r, g, bl = _encode(vals)
            elif space == "display-p3":
                r, g, bl = _encode(_mul(_XYZ65_TO_LIN, _mul(_P3_TO_XYZ65, [_decode(x) for x in vals])))
            elif space in ("xyz", "xyz-d65"):
                r, g, bl = _encode(_mul(_XYZ65_TO_LIN, vals))
            elif space == "xyz-d50":
                r, g, bl = _encode(_mul(_XYZ65_TO_LIN, _mul(_D50_TO_D65, vals)))
            else:   # srgb (a98-rgb·rec2020·prophoto-rgb 도 sRGB 로 어림)
                r, g, bl = (255 * min(1.0, max(0.0, x)) for x in vals)
        return (r, g, bl, max(0.0, min(1.0, alpha)))
    except (ValueError, OverflowError, ZeroDivisionError):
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


# 브라우저(Chromium·Edge)의 '최소 글자 크기' 기본값: 사용자 기본 글자 크기를 기준으로 한(상대) 크기는 6px 아래로 작아지지 않음.
# px·pt 처럼 절대 크기로 지정했거나 절대 크기 부모의 em·% 이면 그대로 (font_size_absolute)
MIN_LOGICAL_PX = 6.0
_ABSOLUTE_UNITS = ("px", "pt", "pc", "in", "cm", "mm", "vw", "vh")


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


def font_size_absolute(value: str, parent_absolute: bool) -> bool:
    """글자 크기가 절대 크기인지 (최소 글자 크기를 적용하지 않음): px 등 절대 단위, 또는 절대 크기 부모의 em·%·smaller."""
    v = (value or "").strip().lower()
    if v in _FONT_KEYWORDS or v.endswith("rem"):
        return False
    if v.endswith(_ABSOLUTE_UNITS) or v in ("0",):
        return True
    return parent_absolute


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
        if k not in _CASE_KEEP:
            v = v.lower()   # 키워드는 대소문자 구분 없음 (DISPLAY:NONE)
        for k2, v2 in expand_value(k, v).items():
            if k2 == "background-image" and k == "background" and v2 == "none":
                out.setdefault(k2, (v2, important))
            else:
                out[k2] = (v2, important)
    return out


def expand_value(k: str, v: str) -> dict[str, str]:
    """축약 속성(background·font·overflow·inset·-webkit-text-stroke)을 개별 속성으로 펼침."""
    if k not in _CASE_KEEP and not k.startswith("--"):
        v = v.lower()
    if k == "inset":
        p = v.split() or [v]
        p = (p * 4)[:4] if len(p) == 1 else (p + p)[:4] if len(p) == 2 else (p + [p[1]])[:4] if len(p) == 3 else p[:4]
        return dict(zip(("top", "right", "bottom", "left"), p))
    if k == "-webkit-text-stroke":
        w = next((t for t in v.split() if _LEN_RE.match(t) or t in ("thin", "medium", "thick")), "")
        return {"-webkit-text-stroke-width": w} if w else {}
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
    for tok in re.findall(r"#[0-9a-f]{3,8}\b|(?:rgba?|hsla?|lab|lch|oklab|oklch|color)\([^)]*\)|\b[a-z]+\b", low):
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
    for tok in re.findall(r"#[0-9a-f]{3,8}\b|(?:rgba?|hsla?|lab|lch|oklab|oklch|color)\([^)]*\)|\b[a-z]+\b", low):
        if (parse_color(tok) is not None or tok == "currentcolor") and tok not in ("none", "repeat", "center", "top", "left", "no"):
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
    # @keyframes 이름 → {위치(0~100): {속성: 값}}
    keyframes: dict[str, dict[float, dict[str, str]]] = field(default_factory=dict)

    def _add_keyframes(self, name: str, inner: str) -> None:
        frames: dict[float, dict[str, str]] = {}
        j = 0
        while True:
            k = inner.find("{", j)
            if k == -1:
                break
            e = _match_brace(inner, k)
            decls = {p: v for p, (v, _imp) in parse_declarations(inner[k + 1:e]).items()}
            for sel in inner[j:k].split(","):
                sel = sel.strip().lower()
                pos = 0.0 if sel == "from" else 100.0 if sel == "to" else (
                    float(sel[:-1]) if re.fullmatch(r"\d+(?:\.\d+)?%", sel) else None)
                if pos is not None:
                    frames.setdefault(pos, {}).update(decls)
            j = e + 1
        name = name.strip().strip("\"'")
        if frames and name:
            self.keyframes[name] = frames

    def _add_nested(self, parent: str, body: str, base_url: str, fetch: Any, depth: int) -> None:
        """CSS 중첩 규칙 (.a { color: red; & .b { display: none } }) → 평평한 규칙으로 펼침."""
        flat: list[str] = []
        nested: list[tuple[str, str]] = []
        j, n = 0, len(body)
        while j < n:
            k = body.find("{", j)
            if k == -1:
                flat.append(body[j:])
                break
            semi = body.rfind(";", j, k)
            start = j
            if semi != -1:
                flat.append(body[j:semi + 1])
                start = semi + 1
            e = _match_brace(body, k)
            nested.append((body[start:k].strip(), body[k + 1:e]))
            j = e + 1
        decl_text = "".join(flat)
        if decl_text.strip():
            self.add(f"{parent} {{{decl_text}}}", base_url, fetch, depth)
        parents = [x.strip() for x in _split_top(parent, ",") if x.strip()]
        for pre, inner in nested:
            if pre.startswith("@"):
                m = re.match(r"@([\w-]+)\s*(.*)$", pre, re.S)
                name, cond = (m.group(1).lower(), m.group(2)) if m else ("", "")
                if name in ("media", "supports", "layer", "container") and (name != "media" or media_matches(cond)):
                    self._add_nested(parent, inner, base_url, fetch, depth)
                continue
            subs = [ns.replace("&", p) if "&" in ns else f"{p} {ns}"
                    for ns in (x.strip() for x in _split_top(pre, ",")) if ns for p in parents]
            if subs:
                self._add_nested(", ".join(subs), inner, base_url, fetch, depth)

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
                elif name in ("keyframes", "-webkit-keyframes"):
                    self._add_keyframes(prelude, inner)
                i = end + 1
                continue
            brace = css.find("{", i)
            if brace == -1:
                break
            end = _match_brace(css, brace)
            selectors = css[i:brace].strip()
            body = css[brace + 1:end]
            i = end + 1
            if "{" in body:
                if selectors:
                    self._add_nested(selectors, body, base_url, fetch, depth)
                continue
            decls = parse_declarations(body)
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
    _apply_animations(styles, sheets.keyframes)
    return styles, pseudo


_TIME_RE = re.compile(r"^(-?\d*\.?\d+)(ms|s)$")
_ANIMATED = RELEVANT - {"animation", "animation-name", "animation-duration", "animation-delay", "animation-fill-mode",
                        "animation-iteration-count", "content"}


def _apply_animations(styles: dict[Any, dict[str, str]], keyframes: dict[str, dict[float, dict[str, str]]]) -> None:
    """@keyframes 애니메이션이 페이지를 연 직후 정하는 값: 짧고 끝 상태를 유지(forwards)하면 마지막 키프레임,
    아주 길거나 무한 반복이면 첫 키프레임 (예: animation: hide 1ms forwards → opacity:0)."""
    if not keyframes:
        return
    for d in styles.values():
        if "animation" not in d and "animation-name" not in d:
            continue
        for one in _split_top(d.get("animation", ""), ",") or [""]:
            name, times, fill, infinite = "", [], "", False
            for tok in one.split():
                if tok in keyframes and not name:
                    name = tok
                elif _TIME_RE.match(tok):
                    m = _TIME_RE.match(tok)
                    times.append(float(m.group(1)) / (1000 if m.group(2) == "ms" else 1))
                elif tok in ("forwards", "backwards", "both", "none"):
                    fill = tok
                elif tok == "infinite":
                    infinite = True
            name = d.get("animation-name", name).split(",")[0].strip().strip("\"'") or name
            frames = keyframes.get(name)
            if not frames:
                continue
            dur = times[0] if times else 0.0
            delay = times[1] if len(times) > 1 else 0.0
            for k, val in (("animation-duration", None), ("animation-delay", None)):
                m = _TIME_RE.match(d.get(k, "").split(",")[0].strip())
                if m:
                    t = float(m.group(1)) / (1000 if m.group(2) == "ms" else 1)
                    dur, delay = (t, delay) if k == "animation-duration" else (dur, t)
            fill = d.get("animation-fill-mode", fill).split(",")[0].strip()
            infinite = infinite or d.get("animation-iteration-count", "").strip() == "infinite"
            if delay > 0 and fill not in ("backwards", "both"):
                continue
            if not infinite and dur <= 2.0 and fill in ("forwards", "both"):
                state = frames[max(frames)]
            elif infinite or dur > 2.0:
                state = frames.get(min(frames), {}) if min(frames) == 0.0 else {}
            else:
                continue
            for prop, val in state.items():
                if prop in _ANIMATED:
                    d[prop] = val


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
