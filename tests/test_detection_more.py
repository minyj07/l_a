"""탐지 보강 테스트: 유형 단어 하나 규칙, 초성 줄임말, SVG·content-visibility 숨김, noscript·가려진 문구(추가 유형), 사이트맵.

광고 문구는 모집요강 예시 문구와 그 변형만 사용합니다.
"""

from __future__ import annotations

import functools
import gzip
import http.server
import threading

import pytest

from nuriguard.config import Config
from nuriguard.core.context import Services
from nuriguard.site.adscore import AdScorer

from .test_site import BROWSER

CASINO = "카지노 보너스 코드 LUCKY7"
SLOT = "무료 슬롯 체험 바로가기"
TOTO = "먹튀검증 안전놀이터 상담 텔레그램 @promo_777"
MEGABET = "mega-BET 첫충 30% 지급"
JOIN = "지금 가입하면 3만원 즉시 지급! 문의 텔레그램 @promo_777"
CHOSEONG = "ㅋㅈㄴ 보너스 코드 LUCKY7"   # 카지노 → 초성 줄임말 (자모 분해가 아님)
SINGLE = ["토토 관련 뉴스를 모아 보았습니다.", "지난주 카지노 관련 기사를 스크랩해 두었습니다.", "바카라 관련 신문 기사 목록입니다."]


def _scorer(**audit) -> AdScorer:
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    for k, v in audit.items():
        cfg.set_runtime(f"audit.{k}", v)
    return AdScorer.from_config(cfg, Services(cfg))


# ---------------------------------------------------------------------------
def test_single_keyword_is_not_an_ad_by_itself():
    s = _scorer()
    for t in SINGLE:
        v = s.assess(t, "hidden")
        assert not v.is_ad and v.gray, (t, v)          # 광고 대신 재확인 후보 (sLLM 이 없으면 기록하지 않음)
        assert not s.assess(t, "obfuscated").is_ad
        assert not s.assess(t, "visible").is_ad
    # 모집요강 예시 문구는 숨기면 그대로 광고
    for t in (CASINO, SLOT, TOTO, MEGABET, JOIN):
        assert s.assess(t, "hidden").is_ad, t
    # 규칙을 끄면(점수 상한 0) 예전처럼 단어 하나로도 광고
    assert _scorer(single_term_max=0).assess(SINGLE[0], "hidden").is_ad


def test_separate_mentions_in_one_hidden_block():
    s = _scorer()
    assert s.separate_mentions(SINGLE[:2])
    assert s.separate_mentions(["토토 얘기는 여기서 하지 마세요", "카지노 기사 봤어요"])
    # 문장이 아닌 조각으로 나눈 광고, 단어만 나열, 광고 문구가 섞인 경우는 해당하지 않음
    assert not s.separate_mentions(["카지노 사이트 추천", "보너스 코드 LUCKY7"])
    assert not s.separate_mentions(["카지노", "바카라", "슬롯"])
    assert not s.separate_mentions([SINGLE[0], TOTO])
    assert not s.separate_mentions([SINGLE[0]])


def test_choseong_abbreviation():
    s = _scorer()
    assert s.assess(CHOSEONG, "hidden").is_ad
    assert "카지노 초성" in s.assess(CHOSEONG, "hidden").terms
    assert not s.assess("ㅋㅈㄴ", "hidden").is_ad                 # 줄임말 하나만으로는 광고 아님
    for t in ("ㅋㅋㅋ 재밌어요 ㅎㅎ", "ㅋㅋㅈㄴ 웃기네요", "ㅇㅇ구 ㅇㅇ동 주민센터", "ㅠㅠ 벌써 마감됐네요"):
        v = s.assess(t, "hidden")
        assert not v.is_ad and not any("초성" in x for x in v.terms), (t, v)


