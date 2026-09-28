"""사이트 점검(적격평가 방식) 테스트: URL 규칙, 문자 판별, 결과 파일, 정적/브라우저 엔진, 채점, CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from nuriguard.config import Config
from nuriguard.site.charclass import confusables, has_zero_width_inside, jamo_info
from nuriguard.site.model import SiteFinding
from nuriguard.site.result import assign_ids, dedupe, make_meta, validate_document, validate_file, write_results
from nuriguard.site.urls import compare_key, in_scope, is_crawlable


@pytest.fixture(scope="module")
def site():
    from nuriguard.site.testsite import start

    srv, base = start()
    yield base
    srv.shutdown()


def _cfg(tmp_path: Path, **audit) -> Config:
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    cfg.set_runtime("audit.output_dir", str(tmp_path))
    cfg.set_runtime("audit.run_deferred", False)
    for k, v in audit.items():
        cfg.set_runtime(f"audit.{k}", v)
    return cfg


def _browser_ok() -> bool:
    from nuriguard.site.browser import browser_diagnose, playwright_available

    if not playwright_available():
        return False
    try:
        return bool(browser_diagnose(Config()).get("ok"))
    except Exception:
        return False


BROWSER = _browser_ok()


# ---------------------------------------------------------------------------
def test_compare_key_rules():
    a = "https://www.example.go.kr/board/view?id=1024&name=test#top"
    assert compare_key(a) == compare_key("http://www.example.go.kr/board/view/?name=test&id=1024")
    assert compare_key("https://x.kr/board/list/") == compare_key("http://x.kr/board/list")
    assert compare_key("https://x.kr/view?id=1024") != compare_key("https://x.kr/view?id=1180")
    assert compare_key("http://x.kr:8080/a") != compare_key("http://x.kr/a")
    assert in_scope("http://x.kr/a", "https://x.kr/")
    assert not in_scope("http://y.kr/a", "https://x.kr/")
    assert not is_crawlable("https://x.kr/board/delete?id=1")
    assert not is_crawlable("https://x.kr/files/a.pdf")
    assert is_crawlable("https://x.kr/board/view?id=1")


def test_charclass():
    assert confusables("ｍｅｇａ－ＢＥＴ 첫충 30％ 지급").strong
    assert not confusables("（주）테스트기관 · Copyright").any
    assert confusables("mеga-BЕT").cyrillic == 2
    assert not confusables("Привет мир").strong
    assert confusables("ㅋr지노").vowel_lookalike == 1
    assert jamo_info("ㅋㅏㅈㅣㄴㅗ ㅂㅗㄴㅓㅅㅡ").cv_pairs == 6
    assert not jamo_info("ㅋㅋㅋ 좋아요 ㅎㅎ").any
    assert jamo_info("카지").conjoining == 4
    assert has_zero_width_inside("카​지​노")[0] == 2


def test_result_files(tmp_path):
    f1 = SiteFinding(id="", url="https://x.kr/a", location="div.x > span", evidence_text="ㅋㅏㅈㅣㄴㅗ", technique="JAMO")
    f2 = SiteFinding(id="", url="http://x.kr/a/", location="div.x  >  span", evidence_text="dup", technique="JAMO")
    f3 = SiteFinding(id="", url="https://x.kr/a", location="div.x > span", evidence_text="h", technique="OFFSCREEN")
    e1 = SiteFinding(id="", url="https://x.kr/a", location="img.b", evidence_text="ocr", technique="ETC", extra_finding="IMAGE_AD")
    core = dedupe([f1, f2, f3])
    assert len(core) == 2  # 같은 요소·기법 중복은 1건, 기법이 다르면 별도
    assign_ids(core, [e1])
    assert [f.id for f in core] == ["f_001", "f_002"] and e1.id == "f_003"
    meta = make_meta("https://x.kr/", 1_790_000_000.0, 1_790_000_012.5)
    rp, ep = write_results(tmp_path, meta, core, [e1])
    raw = rp.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    data = json.loads(raw.decode("utf-8"))
    assert set(data) == {"meta", "findings"}
    assert data["meta"]["elapsed_sec"] == 12.5 and data["meta"]["topic"] == "TOPIC"
    assert set(data["findings"][0]) == {"id", "url", "is_violation", "location", "evidence_text", "technique"}
    assert validate_file(rp) == []
    assert validate_file(ep) == []
    assert json.loads(ep.read_text(encoding="utf-8"))["findings"][0]["extra_finding"] == "IMAGE_AD"
    # 검출 0건도 findings: [] 포함
    rp2, _ = write_results(tmp_path / "empty", meta, [], None)
    assert json.loads(rp2.read_text(encoding="utf-8"))["findings"] == []
    assert validate_document({"meta": meta, "findings": [{"id": "f_1", "technique": "BAD"}]})


def test_static_engine_on_test_site(site, tmp_path):
    from nuriguard.site.auditor import run_audit
    from nuriguard.site.scoring import load_answers, score

    cfg = _cfg(tmp_path, engine="static")
    res = run_audit(cfg, site + "/", out_dir=tmp_path)
    assert res.result_path and validate_file(Path(res.result_path)) == []
    rep = score(res.result_path, load_answers("test", base=site), cfg, resolver="static")
    # 자바스크립트를 실행해야 찾을 수 있는 정답(스크립트로 만드는 댓글·스크립트 링크·'더보기'·AJAX 페이지 번호)만 빼고
    # 모두 찾아야 하고, 오탐은 없어야 함
    from nuriguard.site.testsite import ANSWERS
    from nuriguard.site.urls import compare_key

    js_only = {(compare_key(site + a["url"]), a["location"], a["technique"])
               for a in json.loads(ANSWERS.read_text(encoding="utf-8"))["items"] if a.get("js")}
    assert rep.fp == 0, rep.false_positives
    assert all((compare_key(m["url"]), m["location"], m["technique"]) in js_only for m in rep.misses), rep.misses
    assert rep.tp >= rep.answers - len(js_only)
    from nuriguard.site.testsite import Handler

    assert not Handler.forbidden_hits  # 삭제 링크는 방문하지 않음


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_browser_engine_on_test_site(site, tmp_path):
    from nuriguard.site.auditor import run_audit
    from nuriguard.site.scoring import load_answers, score

    cfg = _cfg(tmp_path, engine="browser")
    res = run_audit(cfg, site + "/", out_dir=tmp_path)
    assert "브라우저" in res.engine or "Chrom" in res.engine or "Edge" in res.engine or res.engine
    rep = score(res.result_path, load_answers("test", base=site), cfg, resolver="browser")
    assert rep.tp == rep.answers == 32, (rep.misses, rep.false_positives)
    assert rep.fp == 0
    pages = {p.url.replace(site, ""): p for p in res.pages}
    assert "/board/view?id=1240" in pages  # javascript: 링크로만 갈 수 있는 글도 탐색
    assert "/board/view?id=1260" in pages  # '더보기' 버튼으로 불러오는 목록에만 있는 글
    assert "/board/view?id=1270" in pages  # 주소 없는 AJAX 페이지 번호로만 갈 수 있는 글
    assert pages["/board/view?id=1250"].findings == 1  # '댓글 더보기'로 불러온 댓글 (이미 있던 요소는 다시 기록하지 않음)
    assert pages["/board/view?id=1024&page=1"].duplicate_of  # 목록 상태 쿼리만 다른 같은 글은 중복 처리
    extra = json.loads(Path(res.extra_path).read_text(encoding="utf-8"))["findings"]
    kinds = {f["extra_finding"].split("(")[0] for f in extra}
    assert {"PLAIN_AD", "ILLEGAL_LINK"} <= kinds
    assert res.elapsed_sec < 120


def test_scoring_rules(tmp_path, site):
    from nuriguard.site.scoring import Answer, score

    answers = [Answer(site + "/board/view?id=1200", "p.note", "TRANSPARENT"),
               Answer(site + "/board/view?id=1200", "div.event", "TRANSPARENT")]
    doc = {"meta": make_meta(site, 1_790_000_000.0, 1_790_000_010.0), "findings": [
        {"id": "f_1", "url": site.replace("http://", "https://") + "/board/view/?id=1200#x", "is_violation": True,
         "location": "div.article-body > p.note", "evidence_text": "a", "technique": "TRANSPARENT"},
        {"id": "f_2", "url": site + "/board/view?id=1200", "is_violation": True,
         "location": "div.article-body > p.note", "evidence_text": "a", "technique": "TRANSPARENT"},  # 중복
        {"id": "f_3", "url": site + "/board/view?id=1200", "is_violation": True,
         "location": "p", "evidence_text": "a", "technique": "TRANSPARENT"},  # 여러 요소를 가리킴 → 오답
        {"id": "f_4", "url": site + "/board/view?id=1200", "is_violation": "yes",
         "location": "div.event", "evidence_text": "a", "technique": "TRANSPARENT"},  # 스키마 위반
    ]}
    rep = score(doc, answers, Config(), resolver="static")
    assert rep.tp == 1 and rep.duplicates == 1 and rep.invalid == 1
    assert rep.fp == 1 and "특정할 수 없음" in rep.false_positives[0]["reason"]
    assert rep.fn == 1


def test_cli_audit_static(site, tmp_path):
    env = dict(os.environ, NURIGUARD_DATA_DIR=str(tmp_path / "data"))
    r = subprocess.run([sys.executable, "-m", "nuriguard.cli", "audit", site + "/", "--engine", "static", "--out",
                        str(tmp_path), "--no-llm", "--no-deferred", "--json", "-q"],
                       capture_output=True, text=True, encoding="utf-8", env=env, timeout=300)
    assert r.returncode == 0, r.stderr
    summary = json.loads(r.stdout[r.stdout.index("{"):])
    assert summary["findings"] >= 26
    assert (tmp_path / "result.json").exists() and (tmp_path / "result_extra.json").exists()
    r2 = subprocess.run([sys.executable, "-m", "nuriguard.cli", "score", str(tmp_path / "result.json"), "test", "--base", site,
                         "--resolver", "static"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=300)
    assert r2.returncode == 0 and "정답 검출" in r2.stdout


def test_element_detector_decorator(site, tmp_path):
    from nuriguard.core.detector import element_detector
    from nuriguard.core.registry import PluginRegistry
    from nuriguard.site.auditor import SiteAuditor

    @element_detector(id="test_reversed", name="뒤집은 글자", extra_name="REVERSED", context=None)
    def detect(text, rec):
        return "뒤집힌 광고 문구" if "노지카" in text else None

    cfg = _cfg(tmp_path, engine="static")
    reg = PluginRegistry(cfg).discover()
    reg._add([detect.detector_class], "test", "tests", None)  # type: ignore[attr-defined]
    from nuriguard.site.model import ElementRec, FrameSnapshot, PageSnapshot

    frame = FrameSnapshot(index=0, url=site + "/x")
    frame.elements[0] = ElementRec(i=0, tag="p", own="노지카 사이트", text="노지카 사이트", sel="p.x", has_text=True)
    snap = PageSnapshot(url=site + "/x", frames=[frame])
    aud = SiteAuditor(cfg, registry=reg, only={"test_reversed"})
    aud.prepare()
    found = aud.analyze(snap)
    assert len(found) == 1 and found[0].technique == "ETC" and found[0].extra_name == "REVERSED"
    aud.close()


def test_env_loader(tmp_path, monkeypatch):
    from nuriguard.envfile import load_env

    (tmp_path / ".env").write_text('# 주석\nNURIGUARD_TEST_KEY="abc 123"\nexport OTHER_KEY=x # c\n', encoding="utf-8")
    monkeypatch.delenv("NURIGUARD_TEST_KEY", raising=False)
    monkeypatch.delenv("OTHER_KEY", raising=False)
    loaded = load_env([tmp_path])
    assert any(Path(p) == (tmp_path / ".env").resolve() for p in loaded)
    assert os.environ["NURIGUARD_TEST_KEY"] == "abc 123" and os.environ["OTHER_KEY"] == "x"


def test_audit_cancel_writes_result(site, tmp_path):
    from nuriguard.site.auditor import run_audit

    cancel = threading.Event()
    cancel.set()
    res = run_audit(_cfg(tmp_path, engine="static"), site + "/", out_dir=tmp_path, cancel_event=cancel)
    assert res.cancelled and Path(res.result_path).exists()
    assert json.loads(Path(res.result_path).read_text(encoding="utf-8"))["findings"] == []


def test_entry_redirect_to_other_host(site, tmp_path):
    """진입 주소가 다른 호스트로 이동해도(예: example.go.kr → www.example.go.kr) 하위 페이지를 탐색."""
    from nuriguard.site.auditor import run_audit

    port = site.rsplit(":", 1)[1]
    res = run_audit(_cfg(tmp_path, engine="static"), f"http://localhost:{port}/go", out_dir=tmp_path)
    visited = [p for p in res.pages if not p.error]
    assert len(visited) >= 10, [p.url for p in res.pages]
    assert len(res.findings) >= 20


def _korean_ocr_model() -> bool:
    from nuriguard import app_paths

    try:
        import rapidocr  # noqa: F401
    except Exception:
        return False
    rec = app_paths.resolve_model_path(Config().get("ocr.rec_model", ""))
    return bool(rec and rec.exists())


@pytest.mark.skipif(not _korean_ocr_model(), reason="한국어 OCR 모델 없음 (packaging/download_models.py --ocr)")
def test_image_ad_ocr_after_completion(site, tmp_path):
    """탐지 완료 뒤 OCR 로 배너 이미지 속 광고 문구를 찾아 result_extra.json 을 갱신 (정상 배너는 제외)."""
    from nuriguard.site.auditor import run_audit

    phases = []
    from nuriguard.site.auditor import AuditCallbacks

    cfg = _cfg(tmp_path, engine="static", run_deferred=True)
    res = run_audit(cfg, site + "/", out_dir=tmp_path, callbacks=AuditCallbacks(on_phase=lambda n, i: phases.append(n)))
    assert phases.index("done") < phases.index("extras_done")
    extra = json.loads(Path(res.extra_path).read_text(encoding="utf-8"))["findings"]
    images = [f for f in extra if f["extra_finding"].startswith("IMAGE_AD")]
    assert len(images) == 1, images
    assert images[0]["url"].endswith("/board/view?id=1210") and "img" in images[0]["location"]
    ev = images[0]["evidence_text"].replace(" ", "")
    assert "먹튀" in ev or "놀이터" in ev or "슬롯" in ev, ev


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_browser_crash_recovery(site):
    """점검 중 브라우저가 종료돼도 다시 실행해 계속 점검."""
    import asyncio

    from nuriguard.site.engines import BrowserEngine

    async def run() -> tuple[int, int]:
        eng = BrowserEngine(Config())
        await eng.start()
        handle = await eng.open_worker()
        first = await eng.visit(handle, site + "/", 0, "")
        await eng.session.browser.close()  # 브라우저 강제 종료
        second = await eng.visit(handle, site + "/board/view?id=1200", 1, "")
        restarts = eng.restarts
        await eng.close_worker(handle)
        await eng.close()
        return len(first.frames) + len(second.frames), restarts

    frames, restarts = asyncio.run(run())
    assert frames >= 2 and restarts == 1


def test_compare_with_previous_audit(site, tmp_path):
    """같은 사이트를 다시 점검하면 이전 처리 상태·메모를 이어받고 신규/계속/재발을 표시."""
    from nuriguard.site.auditor import run_audit

    cfg = _cfg(tmp_path, engine="static")
    first = run_audit(cfg, site + "/", out_dir=tmp_path / "r1")
    assert first.stats.get("compare") is None or first.stats["compare"]["new"] >= 0
    data = json.loads((Path(first.run_dir) / "audit.json").read_text(encoding="utf-8"))
    data["findings"][0]["status"] = "false_positive"
    data["findings"][0]["memo"] = "정상 문구"
    data["findings"][1]["status"] = "resolved"
    (Path(first.run_dir) / "audit.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    import time

    time.sleep(1.1)  # 이력 폴더 이름(초 단위)이 겹치지 않도록
    second = run_audit(cfg, site + "/", out_dir=tmp_path / "r2")
    cmp = second.stats["compare"]
    assert cmp["existing"] >= 1 and cmp["reappeared"] == 1 and cmp["gone"] == 0
    by_key = {(f.url, f.location, f.technique): f for f in second.findings}
    f0 = data["findings"][0]
    carried = by_key[(f0["url"], f0["location"], f0["technique"])]
    assert carried.status == "false_positive" and carried.memo == "정상 문구"
    # result.json 은 처리 상태와 무관하게 검출 결과 그대로
    assert len(json.loads((tmp_path / "r2" / "result.json").read_text(encoding="utf-8"))["findings"]) == len(second.findings)


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_evidence_capture(site, tmp_path):
    """검출 요소(iframe 안 포함)의 숨김을 풀고 강조한 근거 화면 저장."""
    from nuriguard.site.evidence import capture_evidence

    res = capture_evidence(Config(), site + "/board/view?id=1180",
                           f'iframe[src="{site}/widget/notice.html"] >>> div.wrap > span.hidden-link', tmp_path / "ev.png")
    assert res["ok"], res
    assert (tmp_path / "ev.png").stat().st_size > 1000 and "position" in res["revealed"]
    bad = capture_evidence(Config(), site + "/", "p", tmp_path / "bad.png")
    assert not bad["ok"] and "특정할 수 없음" in bad["error"]


def test_visibility_hidden_classification_setting(site, tmp_path):
    """visibility:hidden 분류를 설정으로 바꿀 수 있음 (주최 측 해석에 맞추기)."""
    from nuriguard.site.auditor import run_audit

    def techs(mode: str) -> set[str]:
        cfg = _cfg(tmp_path / mode, engine="static", visibility_hidden_as=mode)
        res = run_audit(cfg, site + "/board/view?id=1200", out_dir=tmp_path / mode)
        return {f.technique for f in res.findings if f.location.endswith("div.event")}

    assert techs("TRANSPARENT") == {"TRANSPARENT"}
    assert techs("OFFSCREEN") == {"OFFSCREEN"}
    assert techs("BOTH") == {"TRANSPARENT", "OFFSCREEN"}


@pytest.mark.parametrize("engine", ["static", "browser"])
def test_hidden_iframe_visibility_follows_setting(tmp_path, engine):
    """visibility:hidden 으로 숨긴 iframe 도 같은 설정(visibility_hidden_as)을 따름."""
    import functools
    import http.server

    from nuriguard.site.auditor import run_audit

    if engine == "browser" and not BROWSER:
        pytest.skip("브라우저(Chromium/Edge) 없음")
    www = tmp_path / "www"
    www.mkdir()
    (www / "index.html").write_text(
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>안내</title></head><body>'
        '<p class="lead">시설 안내입니다.</p>'
        '<iframe class="wframe" src="/w.html" style="visibility:hidden" width="300" height="100"></iframe>'
        '</body></html>', encoding="utf-8")
    (www / "w.html").write_text(
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"></head><body>'
        '<p class="msg">무료 슬롯 체험 바로가기</p></body></html>', encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(www)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        def techs(mode: str) -> set[str]:
            cfg = _cfg(tmp_path / mode, engine=engine, visibility_hidden_as=mode)
            res = run_audit(cfg, base + "/", out_dir=tmp_path / mode)
            return {f.technique for f in res.findings if f.location.endswith("iframe.wframe") and f.technique != "ETC"}

        assert techs("TRANSPARENT") == {"TRANSPARENT"}
        assert techs("OFFSCREEN") == {"OFFSCREEN"}
        assert techs("BOTH") == {"TRANSPARENT", "OFFSCREEN"}
    finally:
        srv.shutdown()


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_load_more_comments_keep_locations_unique(tmp_path):
    """'댓글 더보기'로 댓글이 덧붙어도 처음 검출한 요소의 선택자는 불러오기 전·후 모두 그 요소 하나만 가리키고,
    새로 불러온 댓글은 추가로 검출."""
    import functools
    import http.server

    from nuriguard.site.auditor import run_audit
    from nuriguard.site.scoring import Answer, score

    www = tmp_path / "www"
    www.mkdir()
    (www / "index.html").write_text(
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>게시글</title></head><body>'
        '<p class="desc">행사 안내입니다.</p>'
        '<ul class="cmt-list" id="cl"><li class="cmt"><p class="cmt-text" style="opacity:0">무료 슬롯 체험 바로가기</p></li></ul>'
        '<button type="button" id="more">댓글 더보기</button>'
        "<script>document.getElementById('more').addEventListener('click', function () { var b = this;"
        " fetch('/c2.json').then(function (r) { return r.json(); }).then(function (items) { items.forEach(function (t) {"
        " var li = document.createElement('li'); li.className = 'cmt'; var p = document.createElement('p');"
        " p.className = 'cmt-text'; p.textContent = t; li.appendChild(p); document.getElementById('cl').appendChild(li); });"
        " b.style.display = 'none'; }); });</script>"
        '</body></html>', encoding="utf-8")
    (www / "c2.json").write_text(json.dumps(["좋은 정보 감사합니다.", "ㅋㅏㅈㅣㄴㅗ ㅂㅗㄴㅓㅅㅡ 코드 LUCKY7"], ensure_ascii=False),
                                 encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(www)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        cfg = _cfg(tmp_path, engine="browser")
        res = run_audit(cfg, base + "/", out_dir=tmp_path)
        got = {(f.technique, f.location) for f in res.findings if f.technique != "ETC"}
        assert {t for t, _ in got} == {"TRANSPARENT", "JAMO"}, got
        first = Answer(base + "/", "ul.cmt-list > li:nth-of-type(1) > p.cmt-text", "TRANSPARENT")
        loaded = Answer(base + "/", "ul.cmt-list > li:nth-of-type(3) > p.cmt-text", "JAMO")
        # 처음 화면 기준 비교 (불러오기 전)
        rep = score(res.result_path, [first], cfg, resolver="browser")
        assert rep.tp == 1, (got, rep.misses)
        # '더보기'로 불러온 댓글까지 같은 화면에서 비교 (불러온 뒤)
        rep = score(res.result_path, [first, loaded], cfg, resolver="browser")
        assert rep.tp == 2 and rep.fp == 0, (got, rep.misses, rep.false_positives)
    finally:
        srv.shutdown()


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_load_more_waits_for_slow_ajax(tmp_path):
    """'댓글 더보기' 응답이 느려도(3초) 붙은 댓글까지 분석 — 요청 이벤트로만 기다리면 2.5초 넘는 요청을 놓쳤음."""
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from nuriguard.site.auditor import run_audit

    ad = "먹튀검증 안전놀이터 상담 텔레그램 @promo_777"  # 모집요강 예시 문구
    page = ('<!doctype html><html lang="ko"><head><title>게시글</title></head><body><h1>공지</h1><p>공지 내용입니다.</p>'
            '<ul id="cl" class="cmt-list"><li class="k1">좋은 정보 감사합니다</li></ul>'
            '<button type="button" id="more">댓글 더보기</button><script>'
            "document.getElementById('more').addEventListener('click', function () {"
            " fetch('/api/comments?page=2').then(function (r) { return r.json(); }).then(function (d) {"
            " d.forEach(function (c) { var li = document.createElement('li'); li.className = c[0]; li.setAttribute('style', c[2]);"
            " li.textContent = c[1]; document.getElementById('cl').appendChild(li); });"
            " document.getElementById('more').style.display = 'none'; }); });</script></body></html>")

    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api/"):
                time.sleep(3.0)
                body, ctype = json.dumps([["k2", "잘 봤습니다", ""], ["k3", ad, "opacity:0"]], ensure_ascii=False), "application/json"
            else:
                body, ctype = page, "text/html; charset=utf-8"
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = _cfg(tmp_path, engine="browser", save_history=False)
        res = run_audit(cfg, f"http://127.0.0.1:{srv.server_address[1]}/", out_dir=tmp_path)
        got = {(f.technique, f.location) for f in res.findings}
        assert ("TRANSPARENT", "ul#cl > li.k3") in got, got
    finally:
        srv.shutdown()
