"""메인 창: 왼쪽 사이드바(메뉴) + 오른쪽 화면."""

from __future__ import annotations

import logging

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_TITLE, __version__, app_paths
from . import theme
from .audit_tab import AuditTab
from .detectors_tab import DetectorsTab, open_path
from .eval_tab import EvalTab
from .scan_tab import ScanTab
from .settings_tab import SettingsTab
from .state import AppState
from .theme import C
from .widgets import QtLogHandler

# (아이콘, 메뉴 이름, 화면 제목, 설명)
PAGES = [
    ("search", "사이트 점검", "사이트 점검",
     "진입 URL 하나로 하위 페이지·게시글·댓글·iframe 을 탐색해 숨기거나 변형한 불법광고를 찾고 result.json 을 만듭니다."),
    ("file", "페이지·파일 검사", "페이지·파일 검사",
     "URL 목록·저장한 HTML·이미지·텍스트 파일을 페이지 단위로 불법광고 여부와 근거를 판정합니다."),
    ("layout-grid", "탐지기 관리", "탐지기 관리",
     "탐지 알고리즘(플러그인)을 추가·제거하고, 사용 여부·가중치·옵션을 바꾸고 계약 검증을 실행합니다."),
    ("chart-column", "검증", "검증",
     "벤치마크 사이트로 사이트 점검 성능을 채점하고 추천 설정을 찾습니다. 정답 데이터셋으로 페이지 판정 성능도 측정합니다."),
    ("settings", "설정", "설정", "점검 방식·결과 파일 위치·OCR·sLLM 등 프로그램 설정을 바꿉니다."),
    ("list", "로그", "로그", "프로그램 동작 기록입니다. 문제가 생기면 이 내용을 함께 전달해 주세요."),
]


class LogTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.text = QPlainTextEdit()
        self.text.setObjectName("log")
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        clear = theme.set_variant(QPushButton("지우기"), "secondary", "trash-2")
        clear.clicked.connect(self.text.clear)
        row.addStretch(1)
        row.addWidget(clear)
        lay.addLayout(row)

    def append(self, level: str, message: str) -> None:
        color = {"ERROR": "#FF8A8A", "CRITICAL": "#FF8A8A", "WARNING": "#FBBF24"}.get(level)
        if color:
            safe = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            self.text.appendHtml(f"<span style='color:{color}'>{safe}</span>")
        else:
            self.text.appendPlainText(message)
        self.text.moveCursor(QTextCursor.End)


class Page(QWidget):
    """화면 머리글(제목·설명) + 내용. bare=True 면 머리글·여백 없이 내용이 화면 전체를 씀 (사이트 점검)."""

    def __init__(self, title: str, subtitle: str, content: QWidget, bare: bool = False) -> None:
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        if bare:
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
        else:
            lay.setContentsMargins(28, 22, 28, 20)
            lay.setSpacing(16)
            lay.addWidget(theme.PageHeader(title, subtitle))
        lay.addWidget(content, 1)
        self.content = content


