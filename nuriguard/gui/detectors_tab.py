"""탐지기 관리 탭: 사용 여부·가중치·옵션 설정, 플러그인 추가/제거, 계약 검증."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import app_paths
from ..core.detector import PLUGIN_KIND_LABELS
from ..evaluation.validator import validate_plugin
from . import theme
from .state import AppState
from .workers import Worker, start_worker

COLS = ["사용", "이름", "ID", "종류", "가중치", "상태", "비용", "출처", "버전", "제작자", "설명"]

PLUGIN_TEMPLATE = '''"""{name} - NuriGuard 탐지 플러그인

이 파일을 plugins 폴더에 두면 프로그램이 자동으로 인식합니다.
사용 가능한 라이브러리: numpy, lxml, Pillow(PIL), requests, yaml, onnxruntime 등 (설치본에 포함된 것)
"""

from nuriguard.sdk import DetectorResult, Finding, TextDetector


class MyDetector(TextDetector):
    id = "{pid}"                 # 영문 소문자/숫자/_/- (다른 탐지기와 겹치지 않게)
    name = "{name}"
    version = "0.1.0"
    author = ""
    description = "탐지 방법을 한두 문장으로 설명하세요."
    default_weight = 0.8         # 다른 탐지기와 결합할 때의 가중치 (0~1)
    cost = "low"                 # low / medium / high (처리 시간)

    def setup(self, env):
        # 모델 파일 등 무거운 자원은 여기서 한 번만 불러옵니다.
        # 사용할 수 없으면: from nuriguard.sdk import PluginUnavailable; raise PluginUnavailable("이유")
        self.words = ["예시단어1", "예시단어2"]

    def detect_text(self, text, ctx):
        hits = [w for w in self.words if w in text]
        if not hits:
            return 0.0
        score = min(1.0, 0.4 * len(hits))
        return DetectorResult(
            detector=self.id,
            score=score,
            category="other",   # gambling / adult / loan / drug / medicine / fraud / other
            findings=[Finding(self.id, "other", score, "예시 단어 발견: " + ", ".join(hits))],
        )
'''


def open_path(path: Path) -> None:
    if not path.suffix:
        path.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class DetectorsTab(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self._filling = False
        self._build()
        self.refresh()
        state.plugins_changed.connect(self.refresh)
        state.status_changed.connect(self.refresh)
        state.busy_changed.connect(lambda b: self.setEnabled(not b))

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        info = QLabel(
            "탐지 알고리즘을 켜고 끄거나 가중치를 바꿀 수 있습니다. 다른 사람이 만든 알고리즘(.py 파일, 폴더, .zip)은 "
            "'플러그인 추가'로 넣으면 자동으로 계약 검증이 실행됩니다. 추가 후에는 '검증' 탭에서 정답 데이터로 "
            "성능 변화(기여도)를 확인하세요."
        )
        info.setWordWrap(True)
        info.setObjectName("hint")
        root.addWidget(info)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        theme.style_table(self.table, 40)
        self.table.setWordWrap(False)
        for col, w in enumerate([52, 190, 140, 100, 96, 150, 60, 70, 70, 90]):
            self.table.setColumnWidth(col, w)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        split.addWidget(self.table)

        lower = QWidget()
        ll = QHBoxLayout(lower)
        opt_box = QGroupBox("선택한 탐지기 옵션 (YAML)")
        ol = QVBoxLayout(opt_box)
        self.options = QPlainTextEdit()
        self.options.setPlaceholderText("탐지기를 선택하세요")
        ol.addWidget(self.options)
        b = theme.set_variant(QPushButton("옵션 저장"), "secondary", "save")
        b.clicked.connect(self._save_options)
        ol.addWidget(b)
        ll.addWidget(opt_box, 1)
        val_box = QGroupBox("계약 검증 결과 / 로드 오류")
        vl = QVBoxLayout(val_box)
        self.failures = QListWidget()
        self.failures.setMaximumHeight(80)
        vl.addWidget(self.failures)
        self.validation = QPlainTextEdit()
        self.validation.setReadOnly(True)
        vl.addWidget(self.validation)
        ll.addWidget(val_box, 2)
        split.addWidget(lower)
        split.setSizes([330, 260])
        root.addWidget(split, 1)

        btns = QHBoxLayout()
        add_btn = QPushButton("플러그인 추가")
        add_menu = QMenu(self)
        add_menu.addAction("파일 (.py / .zip)…").triggered.connect(lambda: self._add_plugin(folder=False))
        add_menu.addAction("폴더…").triggered.connect(lambda: self._add_plugin(folder=True))
        add_btn.setMenu(add_menu)
        theme.set_variant(add_btn, "primary", "plus")
        btns.addWidget(add_btn)
        for text, slot in (
            ("선택 플러그인 제거", self._remove_plugin),
            ("새 플러그인 만들기", self._new_plugin),
            ("플러그인 폴더 열기", lambda: open_path(app_paths.user_plugin_dir())),
            ("다시 불러오기", self._reload),
            ("상태 확인", self._check_status),
            ("선택 검증", self._validate_selected),
            ("전체 검증", self._validate_all),
        ):
            bt = theme.set_variant(QPushButton(text), "secondary")
            bt.clicked.connect(slot)
            btns.addWidget(bt)
        btns.addStretch(1)
        save = theme.set_variant(QPushButton("변경 저장"), "primary", "save")
        save.clicked.connect(self._save)
        btns.addWidget(save)
        root.addLayout(btns)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        reg = self.state.registry
        entries = reg.entries()
        self._filling = True
        self.table.setRowCount(len(entries))
        for row, e in enumerate(entries):
            chk = QCheckBox()
            chk.setChecked(reg.is_enabled(e.id))
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.addWidget(chk)
            cl.setAlignment(Qt.AlignCenter)
            cl.setContentsMargins(0, 0, 0, 0)
            self.table.setCellWidget(row, 0, cell)
            spin = QDoubleSpinBox()
            spin.setButtonSymbols(QAbstractSpinBox.NoButtons)  # 표 안에서는 화살표 없이 (입력·마우스 휠로 조절)
            spin.setRange(0.0, 1.0)
            spin.setSingleStep(0.05)
            spin.setDecimals(2)
            spin.setValue(reg.weight(e.id))
            if e.kind == "enricher":
                spin.setEnabled(False)
                spin.setToolTip("보강 단계는 가중치를 사용하지 않습니다.")
            elif e.kind == "verifier":
                spin.setToolTip("재검증기 가중치 = 최종 점수에 섞는 비율 ((1-w)·1차점수 + w·재검증확률)")
            self.table.setCellWidget(row, 4, spin)
            st = self.state.plugin_status.get(e.id)
            if st is None:
                status_text = "미확인 ('상태 확인')"
            elif not st.enabled:
                status_text = "사용 안 함"
            elif st.available:
                status_text = "사용 가능"
            else:
                status_text = f"사용 불가: {st.reason}"
            values = [e.name, e.id, PLUGIN_KIND_LABELS.get(e.kind, e.kind), None, status_text,
                      e.cls.cost if e.cls else "",
                      {"builtin": "기본", "plugin": "플러그인", "entrypoint": "설치 패키지"}.get(e.origin, e.origin),
                      e.version, e.author, e.description]
            for col, v in enumerate(values, start=1):
                if v is None:
                    continue
                item = QTableWidgetItem(str(v))
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if col in (5, 10):
                    item.setToolTip(str(v))
                if e.origin == "plugin":
                    item.setForeground(QColor(21, 94, 239))
                if col == 5 and st is not None and st.enabled and not st.available:
                    item.setForeground(QColor(180, 35, 24))
                self.table.setItem(row, col, item)
            self.table.item(row, 1).setData(Qt.UserRole, e.id)
        self._filling = False
        self.failures.clear()
        for f in reg.failures():
            it = QListWidgetItem(f"로드 실패: {f.path or f.module} → {f.error}")
            it.setForeground(QColor(180, 35, 24))
            self.failures.addItem(it)
        if not reg.failures():
            self.failures.addItem("로드 오류 없음")

    def _row_id(self, row: int) -> str | None:
        item = self.table.item(row, 1)
        return item.data(Qt.UserRole) if item else None

    def _selected_id(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        return self._row_id(rows[0].row()) if rows else None

    def _selection_changed(self) -> None:
        pid = self._selected_id()
        if not pid:
            return
        opts = self.state.registry.options(pid)
        entry = self.state.registry.get(pid)
        helptext = ""
        if entry and entry.cls and entry.cls.option_help:
            helptext = "".join(f"# {k}: {v}\n" for k, v in entry.cls.option_help.items())
        self.options.setPlainText(helptext + (yaml.safe_dump(opts, allow_unicode=True, sort_keys=False) if opts else "# 옵션 없음\n"))

    def _collect(self) -> None:
        cfg = self.state.config
        reg = self.state.registry
        for row in range(self.table.rowCount()):
            pid = self._row_id(row)
            if not pid:
                continue
            chk = self.table.cellWidget(row, 0).findChild(QCheckBox)
            spin = self.table.cellWidget(row, 4)
            if chk is not None and chk.isChecked() != reg.is_enabled(pid):
                cfg.set_plugin_enabled(pid, chk.isChecked())
            if isinstance(spin, QDoubleSpinBox) and abs(spin.value() - reg.weight(pid)) > 1e-9:
                cfg.set_plugin_weight(pid, spin.value())

    def _save(self) -> None:
        self._collect()
        self.state.save_config()
        self.state.reload_plugins()
        self.window().statusBar().showMessage("탐지기 설정을 저장했습니다.", 5000)

    def _save_options(self) -> None:
        pid = self._selected_id()
        if not pid:
            return
        try:
            data = yaml.safe_load(self.options.toPlainText()) or {}
            if not isinstance(data, dict):
                raise ValueError("옵션은 '키: 값' 형식이어야 합니다.")
        except Exception as exc:
            QMessageBox.warning(self, "옵션 형식 오류", str(exc))
            return
        self.state.config.set(f"detectors.{pid}.options", data)
        self.state.save_config()
        self.window().statusBar().showMessage(f"{pid} 옵션을 저장했습니다.", 5000)

    def _reload(self) -> None:
        self.state.reload_plugins()
        self.window().statusBar().showMessage("플러그인을 다시 불러왔습니다.", 4000)

    def _add_plugin(self, folder: bool = False) -> None:
        if folder:
            path = QFileDialog.getExistingDirectory(self, "플러그인 폴더 선택 (__init__.py 또는 plugin.yaml 포함)")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "플러그인 파일 선택", "", "플러그인 (*.py *.zip);;모든 파일 (*)")
        if not path:
            return
        try:
            added = self.state.registry.import_plugin(path)
        except Exception as exc:
            QMessageBox.critical(self, "추가 실패", str(exc))
            return
        self.state.plugins_changed.emit()
        if not added:
            QMessageBox.information(self, "플러그인 추가", "새로 인식된 탐지기가 없습니다. 아래 '로드 오류'를 확인하세요.")
            return
        self._run_validation(added, title=f"추가된 플러그인 검증: {', '.join(added)}")

    def _remove_plugin(self) -> None:
        pid = self._selected_id()
        if not pid:
            return
        entry = self.state.registry.get(pid)
        if entry is None or entry.origin != "plugin":
            QMessageBox.information(self, "제거", "기본 탐지기는 제거할 수 없습니다. '사용' 체크를 해제하세요.")
            return
        if QMessageBox.question(self, "플러그인 제거", f"'{entry.name}' 플러그인을 제거할까요?\n(파일은 plugins/_removed 폴더로 이동됩니다)") != QMessageBox.Yes:
            return
        try:
            moved = self.state.registry.remove_plugin(pid)
        except Exception as exc:
            QMessageBox.critical(self, "제거 실패", str(exc))
            return
        self.state.plugins_changed.emit()
        self.window().statusBar().showMessage(f"제거됨 → {moved}", 6000)

    def _new_plugin(self) -> None:
        name, ok = QInputDialog.getText(self, "새 플러그인", "탐지기 이름 (예: 나의 탐지기)")
        if not ok or not name.strip():
            return
        pid, ok = QInputDialog.getText(self, "새 플러그인", "탐지기 ID (영문 소문자/숫자/_, 예: my_detector)")
        if not ok or not pid.strip():
            return
        pid = pid.strip().lower()
        target = app_paths.user_plugin_dir() / f"{pid}.py"
        if target.exists():
            QMessageBox.warning(self, "새 플러그인", f"이미 파일이 있습니다: {target}")
            return
        target.write_text(PLUGIN_TEMPLATE.format(name=name.strip(), pid=pid), encoding="utf-8")
        self.state.reload_plugins()
        QMessageBox.information(self, "새 플러그인", f"템플릿을 만들었습니다:\n{target}\n\n파일을 편집한 뒤 '다시 불러오기'를 누르세요.")
        try:
            open_path(target)
        except Exception:
            pass

    def _check_status(self) -> None:
        """모든 활성 플러그인의 setup() 을 실행해 사용 가능 여부(모델 파일 등)를 확인."""
        from ..core.pipeline import Engine

        state = self.state

        def job(w: Worker) -> dict:
            engine = Engine(state.config, registry=state.registry, services=state.services)
            try:
                return engine.prepare()
            finally:
                engine.close_plugins()

        worker = Worker(job)
        worker.finished.connect(self._status_checked)
        worker.failed.connect(self._validation_failed)
        self.window().statusBar().showMessage("플러그인 상태 확인 중… (OCR/sLLM 모델 로드)", 4000)
        self._sthread = start_worker(self, worker)

    def _status_checked(self, status: dict) -> None:
        self.state.set_plugin_status(status)
        bad = [s for s in status.values() if s.enabled and not s.available]
        self.window().statusBar().showMessage(
            "모든 활성 탐지기 사용 가능" if not bad else f"사용 불가 {len(bad)}개: " + ", ".join(s.id for s in bad), 8000)

    # ------------------------------------------------------------------
    def _validate_selected(self) -> None:
        pid = self._selected_id()
        if pid:
            self._run_validation([pid])

    def _validate_all(self) -> None:
        self._run_validation(self.state.registry.ids())

    def _run_validation(self, ids: list[str], title: str = "") -> None:
        reg, cfg, services = self.state.registry, self.state.config, self.state.services
        self.validation.setPlainText((title + "\n" if title else "") + "검증 중…")

        def job(w: Worker) -> str:
            out = []
            for i, pid in enumerate(ids, 1):
                w.progress.emit(i, len(ids), pid)
                entry = reg.get(pid)
                if entry is None:
                    continue
                out.append(validate_plugin(entry, cfg, services).to_text())
            return "\n\n".join(out)

        self._validation_title = title
        worker = Worker(job)
        # 슬롯은 반드시 GUI 스레드 객체의 메서드로 연결 (람다는 작업 스레드에서 실행됨)
        worker.finished.connect(self._validation_done)
        worker.failed.connect(self._validation_failed)
        self._vthread = start_worker(self, worker)

    def _validation_done(self, text: str) -> None:
        title = getattr(self, "_validation_title", "")
        self.validation.setPlainText((title + "\n\n" if title else "") + text)

    def _validation_failed(self, msg: str) -> None:
        self.validation.setPlainText("검증 실패: " + msg)
