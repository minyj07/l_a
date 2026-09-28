"""탐지 탭: 입력(URL/파일/폴더) → 탐지 실행 → 결과 표와 근거 상세 → 내보내기."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableView,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core.models import TargetResult
from ..core.pipeline import Engine, ScanCallbacks, ScanSummary
from ..exporters import export_results
from . import theme
from .state import AppState
from .widgets import ResultFilterProxy, ResultTableModel, result_detail_html
from .workers import Worker, start_worker

MODES = [("fast", "빠름 (OCR 최소, sLLM 끔)"), ("balanced", "균형 (권장)"), ("thorough", "정밀 (느림)"), ("custom", "사용자 지정")]


class InputEdit(QPlainTextEdit):
    """파일/폴더를 끌어다 놓으면 경로를 줄 단위로 추가."""

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setPlaceholderText(
            "검사할 대상을 한 줄에 하나씩 입력하세요.\n"
            "  예) https://www.example.go.kr/board/list.do\n"
            "      C:\\저장한페이지\\게시글.html   (HTML·MHT·이미지·텍스트 파일, 폴더, URL 목록 .txt/.csv)\n"
            "파일이나 폴더를 이 칸으로 끌어다 놓아도 됩니다."
        )

    def dragEnterEvent(self, e: Any) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e: Any) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e: Any) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            for url in e.mimeData().urls():
                self.appendPlainText(url.toLocalFile() if url.isLocalFile() else url.toString())
            e.acceptProposedAction()
        else:
            super().dropEvent(e)


class ScanTab(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.thread: Any = None
        self.worker: Worker | None = None
        self.results: list[TargetResult] = []
        self.started_at = 0.0
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.load_from_config()
        state.config_changed.connect(self.load_from_config)

    # ------------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(14)
        box_in = QGroupBox("검사 대상")
        lin = QVBoxLayout(box_in)
        self.input = InputEdit()
        lin.addWidget(self.input)
        row = QHBoxLayout()
        for text, ic, slot in (("파일 추가", "plus", self._add_files), ("폴더 추가", "folder", self._add_folder),
                               ("URL 목록 불러오기", "list-checks", self._add_list), ("지우기", "x", self.input.clear)):
            b = theme.set_variant(QPushButton(text), "secondary", ic)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lin.addLayout(row)
        top.addWidget(box_in, 3)

        box_opt = QGroupBox("옵션")
        form = QFormLayout(box_opt)
        self.mode = QComboBox()
        for key, label in MODES:
            self.mode.addItem(label, key)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        form.addRow("모드", self.mode)
        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(1, 3600)
        self.timeout.setSuffix(" 초")
        form.addRow("대상당 제한시간", self.timeout)
        self.ocr = QCheckBox("이미지 OCR (배너 속 글자)")
        self.llm = QCheckBox("sLLM 재검증 (애매한 경우만)")
        self.cloak = QCheckBox("클로킹 확인 (검색봇 위장 재요청)")
        form.addRow(self.ocr)
        form.addRow(self.llm)
        form.addRow(self.cloak)
        crawl_row = QHBoxLayout()
        self.crawl = QCheckBox("사이트 내부 링크 따라가기")
        self.depth = QSpinBox()
        self.depth.setRange(1, 5)
        self.depth.setPrefix("깊이 ")
        self.max_pages = QSpinBox()
        self.max_pages.setRange(1, 5000)
        self.max_pages.setPrefix("최대 ")
        self.max_pages.setSuffix(" 쪽")
        crawl_row.addWidget(self.crawl)
        crawl_row.addWidget(self.depth)
        crawl_row.addWidget(self.max_pages)
        form.addRow(crawl_row)
        for w in (self.timeout,):
            w.valueChanged.connect(self._to_custom)
        for w in (self.ocr, self.llm, self.cloak):
            w.toggled.connect(self._to_custom)
        top.addWidget(box_opt, 2)
        root.addLayout(top)

        ctl = QHBoxLayout()
        self.btn_start = theme.set_variant(QPushButton("탐지 시작"), "primary", "play")
        self.btn_start.setMinimumWidth(120)
        self.btn_start.clicked.connect(self.start)
        self.btn_stop = theme.set_variant(QPushButton("중지"), "secondary", "square")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop)
        self.progress = QProgressBar()
        self.progress.setFormat("%v / %m")
        self.progress.setTextVisible(False)
        self.status = QLabel("대기 중")
        self.status.setObjectName("statusText")
        ctl.addWidget(self.btn_start)
        ctl.addWidget(self.btn_stop)
        ctl.addWidget(self.progress, 1)
        ctl.addWidget(self.status)
        root.addLayout(ctl)

        split = QSplitter(Qt.Vertical)
        self.model = ResultTableModel(self)
        self.proxy = ResultFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setTextElideMode(Qt.ElideMiddle)  # 긴 경로도 파일명이 보이도록
        theme.style_table(self.table, 36)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        for col, w in enumerate([40, 70, 55, 110, 330, 200, 360, 70]):
            self.table.setColumnWidth(col, w)
        hh.setStretchLastSection(False)
        self.table.selectionModel().currentRowChanged.connect(self._show_detail)
        split.addWidget(self.table)
        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(True)
        self.detail.setPlaceholderText("결과를 선택하면 탐지 근거가 여기에 표시됩니다.")
        split.addWidget(self.detail)
        split.setSizes([380, 260])
        root.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.only_illegal = QCheckBox("불법광고만 보기")
        self.only_illegal.toggled.connect(self.proxy.set_only_illegal)
        bottom.addWidget(self.only_illegal)
        bottom.addStretch(1)
        self.btn_export = QPushButton("결과 저장")
        menu = QMenu(self)
        for label, fmt in (("Excel (.xlsx)", "xlsx"), ("CSV (.csv)", "csv"), ("HTML 보고서 (.html)", "html"), ("JSON (.json)", "json")):
            act = menu.addAction(label)
            act.triggered.connect(lambda _=False, f=fmt: self.export(f))
        self.btn_export.setMenu(menu)
        theme.set_variant(self.btn_export, "secondary", "download")
        clear = theme.set_variant(QPushButton("결과 지우기"), "ghost", "trash-2")
        clear.clicked.connect(self.clear_results)
        bottom.addWidget(self.btn_export)
        bottom.addWidget(clear)
        root.addLayout(bottom)

    # ------------------------------------------------------------------
    def load_from_config(self) -> None:
        cfg = self.state.config
        self._loading = True
        mode = cfg.get("scan.mode", "balanced")
        idx = max(0, [m for m, _ in MODES].index(mode) if mode in [m for m, _ in MODES] else 1)
        self.mode.setCurrentIndex(idx)
        self._apply_values(cfg)
        self._loading = False

    def _apply_values(self, cfg: Any) -> None:
        self.timeout.setValue(float(cfg.get("scan.per_target_timeout_sec", 20)))
        self.ocr.setChecked(bool(cfg.get("ocr.enabled", True)))
        self.llm.setChecked(bool(cfg.get("llm.enabled", True)))
        self.cloak.setChecked(bool(cfg.get("network.cloaking_check", False)))
        self.crawl.setChecked(bool(cfg.get("crawl.enabled", False)))
        self.depth.setValue(int(cfg.get("crawl.max_depth", 1)))
        self.max_pages.setValue(int(cfg.get("crawl.max_pages", 30)))

    def _mode_changed(self) -> None:
        if getattr(self, "_loading", False):
            return
        key = self.mode.currentData()
        cfg = self.state.config
        cfg.set("scan.mode", key)
        if key != "custom":
            # 모드를 고른 순간에만 프리셋 값(OCR 이미지 수, sLLM 사용 등)을 적용
            cfg.apply_preset(key, persist=True)
        try:
            cfg.save()
        except OSError:
            pass
        self._loading = True
        self._apply_values(cfg)
        self._loading = False

    def _to_custom(self, *_: Any) -> None:
        if getattr(self, "_loading", False):
            return
        idx = [m for m, _ in MODES].index("custom")
        if self.mode.currentIndex() != idx:
            self._loading = True
            self.mode.setCurrentIndex(idx)
            self._loading = False

    def _scan_config(self) -> Any:
        """현재 화면의 옵션을 설정에 반영(다음 실행 때도 유지)하고 실행용 설정을 반환."""
        cfg = self.state.config
        cfg.set("scan.mode", self.mode.currentData())
        cfg.set("scan.per_target_timeout_sec", float(self.timeout.value()))
        cfg.set("ocr.enabled", self.ocr.isChecked())
        cfg.set("llm.enabled", self.llm.isChecked())
        cfg.set("network.cloaking_check", self.cloak.isChecked())
        cfg.set("crawl.enabled", self.crawl.isChecked())
        cfg.set("crawl.max_depth", int(self.depth.value()))
        cfg.set("crawl.max_pages", int(self.max_pages.value()))
        try:
            cfg.save()
        except OSError:
            pass
        return cfg

    # ------------------------------------------------------------------
    def _add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "파일 선택", "", "지원 파일 (*.html *.htm *.mht *.mhtml *.png *.jpg *.jpeg *.gif *.bmp *.webp *.txt *.csv);;모든 파일 (*)"
        )
        for f in files:
            self.input.appendPlainText(f)

    def _add_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "폴더 선택")
        if d:
            self.input.appendPlainText(d)

    def _add_list(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "URL 목록 파일", "", "목록 (*.txt *.csv);;모든 파일 (*)")
        if f:
            self.input.appendPlainText(f)

    def inputs(self) -> list[str]:
        return [ln.strip() for ln in self.input.toPlainText().splitlines() if ln.strip()]

    # ------------------------------------------------------------------
    def start(self) -> None:
        items = self.inputs()
        if not items:
            QMessageBox.information(self, "입력 필요", "검사할 URL이나 파일/폴더를 입력하세요.")
            return
        if self.state.busy:
            QMessageBox.information(self, "실행 중", "다른 작업이 실행 중입니다.")
            return
        cfg = self._scan_config()
        # 설정이 바뀌었을 수 있으므로 모델 등 공유 자원은 유지하되 설정 참조만 갱신
        self.state.services.config = cfg
        state = self.state

        def job(w: Worker) -> ScanSummary:
            engine = Engine(cfg, registry=state.registry, services=state.services)
            try:
                status = engine.prepare(progress=lambda m: w.message.emit("INFO", m))
                for st in status.values():
                    if st.enabled and not st.available:
                        w.message.emit("WARNING", f"{st.name} 사용 불가: {st.reason}")
                return engine.scan(
                    items,
                    ScanCallbacks(
                        on_result=lambda r: w.item.emit(r),
                        on_progress=lambda d, t, m: w.progress.emit(d, t, m),
                        on_log=lambda lv, m: w.message.emit(lv, m),
                    ),
                    w.cancel_event,
                )
            finally:
                engine.close_plugins()

        self.worker = Worker(job)
        self.worker.item.connect(self._on_result)
        self.worker.progress.connect(self._on_progress)
        self.worker.message.connect(self._on_message)
        self.worker.finished.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        self.progress.setRange(0, 0)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.state.set_busy(True)
        self.started_at = time.monotonic()
        self._illegal = 0
        self._timer.start(500)
        self.status.setText("준비 중…")
        self.thread = start_worker(self, self.worker)

    def stop(self) -> None:
        if self.worker:
            self.worker.cancel()
            self.status.setText("중지하는 중…")

    def _tick(self) -> None:
        el = time.monotonic() - self.started_at
        done = self.progress.value() if self.progress.maximum() else 0
        self.status.setText(f"경과 {int(el // 60):02d}:{int(el % 60):02d} · 불법광고 {self._illegal}건"
                            + (f" · {done}건 완료" if done else ""))

    def _on_result(self, r: TargetResult) -> None:
        self.results.append(r)
        self.model.add(r)
        if r.is_illegal and not r.error:
            self._illegal += 1
        if len(self.results) == 1:
            self.table.selectRow(0)

    def _on_progress(self, done: int, total: int, msg: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)

    def _on_message(self, level: str, msg: str) -> None:
        import logging

        logging.getLogger("nuriguard.scan").log(getattr(logging, level, logging.INFO), msg)
        if level in ("INFO", "WARNING"):
            self.window().statusBar().showMessage(msg, 5000)

    def _finish_ui(self) -> None:
        self._timer.stop()
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.state.set_busy(False)
        if self.progress.maximum() == 0:
            self.progress.setRange(0, 1)

    def _on_finished(self, summary: ScanSummary) -> None:
        self._finish_ui()
        self.state.set_plugin_status(summary.plugin_status)
        self.status.setText(
            f"완료 {summary.done}/{summary.total}건 · 불법광고 {summary.illegal}건 · 오류 {summary.errors}건 · "
            f"{summary.elapsed_sec:.1f}초" + (" (중지됨)" if summary.cancelled else "")
        )

    def _on_failed(self, msg: str) -> None:
        self._finish_ui()
        self.status.setText("오류로 중단됨")
        QMessageBox.critical(self, "탐지 오류", msg)

    def _show_detail(self, current: Any, _prev: Any = None) -> None:
        if not current.isValid():
            return
        src = self.proxy.mapToSource(current)
        if 0 <= src.row() < len(self.model.rows):
            self.detail.setHtml(result_detail_html(self.model.rows[src.row()]))

    # ------------------------------------------------------------------
    def export(self, fmt: str) -> None:
        if not self.results:
            QMessageBox.information(self, "저장", "저장할 결과가 없습니다.")
            return
        default = f"탐지결과_{time.strftime('%Y%m%d_%H%M%S')}.{fmt}"
        path, _ = QFileDialog.getSaveFileName(self, "결과 저장", str(Path.home() / default), f"*.{fmt}")
        if not path:
            return
        try:
            out = export_results(self.results, path, fmt)
        except Exception as exc:
            QMessageBox.critical(self, "저장 실패", str(exc))
            return
        self.window().statusBar().showMessage(f"저장됨: {out}", 8000)

    def clear_results(self) -> None:
        self.results = []
        self.model.clear()
        self.detail.clear()
        self.progress.setValue(0)
        self.status.setText("대기 중")
