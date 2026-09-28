"""검증 탭.

- 사이트 점검 · 추천 설정: 벤치마크 사이트로 사이트 점검 채점, 추천 설정 찾기 (bench_panel.py)
- 페이지 판정 데이터셋: 정답 데이터셋으로 성능 측정 → 탐지기별 기여도 → 가중치 보정 → 기준선 비교, ML 분류기 학습
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.categories import category_label
from ..evaluation.dataset import load_dataset
from ..evaluation.evaluator import EvalReport, Evaluator, apply_tuning, load_baseline, set_baseline
from ..evaluation.report import render_eval_html
from ..ml.train import train_ngram
from . import theme
from .bench_panel import BenchPanel
from .detectors_tab import open_path
from .state import AppState
from .workers import Worker, start_worker

DATASET_HELP = (
    "정답 데이터셋 형식: ① labels.csv(열: path,label,category,note)가 있는 폴더, "
    "② positive/negative(또는 불법/정상) 하위 폴더, ③ JSONL 텍스트 파일({\"text\":…, \"label\":1}). "
    "label: 1=불법광고, 0=정상 · category: gambling/adult/loan/drug/medicine/fraud/other"
)


def _pct(v: Any) -> str:
    return "-" if v is None else f"{float(v) * 100:.1f}%"



def _kpi_html(label: str, value: str) -> str:
    return (f"<div style='color:{theme.C.TEXT_3};font-size:12px;font-weight:600'>{label}</div>"
            f"<div style='color:{theme.C.TEXT};font-size:19px;font-weight:700'>{value}</div>")


class EvalTab(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.report: EvalReport | None = None
        self.worker: Worker | None = None
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.sections = QTabWidget()
        self.sections.setObjectName("segTabs")
        self.sections.setDocumentMode(True)
        self.bench = BenchPanel(self.state)
        self.sections.addTab(self.bench, "사이트 점검 · 추천 설정")
        dataset_page = QWidget()
        self.sections.addTab(dataset_page, "페이지 판정 데이터셋")
        outer.addWidget(self.sections)
        root = QVBoxLayout(dataset_page)
        root.setContentsMargins(0, 14, 0, 0)
        root.setSpacing(14)
        box = QGroupBox("정답 데이터셋")
        bl = QVBoxLayout(box)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setPlaceholderText("검증 데이터셋 폴더 또는 JSONL/CSV 파일")
        self.path.editingFinished.connect(self._peek)
        row.addWidget(self.path, 1)
        b1 = QPushButton("폴더 선택")
        b1.clicked.connect(self._pick_folder)
        b2 = QPushButton("파일 선택")
        b2.clicked.connect(self._pick_file)
        row.addWidget(b1)
        row.addWidget(b2)
        bl.addLayout(row)
        help_label = QLabel(DATASET_HELP)
        help_label.setWordWrap(True)
        help_label.setObjectName("hint")
        bl.addWidget(help_label)
        self.ds_info = QLabel("")
        bl.addWidget(self.ds_info)
        root.addWidget(box)

        ctl = QHBoxLayout()
        self.ablation = QCheckBox("탐지기별 기여도 분석")
        self.ablation.setChecked(True)
        self.tune = QCheckBox("가중치 자동 보정 계산")
        self.tune.setChecked(True)
        ctl.addWidget(self.ablation)
        ctl.addWidget(self.tune)
        self.btn_run = theme.set_variant(QPushButton("검증 실행"), "primary", "play")
        self.btn_run.clicked.connect(self.run)
        self.btn_stop = theme.set_variant(QPushButton("중지"), "secondary", "square")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(lambda: self.worker and self.worker.cancel())
        self.progress = QProgressBar()
        ctl.addWidget(self.btn_run)
        ctl.addWidget(self.btn_stop)
        ctl.addWidget(self.progress, 1)
        root.addLayout(ctl)

        kpi = QGridLayout()
        self.kpis: dict[str, QLabel] = {}
        names = [("f1", "F1"), ("precision", "정밀도"), ("recall", "재현율"), ("accuracy", "정확도"), ("fpr", "오탐률"),
                 ("auc", "AUC"), ("confusion", "TP/FP/TN/FN"), ("time", "처리시간 평균/p95/최대")]
        for i, (key, label) in enumerate(names):
            box_k = QLabel(_kpi_html(label, "-"))
            box_k.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            box_k.setObjectName("metric")
            self.kpis[key] = box_k
            kpi.addWidget(box_k, 0, i)
        root.addLayout(kpi)

        self.tabs = QTabWidget()
        self.det_table = self._make_table(["ID", "이름", "사용", "가중치", "단독 정밀도", "단독 재현율", "단독 F1",
                                           "AUC", "평균점수 불법/정상", "기여도 ΔF1", "평균 ms", "비고"])
        self.tabs.addTab(self.det_table, "탐지기별 성능·기여도")
        self.err_table = self._make_table(["결과", "항목", "정답", "점수", "정답 유형", "주요 근거", "비고"])
        self.tabs.addTab(self.err_table, "오탐·미탐 목록")
        self.cat_table = self._make_table(["유형", "정답 수", "탐지", "재현율", "유형 일치"])
        self.tabs.addTab(self.cat_table, "유형별")
        self.tuned_text = QPlainTextEdit()
        self.tuned_text.setReadOnly(True)
        self.tabs.addTab(self.tuned_text, "가중치 보정 제안 / 기준선 비교")
        root.addWidget(self.tabs, 1)

        btns = QHBoxLayout()
        for text, slot in (
            ("보고서 열기", self._open_report),
            ("기준선으로 저장", self._set_baseline),
            ("기준선과 비교", self._compare),
            ("보정 결과 적용", self._apply_tuning),
            ("ML 분류기 학습(이 데이터셋)", self._train),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            btns.addWidget(b)
        btns.addStretch(1)
        root.addLayout(btns)

    def _make_table(self, headers: list[str]) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)
        return t

    # ------------------------------------------------------------------
    def _pick_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "데이터셋 폴더 선택")
        if d:
            self.path.setText(d)
            self._peek()

    def _pick_file(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "데이터셋 파일", "", "데이터셋 (*.jsonl *.json *.csv);;모든 파일 (*)")
        if f:
            self.path.setText(f)
            self._peek()

    def _peek(self) -> None:
        p = self.path.text().strip()
        if not p:
            return
        try:
            ds = load_dataset(p)
            warn = f" · 경고 {len(ds.warnings)}건 (예: {ds.warnings[0]})" if ds.warnings else ""
            self.ds_info.setText(ds.summary() + warn)
        except Exception as exc:
            self.ds_info.setText(f"<span style='color:#b42318'>불러오기 실패: {exc}</span>")

    # ------------------------------------------------------------------
    def run(self) -> None:
        p = self.path.text().strip()
        if not p:
            QMessageBox.information(self, "검증", "데이터셋을 선택하세요.")
            return
        if self.state.busy:
            QMessageBox.information(self, "실행 중", "다른 작업이 실행 중입니다.")
            return
        try:
            ds = load_dataset(p)
        except Exception as exc:
            QMessageBox.critical(self, "데이터셋 오류", str(exc))
            return
        if not ds.items:
            QMessageBox.warning(self, "데이터셋", "평가할 항목이 없습니다.\n" + "\n".join(ds.warnings[:5]))
            return
        state = self.state
        ablation, tune = self.ablation.isChecked(), self.tune.isChecked()

        def job(w: Worker) -> EvalReport:
            ev = Evaluator(state.config, registry=state.registry, services=state.services)
            rep = ev.run(ds, progress=lambda d, t, m: w.progress.emit(d, t, m),
                         on_log=lambda lv, m: w.message.emit(lv, m), cancel=w.cancel_event,
                         ablation=ablation, tune=tune)
            rep.save()
            return rep

        self.worker = Worker(job)
        self.worker.progress.connect(self._on_progress)
        self.worker.message.connect(self._on_message)
        self.worker.finished.connect(self._done)
        self.worker.failed.connect(self._failed)
        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.progress.setRange(0, 0)
        self.state.set_busy(True)
        self._thread = start_worker(self, self.worker)

    def _on_progress(self, done: int, total: int, _msg: str) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)

    def _on_message(self, _level: str, msg: str) -> None:
        self.window().statusBar().showMessage(msg, 4000)

    def _end(self) -> None:
        self.btn_run.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.state.set_busy(False)
        if self.progress.maximum() == 0:
            self.progress.setRange(0, 1)

    def _failed(self, msg: str) -> None:
        self._end()
        QMessageBox.critical(self, "검증 실패", msg)

    def _done(self, rep: EvalReport) -> None:
        self._end()
        self.report = rep
        self._render(rep)
        self.window().statusBar().showMessage(f"검증 완료 · 보고서: {rep.run_dir}", 8000)

    # ------------------------------------------------------------------
    def _set_kpi(self, key: str, label: str, value: str) -> None:
        self.kpis[key].setText(_kpi_html(label, value))

    def _render(self, rep: EvalReport, comparison: dict[str, Any] | None = None) -> None:
        o = rep.overall
        self._set_kpi("f1", "F1", _pct(o.get("f1")))
        self._set_kpi("precision", "정밀도", _pct(o.get("precision")))
        self._set_kpi("recall", "재현율", _pct(o.get("recall")))
        self._set_kpi("accuracy", "정확도", _pct(o.get("accuracy")))
        self._set_kpi("fpr", "오탐률", _pct(o.get("fpr")))
        self._set_kpi("auc", "AUC", "-" if o.get("auc") is None else f"{o['auc']:.3f}")
        self._set_kpi("confusion", "TP/FP/TN/FN", f"{o['tp']}/{o['fp']}/{o['tn']}/{o['fn']}")
        t = rep.timing
        self._set_kpi("time", "처리시간 평균/p95/최대", f"{t.get('mean', 0):.2f}/{t.get('p95', 0):.2f}/{t.get('max', 0):.2f}초")

        self.det_table.setRowCount(len(rep.detectors))
        for r, d in enumerate(rep.detectors):
            s = d.standalone or {}
            vals = [d.id, d.name, "O" if d.available else "X", f"{d.weight:.2f}", _pct(s.get("precision")),
                    _pct(s.get("recall")), _pct(s.get("f1")), "-" if s.get("auc") is None else f"{s['auc']:.3f}",
                    f"{d.mean_pos:.2f} / {d.mean_neg:.2f}",
                    "-" if d.delta_f1 is None else f"{d.delta_f1:+.3f}", f"{d.avg_ms:.1f}", d.reason]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c == 9 and d.delta_f1 is not None:
                    it.setForeground(QColor(6, 118, 71) if d.delta_f1 > 0 else QColor(180, 35, 24) if d.delta_f1 < 0 else QColor(0, 0, 0))
                self.det_table.setItem(r, c, it)

        wrong = [it for it in rep.items if it.outcome in ("FP", "FN", "ERROR")]
        self.err_table.setRowCount(len(wrong))
        for r, it in enumerate(wrong):
            vals = [it.outcome, it.id, str(it.label), f"{it.score:.3f}", category_label(it.category),
                    " / ".join(it.top_findings), it.error or it.note]
            for c, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                if c == 0:
                    cell.setForeground(QColor(180, 35, 24) if it.outcome == "FN" else QColor(181, 71, 8))
                self.err_table.setItem(r, c, cell)

        cats = list(rep.category_recall.values())
        self.cat_table.setRowCount(len(cats))
        for r, v in enumerate(cats):
            for c, val in enumerate([v["label"], v["total"], v["detected"], _pct(v["recall"]), v["category_correct"]]):
                self.cat_table.setItem(r, c, QTableWidgetItem(str(val)))

        lines = []
        if rep.tuned:
            tt = rep.tuned
            cv = tt.get("cross_validation")
            lines.append("[가중치 자동 보정 제안]  ('보정 결과 적용'을 누르면 결합 방식이 learned 로 바뀝니다)")
            lines.append(f"  편향(bias): {tt['bias']}")
            for k, v in tt["weights"].items():
                lines.append(f"  {k:20s} {v:.3f}")
            lines.append(f"  같은 데이터 F1: {_pct(tt['fit']['f1'])}  (낙관적 추정)")
            if cv:
                lines.append(f"  5-겹 교차검증 F1: {_pct(cv['f1'])}  정밀도 {_pct(cv['precision'])}  재현율 {_pct(cv['recall'])}")
            lines.append(f"  제안 임계값: {tt['suggested_threshold']} (F1 {_pct(tt['suggested_threshold_f1'])})")
        lines.append(f"\n현재 임계값 {rep.threshold} · 최적 임계값 {rep.best_threshold} (F1 {_pct(rep.best_f1)})")
        if comparison:
            lines.append(f"\n[기준선 비교] 기준선: {comparison.get('baseline')}")
            for k, v in comparison["deltas"].items():
                lines.append(f"  {k:10s} {v:+.4f}")
            lines.append(f"  새로 맞힌 항목 {len(comparison['fixed'])}건: {', '.join(comparison['fixed'][:10])}")
            lines.append(f"  새로 틀린 항목 {len(comparison['broken'])}건: {', '.join(comparison['broken'][:10])}")
        if rep.warnings:
            lines.append("\n[경고]\n  " + "\n  ".join(rep.warnings[:20]))
        self.tuned_text.setPlainText("\n".join(lines))

    # ------------------------------------------------------------------
    def _need_report(self) -> bool:
        if self.report is None:
            QMessageBox.information(self, "검증", "먼저 검증을 실행하세요.")
            return False
        return True

    def _open_report(self) -> None:
        if self._need_report() and self.report.run_dir:
            open_path(Path(self.report.run_dir) / "report.html")

    def _set_baseline(self) -> None:
        if self._need_report():
            p = set_baseline(self.report)
            self.window().statusBar().showMessage(f"기준선으로 저장했습니다: {p}", 6000)

    def _compare(self) -> None:
        if not self._need_report():
            return
        base = load_baseline()
        if base is None:
            QMessageBox.information(self, "기준선 비교", "저장된 기준선이 없습니다. 먼저 '기준선으로 저장'을 하세요.")
            return
        comp = self.report.compare(base)
        self._render(self.report, comp)
        self.tabs.setCurrentWidget(self.tuned_text)
        if self.report.run_dir:
            (Path(self.report.run_dir) / "report.html").write_text(render_eval_html(self.report, comp), encoding="utf-8")

    def _apply_tuning(self) -> None:
        if not self._need_report():
            return
        if not self.report.tuned:
            QMessageBox.information(self, "가중치 보정", "보정 결과가 없습니다 ('가중치 자동 보정 계산'을 켜고 다시 실행).")
            return
        cv = (self.report.tuned.get("cross_validation") or {}).get("f1")
        msg = "탐지기 결합 방식을 학습된 가중치(learned)로 바꿀까요?"
        if cv is not None:
            msg += f"\n교차검증 F1: {_pct(cv)} (현재 F1: {_pct(self.report.overall.get('f1'))})"
        if QMessageBox.question(self, "가중치 보정 적용", msg) != QMessageBox.Yes:
            return
        apply_tuning(self.state.config, self.report.tuned)
        self.state.save_config()
        self.window().statusBar().showMessage("보정된 가중치를 적용했습니다. 검증을 다시 실행해 확인하세요.", 8000)

    def _train(self) -> None:
        p = self.path.text().strip()
        if not p:
            QMessageBox.information(self, "ML 학습", "학습에 사용할 데이터셋을 먼저 선택하세요.")
            return
        if self.state.busy:
            return
        use_ocr = QMessageBox.question(self, "ML 학습", "이미지 OCR 텍스트도 학습에 사용할까요? (느려질 수 있음)") == QMessageBox.Yes
        cfg = self.state.config

        def job(w: Worker) -> dict[str, Any]:
            return train_ngram(p, cfg, use_ocr=use_ocr, progress=lambda d, t, m: w.progress.emit(d, t, m))

        worker = Worker(job)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._trained)
        worker.failed.connect(self._failed)
        self.state.set_busy(True)
        self.btn_run.setEnabled(False)
        self._tthread = start_worker(self, worker)

    def _trained(self, res: dict[str, Any]) -> None:
        self._end()
        ho = res.get("holdout")
        msg = f"학습 완료: {res['n_train']}건 (불법 {res['n_pos']}건), {res['seconds']}초\n모델: {res['model_path']}"
        if ho:
            msg += f"\n검증용 분리 데이터({ho['n_test']}건) F1: {ho['f1']:.3f}, 정밀도 {ho['precision']:.3f}, 재현율 {ho['recall']:.3f}"
        msg += "\n\n다음 탐지부터 ML 분류기가 이 모델을 사용합니다. 검증을 다시 실행해 기여도를 확인하세요."
        self.state.reload_plugins()
        QMessageBox.information(self, "ML 학습", msg)
