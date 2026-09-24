from nuriguard.cli import main

from .conftest import DEMO


def test_cli_scan_and_evaluate(tmp_path, capsys):
    out = tmp_path / "res.csv"
    assert main(["scan", str(DEMO / "pages"), "--no-ocr", "--no-llm", "-q", "--out", str(out)]) == 0
    assert out.exists()
    assert main(["evaluate", str(DEMO), "--no-ocr", "--no-llm", "-q", "--out-dir", str(tmp_path / "ev")]) == 0
    assert (tmp_path / "ev" / "report.html").exists()
    assert main(["plugins", "list"]) == 0
    assert main(["plugins", "validate", "keyword"]) == 0
    text = capsys.readouterr().out
    assert "keyword" in text
