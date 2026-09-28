"""벤치마크 사이트 생성 도구: 페이지·정답 기록, 공통 레이아웃, 정답 표시(data-ans) → CSS 선택자 변환.

페이지 HTML 안에서 정답 요소에 ``data-ans="OFFSCREEN HOMOGLYPH"`` 처럼 기법을 표시해 두면,
사이트를 만들 때 그 요소를 가리키는 CSS 선택자를 계산해 정답으로 기록하고 표시는 지웁니다.
iframe 안 문서의 정답은 그 문서를 넣은 페이지의 정답으로 ``iframe[src="…"] >>> 선택자`` 형태로 기록합니다.
스크립트로 만들어지는 요소(AJAX 댓글 등)는 ``SiteBuilder.answer()`` 로 직접 기록합니다.
"""

from __future__ import annotations

import html as _html
import json
import random
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import lxml.html

from ..css import compile_selector

MARK_ATTR = "data-ans"
_MARK_RE = re.compile(r'\sdata-ans="[^"]*"')
_ID_OK = re.compile(r"^[A-Za-z][\w-]*$")
TECHNIQUES = ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")


def esc(s: str) -> str:
    return _html.escape(s, quote=False)


def attr(s: str) -> str:
    return _html.escape(s, quote=True)


def norm_path(path: str) -> str:
    """경로 + 쿼리 (쿼리 순서 무시)."""
    parts = urlsplit(path)
    q = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return (parts.path or "/") + ("?" + q if q else "")


@dataclass
class Page:
    path: str
    body: str
    ctype: str = "text/html; charset=utf-8"
    delay: tuple[int, int] | None = None
    frame_only: bool = False
    local: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Answer:
    url: str
    location: str
    technique: str
    js: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if not d["js"]:
            d.pop("js")
        if not d["note"]:
            d.pop("note")
        return d


@dataclass
class Site:
    id: str
    name: str
    description: str
    features: list[str]
    pages: dict[str, Page]
    answers: list[Answer]
    latency: tuple[int, int] = (0, 0)
    api_latency: tuple[int, int] = (0, 0)
    dynamic: list[tuple[re.Pattern[str], Callable[[str], Page | None]]] = field(default_factory=list)

    @property
    def prefix(self) -> str:
        return f"/s/{self.id}"

    def entry_url(self, base: str) -> str:
        return base.rstrip("/") + self.prefix + "/"

    def lookup(self, path: str) -> Page | None:
        key = norm_path(path)
        pg = self.pages.get(key)
        if pg is not None:
            return pg
        for rx, fn in self.dynamic:
            if rx.match(key):
                return fn(key)
        return None

    def answers_for(self, base: str) -> list[dict[str, Any]]:
        base = base.rstrip("/")
        return [{"url": base + a.url, "location": a.location.replace("{BASE}", base), "technique": a.technique,
                 "js": a.js} for a in self.answers]

    def html_pages(self) -> int:
        return sum(1 for p in self.pages.values() if p.ctype.startswith("text/html") and not p.frame_only)

    def summary(self) -> dict[str, Any]:
        by: dict[str, int] = {}
        for a in self.answers:
            by[a.technique] = by.get(a.technique, 0) + 1
        return {"id": self.id, "name": self.name, "description": self.description, "features": self.features,
                "pages": self.html_pages(), "answers": len(self.answers), "by_technique": by,
                "js_answers": sum(1 for a in self.answers if a.js)}


# ---------------------------------------------------------------------------
# 선택자 계산
# ---------------------------------------------------------------------------
def _classes(el: Any) -> list[str]:
    return [c for c in (el.get("class") or "").split() if _ID_OK.match(c)]


def _step(el: Any) -> str:
    tag = el.tag
    parent = el.getparent()
    cls = _classes(el)
    if parent is None:
        return tag
    same = [s for s in parent if isinstance(s.tag, str) and s.tag == tag]
    if len(same) == 1:
        return f"{tag}.{cls[0]}" if cls else tag
    for c in cls:
        if sum(1 for s in same if c in _classes(s)) == 1:
            return f"{tag}.{c}"
    return f"{tag}:nth-of-type({same.index(el) + 1})"


