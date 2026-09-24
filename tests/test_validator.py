import textwrap

from nuriguard.config import Config
from nuriguard.core.registry import PluginRegistry
from nuriguard.evaluation.validator import FAIL, PASS, WARN, validate_plugin


def _cfg():
    return Config(user={}, runtime={"ocr": {"enabled": False}, "llm": {"enabled": False}})


def test_builtin_detectors_pass():
    cfg = _cfg()
    reg = PluginRegistry(cfg, plugin_dirs=[]).discover()
    for pid in ("keyword", "contact", "hidden_content", "link_reputation", "script_injection"):
        rep = validate_plugin(reg.get(pid), cfg)
        assert rep.status in (PASS, WARN), rep.to_text()
        assert all(c.status != FAIL for c in rep.checks)
    # 모델이 없는 탐지기는 경고(사용 불가)로 표시
    rep = validate_plugin(reg.get("ngram_classifier"), cfg)
    assert rep.status == WARN


def test_bad_plugin_fails(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    (d / "bad.py").write_text(textwrap.dedent('''
        from nuriguard.sdk import TextDetector
        class Bad(TextDetector):
            id = "bad_test"
            name = "나쁜 예"
            def detect_text(self, text, ctx):
                raise ValueError("계산 실패")
    '''), encoding="utf-8")
    cfg = _cfg()
    reg = PluginRegistry(cfg, plugin_dirs=[d]).discover()
    rep = validate_plugin(reg.get("bad_test"), cfg)
    assert rep.status == FAIL
    assert any(c.name == "실행 계약" and c.status == FAIL for c in rep.checks)