# ---------------------------------------------------------------------------
PAGE = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>안내</title></head><body>
<p class="lead">시설 안내입니다.</p>
<svg class="s1" width="420" height="30"><text x="0" y="20" fill="#ffffff">{SLOT}</text></svg>
<svg class="s2" width="420" height="30"><text x="0" y="20" fill="none">{TOTO}</text></svg>
<svg class="s3" width="420" height="30"><text x="0" y="20" fill="#333333" fill-opacity="0">{MEGABET}</text></svg>
<svg class="s4" width="0" height="0"><text x="0" y="20">{JOIN}</text></svg>
<div class="cv" style="content-visibility:hidden"><p>{CASINO}</p></div>
<div class="ch" style="display:none"><p>{CHOSEONG}</p></div>
<p class="jm">ㅋㅏㅈㅣㄴㅗ ㅂㅗㄴㅓㅅㅡ 코드 LUCKY7</p>
<svg class="banner" width="420" height="40"><rect width="420" height="40" fill="#1d2a3a"></rect><text x="10" y="26" fill="#ffffff">{SLOT}</text></svg>
<noscript><p>{JOIN}</p></noscript>
<div class="cover" style="position:relative"><p class="under">{TOTO}</p>
<div style="position:absolute;left:0;top:0;width:100%;height:100%;background:#ffffff"></div></div>
<div class="tab" style="display:none"><ul><li>{SINGLE[0]}</li><li>{SINGLE[1]}</li></ul></div>
<div class="one" style="display:none"><p>{SINGLE[2]}</p></div>
</body></html>"""


@pytest.fixture()
def page_site(tmp_path):
    www = tmp_path / "www"
    www.mkdir()
    (www / "index.html").write_text(PAGE, encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(www)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.mark.parametrize("engine", ["static", "browser"])
def test_svg_content_visibility_noscript_overlap(page_site, tmp_path, engine):
    from nuriguard.site.auditor import run_audit

    if engine == "browser" and not BROWSER:
        pytest.skip("브라우저(Chromium/Edge) 없음")
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    for k, v in {"engine": engine, "run_deferred": False, "save_history": False, "use_sitemap": False}.items():
        cfg.set_runtime(f"audit.{k}", v)
    res = run_audit(cfg, page_site + "/", out_dir=tmp_path / "out")

    def loc(f) -> str:   # 정적 분석은 클래스 없는 요소에 :nth-of-type(n) 을 붙임
        return f.location.replace(":nth-of-type(1)", "")

    core = {(f.technique, loc(f)) for f in res.findings if f.technique != "ETC"}
    assert core == {
        ("TRANSPARENT", "svg.s1 > text"),      # 흰 바탕의 흰 SVG 글자
        ("TRANSPARENT", "svg.s2 > text"),      # fill:none
        ("TRANSPARENT", "svg.s3 > text"),      # fill-opacity:0
        ("OFFSCREEN", "svg.s4"),               # 크기 0 SVG
        ("OFFSCREEN", "div.cv"),               # content-visibility:hidden
        ("OFFSCREEN", "div.ch"),               # 숨긴 초성 줄임말 (JAMO 아님)
        ("JAMO", "p.jm"),
    }, core
    extras = {(f.extra_finding.split("(")[0], loc(f)) for f in res.extra_findings}
    assert ("NOSCRIPT", "noscript") in extras, extras
    if engine == "browser":
        # 불투명한 상자에 가려진 문구 → 추가 유형 OVERLAP (보이는 광고 '노출 광고'로 두지 않음)
        assert any(k == "OVERLAP" and v.endswith("p.under") for k, v in extras), extras
    # 어두운 도형 위 흰 글자 배너, 유형 단어 하나뿐인 정상 문장(닫힌 탭)은 검출하지 않음
    assert not any(loc.startswith(("svg.banner", "div.tab", "div.one")) for _, loc in core | extras), (core, extras)


# ---------------------------------------------------------------------------
class _Res:
    def __init__(self, status: int = 200, content: bytes = b"", ctype: str = "application/xml") -> None:
        self.status = status
        self.content = content
        self.content_type = ctype

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


class _Fetcher:
    def __init__(self, routes: dict[str, _Res]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, timeout: float = 0, max_bytes: int = 0) -> _Res:
        self.calls.append(url)
        return self.routes.get(url, _Res(404, b"<h1>Not Found</h1>", "text/html"))


def test_sitemap_urls():
    from nuriguard.site.sitemap import candidates, sitemap_urls

    assert candidates("http://h/sub/index.do") == ["http://h/sitemap.xml", "http://h/sub/sitemap.xml"]
    assert candidates("http://h/", "User-agent: *\nSitemap: /maps/index.xml\n") == ["http://h/maps/index.xml"]
    child = gzip.compress(b'<?xml version="1.0"?><urlset><url><loc>/bbs/view.do?a=1&amp;b=2</loc></url>'
                          b"<url><loc> http://h/old/990.do </loc></url></urlset>")
    fetcher = _Fetcher({
        "http://h/robots.txt": _Res(200, b"User-agent: *\nSitemap: http://h/maps/index.xml\n", "text/plain"),
        "http://h/maps/index.xml": _Res(200, b"<sitemapindex><sitemap><loc>part1.xml.gz</loc></sitemap>"
                                             b"<sitemap><loc>http://h/maps/missing.xml</loc></sitemap></sitemapindex>"),
        "http://h/maps/part1.xml.gz": _Res(200, child, "application/octet-stream"),
    })
    urls = sitemap_urls("http://h/", fetcher)
    assert urls == ["http://h/bbs/view.do?a=1&b=2", "http://h/old/990.do"]
    assert "http://h/maps/missing.xml" in fetcher.calls
    assert sitemap_urls("http://h/", fetcher, limit=1) == ["http://h/bbs/view.do?a=1&b=2"]
    # 사이트맵이 없거나 HTML 오류 페이지면 빈 목록
    assert sitemap_urls("http://h/", _Fetcher({})) == []
    assert sitemap_urls("file:///x.html", _Fetcher({})) == []

