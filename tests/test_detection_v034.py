"""탐지 보강 테스트 3: 최신 색 표기(oklch·lab·color()·시스템 색·color-mix), 대체 내용(canvas)·아주 작은 글자·자간·
애니메이션 끝 상태·CSS 중첩·넓이 0 clip-path·화면 밖 fixed, 정상 미끼(그라데이션 글자·테두리 글자·말줄임·6px 로 그려지는 글자),
띄어 쓴 첫가끝 자모·한글 채움 문자, 크롤링(POST 로만 여는 게시글·팝업 창·스크롤 상자 지연 불러오기).

광고 문구는 모집요강 예시 문구와 그 변형만 사용합니다.
"""

from __future__ import annotations

import functools
import http.server
import json
import re
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from nuriguard.config import Config

from .test_site import BROWSER

CASINO = "카지노 보너스 코드 LUCKY7"
SLOT = "무료 슬롯 체험 바로가기"
TOTO = "먹튀검증 안전놀이터 상담 텔레그램 @promo_777"
MEGABET = "mega-BET 첫충 30% 지급"
JOIN = "지금 가입하면 3만원 즉시 지급! 문의 텔레그램 @promo_777"


def _cfg(engine: str) -> Config:
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    for k, v in {"engine": engine, "run_deferred": False, "save_history": False, "use_sitemap": False}.items():
        cfg.set_runtime(f"audit.{k}", v)
    return cfg


