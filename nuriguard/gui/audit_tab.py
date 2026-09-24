"""사이트 점검 탭 (메인 화면).

진입 URL 입력 → [탐지 시작] → 하위 페이지·게시글·댓글·iframe 탐색 → [탐지 완료] 시 result.json 생성.
검출 결과를 유형별로 보여 주고, 근거·위치 확인, 처리 상태/메모 관리, 보고서 내보내기, 점검 이력,
정답셋 채점(검증)을 제공합니다.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import app_paths
from ..site.model import TECHNIQUE_LABELS, SiteFinding
from ..site.report import COLORS, STATUS_LABELS, TECHNIQUE_HELP, export_csv, export_html, export_xlsx, technique_label
from .detectors_tab import open_path
from .state import AppState
from .workers import Worker, start_worker

MODES = [("balanced", "균형 (권장)"), ("fast", "빠름 (sLLM·OCR 끔)"), ("thorough", "정밀 (느림)")]
CORE = ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")


def _e(s: Any) -> str:
    import html

    return html.escape(str(s if s is not None else ""))


CHANGE_LABELS = {"new": "신규", "existing": "계속", "reappeared": "재발"}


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
                return technique_label(f)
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
        if role == Qt.ForegroundRole and c == 1:
            return QColor(COLORS.get(f.technique, "#475467"))
        if role == Qt.ForegroundRole and c == 7 and f.detail.get("change") in ("new", "reappeared"):
            return QColor("#d92d20")
        if role == Qt.BackgroundRole:
            if f.status == "false_positive":
                return QColor(235, 235, 235)
            if f.status == "resolved":
                return QColor(220, 250, 230)
        if role == Qt.UserRole:
            return f
        return None


def _short_url(url: str) -> str:
    from urllib.parse import urlsplit

    p = urlsplit(url)
    return (p.path or "/") + (f"?{p.query}" if p.query else "")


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
        if self.technique and f.technique != self.technique:
            return False
        if self.hide_fp and f.status == "false_positive":
            return False
        if self.text:
            hay = f"{f.url} {f.location} {f.evidence_text} {f.reason} {f.extra_finding}".lower()
            return self.text in hay
        return True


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
        self._test_server: Any = None
        self._score_after: dict[str, Any] | None = None
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.load_history()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        lab = QLabel("점검할 사이트 주소")
        lab.setStyleSheet("font-weight:bold")
        top.addWidget(lab)
        self.url = QLineEdit()
        self.url.setPlaceholderText("예) https://www.example.go.kr/  (진입 URL 하나만 입력하면 하위 페이지·게시글·댓글·iframe 까지 자동 탐색)")
        self.url.returnPressed.connect(self.start)
        f = self.url.font()
        f.setPointSize(f.pointSize() + 2)
        self.url.setFont(f)
        top.addWidget(self.url, 1)
        self.mode = QComboBox()
        for key, label in MODES:
            self.mode.addItem(label, key)
        top.addWidget(self.mode)
        self.btn_start = QPushButton("탐지 시작")
        self.btn_start.setStyleSheet("QPushButton{background:#1570ef;color:white;font-weight:bold;padding:6px 18px}"
                                     "QPushButton:disabled{background:#98a2b3}")
        self.btn_start.clicked.connect(self.start)
        top.addWidget(self.btn_start)
        self.btn_stop = QPushButton("중지")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop)
        top.addWidget(self.btn_stop)
        root.addLayout(top)

        st = QHBoxLayout()
        self.status = QLabel("대기 중 · 주소를 입력하고 [탐지 시작]을 누르세요.")
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        st.addWidget(self.status, 1)
        self.elapsed = QLabel("")
        self.elapsed.setStyleSheet("font-weight:bold;font-size:14px")
        st.addWidget(self.elapsed)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        st.addWidget(self.progress)
        root.addLayout(st)

        cards = QHBoxLayout()
        self.cards: dict[str, QLabel] = {}
        for key in (*CORE, "ETC", "PAGES"):
            label = TECHNIQUE_LABELS.get(key, "점검 페이지") if key != "ETC" else "추가 유형"
            w = QLabel()
            w.setAlignment(Qt.AlignCenter)
            w.setMinimumWidth(120)
            color = COLORS.get(key, "#344054")
            w.setStyleSheet(f"border:1px solid #eaecf0;border-radius:8px;padding:6px;color:{color}")
            w.setProperty("label", label)
            cards.addWidget(w)
            self.cards[key] = w
        root.addLayout(cards)
        self._set_cards({})

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        frow = QHBoxLayout()
        self.filter_tech = QComboBox()
        self.filter_tech.addItem("모든 유형", "")
        for t in CORE:
            self.filter_tech.addItem(f"{TECHNIQUE_LABELS[t]} ({t})", t)
        self.filter_tech.currentIndexChanged.connect(lambda _i: self.proxy.set(technique=self.filter_tech.currentData()))
        frow.addWidget(self.filter_tech)
        self.search = QLineEdit()
        self.search.setPlaceholderText("검색 (주소·위치·문구)")
        self.search.textChanged.connect(self._search_changed)
        frow.addWidget(self.search, 1)
        self.hide_fp = QCheckBox("오탐 숨기기")
        self.hide_fp.toggled.connect(self._hide_fp_changed)
        frow.addWidget(self.hide_fp)
        ll.addLayout(frow)

        self.inner = QTabWidget()
        self.model = FindingModel()
        self.proxy = FindingFilter()
        self.proxy.setSourceModel(self.model)
        self.table = self._make_view(self.proxy)
        self.inner.addTab(self.table, "검출 결과 (4종 · result.json)")
        self.extra_model = FindingModel()
        self.extra_proxy = FindingFilter()
        self.extra_proxy.setSourceModel(self.extra_model)
        self.extra_table = self._make_view(self.extra_proxy)
        self.inner.addTab(self.extra_table, "추가 유형 (result_extra.json)")
        self.pages_table = QTableWidget(0, 5)
        self.pages_table.setHorizontalHeaderLabels(["페이지", "제목", "4종", "추가", "비고"])
        self.pages_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.pages_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pages_table.cellDoubleClicked.connect(self._page_open)
        self.inner.addTab(self.pages_table, "점검한 페이지")
        self.history = QTableWidget(0, 6)
        self.history.setHorizontalHeaderLabels(["점검 시각", "진입 URL", "4종", "추가", "소요(초)", "폴더"])
        self.history.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.history.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.history.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.history.cellDoubleClicked.connect(self._history_open)
        self.inner.addTab(self.history, "점검 이력")
        ll.addWidget(self.inner, 1)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(True)
        rl.addWidget(self.detail, 1)
        brow = QHBoxLayout()
        for text, slot in (("선택자 복사", self._copy_selector), ("페이지 열기", self._open_page), ("근거 화면", self._evidence),
                           ("불법광고 확인", lambda: self._set_status("confirmed")), ("오탐", lambda: self._set_status("false_positive")),
                           ("조치 완료", lambda: self._set_status("resolved")), ("메모", self._memo)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            brow.addWidget(b)
        rl.addLayout(brow)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)

        bottom = QHBoxLayout()
        for text, slot in (("결과 폴더 열기", self._open_folder), ("result.json 보기", self._open_result),
                           ("보고서(HTML)", self._report_html), ("엑셀로 내보내기", self._export_xlsx),
                           ("CSV", self._export_csv)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bottom.addWidget(b)
        bottom.addStretch(1)
        b = QPushButton("정답셋 채점…")
        b.setToolTip("result.json 을 정답 파일과 비교해 정답 검출 수·정확도·예상 점수를 계산합니다.")
        b.clicked.connect(self._score_dialog)
        bottom.addWidget(b)
        b = QPushButton("테스트 사이트로 검증")
        b.setToolTip("프로그램에 들어 있는 테스트 사이트(정답 32건)를 실행해 점검하고 바로 채점합니다.\n탐지기를 추가·수정한 뒤 성능을 확인할 때 사용하세요.")
        b.clicked.connect(self._test_site)
        bottom.addWidget(b)
        root.addLayout(bottom)

    def _make_view(self, proxy: QSortFilterProxyModel) -> QTableView:
        v = QTableView()
        v.setModel(proxy)
        v.setSortingEnabled(True)
        v.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.setSelectionMode(QAbstractItemView.SingleSelection)
        v.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.setWordWrap(False)
        v.verticalHeader().setVisible(False)
        h = v.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(False)
        for col, w in enumerate((60, 150, 170, 260, 260, 60, 90, 50)):
            v.setColumnWidth(col, w)
        v.selectionModel().currentRowChanged.connect(self._row_changed)
        v.setContextMenuPolicy(Qt.CustomContextMenu)
        v.customContextMenuRequested.connect(self._context_menu)
        return v

    def _search_changed(self, text: str) -> None:
        self.proxy.set(text=text)
        self.extra_proxy.set(text=text)

    def _hide_fp_changed(self, on: bool) -> None:
        self.proxy.set(hide_fp=on)
        self.extra_proxy.set(hide_fp=on)

    def _set_cards(self, counts: dict[str, int]) -> None:
        for key, w in self.cards.items():
            n = counts.get(key, 0)
            sub = key if key in CORE or key == "ETC" else ""
            w.setText(f"<div style='font-size:20px;font-weight:bold'>{n}</div><div>{w.property('label')}</div>"
                      + (f"<div style='font-size:10px;color:#667085'>{sub}</div>" if sub else ""))

    def _counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for f in self.model.rows:
            c[f.technique] = c.get(f.technique, 0) + 1
        c["ETC"] = len(self.extra_model.rows)
        c["PAGES"] = self.visited
        return c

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
        self.model.set_rows([])
        self.extra_model.set_rows([])
        self.pages_table.setRowCount(0)
        self.pages = []
        self.visited = 0
        self.result = None
        self.detail.clear()
        self._set_cards({})
        cfg = self._config_for_run()
        registry = self.state.registry
        services = self.state.services

        def job(w: Worker) -> Any:
            from ..site.auditor import AuditCallbacks, SiteAuditor

            cb = AuditCallbacks(
                on_status=lambda m: w.message.emit("status", m),
                on_page=lambda p: w.item.emit(("page", p)),
                on_finding=lambda f: w.item.emit(("finding", f)),
                on_progress=lambda v, q, e: w.progress.emit(v, q, ""),
                on_phase=lambda name, info: w.item.emit(("phase", name, info)),
            )
            auditor = SiteAuditor(cfg, registry=registry, services=services, callbacks=cb, cancel_event=w.cancel_event)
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
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.progress.setRange(0, 0)
        self.t0 = time.monotonic()
        self._timer.start(100)
        self.status.setText("탐지 중… 브라우저를 준비하고 있습니다.")
        self.elapsed.setStyleSheet("font-weight:bold;font-size:14px;color:#1570ef")

    def stop(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.status.setText("중지하는 중… 지금까지 찾은 결과로 result.json 을 만듭니다.")

    def _tick(self) -> None:
        self.elapsed.setText(f"{time.monotonic() - self.t0:6.1f}초")

    def _on_message(self, level: str, msg: str) -> None:
        if level == "status" and self.running:
            self.status.setText(msg)

    def _on_progress(self, visited: int, queued: int, _msg: str) -> None:
        self.visited = visited
        self.status.setText(f"탐지 중… 방문 {visited}쪽 · 대기 {queued}쪽 · 검출 {len(self.model.rows)}건")
        self._set_cards(self._counts())

    def _on_item(self, item: Any) -> None:
        kind = item[0]
        if kind == "page":
            p = item[1]
            from dataclasses import asdict

            d = asdict(p)
            self.pages.append(d)
            r = self.pages_table.rowCount()
            self.pages_table.insertRow(r)
            note = p.error or (f"같은 내용: {p.duplicate_of}" if p.duplicate_of else "")
            for c, v in enumerate((p.url, p.title, str(p.findings), str(p.extra_findings), note)):
                it = QTableWidgetItem(v)
                if c == 0:
                    it.setToolTip(p.url)
                self.pages_table.setItem(r, c, it)
        elif kind == "finding":
            f: SiteFinding = item[1]
            (self.model if f.technique in CORE else self.extra_model).append(f)
            self._set_cards(self._counts())
        elif kind == "phase":
            name, info = item[1], item[2]
            if name == "done":
                self._timer.stop()
                el = info.get("elapsed_sec", 0.0)
                self.elapsed.setText(f"{el:.1f}초")
                self.elapsed.setStyleSheet("font-weight:bold;font-size:14px;color:#067647")
                path = info.get("result_path", "")
                self.status.setText(f"탐지 완료 · 4종 {info.get('findings', 0)}건 · 추가 유형 {info.get('extra_findings', 0)}건 · "
                                    f"result.json: {path}")
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
            elif name == "extras":
                self.progress.setRange(0, 0)
                self.status.setText(self.status.text() + " · 이미지 OCR 등 추가 유형 분석 중…")
            elif name == "verify":
                if info.get("candidates"):
                    self.status.setText(f"애매한 후보 {info['candidates']}건 재확인 중…")

    def _on_failed(self, msg: str) -> None:
        self._end()
        self._stop_test_site()
        QMessageBox.critical(self, "점검 실패", msg)

    def _on_finished(self, result: Any) -> None:
        self._end()
        self.result = result
        self.summary = result.summary_dict()
        self.meta = result.meta
        self.run_dir = Path(result.run_dir) if result.run_dir else None
        self.visited = self.summary.get("pages", 0)
        self.model.set_rows(result.findings)
        self.extra_model.set_rows(result.extra_findings)
        self._set_cards(self._counts())
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        msg = (f"탐지 완료 · {result.elapsed_sec:.1f}초 · 방문 {self.visited}쪽 · 4종 {len(result.findings)}건 · "
               f"추가 유형 {len(result.extra_findings)}건 · 엔진: {result.engine}")
        if result.result_path:
            msg += f"\nresult.json: {result.result_path}"
        if result.error:
            msg += f"\n오류: {result.error}"
        if result.cancelled:
            msg = "중지됨 · " + msg
        if result.timed_out:
            msg += " (시간 예산 초과로 일부만 점검)"
        cmp = result.stats.get("compare")
        if cmp:
            msg += (f"\n이전 점검({cmp.get('previous_started', '')}) 대비: 신규 {cmp.get('new', 0)} · 계속 {cmp.get('existing', 0)}"
                    f" · 재발 {cmp.get('reappeared', 0)} · 사라짐 {cmp.get('gone', 0)} (처리 상태·메모는 이어서 표시)")
        self.status.setText(msg)
        self.load_history()
        if self._score_after:
            self._run_score(result.result_path, self._score_after)

    def _end(self) -> None:
        self._timer.stop()
        self.running = False
        self.state.set_busy(False)
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.progress.setRange(0, 1)
        self.worker = None

    # ------------------------------------------------------------------ 상세
    def _current(self) -> SiteFinding | None:
        view = self.extra_table if self.inner.currentWidget() is self.extra_table else self.table
        idx = view.currentIndex()
        if not idx.isValid():
            return None
        return view.model().data(idx, Qt.UserRole)

    def _row_changed(self, cur: QModelIndex, _prev: QModelIndex) -> None:
        f = cur.model().data(cur, Qt.UserRole) if cur.isValid() else None
        if f is None:
            return
        color = COLORS.get(f.technique, "#475467")
        terms = ", ".join(f.terms[:8])
        self.detail.setHtml(
            f"<h3 style='color:{color}'>{_e(technique_label(f))}</h3>"
            f"<p style='color:#475467'>{_e(TECHNIQUE_HELP.get(f.technique, ''))}</p>"
            f"<p><b>페이지</b><br><a href='{_e(f.url)}'>{_e(f.url)}</a><br><span style='color:#667085'>{_e(f.page_title)}</span></p>"
            + (f"<p><b>iframe 문서</b><br>{_e(f.frame_url)}</p>" if f.frame_url and f.frame_url != f.url else "")
            + f"<p><b>위치 (CSS 선택자)</b><br><code>{_e(f.location)}</code></p>"
            f"<p><b>근거 원문</b><br><span style='background:#fef3f2'>{_e(f.evidence_text)}</span></p>"
            f"<p><b>판단 근거</b><br>{_e(f.reason)}</p>"
            + (f"<p><b>키워드</b> {_e(terms)}</p>" if terms else "")
            + f"<p style='color:#667085'>탐지기: {_e(f.detector)} · 신뢰도 {f.confidence:.2f}"
            + (f" · 광고 점수 {float(f.detail.get('ad_score')):.2f}" if f.detail.get("ad_score") is not None else "")
            + (f" · sLLM {float(f.detail.get('llm')):.2f}" if f.detail.get("llm") is not None else "")
            + (f" · 유형 {_e(f.category)}" if f.category else "") + "</p>"
            f"<p><b>처리 상태</b> {_e(STATUS_LABELS.get(f.status, f.status))}" + (f" · 메모: {_e(f.memo)}" if f.memo else "") + "</p>"
        )

    def _context_menu(self, pos: Any) -> None:
        f = self._current()
        if f is None:
            return
        m = QMenu(self)
        m.addAction("선택자 복사", self._copy_selector)
        m.addAction("페이지 주소 복사", lambda: QGuiApplication.clipboard().setText(f.url))
        m.addAction("근거 원문 복사", lambda: QGuiApplication.clipboard().setText(f.evidence_text))
        m.addAction("브라우저에서 페이지 열기", self._open_page)
        m.addSeparator()
        for key in ("confirmed", "false_positive", "resolved", "new"):
            m.addAction(f"상태: {STATUS_LABELS[key]}", lambda k=key: self._set_status(k))
        m.exec(self.sender().viewport().mapToGlobal(pos))

    def _copy_selector(self) -> None:
        f = self._current()
        if f is not None:
            QGuiApplication.clipboard().setText(f.location)
            self.status.setText("선택자를 복사했습니다: " + f.location)

    def _open_page(self) -> None:
        f = self._current()
        if f is not None:
            QDesktopServices.openUrl(QUrl(f.url))

    def _page_open(self, row: int, _col: int) -> None:
        it = self.pages_table.item(row, 0)
        if it:
            QDesktopServices.openUrl(QUrl(it.text()))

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
        self.status.setText("근거 화면을 만드는 중… (페이지를 열어 숨김을 풀고 강조)")
        start_worker(self, worker)

    def _evidence_done(self, res: Any) -> None:
        if not res.get("ok"):
            QMessageBox.warning(self, "근거 화면", f"만들지 못했습니다: {res.get('error', '')}\n(페이지 내용이 바뀌었거나 접속할 수 없는 경우)")
            return
        f = getattr(self, "_evidence_target", None)
        if f is not None:
            f.detail["evidence_image"] = res["path"]
            self._save_run()
        self.status.setText(f"근거 화면 저장: {res['path']} (풀어 준 숨김: {', '.join(res.get('revealed') or []) or '없음'})")
        open_path(Path(res["path"]))

    def _set_status(self, status: str) -> None:
        f = self._current()
        if f is None:
            return
        f.status = status
        (self.model if f.technique in CORE else self.extra_model).refresh_row(f)
        self._save_run()
        view = self.extra_table if self.inner.currentWidget() is self.extra_table else self.table
        self._row_changed(view.currentIndex(), QModelIndex())

    def _memo(self) -> None:
        f = self._current()
        if f is None:
            return
        text, ok = QInputDialog.getText(self, "메모", "처리 메모", text=f.memo)
        if ok:
            f.memo = text
            self._save_run()
            view = self.extra_table if self.inner.currentWidget() is self.extra_table else self.table
            self._row_changed(view.currentIndex(), QModelIndex())

    def _save_run(self) -> None:
        """처리 상태·메모를 점검 이력(audit.json)에 저장."""
        if not self.run_dir or not (self.run_dir / "audit.json").exists():
            return
        try:
            data = json.loads((self.run_dir / "audit.json").read_text(encoding="utf-8"))
            data["findings"] = [f.to_dict() for f in self.model.rows]
            data["extra_findings"] = [f.to_dict() for f in self.extra_model.rows]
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
        if folder is None:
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
        self.model.set_rows([SiteFinding.from_dict(d) for d in data.get("findings", [])])
        self.extra_model.set_rows([SiteFinding.from_dict(d) for d in data.get("extra_findings", [])])
        self.pages_table.setRowCount(0)
        for p in self.pages:
            r = self.pages_table.rowCount()
            self.pages_table.insertRow(r)
            for c, v in enumerate((p.get("url", ""), p.get("title", ""), str(p.get("findings", 0)), str(p.get("extra_findings", 0)),
                                   p.get("error") or (f"같은 내용: {p['duplicate_of']}" if p.get("duplicate_of") else ""))):
                self.pages_table.setItem(r, c, QTableWidgetItem(v))
        self.url.setText(self.summary.get("entry_url", ""))
        self._set_cards(self._counts())
        self.status.setText(f"이력 불러옴: {self.summary.get('entry_url', '')} ({folder.text()})")
        self.inner.setCurrentWidget(self.table)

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
        if not self.model.rows and not self.extra_model.rows and not self.summary:
            QMessageBox.information(self, "내보내기", "내보낼 점검 결과가 없습니다.")
            return False
        return True

    def _report_html(self) -> None:
        if not self._need_rows():
            return
        d = self.run_dir or app_paths.data_dir()
        path = export_html(Path(d) / "report.html", self.summary, self.model.rows, self.extra_model.rows, self.pages, self.meta)
        open_path(path)

    def _export_xlsx(self) -> None:
        if not self._need_rows():
            return
        path, _ = QFileDialog.getSaveFileName(self, "엑셀로 저장", str(Path.home() / "불법광고_점검결과.xlsx"), "Excel (*.xlsx)")
        if path:
            export_xlsx(Path(path), self.model.rows, self.extra_model.rows, self.pages)
            self.status.setText(f"저장했습니다: {path}")

    def _export_csv(self) -> None:
        if not self._need_rows():
            return
        path, _ = QFileDialog.getSaveFileName(self, "CSV 로 저장", str(Path.home() / "불법광고_점검결과.csv"), "CSV (*.csv)")
        if path:
            export_csv(Path(path), self.model.rows + self.extra_model.rows)
            self.status.setText(f"저장했습니다: {path}")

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

        self.status.setText(self.status.text() + " · 채점 중…")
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
