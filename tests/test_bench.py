"""벤치마크 사이트·추천 설정 찾기 테스트."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import lxml.html
import pytest

from nuriguard.config import Config
from nuriguard.site import bench
from nuriguard.site.css import compile_selector
from nuriguard.site.urls import date_step

from .test_site import BROWSER


def _cfg(**audit) -> Config:
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    for k, v in audit.items():
        cfg.set_runtime(f"audit.{k}", v)
    return cfg


@pytest.fixture(scope="module")
def server():
    srv = bench.start(latency=False)
    yield srv
    srv.shutdown()


# ---------------------------------------------------------------------------
def test_sites_and_answers_are_consistent():
    sites = bench.all_sites()
    assert set(sites) == {"gov", "egov", "frames", "css", "text", "community", "large", "clean"}
    assert sum(len(s.answers) for s in sites.values()) >= 100
    assert not sites["clean"].answers
    techs = {a.technique for s in sites.values() for a in s.answers}
    assert techs == {"HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN"}
    for sid, site in sites.items():
        for a in site.answers:
            page = site.lookup(a.url[len(site.prefix):])
            assert page is not None, (sid, a)
            if a.js or ">>>" in a.location:
                continue
            # 정적 HTML 에서 정답 선택자가 요소 하나만 가리킴 (표시 속성은 지워짐)
            doc = lxml.html.document_fromstring(page.body)
            found = compile_selector(a.location)(doc)
            assert len(found) == 1, (sid, a)
            assert "data-ans" not in page.body


def test_ad_text_is_limited_to_guide_examples():
    """광고 문구는 모집요강 예시 문구(와 기존 테스트 사이트 문구)의 변형만 사용."""
    from nuriguard.core.textnorm import compose_jamo, normalize
    from nuriguard.site.bench import phrases as P

    bases = {compose_jamo(normalize(t)) for t in P.PLAIN}
    for v in list(P.JAMO_VARIANTS.values()) + list(P.HOMOGLYPH_VARIANTS.values()) + list(P.MIXED.values()) + [P.FILLER]:
        n = compose_jamo(normalize(v))
        assert any(n == b or n.replace(" ", "") == b.replace(" ", "") for b in bases) or "벤트" in n, v
    # 초성 줄임말: 예시 문구의 한 단어를 초성만 남긴 것
    for v in P.CHOSEONG_VARIANTS.values():
        assert any(v == P.choseong(t, [w]) for t in P.PLAIN for w in t.split()), v


def test_server_routes(server):
    site = bench.get_site("egov")
    with urllib.request.urlopen(site.entry_url(server.base), timeout=10) as r:
        assert r.status == 200 and "전자정부" in r.read().decode("utf-8")
    with urllib.request.urlopen(server.base + "/s/egov/api/comments.do?page=1&nttId=135", timeout=10) as r:
        data = json.loads(r.read().decode("utf-8"))
        assert data["more"] and len(data["items"]) == 4
    with urllib.request.urlopen(server.base + "/s/large/schedule/calendar.do?ym=203001", timeout=10) as r:
        assert "2030년 1월" in r.read().decode("utf-8")
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(server.base + "/s/gov/nope.do", timeout=10)


def test_export_answers(tmp_path):
    from nuriguard.site.scoring import load_answers

    paths = bench.export_answers(tmp_path, base="http://127.0.0.1:9")
    assert len(paths) == 8
    data = json.loads((tmp_path / "answers_frames.json").read_text(encoding="utf-8"))
    assert data["site"]["answers"] == len(data["items"])
    assert all(it["url"].startswith("http://127.0.0.1:9/s/frames/") for it in data["items"])
    assert any(">>>" in it["location"] and "http://127.0.0.1:9" in it["location"] for it in data["items"])
    # 주소 없이 저장한 정답은 채점할 때 --base 로 채움
    bench.export_answers(tmp_path / "rel")
    ans = load_answers(tmp_path / "rel" / "answers_frames.json", base="http://127.0.0.1:9")
    assert all(a.url.startswith("http://127.0.0.1:9/s/frames/") and "{BASE}" not in a.location for a in ans)


def test_date_step():
    assert date_step("http://h/cal.do?ym=202609", "http://h/cal.do?ym=202610")
    assert date_step("http://h/cal.do", "http://h/cal.do?year=2026&month=11")
    assert date_step("http://h/calendar/2026/10", "http://h/calendar/2026/11")
    assert not date_step("http://h/list.do?page=1", "http://h/list.do?page=2")
    assert not date_step("http://h/view.do?nttId=1", "http://h/view.do?nttId=2")
    assert not date_step("http://h/board/10", "http://h/board/11")


# ---------------------------------------------------------------------------
def test_static_bench_and_scoring_cache(server, tmp_path, monkeypatch):
    from nuriguard.site import scoring
    from nuriguard.site.tuning import run_bench

    cfg = _cfg(engine="static")
    cache: dict = {}
    res = run_bench(cfg, ["css", "text", "gov", "clean"], server=server, cache=cache, out_root=tmp_path)
    css = res.site("css")
    assert css.answers == len(bench.get_site("css").answers)
    # 정적 분석도 CSS 변형(변수·옛 표현 속성·scale·translateX 등)을 모두 찾음
    assert css.tp == css.answers and css.fp == 0, (css.misses, css.false_positives)
    text = res.site("text")
    assert text.tp == text.answers and text.fp == 0, (text.misses, text.false_positives)
    # 누리시청: 목록에서 링크가 끊기고 사이트맵(sitemap.xml)에만 있는 옛 글까지
    gov = res.site("gov")
    assert gov.tp == gov.answers and gov.fp == 0, (gov.misses, gov.false_positives)
    assert res.site("clean").fp == 0, res.site("clean").false_positives
    assert res.total.score > 80
    # 두 번째 채점은 캐시로 (선택자 비교를 다시 하지 않음)
    if cache:
        monkeypatch.setattr(scoring.StaticResolver, "resolve_all", lambda self, req: pytest.fail(f"캐시 미사용: {req}"))
        res2 = run_bench(cfg, ["css"], server=server, cache=cache, out_root=tmp_path)
        assert res2.site("css").tp == css.tp


def test_tune_logic(server, tmp_path, monkeypatch):
    from nuriguard.site import tuning

    monkeypatch.setattr(tuning, "PARAMS", [
        tuning.Param("audit.ad_thresholds.hidden", "숨긴 문구 판정 기준", tuning._v("audit.ad_thresholds.hidden", 0.9), ("css",)),
        tuning.Param("audit.dedupe_same_content", "같은 내용 중복", tuning._v("audit.dedupe_same_content", False), ("css",), quick=False),
    ])
    monkeypatch.setattr(bench, "start", lambda *a, **k: _NoShutdown(server))
    cfg = _cfg(engine="static")
    rep = tuning.tune(cfg, "quick", ["css"], llm=False)
    assert rep.baseline is not None and not rep.cancelled
    # 기준을 0.9 로 올리면 거의 못 찾으므로 현재 값 유지, full 전용 항목은 빠르게 모드에서 제외
    assert rep.recommended == {}
    assert [t.key for t in rep.trials] == ["audit.ad_thresholds.hidden", "audit.ad_thresholds.hidden"]
    params = rep.params_summary()
    assert params[0]["changed"] is False and "0.9" in " ".join(params[0]["worse"])
    out = rep.save(tmp_path / "tune")
    assert (out / "report.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert json.loads((out / "tune.json").read_text(encoding="utf-8"))["params"]
    # 추천 값 적용은 사용자 설정에 기록
    user = Config(user={})
    tuning.apply_recommendation(user, {"audit.idle_ms": 400, "audit.ad_thresholds.hidden": 0.2})
    assert user.get("audit.idle_ms") == 400 and user.user["audit"]["ad_thresholds"]["hidden"] == 0.2


def test_better_rule():
    from nuriguard.site.tuning import Aggregate, _better, _no_worse

    same = Aggregate(answers=10, counted=10, tp=10, fp=0, elapsed_sec=100)
    assert _no_worse(Aggregate(answers=10, counted=10, tp=10, fp=0, elapsed_sec=104), same)
    assert not _no_worse(Aggregate(answers=10, counted=10, tp=10, fp=0, elapsed_sec=120), same)
    assert not _no_worse(Aggregate(answers=10, counted=10, tp=9, fp=0, elapsed_sec=50), same)

    base = Aggregate(answers=10, counted=10, tp=10, fp=0, elapsed_sec=100)
    assert _better(Aggregate(answers=10, counted=10, tp=10, fp=0, elapsed_sec=80), base)       # 같은 결과면 충분히 빠를 때
    assert not _better(Aggregate(answers=10, counted=10, tp=10, fp=0, elapsed_sec=95), base)   # 조금 빠른 건 잡음으로 봄
    assert not _better(Aggregate(answers=10, counted=11, tp=10, fp=1, elapsed_sec=50), base)   # 오탐이 늘면 빨라도 아님
    assert _better(Aggregate(answers=10, counted=11, tp=11, fp=0, elapsed_sec=200), Aggregate(answers=11, counted=10, tp=10, elapsed_sec=100))


class _NoShutdown:
    """테스트용: 모듈 서버를 tune() 이 끄지 않도록 감쌈."""

    def __init__(self, srv) -> None:
        self._srv = srv
        self.base = srv.base

    def shutdown(self) -> None:
        pass


# ---------------------------------------------------------------------------
@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_browser_bench_script_links_and_late_text(server, tmp_path):
    """javascript: 링크·onclick 쪽 번호만 있는 게시판, 폼을 POST 로 보내 여는 자료실 글, AJAX 댓글·'더보기',
    로딩 0.4초 뒤 끼워 넣는 문구, 정상 사이트 오탐 0."""
    from nuriguard.site.tuning import run_bench

    res = run_bench(_cfg(engine="browser"), ["egov", "clean"], server=server, out_root=tmp_path)
    egov = res.site("egov")
    assert egov.tp == egov.answers == 7, (egov.misses, egov.false_positives)
    assert egov.fp == 0 and egov.pages >= 55
    assert res.site("clean").fp == 0, res.site("clean").false_positives


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_browser_bench_infinite_scroll_and_replies(server, tmp_path):
    """무한 스크롤로 두 번째에 불러오는 글(동시에 여러 탭으로 점검), 상자 안을 두 번 스크롤해야 나오는 한마디, 여러 쪽 AJAX 댓글·답글."""
    from nuriguard.site.tuning import run_bench

    res = run_bench(_cfg(engine="browser"), ["community"], server=server, out_root=tmp_path)
    com = res.site("community")
    assert com.tp == com.answers and com.fp == 0, (com.misses, com.false_positives)


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_browser_bench_calendar_trap_is_limited(server, tmp_path):
    from nuriguard.site.auditor import run_audit

    site = bench.get_site("large")
    cfg = _cfg(engine="browser", save_history=False, run_deferred=False, max_date_hops=3)
    res = run_audit(cfg, site.entry_url(server.base), out_dir=Path(tmp_path))
    cal = [p for p in res.pages if "calendar.do" in p.url]
    assert 1 <= len(cal) <= 8, len(cal)   # 첫 달 + 앞뒤로 3번씩
    assert res.stats.get("date_hops_skipped", 0) >= 1