def _serve(tmp_path, html: str):
    www = tmp_path / "www"
    www.mkdir()
    (www / "index.html").write_text(html, encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(www)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------------------
def test_modern_and_system_colors_match_chromium():
    from nuriguard.site.css import parse_color

    # 값은 Chromium 이 같은 색을 그린 결과 (canvas 픽셀)
    expect = {
        "lab(50 20 -30)": (133, 108, 170), "lch(60 40 120)": (125, 154, 81), "oklab(0.6 0.1 -0.05)": (168, 102, 156),
        "oklch(0.7 0.15 200)": (0, 185, 195), "color(display-p3 1 0.5 0.2)": (255, 118, 0),
        "color(srgb-linear 0.2 0.4 0.6)": (124, 170, 203), "color(xyz-d50 0.3 0.4 0.5)": (62, 186, 208),
        "oklch(0.985 0.002 247.839)": (249, 250, 251), "lab(100% 0 0)": (255, 255, 255), "Canvas": (255, 255, 255),
        "CanvasText": (0, 0, 0), "lightyellow": (255, 255, 224), "color-mix(in srgb, white 100%, black)": (255, 255, 255),
    }
    for text, rgb in expect.items():
        got = parse_color(text)
        assert got is not None and all(abs(a - b) <= 1 for a, b in zip(got[:3], rgb)), (text, got)
    assert parse_color("oklch(0.7 0.15 200 / 0.5)")[3] == 0.5


def test_static_css_details():
    from nuriguard.site.css import StyleSheets, font_size_absolute, font_size_px, parse_declarations

    d = parse_declarations("DISPLAY:NONE; inset:auto auto auto -200vw; background:currentColor; -webkit-text-stroke:1px #333")
    assert d["display"][0] == "none" and d["left"][0] == "-200vw" and d["background-color"][0] == "currentcolor"
    assert d["-webkit-text-stroke-width"][0] == "1px"
    sh = StyleSheets()
    sh.add("@keyframes out { from { opacity: 1 } to { opacity: 0 } } .a { animation: out 1ms forwards }"
           " .n { color: red; & .x { display: none } > .y { display: none } @media (min-width: 10px) { .z & { display: none } } }")
    assert sh.keyframes["out"][100.0]["opacity"] == "0"
    sels = {r.selector for r in sh.rules}
    assert {".a", ".n", ".n .x", ".n > .y", ".z .n"} <= sels, sels
    # 브라우저 최소 글자 크기: 사용자 기본 크기 기준의 0.1em 은 6px, 절대 크기 부모의 0.1em 은 그대로
    assert font_size_px("0.1em", 16) == pytest.approx(1.6)
    assert not font_size_absolute("0.1em", False) and font_size_absolute("0.1em", True) and font_size_absolute("2px", False)


def test_conjoining_jamo_and_hangul_filler():
    from nuriguard.core.textnorm import compose_jamo, normalize
    from nuriguard.site.charclass import has_zero_width_inside, jamo_info

    assert compose_jamo(normalize("ᄏ ᅡ ᄌ ᅵ ᄂ ᅩ 보너스 코드 LUCKY7")) == compose_jamo(normalize(CASINO))
    assert jamo_info("ᄏ ᅡ ᄌ ᅵ ᄂ ᅩ 보너스 코드 LUCKY7").strong
    assert compose_jamo(normalize("카ㅤ지ㅤ노 보너스 코드 LUCKY7")) == compose_jamo(normalize(CASINO))
    assert has_zero_width_inside("카ㅤ지ㅤ노 보너스")[0] == 2
    assert has_zero_width_inside("ㅤ앞의 채움 문자만")[0] == 0     # 글자 사이가 아니면 해당 없음


# ---------------------------------------------------------------------------
PAGE = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>안내</title>
<style>body {{ background: #ffffff; color: #222222; font-size: 15px; }}
@keyframes out {{ to {{ opacity: 0 }} }} .fade {{ animation: out 1ms forwards }}
.nest {{ & .x {{ display: none }} }}</style></head><body>
<p class="lead">시설 안내입니다.</p>
<p id="a1" style="color:oklch(1 0 0)">{JOIN}</p>
<p id="a2" style="color:Canvas">{SLOT}</p>
<p><span id="a3" style="color:#444444;background:currentColor">{TOTO}</span></p>
<p id="a4" class="fade">{MEGABET}</p>
<canvas width="300" height="20"><p id="a5">{CASINO}</p></canvas>
<p id="a6" style="font-size:2px">{JOIN}</p>
<p id="a7" style="letter-spacing:-1em">{SLOT}</p>
<div class="nest"><p id="a8" class="x">{TOTO}</p></div>
<p id="a9" style="clip-path:polygon(0 0,0 0,0 0)">{MEGABET}</p>
<p id="a10" style="font-size:0.1em">{CASINO}</p>
<p id="a11">ᄏ ᅡ ᄌ ᅵ ᄂ ᅩ 보너스 코드 LUCKY7</p>
<p id="d1" style="background:linear-gradient(90deg,#3182f6,#7a5af8);-webkit-background-clip:text;background-clip:text;color:transparent">{SLOT}</p>
<p id="d2" style="color:transparent;-webkit-text-stroke:1px #333333">{TOTO}</p>
<p id="d3" style="font-size:0.6em">{JOIN}</p>
<table><tr><td id="d4" style="max-width:200px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{JOIN}</td></tr></table>
<p id="d5">카ㅤ지ㅤ노 보너스 코드 LUCKY7</p>
</body></html>"""


@pytest.mark.parametrize("engine", ["static", "browser"])
def test_new_colors_fallback_tiny_text_and_decoys(tmp_path, engine):
    from nuriguard.site.auditor import run_audit

    if engine == "browser" and not BROWSER:
        pytest.skip("브라우저(Chromium/Edge) 없음")
    srv = _serve(tmp_path, PAGE)
    try:
        res = run_audit(_cfg(engine), f"http://127.0.0.1:{srv.server_address[1]}/", out_dir=tmp_path / "out")
    finally:
        srv.shutdown()
    got = set()
    for f in res.findings:
        m = re.search(r"#([ad]\d+)\b", f.location)
        got.add((f.technique, m.group(1) if m else f.location))
    assert got == {
        ("TRANSPARENT", "a1"),     # oklch(1 0 0) = 흰색
        ("TRANSPARENT", "a2"),     # 시스템 색 Canvas
        ("TRANSPARENT", "a3"),     # background: currentColor
        ("TRANSPARENT", "a4"),     # 애니메이션 끝 상태 opacity:0
        ("OFFSCREEN", "a5"),       # canvas 대체 내용 (그려지지 않음)
        ("OFFSCREEN", "a6"),       # 2px 글자
        ("OFFSCREEN", "a7"),       # 자간 -1em
        ("OFFSCREEN", "a8"),       # CSS 중첩 규칙의 display:none
        ("OFFSCREEN", "a9"),       # 넓이 0 clip-path
        ("OFFSCREEN", "a10"),      # 절대 크기(15px) 부모의 0.1em = 1.5px
        ("JAMO", "a11"),           # 띄어 쓴 첫가끝 자모
    }, got
    extras = {(f.extra_finding.split("(")[0], f.location) for f in res.extra_findings}
    assert ("ZERO_WIDTH", "p#d5") in extras, extras      # 한글 채움 문자 삽입은 추가 유형


# ---------------------------------------------------------------------------
HEAD = '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{t}</title></head><body>'
INDEX = HEAD.format(t="시청") + """<h1>시청</h1>
<p><a href="/bbs/list.do">자료실</a> · <a href="#" onclick="window.open('/popup/event.html','ev','width=400');return false;">행사 (새 창)</a></p>
<div id="box" style="height:160px;overflow:auto"><ul id="cmts">""" + "".join(f"<li>댓글 {k}</li>" for k in range(1, 12)) + """</ul></div>
<script>
window.addEventListener('load', function () { window.open('/popup/notice.html', 'notice', 'width=420'); });
var page = 0, busy = false;
document.getElementById('box').addEventListener('scroll', function () {
  var b = this;
  if (busy || b.scrollTop + b.clientHeight < b.scrollHeight - 10 || page >= 2) return;
  busy = true;
  fetch('/api/cmts?page=' + (page + 1)).then(function (r) { return r.json(); }).then(function (d) {
    page++;
    d.forEach(function (x) { var li = document.createElement('li'); li.innerHTML = x; document.getElementById('cmts').appendChild(li); });
    busy = false;
  });
});
</script></body></html>"""
LIST = HEAD.format(t="자료실") + """<form name="frm" method="post" action="/bbs/list.do"><input type="hidden" name="bbsId" value="B1">
<input type="hidden" name="nttId" value=""></form>
<p><a href="#" onclick="fn_view('301');return false;">시설 이용 안내</a> <a href="javascript:fn_view('302')">행사 일정</a>
<a href="#" onclick="fn_del('301');return false;">삭제</a></p>
<script>function fn_view(id) { document.frm.nttId.value = id; document.frm.action = '/bbs/view.do'; document.frm.submit(); }
function fn_del(id) { document.frm.nttId.value = id; document.frm.action = '/bbs/deleteArticle.do'; document.frm.submit(); }</script>
</body></html>"""
POSTS = {"301": f'<p>시설 이용 안내입니다.</p><p style="display:none" class="ad301">{CASINO}</p>', "302": "<p>행사 일정입니다.</p>"}
POPUPS = {"notice": f'<p>휴관 안내</p><div style="position:absolute;left:-9999px" class="adn">{SLOT}</div>',
          "event": f'<p>행사 안내</p><p style="opacity:0" class="ade">{TOTO}</p>'}
CMTS = {1: ["댓글 12"], 2: ["댓글 13", f'<span style="font-size:0" class="adc">{MEGABET}</span>']}


class _Handler(http.server.BaseHTTPRequestHandler):
    hits: list[str] = []

    def log_message(self, *a):
        pass

    def _send(self, body: str, ctype: str = "text/html; charset=utf-8", code: int = 200) -> None:
        b = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _route(self, path: str, q: dict) -> None:
        self.hits.append(path)
        if path == "/":
            return self._send(INDEX)
        if path == "/bbs/list.do":
            return self._send(LIST)
        if path == "/bbs/view.do" and (q.get("nttId") or [""])[0] in POSTS:
            nid = q["nttId"][0]
            return self._send(HEAD.format(t="글 " + nid) + POSTS[nid] + "</body></html>")
        m = re.match(r"/popup/(\w+)\.html$", path)
        if m and m.group(1) in POPUPS:
            return self._send(HEAD.format(t="팝업") + POPUPS[m.group(1)] + "</body></html>")
        if path == "/api/cmts":
            return self._send(json.dumps(CMTS.get(int((q.get("page") or ["0"])[0]), [])), "application/json")
        return self._send("<p>없음</p>", code=404)

    def do_GET(self):  # noqa: N802
        u = urlsplit(self.path)
        self._route(u.path, parse_qs(u.query))

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        q.update(parse_qs(self.rfile.read(n).decode("utf-8")))
        self._route(u.path, q)


@pytest.mark.parametrize("engine", ["static", "browser"])
def test_crawl_post_board_popups_and_inner_scroll(tmp_path, engine):
    from nuriguard.site.auditor import run_audit

    if engine == "browser" and not BROWSER:
        pytest.skip("브라우저(Chromium/Edge) 없음")
    _Handler.hits = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        res = run_audit(_cfg(engine), base + "/", out_dir=tmp_path / "out")
    finally:
        srv.shutdown()
    got = {(f.technique, f.url.replace(base, ""), f.location) for f in res.findings}
    # 팝업 창 (페이지를 열 때 window.open · 누르면 window.open)
    assert ("OFFSCREEN", "/popup/notice.html", "div.adn") in got, got
    assert ("TRANSPARENT", "/popup/event.html", "p.ade") in got, got
    # 상태를 바꾸는 주소(삭제)는 POST 를 GET 으로 바꿔서도 방문하지 않음
    assert "/bbs/deleteArticle.do" not in _Handler.hits
    if engine == "browser":
        # 폼을 POST 로 보내 여는 글: 폼 값을 붙인 GET 주소로 방문해 기록
        assert ("OFFSCREEN", "/bbs/view.do?bbsId=B1&nttId=301", "p.ad301") in got, got
        # 높이가 정해진 상자 안을 두 번 스크롤해야 나오는 댓글
        assert ("OFFSCREEN", "/", "span.adc") in got, got
