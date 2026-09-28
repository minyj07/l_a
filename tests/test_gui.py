"""GUI 스모크 테스트 (화면 없이 offscreen 으로 실행)."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 미설치", exc_type=ImportError)

from .conftest import DEMO  # noqa: E402


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _wait(app, cond, timeout=60):
    end = time.time() + timeout
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.02)


def test_main_window_scan(app):
    from nuriguard.gui.main_window import MainWindow

    w = MainWindow()
    w.state.config.set_runtime("ocr.enabled", False)
    w.state.config.set_runtime("llm.enabled", False)
    w.show()
    assert w.tabs.count() == 6
    w.scan_tab.input.setPlainText(str(DEMO / "pages"))
    w.scan_tab.mode.setCurrentIndex(3)  # 사용자 지정
    w.scan_tab.ocr.setChecked(False)
    w.scan_tab.llm.setChecked(False)
    w.scan_tab.start()
    _wait(app, lambda: not w.state.busy)
    assert len(w.scan_tab.model.rows) == 15
    assert any(r.is_illegal for r in w.scan_tab.model.rows)
    w.scan_tab.table.selectRow(0)
    app.processEvents()
    assert "점수" in w.scan_tab.detail.toPlainText()
    w.detectors_tab.refresh()
    assert w.detectors_tab.table.rowCount() >= 9
    w.close()


def test_bench_panel(app, tmp_path, monkeypatch):
    """검증 화면: 벤치마크 사이트 채점 → 추천 설정 찾기(작은 설정 목록) → 결과 표."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    from nuriguard.gui.main_window import MainWindow
    from nuriguard.site import tuning

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(tuning, "PARAMS", [
        tuning.Param("audit.ad_thresholds.hidden", "숨긴 문구 판정 기준", tuning._v("audit.ad_thresholds.hidden", 0.9), ("css",))])
    w = MainWindow()
    cfg = w.state.config
    cfg.set_runtime("llm.enabled", False)
    cfg.set_runtime("audit.engine", "static")
    p = w.eval_tab.bench
    assert w.eval_tab.sections.count() == 2 and p.site_table.rowCount() == 8
    for r in range(p.site_table.rowCount()):
        it = p.site_table.item(r, 0)
        it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in ("css", "clean") else Qt.Unchecked)
    assert p.selected_sites() == ["css", "clean"]
    p._run("bench")
    _wait(app, lambda: not w.state.busy, timeout=180)
    assert p.result is not None and p.site_res.rowCount() == 2
    assert "채점 완료" in p.status.text()
    p._run("tune")
    _wait(app, lambda: not w.state.busy, timeout=240)
    assert p.report is not None and p.rec_table.rowCount() == 1
    assert p.trial_table.rowCount() == 2 and p.btn_report.isEnabled()
    w.close()


def test_audit_tab_test_site(app, tmp_path, monkeypatch):
    """사이트 점검 탭: 내장 테스트 사이트 점검 → 결과 표 → 상태 관리 → 자동 채점."""
    from PySide6.QtWidgets import QMessageBox

    from nuriguard.gui.main_window import MainWindow

    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()) or 0)
    w = MainWindow()
    cfg = w.state.config
    cfg.set_runtime("llm.enabled", False)
    cfg.set_runtime("audit.engine", "static")
    cfg.set_runtime("audit.output_dir", str(tmp_path))
    cfg.set_runtime("audit.run_deferred", False)
    t = w.audit_tab
    t.mode.setCurrentIndex(1)  # 빠름
    t._test_site()
    _wait(app, lambda: not t.running and shown, timeout=240)
    assert len(t.model.rows) >= 26
    assert "탐지 완료" in t.status.text()
    assert shown and "정답 검출" in shown[0]
    assert (tmp_path / "result.json").exists()
    t.table.selectRow(0)
    app.processEvents()
    assert "위치" in t.detail.toPlainText()
    f = t._current()
    t._set_status("false_positive")
    import json

    saved = json.loads((t.run_dir / "audit.json").read_text(encoding="utf-8"))
    assert any(x["status"] == "false_positive" and x["location"] == f.location for x in saved["findings"])
    assert t.history.rowCount() >= 1
    w.close()