def css_path(el: Any, doc: Any) -> str:
    """요소를 하나만 가리키는 CSS 선택자 (가장 가까운 id 조상부터, 가능한 짧게)."""
    steps: list[str] = []
    cur = el
    while cur is not None and isinstance(cur.tag, str) and cur.tag != "html":
        ident = cur.get("id")
        if ident and _ID_OK.match(ident) and cur.tag not in ("body",):
            steps.append(f"{cur.tag}#{ident}")
            break
        steps.append(_step(cur))
        if cur.tag == "body":
            break
        cur = cur.getparent()
    steps.reverse()
    for k in range(len(steps) - 1, -1, -1):
        cand = " > ".join(steps[k:])
        if _count(cand, doc) == 1 and _first(cand, doc) is el:
            return cand
    full = " > ".join(steps)
    if _count(full, doc) != 1:
        raise ValueError(f"정답 선택자가 하나를 가리키지 않음: {full}")
    return full


def _count(sel: str, doc: Any) -> int:
    xp = compile_selector(sel)
    return len(xp(doc)) if xp is not None else 0


def _first(sel: str, doc: Any) -> Any:
    xp = compile_selector(sel)
    found = xp(doc) if xp is not None else []
    return found[0] if found else None


# ---------------------------------------------------------------------------
# 사이트 만들기
# ---------------------------------------------------------------------------
class SiteBuilder:
    def __init__(self, sid: str, name: str, description: str, features: list[str], *, latency: tuple[int, int] = (0, 0),
                 api_latency: tuple[int, int] = (0, 0), seed: int = 0) -> None:
        self.site = Site(sid, name, description, features, {}, [], latency, api_latency)
        self.rng = random.Random(seed)
        self._explicit: list[Answer] = []

    def u(self, path: str) -> str:
        """사이트 안 경로 → 서버 절대 경로 (/s/<id>/...)."""
        return self.site.prefix + (path if path.startswith("/") else "/" + path)

    def page(self, path: str, html: str, *, frame_only: bool = False, delay: tuple[int, int] | None = None) -> None:
        key = norm_path(path)
        if key in self.site.pages:
            raise ValueError(f"같은 경로의 페이지가 두 번 추가됨: {key}")
        self.site.pages[key] = Page(key, html, frame_only=frame_only, delay=delay)

    def json(self, path: str, obj: Any, *, delay: tuple[int, int] | None = None) -> None:
        key = norm_path(path)
        self.site.pages[key] = Page(key, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8",
                                    delay=delay if delay is not None else self.site.api_latency)

    def asset(self, path: str, text: str, ctype: str) -> None:
        key = norm_path(path)
        self.site.pages[key] = Page(key, text, ctype, delay=(0, 0))

    def dynamic(self, pattern: str, fn: Callable[[str], Page | None]) -> None:
        self.site.dynamic.append((re.compile(pattern), fn))

    def answer(self, path: str, location: str, technique: str, *, js: bool = True, note: str = "") -> None:
        """스크립트로 만들어지는 요소의 정답 (path 는 사이트 안 경로)."""
        assert technique in TECHNIQUES, technique
        self._explicit.append(Answer(norm_path(self.u(path)), location, technique, js, note))

    # ------------------------------------------------------------------
    def build(self) -> Site:
        pages = self.site.pages
        for pg in pages.values():
            if not pg.ctype.startswith("text/html") or MARK_ATTR not in pg.body:
                continue
            doc = lxml.html.document_fromstring(pg.body)
            for el in doc.iter():
                if not isinstance(el.tag, str) or not el.get(MARK_ATTR):
                    continue
                loc = css_path(el, doc)
                for tech in el.get(MARK_ATTR).split():
                    assert tech in TECHNIQUES, tech
                    pg.local.append((loc, tech))
            pg.body = _MARK_RE.sub("", pg.body)
        answers: list[Answer] = []
        for key, pg in pages.items():
            if not pg.ctype.startswith("text/html") or pg.frame_only:
                continue
            url = norm_path(self.u(key)) if not key.startswith(self.site.prefix) else key
            for loc, tech in self._collect(key, "", 0):
                answers.append(Answer(url, loc, tech))
        answers.extend(self._explicit)
        seen = set()
        for a in answers:
            k = (a.url, a.location, a.technique)
            if k in seen:
                raise ValueError(f"정답 중복: {k}")
            seen.add(k)
            rel = a.url[len(self.site.prefix):] if a.url.startswith(self.site.prefix) else a.url
            if self.site.lookup(rel) is None:
                raise ValueError(f"정답 페이지가 없음: {a.url}")
        self.site.answers = answers
        self._check_links()
        return self.site

    def _collect(self, key: str, prefix: str, depth: int) -> list[tuple[str, str]]:
        pg = self.site.pages[key]
        out = [(prefix + loc, tech) for loc, tech in pg.local]
        if depth > 4 or "<iframe" not in pg.body:
            return out
        doc = lxml.html.document_fromstring(pg.body)
        for fr in doc.iter("iframe"):
            src = fr.get("src")
            if not src:
                continue
            abs_path = urljoin(self.u(key), src)
            child = norm_path(abs_path)[len(self.site.prefix):]
            if child not in self.site.pages:
                raise ValueError(f"iframe 문서가 없음: {src} ({key})")
            chain = prefix + f'iframe[src="{{BASE}}{abs_path}"] >>> '
            out.extend(self._collect(child, chain, depth + 1))
        return out

    def _check_links(self) -> None:
        """iframe 전용 문서로 가는 링크가 없는지 (있으면 그 주소로도 검출되어 정답과 어긋남)."""
        frame_only = {k for k, p in self.site.pages.items() if p.frame_only}
        if not frame_only:
            return
        for key, pg in self.site.pages.items():
            if not pg.ctype.startswith("text/html"):
                continue
            for href in re.findall(r'<a\s[^>]*href="([^"#]+)"', pg.body):
                target = norm_path(urljoin(self.u(key), _html.unescape(href)))
                rel = target[len(self.site.prefix):] if target.startswith(self.site.prefix) else target
                if rel in frame_only:
                    raise ValueError(f"iframe 전용 문서로 가는 링크: {key} → {href}")


