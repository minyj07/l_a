import threading
from pathlib import Path

from nuriguard.core.models import Target, TargetKind
from nuriguard.core.pipeline import Engine, ScanCallbacks

from .conftest import DEMO


def test_engine_scans_demo_pages(engine):
    summary = engine.scan([str(DEMO / "pages")])
    by_name = {Path(r.target.location).name: r for r in summary.results}
    assert summary.done == summary.total == 15
    for name in ("pos_hidden_css_links.html", "pos_board_post.html", "pos_font_zero.html", "pos_meta_refresh.html",
                 "pos_comment_links.html", "pos_hidden_iframe.html", "pos_obfuscated.html", "pos_loan_post.html"):
        assert by_name[name].is_illegal, (name, by_name[name].score)
    for name in ("neg_notice.html", "neg_prevention.html", "neg_festival_food.html", "neg_loan_program.html",
                 "neg_menu_hidden.html", "neg_banner_image.html"):
        assert not by_name[name].is_illegal, (name, by_name[name].score)
    assert by_name["pos_loan_post.html"].category == "loan"
    assert by_name["pos_hidden_css_links.html"].category == "gambling"


def test_raw_text_and_findings(engine):
    res, _ = engine.scan_target(Target(TargetKind.RAW_TEXT, "", raw_text="바카라사이트 가입코드 777 텔레그램 @abc_1234"))
    assert res.is_illegal and res.findings
    assert any(f.detector == "keyword" for f in res.findings)


def test_early_exit_skips_enrichment(config):
    cfg = config.copy({"ocr": {"enabled": True}})
    eng = Engine(cfg)
    eng.prepare()
    try:
        res, _ = eng.scan_target(Target(TargetKind.HTML_FILE, str(DEMO / "pages" / "pos_hidden_css_links.html")))
        if eng.enrichers:  # OCR 라이브러리가 있을 때만 의미 있음
            assert any("조기 판정" in s for s in res.skipped_stages)
    finally:
        eng.close()


def test_cancel_stops_scan(engine):
    cancel = threading.Event()
    cancel.set()
    summary = engine.scan([str(DEMO / "pages")], ScanCallbacks(), cancel)
    assert summary.cancelled


def test_missing_file_is_error_not_crash(engine):
    res, _ = engine.scan_target(Target(TargetKind.HTML_FILE, "/nonexistent/page.html"))
    assert res.error


def test_only_and_exclude(config):
    eng = Engine(config, only=["keyword"])
    st = eng.prepare()
    assert [p.id for p in eng.active_plugins()] == ["keyword"]
    assert not st["hidden_content"].enabled
    eng.close()
