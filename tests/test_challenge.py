"""보안 확인(Cloudflare 등) 화면 처리 테스트 — 가짜 확인 서버(tests/cf_fake.py)와 가상 화면(conftest.display) 사용."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from nuriguard.config import Config
from nuriguard.site import challenge

from .cf_fake import AD, CHALLENGE_PAGE, Handler
from .test_site import BROWSER


def _cfg(tmp_path: Path, **audit) -> Config:
    cfg = Config()
    cfg.set_runtime("llm.enabled", False)
    cfg.set_runtime("audit.output_dir", str(tmp_path))
    cfg.set_runtime("audit.run_deferred", False)
    cfg.set_runtime("audit.save_history", False)
    cfg.set_runtime("audit.concurrency", 4)
    for k, v in audit.items():
        cfg.set_runtime(f"audit.{k}", v)
    return cfg


def _findings(res) -> list[str]:
    return [f.evidence_text for f in res.findings]


# ---------------------------------------------------------------------------
def test_detect_signals():
    page = CHALLENGE_PAGE % {"mode": "human"}
    assert challenge.detect(403, {"cf-mitigated": "challenge"}) == challenge.CHALLENGE
    assert challenge.detect(403, {"Server": "cloudflare"}, "Just a moment...", "<html></html>") == challenge.CHALLENGE
    assert challenge.detect(403, {"server": "cloudflare"}, "", page) == challenge.CHALLENGE
    assert challenge.detect(503, {}, "잠시만 기다리십시오…", "<script src='/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1'></script>") \
        == challenge.CHALLENGE
    assert challenge.detect(202, {"x-amzn-waf-action": "challenge"}) == challenge.CHALLENGE
    # 일반 페이지에 들어가는 Cloudflare 스크립트·로그인 양식의 Turnstile 위젯은 확인 화면이 아님
    normal = ("<title>기관 누리집</title><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script>"
              "<div class='cf-turnstile'></div><script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script>")
    assert challenge.detect(200, {"server": "cloudflare"}, "기관 누리집", normal) == ""
    assert challenge.detect(403, {"server": "nginx"}, "403 Forbidden", "<h1>Forbidden</h1>") == ""
    assert challenge.detect(403, {"server": "cloudflare", "cf-ray": "x"}, "Attention Required! | Cloudflare",
                            "<div id='cf-error-details'>Sorry, you have been blocked</div>") == challenge.BLOCKED
    assert challenge.detect(403, {"server": "cloudflare", "cf-ray": "x"}, "Access denied",
                            "<div class='cf-error-details'>Error code 1020</div>") == challenge.BLOCKED
    assert challenge.still_challenge(None) and challenge.still_challenge({"url": "about:blank", "title": "", "chl": False})
    assert challenge.still_challenge({"url": "http://x/", "title": "Just a moment...", "chl": False, "ready": "complete"})
    assert not challenge.still_challenge({"url": "http://x/", "title": "누리집", "chl": False, "ready": "complete"})


def test_static_engine_reports_challenge(cf_site, tmp_path):
    from nuriguard.site.auditor import run_audit

    Handler.mode = "never"
    res = run_audit(_cfg(tmp_path, engine="static"), cf_site + "/", out_dir=tmp_path)
    assert res.pages and "보안 확인" in res.pages[0].error and "정적 분석" in res.pages[0].error
    assert res.stats["challenge"]["failed"] == 1
    assert any("보안 확인" in n for n in res.notes)
    assert res.result_path  # 결과 파일은 만듦 (검출 0건)


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_browser_waits_for_automatic_check(cf_site, tmp_path):
    """브라우저가 스스로 확인을 마치는 화면: 창을 띄우지 않고 이어서 점검."""
    from nuriguard.site.auditor import AuditCallbacks, run_audit

    Handler.mode = "auto"
    events: list[str] = []
    cb = AuditCallbacks(on_challenge=lambda kind, info: events.append(kind))
    res = run_audit(_cfg(tmp_path, engine="browser", challenge_manual=True), cf_site + "/", out_dir=tmp_path, callbacks=cb)
    assert not res.error, res.error
    assert {p.url.replace(cf_site, "") for p in res.pages if not p.error} == {"/", "/a", "/b"}
    assert AD in _findings(res)
    ch = res.stats["challenge"]
    assert ch["auto"] >= 1 and ch["failed"] == 0 and ch["user"] == 0 and not ch["window"]
    assert events == []  # 사용자에게 묻지 않음


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_no_window_when_manual_pass_is_off(cf_site, tmp_path):
    from nuriguard.site.auditor import AuditCallbacks, run_audit

    Handler.mode = "never"
    events: list[str] = []
    cb = AuditCallbacks(on_challenge=lambda kind, info: events.append(kind))
    t0 = time.monotonic()
    res = run_audit(_cfg(tmp_path, engine="browser", challenge_manual=False, challenge_wait_sec=1), cf_site + "/",
                    out_dir=tmp_path, callbacks=cb)
    assert time.monotonic() - t0 < 60
    assert [p.error for p in res.pages] == [challenge.MESSAGES[challenge.CHALLENGE]]
    assert res.stats["challenge"]["failed"] == 1 and not res.stats["challenge"]["window"]
    assert events == [] and not res.findings


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_user_passes_check_in_visible_window(cf_site, tmp_path, display):
    """사용자가 직접 확인을 마쳐야 하는 화면: 창을 띄워 기다리고, 통과하면 같은 창에서 모든 페이지를 점검."""
    from nuriguard.site.auditor import AuditCallbacks, run_audit

    Handler.mode = "human"
    events: list[tuple[str, dict]] = []

    def on_challenge(kind: str, info: dict) -> None:
        events.append((kind, dict(info)))
        if kind == "challenge":
            # 사용자 역할: 창에서 '사람입니다' 확인을 마침
            threading.Timer(0.8, lambda: setattr(Handler, "human_ok", True)).start()

    cfg = _cfg(tmp_path, engine="browser", challenge_manual=True, challenge_wait_sec=1, challenge_manual_sec=60)
    res = run_audit(cfg, cf_site + "/", out_dir=tmp_path, callbacks=AuditCallbacks(on_challenge=on_challenge))
    if any(k == "challenge_done" and not i.get("passed") and "띄울 수 없음" in i.get("reason", "") for k, i in events):
        pytest.skip("이 환경에서는 창이 보이는 브라우저를 띄울 수 없음")
    assert not res.error, res.error
    kinds = [k for k, _ in events]
    assert kinds.count("challenge") == 1, kinds          # 한 번만 묻고
    done = [i for k, i in events if k == "challenge_done"]
    assert done and done[0]["passed"], done
    assert {p.url.replace(cf_site, "") for p in res.pages if not p.error} == {"/", "/a", "/b"}, [(p.url, p.error) for p in res.pages]
    assert AD in _findings(res)                            # 통과한 뒤 숨긴 문구도 검출
    ch = res.stats["challenge"]
    assert ch["user"] == 1 and ch["failed"] == 0 and ch["window"], ch
    assert not res.notes


@pytest.mark.skipif(not BROWSER, reason="브라우저(Chromium/Edge) 없음")
def test_user_can_skip_check(cf_site, tmp_path, display):
    from nuriguard.site.auditor import AuditCallbacks, run_audit

    Handler.mode = "never"
    skip = threading.Event()
    events: list[tuple[str, dict]] = []

    def on_challenge(kind: str, info: dict) -> None:
        events.append((kind, dict(info)))
        if kind == "challenge":
            threading.Timer(0.5, skip.set).start()   # 사용자가 [건너뛰기]

    cfg = _cfg(tmp_path, engine="browser", challenge_manual=True, challenge_wait_sec=1, challenge_manual_sec=60)
    t0 = time.monotonic()
    res = run_audit(cfg, cf_site + "/", out_dir=tmp_path, callbacks=AuditCallbacks(on_challenge=on_challenge),
                    challenge_skip=skip)
    if any(k == "challenge_done" and "띄울 수 없음" in i.get("reason", "") for k, i in events):
        pytest.skip("이 환경에서는 창이 보이는 브라우저를 띄울 수 없음")
    assert time.monotonic() - t0 < 45
    done = [i for k, i in events if k == "challenge_done"]
    assert done and not done[0]["passed"] and done[0]["reason"] == "건너뜀", done
    assert [p.error for p in res.pages] == [challenge.MESSAGES[challenge.CHALLENGE]]
    assert res.stats["challenge"]["failed"] == 1
    assert any("보안 확인" in n for n in res.notes)
