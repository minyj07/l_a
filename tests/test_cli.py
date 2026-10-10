import sys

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


def test_cli_without_command(monkeypatch, capsys):
    """명령 없이 실행: 터미널에서는 도움말만, 탐색기에서 두 번 눌러 연 자기만의 콘솔이면 명령을 입력받아 실행."""
    from nuriguard import cli

    monkeypatch.setattr(cli, "_own_console", lambda: False)
    assert main([]) == 0
    assert "usage: nuriguard-cli" in capsys.readouterr().out

    monkeypatch.setattr(cli, "_own_console", lambda: True)
    lines = iter(["plugins list", "no-such-command", 'nuriguard-cli plugins validate "keyword"', "exit"])

    def fake_input(prompt: str = "") -> str:   # 실제 input() 처럼 입력줄 표시를 찍고 다음 줄을 돌려줌
        print(prompt, end="")
        return next(lines)

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(sys, "argv", ["nuriguard-cli"])   # 두 번 눌러 실행한 것처럼 명령줄 인자 없음
    assert main(None) == 0
    out = capsys.readouterr().out
    assert "nuriguard-cli>" in out and "keyword" in out
    assert "(종료 코드 0)" in out and "(종료 코드 2)" in out     # 잘못된 명령은 창을 닫지 않고 오류만 표시
