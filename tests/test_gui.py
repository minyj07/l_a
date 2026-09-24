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
    assert w.tabs.count() == 5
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
