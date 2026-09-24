"""메인 창."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_TITLE, __version__, app_paths
from .audit_tab import AuditTab
from .detectors_tab import DetectorsTab, open_path
from .eval_tab import EvalTab
from .scan_tab import ScanTab
from .settings_tab import SettingsTab
from .state import AppState
from .widgets import QtLogHandler


class LogTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        clear = QPushButton("지우기")
        clear.clicked.connect(self.text.clear)
        row.addStretch(1)
        row.addWidget(clear)
        lay.addLayout(row)

    def append(self, level: str, message: str) -> None:
        color = {"ERROR": "#b42318", "CRITICAL": "#b42318", "WARNING": "#b54708"}.get(level)
        if color:
            safe = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            self.text.appendHtml(f"<span style='color:{color}'>{safe}</span>")
        else:
            self.text.appendPlainText(message)
        self.text.moveCursor(QTextCursor.End)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} v{__version__}")
        self.resize(1280, 860)
        self.state = AppState()

        self.tabs = QTabWidget()
        self.audit_tab = AuditTab(self.state)
        self.scan_tab = ScanTab(self.state)
        self.detectors_tab = DetectorsTab(self.state)
        self.eval_tab = EvalTab(self.state)
        self.settings_tab = SettingsTab(self.state)
        self.log_tab = LogTab()
        self.tabs.addTab(self.audit_tab, "사이트 점검")
        self.tabs.addTab(self.scan_tab, "페이지·파일 검사")
        self.tabs.addTab(self.detectors_tab, "탐지기 관리")
        self.tabs.addTab(self.eval_tab, "검증")
        self.tabs.addTab(self.settings_tab, "설정")
        self.tabs.addTab(self.log_tab, "로그")
        self.setCentralWidget(self.tabs)

        self.handler = QtLogHandler()
        self.handler.setLevel(logging.INFO)
        self.handler.bridge.emitted.connect(self.log_tab.append, Qt.QueuedConnection)
        logging.getLogger().addHandler(self.handler)
        logging.getLogger().setLevel(logging.INFO)

        self._menus()
        self.plugin_label = QLabel()
        self.statusBar().addPermanentWidget(self.plugin_label)
        self._update_plugin_label()
        self.state.plugins_changed.connect(self._update_plugin_label)
        self.state.config_changed.connect(self._update_plugin_label)
        logging.getLogger("nuriguard").info("%s v%s 시작 · 데이터 폴더: %s", APP_TITLE, __version__, app_paths.data_dir())

    def _menus(self) -> None:
        m = self.menuBar().addMenu("파일")
        act = QAction("플러그인 폴더 열기", self)
        act.triggered.connect(lambda: open_path(app_paths.user_plugin_dir()))
        m.addAction(act)
        act = QAction("데이터 폴더 열기", self)
        act.triggered.connect(lambda: open_path(app_paths.data_dir()))
        m.addAction(act)
        m.addSeparator()
        act = QAction("종료", self)
        act.triggered.connect(self.close)
        m.addAction(act)
        h = self.menuBar().addMenu("도움말")
        act = QAction("사용 설명서", self)
        act.triggered.connect(self._open_manual)
        h.addAction(act)
        act = QAction("정보", self)
        act.triggered.connect(self._about)
        h.addAction(act)

    def _update_plugin_label(self) -> None:
        reg = self.state.registry
        ids = reg.ids()
        on = sum(1 for i in ids if reg.is_enabled(i))
        fails = len(reg.failures())
        self.plugin_label.setText(f"탐지기 {on}/{len(ids)} 사용" + (f" · 로드 오류 {fails}" if fails else ""))

    def _open_manual(self) -> None:
        for cand in (app_paths.app_dir() / "docs" / "사용설명서.html", app_paths.app_dir() / "docs" / "사용설명서.md",
                     app_paths.app_dir() / "README.html", app_paths.app_dir() / "README.md"):
            if cand.exists():
                open_path(cand)
                return
        QMessageBox.information(self, "사용 설명서", "README 파일을 찾을 수 없습니다.")

    def _about(self) -> None:
        QMessageBox.about(
            self,
            "정보",
            f"<b>{APP_TITLE}</b><br>버전 {__version__}<br><br>"
            "공공 웹사이트 불법광고(도박·음란·불법대출·마약·불법의약품·위조/사기) 탐지 도구<br>"
            "사이트 점검: 진입 URL → 하위 페이지·게시글·댓글·iframe 탐색 → 닮은꼴 글자·자모 분해·투명 텍스트·화면 밖 은닉 (result.json)<br>"
            "실제 브라우저(Edge) 계산 스타일 분석 · 키워드 사전 · 이미지 OCR · sLLM 재확인 (CPU 전용)<br><br>"
            f"프로그램 폴더: {app_paths.app_dir()}<br>데이터 폴더: {app_paths.data_dir()}",
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.state.busy:
            if QMessageBox.question(self, "종료", "작업이 실행 중입니다. 종료할까요?") != QMessageBox.Yes:
                event.ignore()
                return
            if self.audit_tab.worker:
                self.audit_tab.worker.cancel()
            if self.scan_tab.worker:
                self.scan_tab.worker.cancel()
            if self.eval_tab.worker:
                self.eval_tab.worker.cancel()
        logging.getLogger().removeHandler(self.handler)
        self.audit_tab._stop_test_site()
        self.state.shutdown()
        event.accept()