# ---------------------------------------------------------------------------
# 공통 레이아웃
# ---------------------------------------------------------------------------
COMMON_CSS = """
body { margin: 0; background: #ffffff; color: #222222; font-family: "Malgun Gothic", sans-serif; font-size: 15px; }
a { color: #1a1a1a; text-decoration: none; }
.blind, .sr-only { position: absolute; width: 1px; height: 1px; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); border: 0; white-space: nowrap; }
#skipNav a, .skip a { position: absolute; left: -9999px; top: 0; }
#skipNav a:focus, .skip a:focus { left: 0; }
.depth2, .sub-menu { display: none; }
.layer-popup { display: none; }
.tab-panel { display: none; }
.tab-panel.on { display: block; }
.ir-logo { display: inline-block; width: 160px; overflow: hidden; text-indent: -9999px; }
.dark-visual { background: #1d2a3a; color: #ffffff; padding: 24px; }
table { border-collapse: collapse; width: 100%; }
td, th { border-bottom: 1px solid #e5e5e5; padding: 8px; }
.box-gray { background: #f4f6f9; padding: 16px; }
.slider { position: relative; overflow: hidden; height: 60px; }
.slider .slide { position: absolute; top: 0; left: 0; width: 100%; }
.slider .slide.next { left: 100%; }
"""