class Sidebar(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("sidebar")
        self.setFixedWidth(232)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 28, 16, 20)
        lay.setSpacing(4)

        brand = QHBoxLayout()
        brand.setContentsMargins(6, 0, 6, 0)
        brand.setSpacing(10)
        logo = QLabel()
        logo.setFixedSize(34, 40)
        logo.setPixmap(theme.svg_pixmap("brand-shield", 34, 40))
        brand.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(2)
        n1 = QLabel("NuriGuard")
        n1.setObjectName("brandName")
        n2 = QLabel("불법광고 탐지 도구")
        n2.setObjectName("brandSub")
        names.addWidget(n1)
        names.addWidget(n2)
        brand.addLayout(names, 1)
        lay.addLayout(brand)
        lay.addSpacing(24)

        sec = QLabel("메뉴")
        sec.setObjectName("navSection")
        lay.addWidget(sec)
        lay.addSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QPushButton] = []
        for i, (icon_name, label, _t, _s) in enumerate(PAGES):
            b = QPushButton(label)
            b.setObjectName("navItem")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(theme.icon(icon_name, C.TEXT_2, 18, checked_color=C.PRIMARY_TEXT))
            b.setIconSize(QSize(18, 18))
            self.group.addButton(b, i)
            self.buttons.append(b)
            lay.addWidget(b)
            if i == 1:
                div = QFrame()
                div.setObjectName("navDivider")
                div.setFixedHeight(1)
                lay.addSpacing(10)
                lay.addWidget(div)
                lay.addSpacing(10)
                sec2 = QLabel("관리")
                sec2.setObjectName("navSection")
                lay.addWidget(sec2)
                lay.addSpacing(2)
        lay.addStretch(1)

        self.plugin_label = QLabel("")
        self.plugin_label.setObjectName("sideMeta")
        self.plugin_label.setContentsMargins(10, 0, 0, 6)
        lay.addWidget(self.plugin_label)
        self.help_btn = QPushButton("사용 설명서")
        self.info_btn = QPushButton("정보")
        self.folder_btn = QPushButton("폴더 열기")
        for b, ic in ((self.help_btn, "book-open"), (self.info_btn, "info"), (self.folder_btn, "folder")):
            b.setObjectName("sideLink")
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(theme.icon(ic, C.TEXT_2, 16))
            b.setIconSize(QSize(16, 16))
            lay.addWidget(b)
        ver = QLabel(f"버전 {__version__} · CPU 전용")
        ver.setObjectName("sideVersion")
        ver.setContentsMargins(10, 8, 0, 0)
        lay.addWidget(ver)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} v{__version__}")
        self.resize(1360, 880)
        self.setMinimumSize(1180, 720)
        self.state = AppState()

        self.audit_tab = AuditTab(self.state)
        self.scan_tab = ScanTab(self.state)
        self.detectors_tab = DetectorsTab(self.state)
        self.eval_tab = EvalTab(self.state)
        self.settings_tab = SettingsTab(self.state)
        self.log_tab = LogTab()

        self.sidebar = Sidebar()
        # 화면 모음 (이전 버전의 탭과 같은 순서). 사이트 점검은 머리글 없이 화면 전체를 씀
        self.tabs = QStackedWidget()
        for (_icon, _label, title, subtitle), w in zip(PAGES, (self.audit_tab, self.scan_tab, self.detectors_tab,
                                                                self.eval_tab, self.settings_tab, self.log_tab)):
            self.tabs.addWidget(Page(title, subtitle, w, bare=w is self.audit_tab))
        self.sidebar.group.idClicked.connect(self.tabs.setCurrentIndex)
        self.sidebar.buttons[0].setChecked(True)

        central = QWidget()
        cl = QHBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.sidebar)
        cl.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.handler = QtLogHandler()
        self.handler.setLevel(logging.INFO)
        self.handler.bridge.emitted.connect(self.log_tab.append, Qt.QueuedConnection)
        logging.getLogger().addHandler(self.handler)
        logging.getLogger().setLevel(logging.INFO)

        self.sidebar.help_btn.clicked.connect(self._open_manual)
        self.sidebar.info_btn.clicked.connect(self._about)
        folder_menu = QMenu(self)
        folder_menu.addAction(theme.icon("folder", C.TEXT_2, 16), "결과 파일 폴더",
                              lambda: self.audit_tab._open_folder())
        folder_menu.addAction(theme.icon("puzzle", C.TEXT_2, 16), "플러그인 폴더",
                              lambda: open_path(app_paths.user_plugin_dir()))
        folder_menu.addAction(theme.icon("history", C.TEXT_2, 16), "데이터 폴더 (설정·점검 이력)",
                              lambda: open_path(app_paths.data_dir()))
        self.sidebar.folder_btn.clicked.connect(
            lambda: folder_menu.exec(self.sidebar.folder_btn.mapToGlobal(self.sidebar.folder_btn.rect().topRight())))
        self.plugin_label = self.sidebar.plugin_label
        self._update_plugin_label()
        self.state.plugins_changed.connect(self._update_plugin_label)
        self.state.config_changed.connect(self._update_plugin_label)
        logging.getLogger("nuriguard").info("%s v%s 시작 · 데이터 폴더: %s", APP_TITLE, __version__, app_paths.data_dir())

    def show_page(self, index: int) -> None:
        self.sidebar.buttons[index].setChecked(True)
        self.tabs.setCurrentIndex(index)

    def _update_plugin_label(self) -> None:
        reg = self.state.registry
        ids = reg.ids()
        on = sum(1 for i in ids if reg.is_enabled(i))
        fails = len(reg.failures())
        self.plugin_label.setText(f"탐지기 {on}/{len(ids)}개 사용" + (f" · 로드 오류 {fails}" if fails else ""))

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
            f"프로그램 폴더: {app_paths.app_dir()}<br>데이터 폴더: {app_paths.data_dir()}<br><br>"
            f"<span style='color:{C.TEXT_4}'>글꼴: Pretendard (SIL OFL 1.1) · 아이콘: Lucide (ISC)</span>",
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
        self.eval_tab.bench.shutdown()
        self.audit_tab._stop_test_site()
        self.state.shutdown()
        event.accept()
