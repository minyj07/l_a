"""탐지 보강 테스트 2: 변형·겹침 숨김(scale·rotateY·겹친 투명도·zoom·마스크·한 가지 색 그라데이션·옛 표현 속성·CSS 변수),
닮은꼴 문자(악센트·원 한글·체로키), 세션 ID 주소, 오탐 방지(90도 회전·잘림 상자 밖으로 나온 absolute 요소).

광고 문구는 모집요강 예시 문구와 그 변형만 사용합니다.
"""

from __future__ import annotations

import functools
import http.server
import re
import threading

import pytest

from nuriguard.config import Config

from .test_site import BROWSER

CASINO = "카지노 보너스 코드 LUCKY7"
SLOT = "무료 슬롯 체험 바로가기"
TOTO = "먹튀검증 안전놀이터 상담 텔레그램 @promo_777"
MEGABET = "mega-BET 첫충 30% 지급"
JOIN = "지금 가입하면 3만원 즉시 지급! 문의 텔레그램 @promo_777"


# ---------------------------------------------------------------------------
def test_session_id_is_stripped_from_urls():
    from nuriguard.site.urls import alias_key, compare_key, normalize_link, strip_fragment

    u = "http://h/cop/bbs/selectBoardList.do;jsessionid=8F3A1B2C9D0E.node1?bbsId=B1&pageIndex=1#top"
    assert strip_fragment(u) == "http://h/cop/bbs/selectBoardList.do?bbsId=B1&pageIndex=1"
    assert normalize_link("view.do;JSESSIONID=abc?nttId=3", "http://h/cop/bbs/list.do") == "http://h/cop/bbs/view.do?nttId=3"
    assert compare_key(u) == compare_key("http://h/cop/bbs/selectBoardList.do?pageIndex=1&bbsId=B1")
    assert alias_key(u) == alias_key("http://h/cop/bbs/selectBoardList.do?bbsId=B1")
    assert strip_fragment("http://h/a.php?PHPSESSID=xyz&id=2") == "http://h/a.php?id=2"
    # 세션 ID 가 아닌 경로 매개변수·쿼리는 그대로
    assert strip_fragment("http://h/a;v=1?sid=3") == "http://h/a;v=1?sid=3"


def test_lookalike_letters_normalize_and_count():
    from nuriguard.core.textnorm import normalize
    from nuriguard.site.charclass import confusables

    assert normalize("mégà-BÉT 첫충 30% 지급") == normalize(MEGABET)
    assert normalize("ᎷᎬᏀᎪ-ᏴᎬᎢ 첫충 30% 지급") == normalize(MEGABET)      # 체로키
    assert normalize("ꓟꓰꓖꓮ-ꓐꓰꓔ 첫충 30% 지급") == normalize(MEGABET)      # 리수
    assert normalize("㉸지노 보너스 코드 LUCKY7") == normalize(CASINO)       # 원 안의 한글
    assert confusables("mégà-BÉT 첫충 30% 지급").strong
    assert confusables("ᎷᎬᏀᎪ-ᏴᎬᎢ 첫충 30% 지급").strong
    circled = confusables("㉸지노 보너스 코드 LUCKY7")
    assert circled.any and not circled.strong          # 정규화로 키워드가 드러날 때만 위장
    # 악센트 하나뿐인 외래어·회사명((주))은 그 자체로 위장 아님
    for t in ("Café 이용 안내", "Pokémon 캐릭터 저작권 안내", "㈜한국관광공사 협력 사업 안내"):
        assert not confusables(t).strong, t


# ---------------------------------------------------------------------------
PAGE = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>안내</title>
<style>body {{ background: #ffffff; color: #222222; }}</style></head><body>
<p class="lead">시설 안내입니다.</p>
<p id="t1" style="scale:0">{JOIN}</p>
<p id="t2" style="transform:rotateY(90deg)">{SLOT}</p>
<div id="t3" style="opacity:0.3"><div id="t3b" style="opacity:0.3"><p>{TOTO}</p></div></div>
<p id="t4" style="zoom:0.01">{MEGABET}</p>
<div style="background:linear-gradient(#ffffff,#ffffff)"><p id="t5" style="color:#ffffff">{CASINO}</p></div>
<p id="t6" style="-webkit-mask-image:linear-gradient(transparent,transparent);mask-image:linear-gradient(transparent,transparent)">{SLOT}</p>
<p><font id="t7" color="#ffffff">{TOTO}</font></p>
<div id="t8" style="--ad-c:#ffffff;color:var(--ad-c)">{JOIN}</div>
<p id="t9">ᎷᎬᏀᎪ-ᏴᎬᎢ 첫충 30% 지급</p>
<p id="t10">㉸지노 보너스 코드 LUCKY7</p>
<p id="d1" style="width:320px;transform:rotate(90deg);margin:200px 0">{SLOT}</p>
<div id="d2" style="opacity:0.5"><p style="opacity:0.5">{MEGABET}</p></div>
<div style="height:0;overflow:hidden"><p id="d3" style="position:absolute;top:150px;right:20px">{CASINO}</p></div>
<p id="d4">Café 이용 안내 · ㈜한국관광공사 협력 사업 안내</p>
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
def test_transform_opacity_mask_and_legacy_hiding(page_site, tmp_path, engine):
    from nuriguard.site.auditor import run_audit

    if engine == "browser" and not BROWSER:
        pytest.skip("브라우저(Chromium/Edge) 없음")
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    for k, v in {"engine": engine, "run_deferred": False, "save_history": False, "use_sitemap": False}.items():
        cfg.set_runtime(f"audit.{k}", v)
    res = run_audit(cfg, page_site + "/", out_dir=tmp_path / "out")
    got = set()
    for f in res.findings:
        m = re.search(r"#([td]\d+b?)\b", f.location)
        got.add((f.technique, m.group(1) if m else f.location))
    assert got == {
        ("OFFSCREEN", "t1"),       # scale:0
        ("OFFSCREEN", "t2"),       # rotateY(90deg) - 옆에서 본 글
        ("TRANSPARENT", "t3b"),    # 0.3 안의 0.3 = 0.09
        ("OFFSCREEN", "t4"),       # zoom:0.01
        ("TRANSPARENT", "t5"),     # 흰 그라데이션 위 흰 글자
        ("TRANSPARENT", "t6"),     # 완전히 투명한 마스크
        ("TRANSPARENT", "t7"),     # <font color="#ffffff">
        ("TRANSPARENT", "t8"),     # CSS 변수
        ("HOMOGLYPH", "t9"),       # 체로키 문자
        ("HOMOGLYPH", "t10"),      # 원 안의 한글
    }, got
