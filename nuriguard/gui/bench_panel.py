"""검증 화면 - 벤치마크 사이트로 사이트 점검 성능 채점 · 추천 설정 찾기."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .detectors_tab import open_path
from .state import AppState
from .theme import C
from .workers import Worker, start_worker

MODES = [("빠르게 · 주요 설정 (10분 안팎)", "quick"), ("꼼꼼히 · 모든 설정 (30분 안팎)", "full")]


def _kpi_html(label: str, value: str, sub: str = "") -> str:
    s = (f"<div style='color:{C.TEXT_3};font-size:12px;font-weight:600'>{label}</div>"
         f"<div style='color:{C.TEXT};font-size:19px;font-weight:700'>{value}</div>")
    if sub:
        s += f"<div style='color:{C.TEXT_3};font-size:11px'>{sub}</div>"
    return s


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setObjectName("flatTable")
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setWordWrap(False)
    theme.style_table(t, 36)
    h = t.horizontalHeader()
    h.setSectionResizeMode(QHeaderView.ResizeToContents)
    h.setStretchLastSection(True)
    return t


def _item(text: Any, color: str = "", tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(str(text))
    if color:
        it.setForeground(QColor(color))
    if tip:
        it.setToolTip(tip)
    return it


class BenchPanel(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.worker: Worker | None = None
        self.report: Any = None       # TuneReport
        self.result: Any = None       # BenchResult (채점만 했을 때)
        self._server: Any = None
        self._build()
        self._load_last()

    def _load_last(self) -> None:
        """지난 '추천 설정 찾기' 결과가 있으면 보여 줌."""
        import time

        from ..site.tuning import latest_report

        try:
            rep = latest_report()
        except Exception:
            rep = None
        if rep is None or rep.baseline is None:
            self.status.setText("아직 채점한 적이 없습니다. '현재 설정으로 채점' 또는 '추천 설정 찾기'를 누르세요.")
            return
        self.report = rep
        self._render_bench(rep.baseline, rep.final)
        self._render_changes(rep)
        pending = {k: v for k, v in rep.recommended.items() if self.state.config.get(k) != v}
        self.btn_apply.setEnabled(bool(pending))
        self.btn_report.setEnabled(bool(rep.run_dir))
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(rep.started)) if rep.started else ""
        self.status.setText(f"지난 추천 설정 찾기 결과 ({when})" + (" · 적용하지 않은 추천 설정이 있습니다." if pending else ""))

    # ------------------------------------------------------------------
    def _build(self) -> None:
        from ..site import bench

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 14, 0, 0)
        root.setSpacing(14)

        top = theme.Card()
        head = QHBoxLayout()
        title = QLabel("벤치마크 사이트로 채점 · 추천 설정 찾기")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_site = theme.set_variant(QPushButton("사이트 열어 보기"), "ghost", "globe")
        self.btn_site.setToolTip("벤치마크 사이트를 브라우저로 열어 어떤 사례가 들어 있는지 확인합니다.")
        self.btn_site.clicked.connect(self._open_site)
        head.addWidget(self.btn_site)
        top.lay.addLayout(head)
        hint = QLabel("프로그램에 들어 있는 여러 형태의 테스트 사이트(정답 포함)를 실제로 점검해 공모전 방식으로 채점합니다. "
                      "'추천 설정 찾기'는 판정 기준·대기 시간·동시 탭 수 같은 설정을 하나씩 바꿔 보며 "
                      "검출·정확도가 가장 높고 (같으면) 더 빠른 값을 찾아 줍니다. 이 PC 에서 직접 찾으면 PC 속도까지 반영됩니다.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        top.lay.addWidget(hint)

        # 사이트 목록 (왼쪽 열) - 이름 아래에 특징을 한 줄로
        self.site_table = _table(["", "사이트", "정답"])
        self.site_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.site_table.verticalHeader().setDefaultSectionSize(48)
        sites = bench.all_sites()
        self.site_table.setRowCount(len(sites))
        for r, (sid, site) in enumerate(sites.items()):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked)
            chk.setData(Qt.UserRole, sid)
            self.site_table.setItem(r, 0, chk)
            self.site_table.setItem(r, 1, _item(f"{site.name}\n{' · '.join(site.features)}", tip=f"{sid} · {site.description} ({site.html_pages()}쪽)"))
            self.site_table.setItem(r, 2, _item(len(site.answers)))
        self.site_table.setWordWrap(True)
        self.site_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)

        ctl = QHBoxLayout()
        ctl.setSpacing(8)
        self.mode = QComboBox()
        for label, key in MODES:
            self.mode.addItem(label, key)
        ctl.addWidget(self.mode)
        self.btn_eval = theme.set_variant(QPushButton("현재 설정으로 채점"), "secondary", "chart-column")
        self.btn_eval.clicked.connect(lambda: self._run("bench"))
        self.btn_tune = theme.set_variant(QPushButton("추천 설정 찾기"), "primary", "sparkles")
        self.btn_tune.clicked.connect(lambda: self._run("tune"))
        self.btn_stop = theme.set_variant(QPushButton("중지"), "secondary", "square")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(lambda: self.worker and self.worker.cancel())
        for b in (self.btn_eval, self.btn_tune, self.btn_stop):
            ctl.addWidget(b)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        ctl.addWidget(self.progress, 1)
        top.lay.addLayout(ctl)
        self.status = QLabel("")
        self.status.setObjectName("statusText")
        self.status.setWordWrap(True)
        top.lay.addWidget(self.status)
        root.addWidget(top)

        kpi = QGridLayout()
        kpi.setHorizontalSpacing(10)
        self.kpis: dict[str, QLabel] = {}
        for i, (key, label) in enumerate((("score", "추정 점수"), ("found", "정답 검출"), ("fp", "오탐"), ("time", "점검 시간 합계"))):
            lb = QLabel(_kpi_html(label, "-"))
            lb.setObjectName("metric")
            self.kpis[key] = lb
            kpi.addWidget(lb, 0, i)
        root.addLayout(kpi)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        left = theme.Card(margins=(0, 10, 0, 0), spacing=6)
        lt = QLabel("벤치마크 사이트")
        lt.setObjectName("sectionTitle")
        lt.setContentsMargins(16, 0, 0, 0)
        left.lay.addWidget(lt)
        left.lay.addWidget(self.site_table, 1)
        left.setMinimumWidth(300)
        split.addWidget(left)
        res = theme.Card(margins=(0, 6, 0, 0), spacing=0)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("segTabs")
        self.tabs.setDocumentMode(True)
        self.site_res = _table(["사이트", "현재: 검출", "오탐", "시간", "추천: 검출", "오탐", "시간"])
        self.rec_table = _table(["설정", "현재 값", "추천 값", "효과", "같은 결과가 나온 값", "나빠지거나 느려진 값"])
        self.trial_table = _table(["설정", "값", "확인한 사이트", "검출", "오탐", "시간", "검출·정확도 점수"])
        self.miss_text = QPlainTextEdit()
        self.miss_text.setReadOnly(True)
        self.miss_text.setObjectName("log")
        self.tabs.addTab(self.site_res, "사이트별 결과")
        self.tabs.addTab(self.rec_table, "추천 설정")
        self.tabs.addTab(self.trial_table, "시도한 값")
        self.tabs.addTab(self.miss_text, "남은 미탐·오탐")
        res.lay.addWidget(self.tabs)
        split.addWidget(res)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([360, 900])
        root.addWidget(split, 1)

        btns = QHBoxLayout()
        self.btn_apply = theme.set_variant(QPushButton("추천 설정 적용"), "primary", "check")
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._apply)
        self.btn_report = theme.set_variant(QPushButton("보고서 열기"), "secondary", "file-text")
        self.btn_report.setEnabled(False)
        self.btn_report.clicked.connect(self._open_report)
        btns.addWidget(self.btn_apply)
        btns.addWidget(self.btn_report)
        btns.addStretch(1)
        root.addLayout(btns)

    # ------------------------------------------------------------------
    def selected_sites(self) -> list[str]:
        out = []
        for r in range(self.site_table.rowCount()):
            it = self.site_table.item(r, 0)
            if it is not None and it.checkState() == Qt.Checked:
                out.append(str(it.data(Qt.UserRole)))
        return out

    def _run(self, kind: str) -> None:
        if self.state.busy:
            QMessageBox.information(self, "실행 중", "다른 작업이 실행 중입니다.")
            return
        sites = self.selected_sites()
        if not sites:
            QMessageBox.information(self, "벤치마크", "사이트를 하나 이상 고르세요.")
            return
        from ..site.tuning import estimate_runs, llm_available, run_bench, tune

        cfg, registry, services = self.state.config, self.state.registry, self.state.services
        mode = str(self.mode.currentData())
        if kind == "tune":
            n = estimate_runs(mode, llm_available(cfg), sites)
            msg = (f"설정 값을 바꿔 가며 사이트 점검을 약 {n}번 실행합니다 ({self.mode.currentText().split('(')[-1].rstrip(')')}).\n"
                   "찾는 동안 다른 작업은 할 수 없습니다. 시작할까요?")
            if QMessageBox.question(self, "추천 설정 찾기", msg) != QMessageBox.Yes:
                return

        def job(w: Worker) -> Any:
            if kind == "bench":
                total = len(sites)
                done = [0]

                def on_site(s: Any) -> None:
                    done[0] += 1
                    w.progress.emit(done[0], total, f"{s.name}: 검출 {s.tp}/{s.answers}, 오탐 {s.fp}")

                return run_bench(cfg, sites, cancel=w.cancel_event, on_site=on_site, registry=registry, services=services,
                                 on_status=lambda m: w.message.emit("status", m))
            rep = tune(cfg, mode, sites, cancel=w.cancel_event, registry=registry, services=services,
                       progress=lambda d, t, m: w.progress.emit(d, t, m), on_log=lambda m: w.message.emit("status", m))
            rep.save()
            return rep

        self.worker = Worker(job)
        self.worker.progress.connect(self._on_progress)
        self.worker.message.connect(lambda _lv, m: self.status.setText(m))
        self.worker.finished.connect(self._done)
        self.worker.failed.connect(self._failed)
        for b in (self.btn_eval, self.btn_tune, self.btn_apply):
            b.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.progress.setRange(0, 0)
        self.status.setText("벤치마크 사이트 점검 준비 중…")
        self.state.set_busy(True)
        self._thread = start_worker(self, self.worker)

    def _on_progress(self, done: int, total: int, msg: str) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        if msg:
            self.status.setText(f"{done}/{total} · {msg}")

    def _end(self) -> None:
        self.btn_eval.setEnabled(True)
        self.btn_tune.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.state.set_busy(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(1)

    def _failed(self, msg: str) -> None:
        self._end()
        self.status.setText("실패: " + msg)
        QMessageBox.critical(self, "벤치마크 실패", msg)

    def _done(self, res: Any) -> None:
        from ..site.tuning import BenchResult

        self._end()
        if isinstance(res, BenchResult):
            self.result, self.report = res, None
            self._render_bench(res, None)
            self._render_changes(None)
            t = res.total
            self.status.setText(("중지됨 · " if res.cancelled else "") +
                                f"채점 완료 · 추정 {t.score:.1f}점 · 검출 {t.tp}/{t.answers} · 오탐 {t.fp} · {t.elapsed_sec:.0f}초")
            self.btn_report.setEnabled(False)
            return
        self.report, self.result = res, None
        self._render_bench(res.baseline, res.final)
        self._render_changes(res)
        ch = res.changes()
        if res.cancelled:
            self.status.setText("중지됨 · 지금까지 확인한 결과입니다.")
        elif ch:
            self.status.setText(f"추천 설정 {len(ch)}개를 찾았습니다 · 현재 {res.baseline.total.score:.1f}점 → 추천 {res.final.total.score:.1f}점 "
                                f"({res.finished - res.started:.0f}초). '추천 설정 적용'을 누르면 저장됩니다.")
            self.tabs.setCurrentWidget(self.rec_table)
        else:
            self.status.setText(f"현재 설정이 가장 좋습니다 ({res.finished - res.started:.0f}초).")
        self.btn_apply.setEnabled(bool(res.recommended))
        self.btn_report.setEnabled(bool(res.run_dir))

    # ------------------------------------------------------------------
    def _render_bench(self, base: Any, final: Any) -> None:
        shown = final or base
        if shown is None:
            return
        t = shown.total
        label = "추천 설정" if final is not None else "현재 설정"
        self.kpis["score"].setText(_kpi_html("추정 점수", f"{t.score:.1f}", label))
        self.kpis["found"].setText(_kpi_html("정답 검출", f"{t.tp} / {t.answers}", f"재현율 {t.recall:.1%}"))
        self.kpis["fp"].setText(_kpi_html("오탐", f"{t.fp}", f"정밀도 {t.precision:.1%}"))
        self.kpis["time"].setText(_kpi_html("점검 시간 합계", f"{t.elapsed_sec:.1f}초", f"시간 점수 {t.time_score:.1f}/20"))
        rows = base.sites if base is not None else []
        self.site_res.setRowCount(len(rows))
        for r, s in enumerate(rows):
            f = final.site(s.id) if final is not None else None
            vals = [(s.name, ""), (f"{s.tp}/{s.answers}", C.DANGER if s.fn else ""), (s.fp, C.DANGER if s.fp else ""),
                    (f"{s.elapsed_sec:.1f}초", "")]
            if f is not None:
                vals += [(f"{f.tp}/{f.answers}", C.DANGER if f.fn else ""), (f.fp, C.DANGER if f.fp else ""), (f"{f.elapsed_sec:.1f}초", "")]
            else:
                vals += [("-", C.TEXT_4)] * 3
            for c, (v, color) in enumerate(vals):
                self.site_res.setItem(r, c, _item(v, color, s.error))
        lines = []
        for s in shown.sites:
            for m in s.misses:
                lines.append(f"미탐  {s.id:<10} {m['technique']:<11} {m['url']} | {m['location']}")
            for fp in s.false_positives:
                lines.append(f"오탐  {s.id:<10} {fp['technique']:<11} {fp['url']} | {fp['location']} | {fp.get('evidence_text', '')[:40]}")
        self.miss_text.setPlainText("\n".join(lines) or "남은 미탐·오탐이 없습니다.")

    def _render_changes(self, rep: Any) -> None:
        params = rep.params_summary() if rep is not None else []
        self.rec_table.setRowCount(len(params))
        for r, p in enumerate(params):
            rec = p["recommended"] + (" (변경)" if p["changed"] else " (유지)")
            effect = p["effect"] or (("더 빨랐던 값 " + "; ".join(p["faster"])) if p["faster"] else "")
            vals = [p["label"], p["current"], rec, effect, ", ".join(p["same"]), "; ".join(p["worse"])]
            tip = f"{p['help']}\n({p['key']})"
            for col, v in enumerate(vals):
                it = _item(v, C.PRIMARY if p["changed"] and col in (0, 2) else "", tip)
                if p["changed"] and col == 2:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                self.rec_table.setItem(r, col, it)
        trials = rep.trials if rep is not None else []
        self.trial_table.setRowCount(len(trials))
        for r, t in enumerate(trials):
            from ..site.tuning import _fmt_value

            vals = [t.label, _fmt_value(t.value) + (" (현재)" if t.current else ""), ", ".join(t.sites),
                    f"{t.total['tp']}/{t.total['answers']}", t.total["fp"], f"{t.total['elapsed_sec']:.1f}초", f"{t.total['quality']:.2f}"]
            for col, v in enumerate(vals):
                it = _item(v, C.PRIMARY if t.chosen else "")
                if t.chosen:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                self.trial_table.setItem(r, col, it)

    # ------------------------------------------------------------------
    def _apply(self) -> None:
        rep = self.report
        if rep is None or not rep.recommended:
            return
        from ..site.tuning import apply_recommendation

        lines = [f"· {c['label']}: {c['current']} → {c['recommended']}" for c in rep.changes()]
        if QMessageBox.question(self, "추천 설정 적용", "다음 설정을 저장할까요?\n\n" + "\n".join(lines)) != QMessageBox.Yes:
            return
        apply_recommendation(self.state.config, rep.recommended)
        self.state.save_config()
        self.btn_apply.setEnabled(False)
        self.status.setText("추천 설정을 저장했습니다. 설정 화면에서 확인하거나 바꿀 수 있습니다.")

    def _open_report(self) -> None:
        if self.report is not None and self.report.run_dir:
            open_path(Path(self.report.run_dir) / "report.html")

    def _open_site(self) -> None:
        from ..site import bench

        if self._server is None:
            self._server = bench.start()
        QDesktopServices.openUrl(QUrl(self._server.base + "/"))

    def shutdown(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            self._server = None