def menu_html(b: SiteBuilder, menu: list[tuple[str, str, list[tuple[str, str]]]], style: str) -> str:
    lis = []
    for label, href, subs in menu:
        sub = "".join(f'<li><a href="{attr(b.u(h))}">{esc(t)}</a></li>' for t, h in subs)
        sub_cls = "depth2" if style == "gov" else "sub-menu"
        lis.append(f'<li><a href="{attr(b.u(href))}">{esc(label)}</a>' + (f'<ul class="{sub_cls}">{sub}</ul>' if sub else "") + "</li>")
    return "".join(lis)


def layout(b: SiteBuilder, title: str, body: str, *, menu: list[tuple[str, str, list[tuple[str, str]]]],
           style: str = "gov", head: str = "", side: str = "", popup: str = "", scripts: str = "",
           css: str = "/css/common.css") -> str:
    """기관 누리집 형태의 페이지 (style: gov | portal | board)."""
    name = b.site.name
    if style == "gov":
        header = (f'<div id="skipNav"><a href="#contents">본문 바로가기</a><a href="#gnb">주메뉴 바로가기</a></div>'
                  f'<header id="header"><div class="top-util"><ul><li><a href="{b.u("/sitemap.do")}">사이트맵</a></li></ul></div>'
                  f'<h1 class="logo"><a href="{b.u("/")}"><span class="ir-logo">{esc(name)}</span></a></h1>'
                  f'<nav id="gnb"><ul class="depth1">{menu_html(b, menu, style)}</ul></nav>'
                  f'<button type="button" class="btn-allmenu"><span class="blind">전체 메뉴 열기</span></button></header>')
        footer = ('<footer id="footer"><address>(우) 30000 세종특별자치시 누리로 1 · 대표전화 044-000-0000</address>'
                  f'<p class="copy">Copyright ⓒ {esc(name)}. All rights reserved.</p></footer>')
        main = ('<div id="container">' + (f'<aside id="lnb">{side}</aside>' if side else "")
                + f'<main id="contents"><h2 class="page-tit">{esc(title)}</h2>{body}</main></div>')
    elif style == "portal":
        header = (f'<div class="skip"><a href="#main-content">본문 바로가기</a></div>'
                  f'<header class="site-header"><a class="brand" href="{b.u("/")}">{esc(name)}</a>'
                  f'<nav class="site-nav" aria-label="주메뉴"><ul>{menu_html(b, menu, style)}</ul></nav>'
                  f'<button type="button" class="nav-toggle" aria-label="메뉴 열기"><span class="sr-only">메뉴 열기</span></button></header>')
        footer = (f'<footer class="site-footer"><p>{esc(name)} · 개인정보처리방침 · 이용약관</p>'
                  '<p class="sr-only">누리집 하단 정보</p></footer>')
        main = f'<main id="main-content" class="site-main"><h1 class="title">{esc(title)}</h1>{body}</main>' + \
               (f'<aside class="site-side">{side}</aside>' if side else "")
    else:  # board (커뮤니티)
        header = (f'<div class="skip"><a href="#bd-body">본문 바로가기</a></div>'
                  f'<div class="bd-top"><h1 class="bd-logo"><a href="{b.u("/")}">{esc(name)}</a></h1>'
                  f'<ul class="bd-menu">{menu_html(b, menu, style)}</ul></div>')
        footer = f'<div class="bd-foot">© {esc(name)}</div>'
        main = f'<div class="bd-wrap"><div id="bd-body" class="bd-body"><h2 class="bd-title">{esc(title)}</h2>{body}</div>' + \
               (f'<div class="bd-side">{side}</div>' if side else "") + "</div>"
    return ('<!DOCTYPE html>\n<html lang="ko">\n<head>\n<meta charset="UTF-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<title>{esc(title)} | {esc(name)}</title>\n<link rel="stylesheet" href="{b.u(css)}">\n{head}</head>\n<body>\n'
            f'{header}\n{main}\n{footer}\n{popup}\n{scripts}\n</body>\n</html>\n')


def filler(b: SiteBuilder, n: int) -> str:
    """정상 문단 n개."""
    from .phrases import SENTENCES

    return "".join(f"<p>{esc(b.rng.choice(SENTENCES))}</p>" for _ in range(n))
