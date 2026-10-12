"""사이트 점검 화면 (메인 화면).

첫 화면: 큰 문구 + 가운데 주소 캡슐. 주소를 넣고 Enter 나 [▶] 를 누르면 캡슐이 위로 올라가 넓은 판으로 변하고
(점검 모드·중지/다시 탐지·진행 상황·경과 시간), 그 아래로 유형별 요약 카드 → 검출 결과 목록(왼쪽) + 상세(오른쪽)
→ 내보내기 줄이 차례로 올라옵니다. 캡슐의 [×] 를 누르면 첫 화면으로 돌아갑니다.

검출 결과는 유형별로 보여 주고, 근거·위치 확인, 처리 상태(판정)/메모 관리, 보고서 내보내기, 점검 이력,
정답셋 채점(검증)을 제공합니다. 탐지 작업은 백그라운드 스레드(Worker)에서 돌아갑니다.
"""

from __future__ import annotations

import html
import json
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPoint, QRect, QSize, QSortFilterProxyModel, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import app_paths
from ..site.model import TECHNIQUE_LABELS, SiteFinding
from ..site.report import STATUS_LABELS, TECHNIQUE_HELP, export_csv, export_html, export_xlsx, technique_label
from . import theme
from .detectors_tab import open_path
from .stage import Backdrop, Capsule, Hero, Motion, Spinner, ease_plain, fade_anim, finish_fade, prop_anim, tween
from .state import AppState
from .theme import STATUS_COLORS, TECH_COLORS, C, GlassPanel, Pill, PillDelegate, StatCard, TabButton
from .workers import Worker, start_worker

MODES = [("fast", "빠름"), ("balanced", "균형 (권장)"), ("thorough", "정밀")]
MODE_TIP = "균형: 애매한 문구만 sLLM 으로 재확인 · 빠름: sLLM·OCR 끔 · 정밀: 페이지를 더 오래 기다림 (느림)"
CORE = ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")
CHANGE_LABELS = {"new": "신규", "existing": "계속", "reappeared": "재발"}


def _e(s: Any) -> str:
    return html.escape(str(s if s is not None else ""))


def _breakable(url: str) -> str:
    """긴 주소가 칸 안에서 접히도록 '/'·'?'·'&' 뒤에 줄바꿈 허용 문자(ZWSP)를 넣음."""
    out = []
    for ch in url:
        out.append(ch)
        if ch in "/?&=":
            out.append("​")
    return "".join(out)


class FindingModel(QAbstractTableModel):
    HEADERS = ["ID", "유형", "페이지", "위치 (CSS 선택자)", "근거 원문", "신뢰도", "상태", "변화"]

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[SiteFinding] = []

    def set_rows(self, rows: list[SiteFinding]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def append(self, f: SiteFinding) -> None:
        n = len(self.rows)
        self.beginInsertRows(QModelIndex(), n, n)
        self.rows.append(f)
        self.endInsertRows()

    def refresh_row(self, f: SiteFinding) -> None:
        try:
            r = self.rows.index(f)
        except ValueError:
            return
        self.dataChanged.emit(self.index(r, 0), self.index(r, len(self.HEADERS) - 1))

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole) -> Any:  # noqa: N802
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        f = self.rows[index.row()]
        c = index.column()
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            if c == 0:
                return f.id or "-"
            if c == 1:
                if role == Qt.ToolTipRole or f.technique == "ETC":
                    return technique_label(f)
                return TECHNIQUE_LABELS.get(f.technique, f.technique)
            if c == 2:
                return f.url if role == Qt.ToolTipRole else _short_url(f.url)
            if c == 3:
                return f.location
            if c == 4:
                return f.evidence_text if role == Qt.ToolTipRole else f.evidence_text[:120]
            if c == 5:
                return f"{f.confidence:.2f}"
            if c == 6:
                return STATUS_LABELS.get(f.status, f.status)
            if c == 7:
                return CHANGE_LABELS.get(f.detail.get("change", ""), "")
        if role == PillDelegate.PILL_ROLE:
            if c == 1:
                return TECH_COLORS.get(f.technique, TECH_COLORS["ETC"])
            if c == 6:
                return STATUS_COLORS.get(f.status, STATUS_COLORS["new"])
            return None
        if role == Qt.ForegroundRole:
            if c == 7 and f.detail.get("change") in ("new", "reappeared"):
                return QColor(C.DANGER_TEXT)
            if f.status == "false_positive":
                return QColor(C.TEXT_4)
            if c in (0, 5, 7):
                return QColor(C.TEXT_4)
            if c == 3:
                return QColor(C.TEXT_3)
        if role == Qt.FontRole and c == 3:
            return theme.px_font(12)
        if role == Qt.UserRole:
            return f
        return None


def _short_url(url: str) -> str:
    from urllib.parse import urlsplit

    p = urlsplit(url)
    return (p.path or "/") + (f"?{p.query}" if p.query else "")


def _depth(url: str) -> int:
    from urllib.parse import urlsplit

    path = urlsplit(url).path.strip("/")
    return len(path.split("/")) if path else 0


class FindingFilter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.technique = ""
        self.text = ""
        self.hide_fp = False

    def set(self, technique: str | None = None, text: str | None = None, hide_fp: bool | None = None) -> None:
        if technique is not None:
            self.technique = technique
        if text is not None:
            self.text = text.lower()
        if hide_fp is not None:
            self.hide_fp = hide_fp
        self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        f: SiteFinding = self.sourceModel().rows[row]
        if self.technique:
            core = f.technique in CORE
            if self.technique == "ETC":
                if core:
                    return False
            elif f.technique != self.technique:
                return False
        if self.hide_fp and f.status == "false_positive":
            return False
        if self.text:
            hay = f"{f.url} {f.location} {f.evidence_text} {f.reason} {f.extra_finding}".lower()
            return self.text in hay
        return True


