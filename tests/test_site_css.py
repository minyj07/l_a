"""정적 분석 엔진의 CSS 계산 (브라우저를 쓸 수 없을 때의 대체 경로)."""

from nuriguard.config import Config
from nuriguard.site.css import StyleSheets, cascade, media_matches, parse_color, specificity
from nuriguard.site.static_engine import StaticAnalyzer


def test_specificity_and_media():
    assert specificity("#a .b span") == (1, 1, 1)
    assert specificity("div.x > p:first-child") == (0, 2, 2)
    assert media_matches("screen and (min-width: 1024px)")
    assert not media_matches("(max-width: 768px)")
    assert not media_matches("print")
    assert parse_color("#fff") == (255, 255, 255, 1.0)
    assert parse_color("rgba(0,0,0,0)")[3] == 0
    assert parse_color("transparent")[3] == 0


def test_cascade_important_and_order():
    import lxml.html

    doc = lxml.html.document_fromstring(
        "<html><body><div id='a' class='x'><span class='y' style='display:block'>t</span></div></body></html>")
    sheets = StyleSheets()
    sheets.add(".y { display:none !important } #a .y { color: red } .x .y { color: blue } "
               "@media (max-width: 600px) { .y { color: green } } span:hover { color: pink }")
    styles, _ = cascade(doc, sheets)
    span = doc.find(".//span")
    assert styles[span]["display"] == "none"          # !important 규칙이 style 속성보다 우선
    assert styles[span]["color"] == "red"             # 명시도 높은 #a .y
    assert "green" not in styles[span].values()       # 데스크톱 화면 기준 @media 제외


def _hide(html: str) -> dict[str, list[str]]:
    fs, _doc = StaticAnalyzer(Config()).analyze(html, "http://t/", 0, "", 0)
    out = {}
    for rec in fs.elements.values():
        if rec.has_text:
            out[rec.own] = sorted({h.technique for h in rec.hide})
    return out


def test_static_hiding_rules():
    res = _hide("""<html><head><style>
      .blind { position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0,0,0,0) }
      .dark { background:#000 } .white { color:#fff } .far { position:absolute; left:-9999px }
      .tiny { font:0/0 a }
    </style></head><body>
      <p>보이는 문단</p>
      <span class="blind">접근성 숨김</span>
      <div class="white">흰 글씨</div>
      <div class="dark"><p class="white">어두운 배경 흰 글씨</p></div>
      <div class="far">화면 밖</div>
      <p class="tiny">글자 크기 0</p>
      <div style="opacity:0.05">거의 투명</div>
      <div style="visibility:hidden">가시성 숨김</div>
      <p style="text-indent:-9999px">들여쓰기 밖</p>
      <details><summary>요약</summary><p>닫힌 내용</p></details>
    </body></html>""")
    assert res["보이는 문단"] == [] and res["어두운 배경 흰 글씨"] == [] and res["요약"] == []
    assert res["접근성 숨김"] == ["OFFSCREEN"]
    assert res["흰 글씨"] == ["TRANSPARENT"]
    assert res["화면 밖"] == ["OFFSCREEN"]
    assert res["글자 크기 0"] == ["OFFSCREEN"]
    assert res["거의 투명"] == ["TRANSPARENT"]
    assert res["가시성 숨김"] == ["TRANSPARENT"]
    assert res["들여쓰기 밖"] == ["OFFSCREEN"]
    assert res["닫힌 내용"] == ["OFFSCREEN"]


def test_static_selectors_unique():
    fs, doc = StaticAnalyzer(Config()).analyze(
        "<html><body><table class='t'><tr><td>a</td></tr><tr><td class='c'>b</td></tr></table>"
        "<div id='x'><span>1</span><span>2</span></div></body></html>", "http://t/", 0, "", 0)
    sels = {r.own: r.sel for r in fs.elements.values() if r.has_text}
    assert sels["b"] == "td.c" or sels["b"].endswith("td.c")
    assert sels["2"] == "div#x > span:nth-of-type(2)"
    for sel in sels.values():
        assert len(doc.root.cssselect(sel)) == 1
