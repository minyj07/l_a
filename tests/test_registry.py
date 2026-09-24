import textwrap

from nuriguard.config import Config
from nuriguard.core.pipeline import Engine
from nuriguard.core.registry import PluginRegistry


def _cfg():
    return Config(user={}, runtime={"ocr": {"enabled": False}, "llm": {"enabled": False}})


def test_builtins_loaded():
    reg = PluginRegistry(_cfg(), plugin_dirs=[]).discover()
    ids = reg.ids()
    for pid in ("keyword", "contact", "hidden_content", "link_reputation", "script_injection", "cloaking",
                "ngram_classifier", "ocr", "llm_verifier"):
        assert pid in ids
    assert not reg.failures()


def test_function_class_package_and_command_plugins(tmp_path):
    d = tmp_path / "plugins"
    d.mkdir()
    (d / "fn_plugin.py").write_text(textwrap.dedent('''
        from nuriguard.sdk import text_detector

        @text_detector(id="fn_test", name="함수형", category="gambling", weight=0.5)
        def detect(text):
            return 0.9 if "테스트광고" in text else 0.0
    '''), encoding="utf-8")
    (d / "cls_plugin.py").write_text(textwrap.dedent('''
        from nuriguard.sdk import Detector, Phase

        class Cls(Detector):
            id = "cls_test"
            name = "클래스형"
            phase = Phase.STATIC
            def detect(self, page, ctx):
                return (0.7, "other", "근거 메시지") if page.links else 0.0
    '''), encoding="utf-8")
    pkg = d / "pkg_plugin"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from .impl import PkgDetector\n", encoding="utf-8")
    (pkg / "impl.py").write_text(textwrap.dedent('''
        from nuriguard.sdk import TextDetector

        class PkgDetector(TextDetector):
            id = "pkg_test"
            name = "패키지형"
            def detect_text(self, text, ctx):
                return {"score": 0.4, "category": "other", "message": "패키지"}
    '''), encoding="utf-8")
    cmd = d / "cmd_plugin"
    cmd.mkdir()
    (cmd / "plugin.yaml").write_text(textwrap.dedent('''
        id: cmd_test
        name: 외부 명령
        type: command
        kind: text
        command: ["{python}", "run.py"]
        category: other
    '''), encoding="utf-8")
    (cmd / "run.py").write_text(
        "import json,sys\nd=json.loads(sys.stdin.buffer.read().decode('utf-8'))\n"
        "print(json.dumps({'score': 0.8 if '테스트광고' in d['text'] else 0.0, 'message': 'ok'}))\n",
        encoding="utf-8",
    )
    (d / "broken.py").write_text("raise RuntimeError('일부러 실패')\n", encoding="utf-8")
    (d / "_ignored.py").write_text("raise RuntimeError('로드되면 안 됨')\n", encoding="utf-8")

    cfg = _cfg()
    reg = PluginRegistry(cfg, plugin_dirs=[d]).discover()
    ids = reg.ids()
    for pid in ("fn_test", "cls_test", "pkg_test", "cmd_test"):
        assert pid in ids, reg.failures()
    fails = {f.id: f.error for f in reg.failures()}
    assert "broken" in fails and "일부러 실패" in fails["broken"]
    assert "_ignored" not in fails

    eng = Engine(cfg, registry=reg, only=["fn_test", "cls_test", "pkg_test", "cmd_test"])
    eng.prepare()
    summary = eng.scan(["이 글은 테스트광고 입니다"])
    r = summary.results[0]
    assert r.detector_results["fn_test"].score == 0.9
    assert r.detector_results["cmd_test"].score == 0.8
    assert r.detector_results["pkg_test"].score == 0.4
    assert r.is_illegal
    eng.close()

    # 비활성화 설정이 반영되는지
    cfg.set_plugin_enabled("fn_test", False)
    assert not reg.is_enabled("fn_test")


def test_import_and_remove_plugin(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    f = src / "added.py"
    f.write_text(textwrap.dedent('''
        from nuriguard.sdk import text_detector
        @text_detector(id="added_test", name="추가")
        def detect(text):
            return 0.0
    '''), encoding="utf-8")
    dest = tmp_path / "plugins"
    reg = PluginRegistry(_cfg(), plugin_dirs=[dest]).discover()
    added = reg.import_plugin(f, target_dir=dest)
    assert added == ["added_test"]
    moved = reg.remove_plugin("added_test")
    assert moved.exists() and "_removed" in str(moved)
    assert "added_test" not in reg.ids()


def test_plugin_can_override_builtin(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    (d / "kw.py").write_text(textwrap.dedent('''
        from nuriguard.sdk import text_detector
        @text_detector(id="keyword", name="대체 키워드")
        def detect(text):
            return 0.123
    '''), encoding="utf-8")
    reg = PluginRegistry(_cfg(), plugin_dirs=[d]).discover()
    e = reg.get("keyword")
    assert e.origin == "plugin" and e.replaced


def test_reload_picks_up_changes(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    f = d / "ver.py"
    f.write_text("from nuriguard.sdk import text_detector\n@text_detector(id='ver_test', name='v1')\ndef detect(t):\n    return 0.1\n", encoding="utf-8")
    reg = PluginRegistry(_cfg(), plugin_dirs=[d]).discover()
    assert reg.get("ver_test").name == "v1"
    f.write_text("from nuriguard.sdk import text_detector\n@text_detector(id='ver_test', name='v2')\ndef detect(t):\n    return 0.2\n", encoding="utf-8")
    reg.discover()
    assert reg.get("ver_test").name == "v2"


def test_failed_package_reload_uses_fixed_code(tmp_path):
    d = tmp_path / "p"
    pkg = d / "brokenpkg"
    pkg.mkdir(parents=True)
    (pkg / "impl.py").write_text(textwrap.dedent('''
        from nuriguard.sdk import TextDetector
        class Impl(TextDetector):
            id = "pkg_reload_test"
            name = "old"
            def detect_text(self, text, ctx):
                return 0.0
    '''), encoding="utf-8")
    (pkg / "__init__.py").write_text("from .impl import Impl\nraise RuntimeError('broken')\n", encoding="utf-8")
    reg = PluginRegistry(_cfg(), plugin_dirs=[d]).discover()
    assert reg.get("pkg_reload_test") is None
    (pkg / "impl.py").write_text((pkg / "impl.py").read_text(encoding="utf-8").replace('"old"', '"new"'), encoding="utf-8")
    (pkg / "__init__.py").write_text("from .impl import Impl\n", encoding="utf-8")
    reg.discover()
    assert reg.get("pkg_reload_test").name == "new"