class ChallengeBanner(QFrame):
    """보안 확인(Cloudflare 등) 안내: 사용자가 새로 열린 브라우저 창에서 확인을 마치도록 안내 + 남은 시간 + [건너뛰기]."""

    skip = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("challengeBanner")
        self.setStyleSheet(f"QFrame#challengeBanner {{ background: {C.WARNING_SOFT}; border: 1px solid #F3CFA4;"
                           " border-radius: 12px; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(12)
        ic = QLabel()
        ic.setPixmap(theme.pixmap("shield-alert", C.WARNING, 22))
        lay.addWidget(ic, 0, Qt.AlignTop)
        box = QVBoxLayout()
        box.setSpacing(4)
        self.title = QLabel()
        self.title.setStyleSheet(f"color: {C.TEXT}; font-weight: 700; font-size: 14px; background: transparent;")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.text.setStyleSheet(f"color: {C.TEXT_2}; background: transparent;")
        box.addWidget(self.title)
        box.addWidget(self.text)
        lay.addLayout(box, 1)
        self.remain = Pill("", C.WARNING, C.SURFACE)
        lay.addWidget(self.remain, 0, Qt.AlignVCenter)
        self.btn_skip = theme.set_variant(QPushButton("건너뛰기"), "secondary", "x")
        self.btn_skip.setToolTip("확인하지 않고 계속합니다. 보안 확인이 필요한 페이지는 '점검하지 못함'으로 기록합니다.")
        self.btn_skip.clicked.connect(self._skip)
        lay.addWidget(self.btn_skip, 0, Qt.AlignVCenter)
        self._deadline = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.setVisible(False)

    def opening(self, url: str) -> None:
        self.title.setText("보안 확인 화면이 나타났습니다")
        self.text.setText("사람이 직접 확인해야 하는 화면(Cloudflare 등)이라 브라우저 창을 여는 중입니다…\n" + url)
        self.remain.setVisible(False)
        self.btn_skip.setEnabled(True)
        self.setVisible(True)

    def waiting(self, url: str, timeout: float) -> None:
        self.title.setText("브라우저 창에서 보안 확인을 완료해 주세요")
        self.text.setText("새로 열린 브라우저 창에서 '사람입니다' 확인(체크 상자 등)을 마치면 자동으로 이어서 점검합니다. "
                          "확인하는 동안 다른 페이지 점검은 잠시 멈추고, 기다린 시간은 시간 예산에서 빼 줍니다.\n" + url)
        self._deadline = time.monotonic() + max(0.0, timeout)
        self.remain.setVisible(True)
        self.btn_skip.setEnabled(True)
        self._tick()
        self._timer.start(1000)
        self.setVisible(True)

    def done(self) -> None:
        self._timer.stop()
        self.setVisible(False)

    def _skip(self) -> None:
        self.btn_skip.setEnabled(False)
        self.title.setText("보안 확인을 건너뛰는 중…")
        self.skip.emit()

    def _tick(self) -> None:
        left = max(0, int(self._deadline - time.monotonic()))
        self.remain.setText(f"남은 시간 {left // 60}:{left % 60:02d}")


class _Box(QWidget):
    """크기가 바뀌면 알려 주는 빈 위젯 (안의 구역을 직접 배치)."""

    resized = Signal()

    def resizeEvent(self, e: Any) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.resized.emit()


class AuditTab(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.worker: Worker | None = None
        self.thread: Any = None
        self.t0 = 0.0
        self.running = False
        self.result: Any = None
        self.summary: dict[str, Any] = {}
        self.meta: dict[str, Any] = {}
        self.pages: list[dict[str, Any]] = []
        self.run_dir: Path | None = None
        self.visited = 0
        self.phase = "home"
        self._motion: Motion | None = None
        self._test_server: Any = None
        self._score_after: dict[str, Any] | None = None
        self._challenge_skip = threading.Event()
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.load_history()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        self.backdrop = Backdrop(self)
        self.hero = Hero(self)
        self.content = _Box(self)
        self.content.resized.connect(self._layout_content)
        self._build_content()
        self.capsule = Capsule(self)
        self._build_capsule()
        self.content.hide()
        self._apply_phase(animate=False)

    def _build_capsule(self) -> None:
        s = Capsule.SHADOW
        lay = QVBoxLayout(self.capsule)
        lay.setContentsMargins(s, s, s, s)
        lay.setSpacing(0)

        row1 = QWidget()
        row1.setFixedHeight(74)
        r1 = QHBoxLayout(row1)
        r1.setContentsMargins(20, 0, 11, 0)
        r1.setSpacing(14)
        globe = QLabel()
        globe.setFixedSize(22, 22)
        globe.setPixmap(theme.pixmap("globe", "#8D949E", 22))
        r1.addWidget(globe)
        self.url = QLineEdit()
        self.url.setObjectName("urlInput")
        self.url.setPlaceholderText("예) https://www.example.com")
        self.url.setToolTip("주소 하나만 넣으면 하위 페이지·게시글·댓글·iframe 까지 자동으로 탐색합니다. Enter 로 시작")
        self.url.returnPressed.connect(self.start)
        r1.addWidget(self.url, 1)

        # 결과 화면용 조작부: 틀(ctrl_clip)의 너비를 늘이며 나타남
        self.ctrl_clip = QWidget()
        self.ctrl_clip.setFixedSize(0, 44)
        self.ctrl = QWidget(self.ctrl_clip)
        cl = QHBoxLayout(self.ctrl)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        self.btn_clear = QPushButton()
        self.btn_clear.setObjectName("clearBtn")
        self.btn_clear.setFixedSize(30, 30)
        self.btn_clear.setIcon(theme.icon("x", "#5B6370", 14, disabled_color="#B8BEC8"))
        self.btn_clear.setIconSize(QSize(14, 14))
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setToolTip("주소 지우기 · 첫 화면으로")
        self.btn_clear.clicked.connect(self.go_home)
        cl.addWidget(self.btn_clear)
        vdiv = QFrame()
        vdiv.setObjectName("vdivider")
        vdiv.setFixedSize(1, 28)
        cl.addWidget(vdiv)
        self.mode = QComboBox()
        self.mode.setObjectName("modeSelect")
        self.mode.setMinimumWidth(128)
        self.mode.setToolTip(MODE_TIP)
        for key, label in MODES:
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData("balanced")))
        cl.addWidget(self.mode)
        self.btn_stop = QPushButton("중지")
        self.btn_stop.setObjectName("stopBtn")
        self.btn_stop.setIcon(QIcon(theme.square_pixmap(C.DANGER, 10)))
        self.btn_stop.setIconSize(QSize(10, 10))
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setToolTip("점검을 멈추고 지금까지 찾은 결과로 result.json 을 만듭니다")
        self.btn_stop.clicked.connect(self.stop)
        self.btn_stop.setVisible(False)
        cl.addWidget(self.btn_stop)
        self.btn_restart = QPushButton("다시 탐지")
        self.btn_restart.setObjectName("restartBtn")
        self.btn_restart.setIcon(theme.icon("refresh-cw", "#FFFFFF", 14, disabled_color="#FFFFFF"))
        self.btn_restart.setIconSize(QSize(14, 14))
        self.btn_restart.setCursor(Qt.PointingHandCursor)
        self.btn_restart.setToolTip("같은 주소를 다시 점검합니다")
        self.btn_restart.clicked.connect(self.start)
        cl.addWidget(self.btn_restart)
        r1.addWidget(self.ctrl_clip)

        self.btn_start = QPushButton()
        self.btn_start.setObjectName("sendBtn")
        self.btn_start.setFixedSize(52, 52)
        self.btn_start.setIcon(theme.icon("play", "#FFFFFF", 20, disabled_color="#FFFFFF"))
        self.btn_start.setIconSize(QSize(20, 20))
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.setToolTip("탐지 시작 (Enter)")
        self.btn_start.clicked.connect(self.start)
        r1.addWidget(self.btn_start)
        lay.addWidget(row1)

        self.row2 = QWidget()
        r2 = QVBoxLayout(self.row2)
        r2.setContentsMargins(22, 2, 24, 0)
        r2.setSpacing(12)
        st = QHBoxLayout()
        st.setSpacing(10)
        self.spinner = Spinner()
        st.addWidget(self.spinner, 0, Qt.AlignTop)
        self.status = QLabel()
        self.status.setObjectName("capsuleStatus")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        st.addWidget(self.status, 1)
        self.elapsed = Pill("", C.PRIMARY_TEXT, C.PRIMARY_SOFT, height=22)
        st.addWidget(self.elapsed, 0, Qt.AlignTop)
        r2.addLayout(st)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        r2.addWidget(self.progress)
        self.challenge_banner = ChallengeBanner()
        self.challenge_banner.skip.connect(self._challenge_skip.set)
        self.challenge_banner.installEventFilter(self)
        r2.addWidget(self.challenge_banner)
        lay.addWidget(self.row2)
        lay.addStretch(1)
        self.row2.hide()

    def _build_content(self) -> None:
        c = self.content
        # ── 1. 유형별 요약 카드 (누르면 그 유형만 보기) ────────────────
        self.cards_w = QWidget(c)
        g = QHBoxLayout(self.cards_w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(12)
        self.cards: dict[str, StatCard] = {}
        for key in (*CORE, "ETC", "PAGES"):
            label = TECHNIQUE_LABELS.get(key, "") if key in CORE else ("추가 유형" if key == "ETC" else "점검 페이지")
            card = StatCard(key, label, key)
            card.setToolTip(TECHNIQUE_HELP.get(key, "") if key != "PAGES" else "점검한 페이지 목록 보기")
            card.clicked.connect(lambda k=key: self._card_clicked(k))
            g.addWidget(card, 1)
            self.cards[key] = card
        self._set_cards({})

        # ── 2. 결과 목록 (왼쪽) + 상세 (오른쪽) ─────────────────────────
        self.panels_w = QWidget(c)
        ph = QHBoxLayout(self.panels_w)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(16)

        left = GlassPanel()
        self.list_panel = left
        tabs_row = QWidget()
        tabs_row.setObjectName("panelTabs")
        tabs_row.setAttribute(Qt.WA_StyledBackground, True)
        tr = QHBoxLayout(tabs_row)
        tr.setContentsMargins(16, 0, 16, 0)
        tr.setSpacing(4)
        self.tab_results = TabButton("검출 결과")
        self.tab_pages = TabButton("점검한 페이지", C.TEXT_3, "#ECEEF2")
        self.tab_history = TabButton("점검 이력")
        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self._list_names = ("results", "pages", "history")
        for i, b in enumerate((self.tab_results, self.tab_pages, self.tab_history)):
            self.tab_group.addButton(b, i)
            tr.addWidget(b)
        tr.addStretch(1)
        self.tab_group.idClicked.connect(lambda i: self.show_list(self._list_names[i]))
        left.lay.addWidget(tabs_row)

        filt = QWidget()
        filt.setObjectName("panelFilter")
        filt.setAttribute(Qt.WA_StyledBackground, True)
        fl = QHBoxLayout(filt)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.setSpacing(8)
        self.filter_tech = QComboBox()
        self.filter_tech.setObjectName("filterSelect")
        self.filter_tech.setMinimumWidth(150)
        self.filter_tech.addItem("모든 유형", "")
        for t in CORE:
            self.filter_tech.addItem(TECHNIQUE_LABELS[t], t)
        self.filter_tech.addItem("추가 유형", "ETC")
        self.filter_tech.currentIndexChanged.connect(self._filter_changed)
        fl.addWidget(self.filter_tech)
        sb = QFrame()
        sb.setObjectName("searchBox")
        sb.setFixedHeight(34)
        sl = QHBoxLayout(sb)
        sl.setContentsMargins(10, 0, 10, 0)
        sl.setSpacing(6)
        sic = QLabel()
        sic.setFixedSize(14, 14)
        sic.setPixmap(theme.pixmap("search", "#8D949E", 14))
        sl.addWidget(sic)
        self.search = QLineEdit()
        self.search.setObjectName("searchInput")
        self.search.setPlaceholderText("주소·위치·문구 검색")
        self.search.textChanged.connect(self._search_changed)
        sl.addWidget(self.search, 1)
        fl.addWidget(sb, 1)
        self.hide_fp = QCheckBox("오탐 숨기기")
        self.hide_fp.toggled.connect(self._hide_fp_changed)
        fl.addWidget(self.hide_fp)
        left.lay.addWidget(filt)

        self.inner = QStackedWidget()
        self.model = FindingModel()
        self.proxy = FindingFilter()
        self.proxy.setSourceModel(self.model)
        self.table = self._make_view(self.proxy)
        self.pages_table = QTableWidget(0, 6)
        self.pages_table.setObjectName("flatTable")
        self.pages_table.setHorizontalHeaderLabels(["페이지", "제목", "깊이", "검출", "추가 유형", "비고"])
        self.pages_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pages_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.pages_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.pages_table.cellDoubleClicked.connect(self._page_open)
        self.pages_table.setToolTip("두 번 누르면 브라우저에서 그 페이지를 엽니다.")
        self.pages_table.setWordWrap(False)
        theme.style_table(self.pages_table, 42)
        ph2 = self.pages_table.horizontalHeader()
        ph2.setSectionResizeMode(0, QHeaderView.Stretch)
        ph2.setStretchLastSection(False)
        for col, w in ((1, 220), (2, 60), (3, 70), (4, 90), (5, 180)):
            self.pages_table.setColumnWidth(col, w)
        self.history = QTableWidget(0, 6)
        self.history.setObjectName("flatTable")
        self.history.setHorizontalHeaderLabels(["점검 시각", "진입 URL", "4종", "추가", "소요(초)", "폴더"])
        self.history.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.history.horizontalHeader().setStretchLastSection(False)
        self.history.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.history.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.history.setSelectionMode(QAbstractItemView.SingleSelection)
        self.history.setToolTip("두 번 누르면 그 점검 결과를 다시 불러옵니다.")
        self.history.setWordWrap(False)
        self.history.cellDoubleClicked.connect(self._history_open)
        theme.style_table(self.history, 42)
        for col, w in ((0, 150), (2, 60), (3, 60), (4, 80), (5, 240)):
            self.history.setColumnWidth(col, w)
        self._list_pages: dict[str, QWidget] = {}
        for name, view in zip(self._list_names, (self.table, self.pages_table, self.history)):
            wrap = QWidget()
            wl = QVBoxLayout(wrap)
            wl.setContentsMargins(12, 0, 12, 8)
            wl.addWidget(view)
            self.inner.addWidget(wrap)
            self._list_pages[name] = wrap
        left.lay.addWidget(self.inner, 1)
        self.empty_msg = QLabel("아직 점검 결과가 없습니다.", self.table.viewport())
        self.empty_msg.setObjectName("emptyMsg")
        self.empty_msg.setAlignment(Qt.AlignCenter)
        self.empty_msg.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.table.viewport().installEventFilter(self)
        for sig in (self.proxy.rowsInserted, self.proxy.rowsRemoved, self.proxy.modelReset, self.proxy.layoutChanged):
            sig.connect(lambda *_: self._update_empty())
        ph.addWidget(left, 1)

        right = GlassPanel()
        self.detail_panel = right
        self.detail_stack = QStackedWidget()
        right.lay.addWidget(self.detail_stack)
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setContentsMargins(32, 32, 32, 32)
        el.setSpacing(12)
        el.addStretch(1)
        eic = QLabel()
        eic.setObjectName("emptyIcon")
        eic.setFixedSize(52, 52)
        eic.setAlignment(Qt.AlignCenter)
        eic.setPixmap(theme.pixmap("list-checks", C.PRIMARY, 24))
        el.addWidget(eic, 0, Qt.AlignHCenter)
        et = QLabel("검출 항목을 선택하세요")
        et.setObjectName("emptyTitle")
        et.setAlignment(Qt.AlignCenter)
        el.addWidget(et)
        ed = QLabel("목록에서 항목을 고르면 근거 원문·위치·판단 근거와\n조치 방법이 여기에 표시됩니다.")
        ed.setObjectName("emptyText")
        ed.setAlignment(Qt.AlignCenter)
        ed.setWordWrap(True)
        el.addWidget(ed)
        el.addStretch(1)
        self.detail_stack.addWidget(empty)

        det = QWidget()
        dl = QVBoxLayout(det)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)
        head = QWidget()
        head.setObjectName("detailHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        hl = QVBoxLayout(head)
        hl.setContentsMargins(20, 18, 20, 14)
        hl.setSpacing(10)
        hr = QHBoxLayout()
        hr.setSpacing(8)
        self.detail_tech = Pill("", radius=7, height=22)
        self.detail_id = QLabel("")
        self.detail_id.setObjectName("detailId")
        self.detail_state = Pill("", radius=7, height=22)
        hr.addWidget(self.detail_tech)
        hr.addWidget(self.detail_id)
        hr.addStretch(1)
        hr.addWidget(self.detail_state)
        hl.addLayout(hr)
        self.detail_url = QLabel("")
        self.detail_url.setObjectName("detailUrl")
        self.detail_url.setWordWrap(True)
        self.detail_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hl.addWidget(self.detail_url)
        dl.addWidget(head)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 14, 20, 14)
        bl.setSpacing(12)
        self.detail = QTextBrowser()
        self.detail.setObjectName("detail")
        self.detail.setOpenExternalLinks(True)
        self.detail.document().setDocumentMargin(0)
        bl.addWidget(self.detail, 1)
        acts = QHBoxLayout()
        acts.setSpacing(6)
        self.detail_buttons: list[QPushButton] = []
        for text, ic, slot, tip in (("선택자 복사", "copy", self._copy_selector, "위치(CSS 선택자)를 클립보드에 복사"),
                                    ("페이지 열기", "external-link", self._open_page, "브라우저에서 해당 페이지 열기"),
                                    ("근거 화면", "scan-eye", self._evidence, "숨김을 풀고 강조한 화면을 저장해 보여 줌")):
            b = theme.set_variant(QPushButton(text), "secondary")
            b.setObjectName("detailAct")
            b.setToolTip(tip)
            b.clicked.connect(slot)
            acts.addWidget(b, 1)
            self.detail_buttons.append(b)
        bl.addLayout(acts)
        dl.addWidget(body, 1)
        foot = QWidget()
        foot.setObjectName("detailFoot")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        fo = QVBoxLayout(foot)
        fo.setContentsMargins(20, 14, 20, 18)
        fo.setSpacing(8)
        jl = QLabel("판정")
        jl.setObjectName("sectionLabel")
        fo.addWidget(jl)
        jr = QHBoxLayout()
        jr.setSpacing(8)
        for text, variant, slot, tip, stretch in (
            ("불법광고 확인", "danger", lambda: self._set_status("confirmed"), "처리 상태: 불법광고 확인", 13),
            ("오탐", "secondary", lambda: self._set_status("false_positive"), "처리 상태: 오탐 (다음 점검에도 이어서 표시)", 10),
            ("조치 완료", "secondary", lambda: self._set_status("resolved"), "처리 상태: 조치 완료", 10),
        ):
            b = theme.set_variant(QPushButton(text), variant, size="md")
            b.setToolTip(tip)
            b.clicked.connect(slot)
            jr.addWidget(b, stretch)
            self.detail_buttons.append(b)
        fo.addLayout(jr)
        dl.addWidget(foot)
        memo = theme.set_variant(QPushButton(), "secondary", "sticky-note")
        memo.setObjectName("iconBtn")
        memo.setToolTip("처리 메모 남기기")
        memo.clicked.connect(self._memo)
        acts.addWidget(memo)
        self.detail_buttons.append(memo)
        self.detail_stack.addWidget(det)
        ph.addWidget(right)
        self._show_empty_detail()

        # ── 3. 내보내기·검증 ───────────────────────────────────────────
        self.export_w = QWidget(c)
        eh = QHBoxLayout(self.export_w)
        eh.setContentsMargins(0, 0, 0, 0)
        eh.setSpacing(6)
        lab = QLabel("내보내기")
        lab.setObjectName("exportLabel")
        eh.addWidget(lab)
        eh.addSpacing(6)
        for text, slot, tip in (("결과 폴더", self._open_folder, "result.json 이 있는 폴더 열기"),
                                ("result.json", self._open_result, "result.json 파일 열기"),
                                ("보고서", self._report_html, "HTML 보고서 만들기 (보고·결재용)"),
                                ("엑셀", self._export_xlsx, "엑셀 파일로 내보내기"),
                                ("CSV", self._export_csv, "CSV 파일로 내보내기")):
            b = theme.set_variant(QPushButton(text), "glass")
            b.setToolTip(tip)
            b.clicked.connect(slot)
            eh.addWidget(b)
        eh.addStretch(1)
        b = theme.set_variant(QPushButton("정답셋 채점"), "outline")
        b.setToolTip("result.json 을 정답 파일과 비교해 정답 검출 수·정확도·예상 점수를 계산합니다.")
        b.clicked.connect(self._score_dialog)
        eh.addWidget(b)
        b = theme.set_variant(QPushButton("테스트 사이트로 검증"), "outline")
        b.setToolTip("프로그램에 들어 있는 테스트 사이트(정답 32건)를 실행해 점검하고 바로 채점합니다.\n탐지기를 추가·수정한 뒤 성능을 확인할 때 사용하세요.")
        b.clicked.connect(self._test_site)
        eh.addWidget(b)
        self.show_list("results")

    def _make_view(self, proxy: QSortFilterProxyModel) -> QTableView:
        v = QTableView()
        v.setObjectName("flatTable")
        v.setModel(proxy)
        v.setSortingEnabled(True)
        v.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.setSelectionMode(QAbstractItemView.SingleSelection)
        v.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.setWordWrap(False)
        v.setTextElideMode(Qt.ElideMiddle)
        theme.style_table(v, 44)
        pill = PillDelegate(v)
        v.setItemDelegateForColumn(1, pill)
        v.setItemDelegateForColumn(6, pill)
        tail = theme.ElideDelegate(v, Qt.ElideLeft)
        v.setItemDelegateForColumn(2, tail)
        v.setItemDelegateForColumn(3, tail)
        v.setItemDelegateForColumn(4, theme.ElideDelegate(v, Qt.ElideRight))
        h = v.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(False)
        h.setMinimumSectionSize(48)
        for col, w in enumerate((58, 120, 180, 200, 240, 60, 84, 48)):
            v.setColumnWidth(col, w)
        for col in (0, 5, 7):  # ID·신뢰도·변화는 상세 보기에 표시
            v.setColumnHidden(col, True)
        v.sortByColumn(0, Qt.AscendingOrder)
        v.selectionModel().currentRowChanged.connect(self._row_changed)
        v.setContextMenuPolicy(Qt.CustomContextMenu)
        v.customContextMenuRequested.connect(self._context_menu)
        return v

    # ------------------------------------------------------------------ 배치·전환
    def resizeEvent(self, e: Any) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._apply_phase(animate=False)

    def eventFilter(self, obj: Any, ev: QEvent) -> bool:  # noqa: N802
        t = ev.type()
        table = getattr(self, "table", None)
        banner = getattr(self, "challenge_banner", None)
        if table is not None and obj is table.viewport() and t == QEvent.Resize:
            self._resize_columns()
            self._update_empty()
        elif banner is not None and obj is banner and t in (QEvent.Show, QEvent.Hide, QEvent.ShowToParent, QEvent.HideToParent):
            QTimer.singleShot(0, self._relayout)
        return super().eventFilter(obj, ev)

    def _relayout(self) -> None:
        """상태 글·안내 띠 높이가 바뀌었을 때 캡슐 높이를 다시 맞춤 (전환 중이면 전환이 끝날 때 맞춤)."""
        if self.phase == "results" and (self._motion is None or not self._motion.running):
            self._apply_phase(animate=False)

    def _capsule_height(self) -> int:
        if self.phase != "results":
            return 76
        avail = max(200, self.width() - 80 - 22 - 24 - 14 - 10 - 10 - 72)
        status_h = max(18, self.status.heightForWidth(avail))
        h = 74 + 2 + status_h + 12 + 6 + 28
        if self.challenge_banner.isVisible():
            bw = max(200, self.width() - 80 - 22 - 24)
            bh = self.challenge_banner.heightForWidth(bw) if self.challenge_banner.hasHeightForWidth() else -1
            h += 12 + (bh if bh > 0 else self.challenge_banner.sizeHint().height())
        return h

    def _targets(self) -> tuple[QRect, float, QPoint]:
        w_, h_ = max(self.width(), 1), max(self.height(), 1)
        if self.phase == "results":
            body = QRect(40, 28, w_ - 80, self._capsule_height())
            radius = 22.0
        else:
            w = min(836, w_ - 80)
            body = QRect((w_ - w) // 2, h_ // 2 - 8, w, 76)
            radius = 38.0
        hero_pos = QPoint(0, h_ // 2 - 150 + (-60 if self.phase == "results" else 0))
        return body, radius, hero_pos

    def _apply_phase(self, animate: bool) -> None:
        if self._motion is not None:
            m, self._motion = self._motion, None
            m.stop()
        w_, h_ = max(self.width(), 1), max(self.height(), 1)
        results = self.phase == "results"
        self.backdrop.setGeometry(0, 0, w_, h_)
        body, radius, hero_pos = self._targets()
        self.hero.resize(w_, self.hero.sizeHint().height())
        top = body.bottom() + 1 + 20
        self.content.setGeometry(40, top, w_ - 80, max(100, h_ - top - 24))
        ctrl_w = self.ctrl.sizeHint().width()
        self.ctrl.setGeometry(0, 0, ctrl_w, 44)
        if not animate:
            self.capsule.set_body_geometry(body)
            self.capsule.radius = radius
            self.hero.setGraphicsEffect(None)
            self.hero.move(hero_pos)
            self.hero.setVisible(not results)
            self.backdrop.shift = 1.0 if results else 0.0
            self.btn_start.setFixedWidth(0 if results else 52)
            self.btn_start.setVisible(not results)
            self.ctrl_clip.setGraphicsEffect(None)
            self.ctrl_clip.setFixedWidth(ctrl_w if results else 0)
            self.ctrl_clip.setVisible(results)
            self.row2.setGraphicsEffect(None)
            self.row2.setVisible(results)
            for sec in (self.cards_w, self.panels_w, self.export_w):
                sec.setGraphicsEffect(None)
                sec.setVisible(True)
            self.content.setVisible(results)
            self._layout_content()
            return
        m = Motion()
        self._motion = m
        m.add(prop_anim(self.capsule, b"geometry", Capsule.outer(body), 750))
        m.add(prop_anim(self.capsule, b"radius", radius, 750))
        self.hero.setVisible(True)
        m.add(prop_anim(self.hero, b"pos", hero_pos, 600))
        m.add(fade_anim(self.hero, not results, 450), finisher=lambda: finish_fade(self.hero, not results))
        m.add(prop_anim(self.backdrop, b"shift", 1.0 if results else 0.0, 1000))
        self.btn_start.setVisible(True)
        m.add(tween(self.btn_start.width(), 0 if results else 52, 400, self.btn_start.setFixedWidth, ease_plain()),
              finisher=lambda: (self.btn_start.setFixedWidth(0 if results else 52), self.btn_start.setVisible(not results)))
        self.ctrl_clip.setVisible(True)
        m.add(tween(self.ctrl_clip.width(), ctrl_w if results else 0, 600, self.ctrl_clip.setFixedWidth), 250 if results else 0,
              finisher=lambda: self.ctrl_clip.setFixedWidth(ctrl_w if results else 0))
        m.add(fade_anim(self.ctrl_clip, results, 400), 350 if results else 0,
              finisher=lambda: finish_fade(self.ctrl_clip, results))
        self.row2.setVisible(True)
        m.add(fade_anim(self.row2, results, 400), 450 if results else 0, finisher=lambda: finish_fade(self.row2, results))
        self.content.setVisible(True)
        self._layout_content()
        for sec, dy, (mv, md, fd, fdl) in ((self.cards_w, 140, (700, 200, 500, 250)),
                                           (self.panels_w, 220, (800, 300, 500, 350)),
                                           (self.export_w, 260, (800, 400, 500, 450))):
            m.slide_fade(sec, sec.pos(), dy, results, mv, md, fd, fdl)
        m.on_finish(self._after_motion)
        m.start()

    def _after_motion(self) -> None:
        """전환이 끝나면 모든 값을 목표 상태로 맞춤 (반올림 오차·중간에 바뀐 상태 글 반영)."""
        self._motion = None
        QTimer.singleShot(0, lambda: self._apply_phase(animate=False) if self._motion is None else None)

    def _layout_content(self) -> None:
        w, h = self.content.width(), self.content.height()
        ch = self.cards_w.sizeHint().height()
        eh = 38
        self.detail_panel.setFixedWidth(max(300, min(360, int(w * 0.28))))
        if self._motion is not None and self._motion.running:
            return
        self.cards_w.setGeometry(0, 0, w, ch)
        self.export_w.setGeometry(0, h - eh, w, eh)
        self.panels_w.setGeometry(0, ch + 16, w, max(120, h - ch - 16 - 16 - eh))

    def _resize_columns(self) -> None:
        avail = self.table.viewport().width() - 120 - 84 - 4
        if avail > 120:
            for col, frac in ((2, 0.29), (3, 0.32), (4, 0.39)):
                self.table.setColumnWidth(col, int(avail * frac))
        self.empty_msg.setGeometry(self.table.viewport().rect())

    def _update_empty(self) -> None:
        n = self.proxy.rowCount()
        if self.model.rows:
            text = "조건에 맞는 항목이 없습니다."
        else:
            text = "탐지를 준비하고 있습니다…" if self.running else "아직 검출된 항목이 없습니다."
        self.empty_msg.setText(text)
        self.empty_msg.setGeometry(self.table.viewport().rect())
        self.empty_msg.setVisible(n == 0)
        if n == 0:
            self.empty_msg.raise_()

    def _refresh_ctrl(self) -> None:
        w = self.ctrl.sizeHint().width()
        self.ctrl.setGeometry(0, 0, w, 44)
        if self.phase == "results" and (self._motion is None or not self._motion.running):
            self.ctrl_clip.setFixedWidth(w)

    def _go_results(self) -> None:
        if self.phase != "results":
            self.phase = "results"
            self._apply_phase(animate=True)

    def go_home(self) -> None:
        """[×]: 결과를 지우고 첫 화면으로."""
        if self.running or self.phase == "home":
            return
        self.phase = "home"
        self.url.clear()
        self._clear_results()
        self.summary = {}
        self.meta = {}
        self.run_dir = None
        self.search.clear()
        self.filter_tech.setCurrentIndex(0)
        self.hide_fp.setChecked(False)
        self._apply_phase(animate=True)
        self.url.setFocus()

    def _clear_results(self) -> None:
        self.model.set_rows([])
        self.pages_table.setRowCount(0)
        self.pages = []
        self.visited = 0
        self.result = None
        self._show_empty_detail()
        self._set_cards({})
        self._update_tabs()

    def show_list(self, name: str) -> None:
        """결과 목록 패널의 탭: results / pages / history."""
        self.inner.setCurrentWidget(self._list_pages[name])
        btn = {"results": self.tab_results, "pages": self.tab_pages, "history": self.tab_history}[name]
        if not btn.isChecked():
            btn.setChecked(True)

    def _filter_changed(self, _i: int) -> None:
        t = self.filter_tech.currentData() or ""
        self.proxy.set(technique=t)
        for key, card in self.cards.items():
            card.set_active(bool(t) and key == t)

    def _card_clicked(self, key: str) -> None:
        if key == "PAGES":
            self.show_list("pages")
            return
        cur = self.filter_tech.currentData() or ""
        idx = self.filter_tech.findData("" if cur == key else key)
        self.filter_tech.setCurrentIndex(max(0, idx))
        self.show_list("results")

    def _say(self, lead: str, rest: str = "", color: str = "", tip: str = "") -> None:
        """캡슐의 상태 줄: 굵은 머리말 · 설명 (여러 줄이면 줄바꿈)."""
        self._status_parts = (lead, rest, color, tip)
        text = f"<b style='color:{color or C.PRIMARY_TEXT}'>{_e(lead)}</b>"
        if rest:
            text += " · " + _e(rest).replace("\n", "<br>")
        self.status.setText(text)
        self.status.setToolTip(tip)
        self._relayout()

    def _say_more(self, line: str) -> None:
        """상태 줄의 머리말은 그대로 두고 아래에 한 줄 덧붙임 (채점 결과 등)."""
        lead, rest, color, tip = getattr(self, "_status_parts", ("", "", "", ""))
        rest = "\n".join([ln for ln in rest.split("\n") if ln and not ln.startswith(("채점 중", "채점 결과"))] + [line])
        self._say(lead or "안내", rest, color, tip)

    def _set_elapsed(self, text: str, state: str) -> None:
        self.elapsed.setText(text)
        self.elapsed.setVisible(bool(text))
        self.elapsed.setProperty("state", state)
        fg, bg = {"running": (C.PRIMARY_TEXT, C.PRIMARY_SOFT), "done": (C.SUCCESS, C.SUCCESS_SOFT),
                  "error": (C.DANGER_TEXT, C.DANGER_SOFT)}.get(state, (C.TEXT_3, "#ECEEF2"))
        self.elapsed.set_colors(fg, bg)

    def _search_changed(self, text: str) -> None:
        self.proxy.set(text=text)

    def _hide_fp_changed(self, on: bool) -> None:
        self.proxy.set(hide_fp=on)

    def _set_cards(self, counts: dict[str, int]) -> None:
        for key, card in self.cards.items():
            card.set_value(counts.get(key, 0))

    def _counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for f in self.model.rows:
            key = f.technique if f.technique in CORE else "ETC"
            c[key] = c.get(key, 0) + 1
        c["PAGES"] = self.visited
        return c

    def _update_tabs(self) -> None:
        self.tab_results.set_count(len(self.model.rows))
        self.tab_pages.set_count(self.visited)

    @property
    def core_rows(self) -> list[SiteFinding]:
        return [f for f in self.model.rows if f.technique in CORE]

    @property
    def extra_rows(self) -> list[SiteFinding]:
        return [f for f in self.model.rows if f.technique not in CORE]

    # ------------------------------------------------------------------ 실행
    def _config_for_run(self) -> Any:
        cfg = self.state.config
        mode = self.mode.currentData()
        preset = cfg.preset(mode) if hasattr(cfg, "preset") else {}
        rt = {"audit": dict((preset or {}).get("audit", {}))}
        return cfg.copy(rt)

    def start(self, url: str | None = None, score_with: dict[str, Any] | None = None) -> None:
        if self.running:
            return
        if self.state.busy:
            QMessageBox.information(self, "작업 중", "다른 작업이 실행 중입니다. 끝난 뒤 다시 시도하세요.")
            return
        url = (url if isinstance(url, str) and url else self.url.text()).strip()
        if not url:
            QMessageBox.information(self, "주소 필요", "점검할 사이트 주소(진입 URL)를 입력하세요.")
            return
        self.url.setText(url)
        self._score_after = score_with
        self._clear_results()
        cfg = self._config_for_run()
        registry = self.state.registry
        services = self.state.services
        self._challenge_skip.clear()
        self.challenge_banner.done()
        skip = self._challenge_skip

        def job(w: Worker) -> Any:
            from ..site.auditor import AuditCallbacks, SiteAuditor

            cb = AuditCallbacks(
                on_status=lambda m: w.message.emit("status", m),
                on_page=lambda p: w.item.emit(("page", p)),
                on_finding=lambda f: w.item.emit(("finding", f)),
                on_progress=lambda v, q, e: w.progress.emit(v, q, ""),
                on_phase=lambda name, info: w.item.emit(("phase", name, info)),
                on_challenge=lambda name, info: w.item.emit(("challenge", name, info)),
            )
            auditor = SiteAuditor(cfg, registry=registry, services=services, callbacks=cb, cancel_event=w.cancel_event,
                                  challenge_skip=skip)
            try:
                return auditor.run(url)
            finally:
                auditor.close()

        self.worker = Worker(job)
        self.worker.message.connect(self._on_message)
        self.worker.item.connect(self._on_item)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        self.thread = start_worker(self, self.worker)
        self.running = True
        self.state.set_busy(True)
        self.backdrop.set_busy(True)
        self.btn_stop.setVisible(True)
        self.btn_restart.setVisible(False)
        self.btn_clear.setEnabled(False)
        self._refresh_ctrl()
        self.progress.setRange(0, 0)
        self.t0 = time.monotonic()
        self._timer.start(100)
        self.spinner.set_mode("spin")
        self._set_elapsed("0.0초", "running")
        self._say("탐지 중", "브라우저를 준비하고 있습니다")
        self.show_list("results")
        self._update_empty()
        self._go_results()

    def stop(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self._say("중지하는 중", "지금까지 찾은 결과로 result.json 을 만듭니다")

    def _tick(self) -> None:
        self.elapsed.setText(f"{time.monotonic() - self.t0:.1f}초")

    def _on_message(self, level: str, msg: str) -> None:
        if level == "status" and self.running:
            self._say("탐지 중", msg)

    def _on_progress(self, visited: int, queued: int, _msg: str) -> None:
        self.visited = visited
        self._say("탐지 중", f"방문 {visited}쪽 · 대기 {queued}쪽 · 검출 {len(self.model.rows)}건")
        self._set_cards(self._counts())
        self._update_tabs()

    def _add_page_row(self, url: str, title: str, findings: int, extras: int, note: str) -> None:
        r = self.pages_table.rowCount()
        self.pages_table.insertRow(r)
        for c, v in enumerate((_short_url(url), title, str(_depth(url)), f"{findings}건", f"{extras}건", note)):
            it = QTableWidgetItem(v)
            if c == 0:
                it.setToolTip(url)
                it.setData(Qt.UserRole, url)
            if c in (3, 4):
                it.setForeground(QColor(C.TEXT) if (findings if c == 3 else extras) else QColor(C.TEXT_4))
            self.pages_table.setItem(r, c, it)

    def _on_item(self, item: Any) -> None:
        kind = item[0]
        if kind == "page":
            p = item[1]
            from dataclasses import asdict

            self.pages.append(asdict(p))
            note = p.error or (f"같은 내용: {p.duplicate_of}" if p.duplicate_of else "")
            self._add_page_row(p.url, p.title, p.findings, p.extra_findings, note)
        elif kind == "finding":
            self.model.append(item[1])
            self._set_cards(self._counts())
            self._update_tabs()
        elif kind == "challenge":
            name, info = item[1], item[2]
            if name == "challenge_opening":
                self.challenge_banner.opening(info.get("url", ""))
            elif name == "challenge":
                self.challenge_banner.waiting(info.get("url", ""), float(info.get("timeout", 300) or 300))
                QApplication.alert(self.window(), 0)  # 작업 표시줄에서 알림
            elif name == "challenge_done":
                self.challenge_banner.done()
        elif kind == "phase":
            name, info = item[1], item[2]
            if name == "done":
                self._timer.stop()
                el = info.get("elapsed_sec", 0.0)
                self._set_elapsed(f"{el:.1f}초", "done")
                self.spinner.set_mode("done")
                path = info.get("result_path", "")
                self._say("탐지 완료", f"4종 {info.get('findings', 0)}건 · 추가 유형 {info.get('extra_findings', 0)}건 · result.json 저장",
                          C.TEXT, tip=f"result.json: {path}")
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
            elif name == "extras":
                self.progress.setRange(0, 0)
                self._say("추가 분석 중", "이미지 OCR 등 느린 추가 유형을 분석하고 있습니다 (result.json 은 이미 저장됨)")
            elif name == "verify":
                if info.get("candidates"):
                    self._say("재확인 중", f"애매한 후보 {info['candidates']}건을 sLLM 으로 재확인하고 있습니다")

    def _on_failed(self, msg: str) -> None:
        self._end()
        self.spinner.set_mode("error")
        self._set_elapsed(self.elapsed.text(), "error")
        self._say("점검 실패", msg, C.DANGER_TEXT)
        self._stop_test_site()
        QMessageBox.critical(self, "점검 실패", msg)

    def _on_finished(self, result: Any) -> None:
        self._end()
        self.result = result
        self.summary = result.summary_dict()
        self.meta = result.meta
        self.run_dir = Path(result.run_dir) if result.run_dir else None
        self.visited = self.summary.get("pages", 0)
        self.model.set_rows(list(result.findings) + list(result.extra_findings))
        self._set_cards(self._counts())
        self._update_tabs()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        total = len(result.findings) + len(result.extra_findings)
        lines = [f"방문 {self.visited}쪽 · 검출 {total}건 (4종 {len(result.findings)} · 추가 유형 {len(result.extra_findings)}) · "
                 f"{result.elapsed_sec:.1f}초 · 엔진 {result.engine}"]
        if result.timed_out:
            lines.append("시간 예산을 넘겨 일부만 점검했습니다")
        if result.error:
            lines.append(f"오류: {result.error}")
        ch = result.stats.get("challenge")
        if ch:
            line = (f"보안 확인 {ch.get('pages', 0)}쪽: 직접 통과 {ch.get('user', 0)}회 · 자동 통과 {ch.get('auto', 0)}쪽 · "
                    f"점검하지 못함 {ch.get('failed', 0) + ch.get('blocked', 0)}쪽")
            if ch.get("blocked"):
                line += " (접속 차단 — 누리집 운영 기관에 점검 PC 접속 허용을 요청하세요)"
            lines.append(line)
        cmp = result.stats.get("compare")
        if cmp:
            lines.append(f"이전 점검({cmp.get('previous_started', '')}) 대비: 신규 {cmp.get('new', 0)} · 계속 {cmp.get('existing', 0)}"
                         f" · 재발 {cmp.get('reappeared', 0)} · 사라짐 {cmp.get('gone', 0)} (처리 상태·메모는 이어서 표시)")
        if result.cancelled:
            lead, state, color = "탐지 중지됨", "stopped", C.TEXT_2
        elif result.error:
            lead, state, color = "탐지 완료 (오류 있음)", "error", C.DANGER_TEXT
        else:
            lead, state, color = "탐지 완료", "done", C.TEXT
        self.spinner.set_mode(state)
        self._set_elapsed(f"{result.elapsed_sec:.1f}초", state)
        self._say(lead, "\n".join(lines), color, tip=f"result.json: {result.result_path}" if result.result_path else "")
        self.load_history()
        if self._score_after:
            self._run_score(result.result_path, self._score_after)

    def _end(self) -> None:
        self._timer.stop()
        self.challenge_banner.done()
        self.running = False
        self.state.set_busy(False)
        self.backdrop.set_busy(False)
        self.btn_stop.setVisible(False)
        self.btn_restart.setVisible(True)
        self.btn_clear.setEnabled(True)
        self._refresh_ctrl()
        self.progress.setRange(0, 1)
        self.worker = None
        self._update_empty()

    # ------------------------------------------------------------------ 상세
    def _current(self) -> SiteFinding | None:
        idx = self.table.currentIndex()
        if not idx.isValid():
            return None
        return self.table.model().data(idx, Qt.UserRole)

    def _show_empty_detail(self) -> None:
        self.detail_stack.setCurrentIndex(0)
        for b in getattr(self, "detail_buttons", []):
            b.setEnabled(False)

    def _row_changed(self, cur: QModelIndex, _prev: QModelIndex) -> None:
        f = cur.model().data(cur, Qt.UserRole) if cur.isValid() else None
        if f is None:
            return
        fg, soft = TECH_COLORS.get(f.technique, TECH_COLORS["ETC"])
        sfg, sbg = STATUS_COLORS.get(f.status, STATUS_COLORS["new"])
        self.detail_tech.setText(TECHNIQUE_LABELS.get(f.technique, f.technique) if f.technique in CORE else technique_label(f))
        self.detail_tech.set_colors(fg, soft)
        self.detail_state.setText(STATUS_LABELS.get(f.status, f.status))
        self.detail_state.set_colors(sfg, sbg)
        self.detail_id.setText(f"#{f.id}" if f.id else "")
        self.detail_url.setText(_breakable(f.url))
        self.detail_url.setToolTip(f.url)
        for b in self.detail_buttons:
            b.setEnabled(True)
        self.detail_stack.setCurrentIndex(1)

        def label(text: str, first: bool = False) -> str:
            top = 0 if first else 14
            return f"<p style='margin:{top}px 0 6px 0;font-size:12px;font-weight:600;color:{C.TEXT_4}'>{text}</p>"

        def box(inner: str, bg: str, color: str = C.TEXT, mono: bool = False, big: bool = False) -> str:
            style = ("font-family:Consolas,'Cascadia Mono',monospace;font-size:12px;" if mono
                     else ("font-size:18px;font-weight:600;" if big else ""))
            return (f"<table width='100%' cellspacing='0' cellpadding='10' style='background-color:{bg};border:0'>"
                    f"<tr><td style='{style}color:{color}'>{inner}</td></tr></table>")

        meta = [f"유형 {_e(f.technique)}", f"탐지기 {_e(f.detector)}", f"신뢰도 {f.confidence:.2f}"]
        if f.detail.get("ad_score") is not None:
            meta.append(f"광고 점수 {float(f.detail.get('ad_score')):.2f}")
        if f.detail.get("llm") is not None:
            meta.append(f"sLLM {float(f.detail.get('llm')):.2f}")
        if f.category:
            meta.append(f"분류 {_e(f.category)}")
        change = CHANGE_LABELS.get(f.detail.get("change", ""), "")
        if change:
            meta.append(f"이전 점검 대비 {change}")
        parts = [label("근거 원문", first=True), box(_e(f.evidence_text), C.SUBTLE, big=True)]
        if f.terms:
            parts.append(f"<p style='margin:8px 0 0 0;color:#4A5260'>→ 키워드 <b style='color:{fg}'>{_e(', '.join(f.terms[:10]))}</b></p>")
        parts += [label("위치 (CSS 선택자)"), box(_e(f.location), C.SUBTLE, "#2A3240", mono=True)]
        if f.frame_url and f.frame_url != f.url:
            parts += [label("iframe 문서"), f"<p style='margin:0;color:{C.TEXT_2}'>{_e(f.frame_url)}</p>"]
        if f.page_title:
            parts += [label("페이지 제목"), f"<p style='margin:0;color:{C.TEXT_2}'>{_e(f.page_title)}</p>"]
        parts += [label("판단 근거"), f"<p style='margin:0;color:#2A3240;line-height:160%'>{_e(f.reason)}</p>",
                  f"<p style='margin:8px 0 0 0;color:{C.TEXT_3};line-height:150%'>{_e(TECHNIQUE_HELP.get(f.technique, ''))}</p>"]
        if f.memo:
            parts += [label("메모"), box(_e(f.memo), C.WARNING_SOFT, C.TEXT)]
        parts.append(f"<p style='margin:16px 0 0 0;font-size:12px;color:{C.TEXT_4}'>{' · '.join(meta)}</p>")
        self.detail.setHtml("".join(parts))

    def _context_menu(self, pos: Any) -> None:
        f = self._current()
        if f is None:
            return
        m = QMenu(self)
        m.addAction("선택자 복사", self._copy_selector)
        m.addAction("페이지 주소 복사", lambda: QGuiApplication.clipboard().setText(f.url))
        m.addAction("근거 원문 복사", lambda: QGuiApplication.clipboard().setText(f.evidence_text))
        m.addAction("브라우저에서 페이지 열기", self._open_page)
        m.addAction("메모…", self._memo)
        m.addSeparator()
        for key in ("confirmed", "false_positive", "resolved", "new"):
            m.addAction(f"상태: {STATUS_LABELS[key]}", lambda k=key: self._set_status(k))
        m.exec(self.sender().viewport().mapToGlobal(pos))

    def _copy_selector(self) -> None:
        f = self._current()
        if f is not None:
            QGuiApplication.clipboard().setText(f.location)
            self._say("복사함", "선택자: " + f.location, C.TEXT)

    def _open_page(self) -> None:
        f = self._current()
        if f is not None:
            QDesktopServices.openUrl(QUrl(f.url))

    def _page_open(self, row: int, _col: int) -> None:
        it = self.pages_table.item(row, 0)
        if it:
            QDesktopServices.openUrl(QUrl(it.data(Qt.UserRole) or it.text()))

    def _evidence(self) -> None:
        """선택한 검출 요소의 숨김을 풀고 강조한 화면을 저장해 보여 줌."""
        f = self._current()
        if f is None:
            return
        cfg = self.state.config
        folder = (self.run_dir or app_paths.data_dir()) / "evidence"
        out = folder / f"{(f.id or 'finding')}_{f.technique}.png"
        url, loc = f.url, f.location
        self._evidence_target = f

        def job(w: Worker) -> Any:
            from ..site.evidence import capture_evidence

            return capture_evidence(cfg, url, loc, out)

        worker = Worker(job)
        worker.finished.connect(self._evidence_done)
        worker.failed.connect(self._score_failed)
        self._evidence_worker = worker
        self._say("근거 화면 만드는 중", "페이지를 열어 숨김을 풀고 강조합니다", C.TEXT)
        start_worker(self, worker)

    def _evidence_done(self, res: Any) -> None:
        if not res.get("ok"):
            QMessageBox.warning(self, "근거 화면", f"만들지 못했습니다: {res.get('error', '')}\n(페이지 내용이 바뀌었거나 접속할 수 없는 경우)")
            return
        f = getattr(self, "_evidence_target", None)
        if f is not None:
            f.detail["evidence_image"] = res["path"]
            self._save_run()
        self._say("근거 화면 저장", f"{res['path']} (풀어 준 숨김: {', '.join(res.get('revealed') or []) or '없음'})", C.TEXT)
        open_path(Path(res["path"]))

    def _set_status(self, status: str) -> None:
        f = self._current()
        if f is None:
            return
        f.status = status
        self.model.refresh_row(f)
        self._save_run()
        self._row_changed(self.table.currentIndex(), QModelIndex())

    def _memo(self) -> None:
        f = self._current()
        if f is None:
            return
        text, ok = QInputDialog.getText(self, "메모", "처리 메모", text=f.memo)
        if ok:
            f.memo = text
            self._save_run()
            self._row_changed(self.table.currentIndex(), QModelIndex())

    def _save_run(self) -> None:
        """처리 상태·메모를 점검 이력(audit.json)에 저장."""
        if not self.run_dir or not (self.run_dir / "audit.json").exists():
            return
        try:
            data = json.loads((self.run_dir / "audit.json").read_text(encoding="utf-8"))
            data["findings"] = [f.to_dict() for f in self.core_rows]
            data["extra_findings"] = [f.to_dict() for f in self.extra_rows]
            (self.run_dir / "audit.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, ValueError):
            pass

    # ------------------------------------------------------------------ 이력
    def load_history(self) -> None:
        base = app_paths.data_dir() / "audits"
        runs = sorted((p for p in base.glob("*/audit.json")), reverse=True)[:200] if base.is_dir() else []
        self.history.setRowCount(0)
        for p in runs:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            s = data.get("summary", {})
            r = self.history.rowCount()
            self.history.insertRow(r)
            stamp = p.parent.name
            vals = (f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}", s.get("entry_url", ""),
                    str(s.get("findings", 0)), str(s.get("extra_findings", 0)), str(s.get("elapsed_sec", "")), str(p.parent))
            for c, v in enumerate(vals):
                self.history.setItem(r, c, QTableWidgetItem(v))

    def _history_open(self, row: int, _col: int) -> None:
        folder = self.history.item(row, 5)
        if folder is None or self.running:
            return
        path = Path(folder.text()) / "audit.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "이력", f"열 수 없습니다: {exc}")
            return
        self.run_dir = path.parent
        self.summary = data.get("summary", {})
        self.meta = data.get("meta", {})
        self.pages = data.get("pages", [])
        self.visited = self.summary.get("pages", 0)
        rows = [SiteFinding.from_dict(d) for d in data.get("findings", [])] + \
               [SiteFinding.from_dict(d) for d in data.get("extra_findings", [])]
        self.model.set_rows(rows)
        self.pages_table.setRowCount(0)
        for p in self.pages:
            self._add_page_row(p.get("url", ""), p.get("title", ""), int(p.get("findings", 0) or 0), int(p.get("extra_findings", 0) or 0),
                               p.get("error") or (f"같은 내용: {p['duplicate_of']}" if p.get("duplicate_of") else ""))
        self.url.setText(self.summary.get("entry_url", ""))
        self._set_cards(self._counts())
        self._update_tabs()
        self._show_empty_detail()
        self.spinner.set_mode("done")
        self._set_elapsed(f"{self.summary.get('elapsed_sec', 0) or 0:.1f}초" if isinstance(self.summary.get("elapsed_sec"), (int, float)) else "", "done")
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self._say("이력 불러옴", f"{self.summary.get('entry_url', '')} · 방문 {self.visited}쪽 · 검출 {len(rows)}건", C.TEXT,
                  tip=str(folder.text()))
        self.show_list("results")
        self._go_results()

    # ------------------------------------------------------------------ 내보내기
    def _result_dir(self) -> Path | None:
        rp = self.summary.get("result_path")
        return Path(rp).parent if rp else None

    def _open_folder(self) -> None:
        d = self._result_dir()
        if d is None:
            from ..site.result import output_dir

            d = output_dir(self.state.config)
        open_path(d)

    def _open_result(self) -> None:
        rp = self.summary.get("result_path")
        if rp and Path(rp).exists():
            open_path(Path(rp))
        else:
            QMessageBox.information(self, "result.json", "아직 점검 결과가 없습니다.")

    def _need_rows(self) -> bool:
        if not self.model.rows and not self.summary:
            QMessageBox.information(self, "내보내기", "내보낼 점검 결과가 없습니다.")
            return False
        return True

    def _report_html(self) -> None:
        if not self._need_rows():
            return
        d = self.run_dir or app_paths.data_dir()
        path = export_html(Path(d) / "report.html", self.summary, self.core_rows, self.extra_rows, self.pages, self.meta)
        open_path(path)

    def _export_xlsx(self) -> None:
        if not self._need_rows():
            return
        path, _ = QFileDialog.getSaveFileName(self, "엑셀로 저장", str(Path.home() / "불법광고_점검결과.xlsx"), "Excel (*.xlsx)")
        if path:
            export_xlsx(Path(path), self.core_rows, self.extra_rows, self.pages)
            self._say("저장함", path, C.TEXT)

    def _export_csv(self) -> None:
        if not self._need_rows():
            return
        path, _ = QFileDialog.getSaveFileName(self, "CSV 로 저장", str(Path.home() / "불법광고_점검결과.csv"), "CSV (*.csv)")
        if path:
            export_csv(Path(path), self.core_rows + self.extra_rows)
            self._say("저장함", path, C.TEXT)

    # ------------------------------------------------------------------ 검증 (채점)
    def _score_dialog(self) -> None:
        rp = self.summary.get("result_path")
        if not rp:
            rp, _ = QFileDialog.getOpenFileName(self, "result.json 선택", str(app_paths.app_dir()), "JSON (*.json)")
            if not rp:
                return
        ans, _ = QFileDialog.getOpenFileName(self, "정답 파일 선택 (JSON/CSV: url, location, technique)", str(Path.home()),
                                             "정답 (*.json *.csv)")
        if not ans:
            return
        base, ok = QInputDialog.getText(self, "기본 주소", "정답 파일의 URL 이 '/경로' 형태면 앞에 붙일 주소 (없으면 비워 두세요)")
        if not ok:
            return
        self._run_score(rp, {"answers": ans, "base": base.strip()})

    def _run_score(self, result_path: str, spec: dict[str, Any]) -> None:
        cfg = self.state.config

        def job(w: Worker) -> Any:
            from ..site.scoring import load_answers, score

            answers = load_answers(spec["answers"], base=spec.get("base", ""))
            return score(result_path, answers, cfg, resolver="browser")

        self._say_more("채점 중… (result.json 을 정답과 비교)")
        worker = Worker(job)
        worker.finished.connect(self._scored)
        worker.failed.connect(self._score_failed)
        self._score_worker = worker
        start_worker(self, worker)

    def _score_failed(self, msg: str) -> None:
        self._stop_test_site()
        QMessageBox.warning(self, "채점 실패", msg)

    def _scored(self, rep: Any) -> None:
        lines = [rep.summary()]
        if rep.false_positives:
            lines.append("\n[오탐]")
            lines.extend(f"- {f['technique']} {f['url']} | {f['location']} ({f['reason']})" for f in rep.false_positives[:30])
        if rep.misses:
            lines.append("\n[미탐]")
            lines.extend(f"- {m['technique']} {m['url']} | {m['location']}" for m in rep.misses[:30])
        text = "\n".join(lines)
        if self.run_dir:
            try:
                (self.run_dir / "score.json").write_text(json.dumps(rep.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
        self._say_more("채점 결과: " + (rep.summary().splitlines()[0] if rep.summary() else ""))
        box = QMessageBox(self)
        box.setWindowTitle("채점 결과")
        box.setText(rep.summary())
        box.setDetailedText(text)
        box.exec()
        self._stop_test_site()

    def _test_site(self) -> None:
        if self.running:
            return
        from ..site.testsite import start

        self._stop_test_site()
        self._test_server, base = start()
        self.start(base + "/", score_with={"answers": "test", "base": base})

    def _stop_test_site(self) -> None:
        if self._test_server is not None:
            try:
                self._test_server.shutdown()
            except Exception:
                pass
            self._test_server = None
