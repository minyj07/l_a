"""설정 탭: 성능·네트워크·OCR·sLLM 설정과 실행 환경 진단(속도 측정, 권장값 적용)."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import app_paths
from ..diagnostics import benchmark, component_status, recommend, system_info
from . import theme
from .detectors_tab import open_path
from .state import AppState
from .workers import Worker, start_worker

# (섹션, [(설정 경로, 라벨, 종류, 옵션)])
FIELDS: list[tuple[str, list[tuple[str, str, str, dict[str, Any]]]]] = [
    ("사이트 점검 (result.json)", [
        ("audit.engine", "탐색 엔진 (auto=브라우저→정적)", "choice", {"options": ["auto", "browser", "static"]}),
        ("audit.browser_channel", "브라우저 (auto=내장 Chromium→Edge→Chrome)", "choice", {"options": ["auto", "msedge", "chrome", "chromium"]}),
        ("audit.browser_path", "브라우저 실행 파일 직접 지정", "path", {"filter": "실행 파일 (*.exe);;모든 파일 (*)"}),
        ("audit.concurrency", "동시에 여는 탭 수 (0=자동)", "int", {"min": 0, "max": 32}),
        ("audit.max_tabs", "최대 탭 수 (자동일 때 상한)", "int", {"min": 1, "max": 32}),
        ("audit.time_budget_sec", "전체 시간 예산(초, 평가 상한 1800)", "float", {"min": 30, "max": 86400}),
        ("audit.max_pages", "최대 방문 페이지 수", "int", {"min": 1, "max": 100000}),
        ("audit.scope", "탐색 범위", "choice", {"options": ["host", "domain", "prefix"]}),
        ("audit.headless", "브라우저 창 숨기기 (끄면 처음부터 창을 보이며 점검)", "bool", {}),
        ("audit.challenge_manual", "보안 확인(Cloudflare 등) 화면이 나오면 브라우저 창을 띄워 직접 통과", "bool", {}),
        ("audit.challenge_manual_sec", "직접 통과 최대 대기 (초)", "int", {"min": 10, "max": 3600}),
        ("audit.challenge_wait_sec", "브라우저가 스스로 확인을 마치기를 기다리는 시간 (초)", "float", {"min": 0, "max": 60}),
        ("audit.challenge_tabs", "창을 띄운 뒤 동시에 여는 탭 수 (0=줄이지 않음)", "int", {"min": 0, "max": 32}),
        ("audit.click_discovery", "스크립트 링크·AJAX 페이지 번호 눌러 보기", "bool", {}),
        ("audit.expand_more", "'댓글 더보기'·'더보기' 눌러 불러온 내용도 분석", "bool", {}),
        ("audit.scroll_load", "스크롤해야 불러오는 글(무한 스크롤)도 내려 불러와 분석", "bool", {}),
        ("audit.use_sitemap", "사이트맵(sitemap.xml)에 있는 주소도 방문 (링크가 끊긴 옛 글)", "bool", {}),
        ("audit.check_overlap", "다른 요소 뒤에 가려진 광고 문구 확인 (추가 유형)", "bool", {}),
        ("audit.idle_ms", "로딩 뒤 네트워크 대기 (ms)", "int", {"min": 50, "max": 5000}),
        ("audit.wait_timers", "로딩 중 예약된 짧은 타이머 기다리기 (늦게 넣는 문구 대비)", "bool", {}),
        ("audit.max_date_hops", "달력처럼 날짜만 바뀌는 링크 연속 제한 (0=제한 없음)", "int", {"min": 0, "max": 1000}),
        ("audit.ad_thresholds.hidden", "숨긴 문구 판정 기준 (낮을수록 많이 찾음)", "float", {"min": 0.05, "max": 0.9, "step": 0.01}),
        ("audit.ad_thresholds.obfuscated", "변형 문구 판정 기준 (낮을수록 많이 찾음)", "float", {"min": 0.05, "max": 0.9, "step": 0.01}),
        ("audit.single_term_max", "유형 단어 하나만 있는 숨긴 문구는 이 점수 미만이면 광고로 보지 않음 (0=끔)", "float",
         {"min": 0.0, "max": 0.9, "step": 0.01}),
        ("audit.output_dir", "결과 파일 폴더 (비우면 실행 파일 폴더)", "dir", {}),
        ("audit.topic", "meta.topic 값", "str", {}),
        ("audit.visibility_hidden_as", "visibility:hidden 분류", "choice", {"options": ["TRANSPARENT", "OFFSCREEN", "BOTH"]}),
        ("audit.llm_verify", "애매한 후보 sLLM 재확인", "bool", {}),
        ("audit.run_deferred", "탐지 완료 뒤 이미지 OCR 등 추가 분석", "bool", {}),
        ("audit.write_extra", "추가 유형 결과(result_extra.json) 작성", "bool", {}),
    ]),
    ("일반·성능", [
        ("app.max_workers", "동시 처리 수 (0=자동)", "int", {"min": 0, "max": 32}),
        ("scan.per_target_timeout_sec", "대상당 제한시간(초)", "float", {"min": 1, "max": 3600}),
        ("scan.total_timeout_sec", "전체 제한시간(초, 0=없음)", "float", {"min": 0, "max": 864000}),
        ("scan.decision_threshold", "불법광고 판정 임계값", "float", {"min": 0.05, "max": 0.99, "step": 0.05}),
        ("scan.early_exit_score", "조기 판정 점수(이상이면 OCR/sLLM 생략)", "float", {"min": 0.5, "max": 1.0, "step": 0.01}),
        ("aggregation.method", "탐지기 결합 방식", "choice", {"options": ["noisy_or", "max", "learned"]}),
    ]),
    ("네트워크", [
        ("network.timeout_sec", "요청 제한시간(초)", "float", {"min": 1, "max": 120}),
        ("network.user_agent", "User-Agent", "str", {}),
        ("network.verify_ssl", "인증서 검증", "bool", {}),
        ("network.insecure_ssl_fallback", "인증서 오류 시 검증 없이 재시도", "bool", {}),
        ("network.proxy", "프록시 (예: http://10.0.0.1:8080)", "str", {}),
        ("network.per_host_delay_sec", "같은 사이트 요청 간격(초)", "float", {"min": 0, "max": 10, "step": 0.1}),
        ("html.fetch_external_css", "같은 사이트 외부 CSS 도 분석", "bool", {}),
    ]),
    ("이미지 OCR", [
        ("ocr.enabled", "OCR 사용", "bool", {}),
        ("ocr.max_images_per_page", "페이지당 최대 이미지 수", "int", {"min": 0, "max": 500}),
        ("ocr.min_width", "최소 이미지 너비(px)", "int", {"min": 1, "max": 2000}),
        ("ocr.min_height", "최소 이미지 높이(px)", "int", {"min": 1, "max": 2000}),
        ("ocr.max_side", "OCR 전 최대 변 길이(px)", "int", {"min": 320, "max": 4000}),
        ("ocr.min_confidence", "최소 인식 신뢰도", "float", {"min": 0.0, "max": 1.0, "step": 0.05}),
        ("ocr.gif_frames", "움직이는 GIF 확인 프레임 수", "int", {"min": 1, "max": 10}),
        ("ocr.threads", "OCR 스레드 수 (0=자동)", "int", {"min": 0, "max": 64}),
        ("ocr.max_parallel", "동시 OCR 수 (0=자동)", "int", {"min": 0, "max": 16}),
        ("ocr.det_model", "글자 영역 검출 모델(.onnx)", "path", {"filter": "ONNX (*.onnx)"}),
        ("ocr.rec_model", "한국어 인식 모델(.onnx)", "path", {"filter": "ONNX (*.onnx)"}),
    ]),
    ("sLLM", [
        ("llm.enabled", "sLLM 재검증 사용", "bool", {}),
        ("llm.backend", "백엔드", "choice", {"options": ["auto", "llama_cpp", "openai", "none"]}),
        ("llm.model_path", "GGUF 모델 파일 (비우면 models/llm 자동)", "path", {"filter": "GGUF (*.gguf)"}),
        ("llm.n_ctx", "문맥 길이(토큰)", "int", {"min": 512, "max": 32768}),
        ("llm.n_threads", "스레드 수 (0=자동)", "int", {"min": 0, "max": 64}),
        ("llm.max_input_chars", "입력 최대 글자 수", "int", {"min": 200, "max": 20000}),
        ("llm.gray_zone", "재검증 구간 (1차 점수 하한~상한)", "pair", {"min": 0.0, "max": 1.0}),
        ("llm.timeout_sec", "요청당 최대 대기(초)", "float", {"min": 1, "max": 600}),
        ("llm.isolate_process", "별도 프로세스에서 실행 (안정성)", "bool", {}),
        ("llm.openai_base_url", "OpenAI 호환 서버 주소", "str", {}),
        ("llm.openai_model", "OpenAI 호환 모델 이름", "str", {}),
    ]),
]


class SettingsTab(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.widgets: dict[str, Any] = {}
        self._recommendation: dict[str, Any] | None = None
        self._build()
        self.load()
        state.config_changed.connect(self.load)
        state.busy_changed.connect(lambda b: self.btn_save.setEnabled(not b))

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        inner = QWidget()
        inner.setObjectName("page")
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 0, 8, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        for i, (section, fields) in enumerate(FIELDS):
            box = QGroupBox(section)
            form = QFormLayout(box)
            form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            form.setHorizontalSpacing(16)
            form.setVerticalSpacing(10)
            for path, label, kind, opt in fields:
                w = self._make_widget(kind, opt)
                self.widgets[path] = (kind, w)
                form.addRow(label, w if not isinstance(w, tuple) else w[0])
            grid.addWidget(box, i // 2, i % 2)
        diag = QGroupBox("실행 환경 진단 (평가 PC 에서 한 번 실행해 권장 설정을 확인하세요)")
        dl = QVBoxLayout(diag)
        row = QHBoxLayout()
        b = theme.set_variant(QPushButton("진단 및 속도 측정"), "secondary", "cpu")
        b.clicked.connect(self._diagnose)
        self.btn_apply_rec = theme.set_variant(QPushButton("권장값 적용"), "secondary", "sparkles")
        self.btn_apply_rec.setEnabled(False)
        self.btn_apply_rec.clicked.connect(self._apply_recommendation)
        row.addWidget(b)
        row.addWidget(self.btn_apply_rec)
        row.addStretch(1)
        dl.addLayout(row)
        self.diag_text = QPlainTextEdit()
        self.diag_text.setReadOnly(True)
        self.diag_text.setMinimumHeight(160)
        dl.addWidget(self.diag_text)
        grid.addWidget(diag, (len(FIELDS) + 1) // 2, 0, 1, 2)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        btns = QHBoxLayout()
        self.btn_save = theme.set_variant(QPushButton("저장"), "primary", "save")
        self.btn_save.setMinimumWidth(96)
        self.btn_save.clicked.connect(self.save)
        reset = theme.set_variant(QPushButton("기본값으로 초기화"), "ghost", "refresh-cw")
        reset.clicked.connect(self._reset)
        folder = theme.set_variant(QPushButton("데이터 폴더 열기"), "secondary", "folder-open")
        folder.clicked.connect(lambda: open_path(app_paths.data_dir()))
        models = theme.set_variant(QPushButton("모델 폴더 열기"), "secondary", "folder-open")
        models.clicked.connect(lambda: open_path(app_paths.models_dir()))
        btns.addWidget(self.btn_save)
        btns.addWidget(reset)
        btns.addStretch(1)
        btns.addWidget(models)
        btns.addWidget(folder)
        outer.addLayout(btns)

    def _make_widget(self, kind: str, opt: dict[str, Any]) -> Any:
        if kind == "int":
            w = QSpinBox()
            w.setRange(int(opt.get("min", 0)), int(opt.get("max", 10**6)))
            return w
        if kind == "float":
            w = QDoubleSpinBox()
            w.setRange(float(opt.get("min", 0)), float(opt.get("max", 10**6)))
            w.setSingleStep(float(opt.get("step", 1.0)))
            w.setDecimals(2)
            return w
        if kind == "bool":
            return QCheckBox()
        if kind == "choice":
            w = QComboBox()
            w.addItems(opt.get("options", []))
            return w
        if kind == "pair":
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            a, b = QDoubleSpinBox(), QDoubleSpinBox()
            for s in (a, b):
                s.setRange(float(opt.get("min", 0)), float(opt.get("max", 1)))
                s.setSingleStep(0.05)
                s.setDecimals(2)
                hl.addWidget(s)
            return (holder, a, b)
        if kind in ("path", "dir"):
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit()
            btn = QPushButton("찾기")
            flt = opt.get("filter", "모든 파일 (*)")
            if kind == "dir":
                btn.clicked.connect(lambda: self._browse_dir(edit))
            else:
                btn.clicked.connect(lambda: self._browse(edit, flt))
            hl.addWidget(edit, 1)
            hl.addWidget(btn)
            return (holder, edit)
        return QLineEdit()

    def _browse_dir(self, edit: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "폴더 선택", edit.text() or str(app_paths.app_dir()))
        if d:
            edit.setText(d)

    def _browse(self, edit: QLineEdit, flt: str) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "파일 선택", str(app_paths.models_dir()), flt)
        if f:
            try:
                rel = app_paths.models_dir().resolve()
                from pathlib import Path

                p = Path(f).resolve()
                f = str(p.relative_to(rel)) if str(p).startswith(str(rel)) else str(p)
            except Exception:
                pass
            edit.setText(f)

    # ------------------------------------------------------------------
    def load(self) -> None:
        cfg = self.state.config
        for path, (kind, w) in self.widgets.items():
            v = cfg.get(path)
            if kind == "int":
                w.setValue(int(v or 0))
            elif kind == "float":
                w.setValue(float(v or 0))
            elif kind == "bool":
                w.setChecked(bool(v))
            elif kind == "choice":
                idx = w.findText(str(v))
                w.setCurrentIndex(max(0, idx))
            elif kind == "pair":
                lo, hi = (v or [0.15, 0.85])[:2]
                w[1].setValue(float(lo))
                w[2].setValue(float(hi))
            elif kind in ("path", "dir"):
                w[1].setText(str(v or ""))
            else:
                w.setText(str(v or ""))

    def _collect(self) -> None:
        cfg = self.state.config
        for path, (kind, w) in self.widgets.items():
            if kind == "int":
                v: Any = int(w.value())
            elif kind == "float":
                v = float(w.value())
            elif kind == "bool":
                v = bool(w.isChecked())
            elif kind == "choice":
                v = w.currentText()
            elif kind == "pair":
                lo, hi = float(w[1].value()), float(w[2].value())
                v = [min(lo, hi), max(lo, hi)]
            elif kind in ("path", "dir"):
                v = w[1].text().strip()
            else:
                v = w.text().strip()
            if cfg.get(path) != v:
                cfg.set(path, v)
        # 선택된 모드의 프리셋 값과 달라졌으면 '사용자 지정' 모드로 전환 (다음 탐지 때 덮어쓰지 않도록)
        mode = cfg.get("scan.mode", "custom")
        if mode in cfg.preset_names():
            flat: list[tuple[str, Any]] = []

            def walk(prefix: str, node: Any) -> None:
                if isinstance(node, dict):
                    for k, val in node.items():
                        walk(f"{prefix}.{k}" if prefix else k, val)
                else:
                    flat.append((prefix, node))

            walk("", cfg.preset(mode))
            if any(path != "scan.mode" and cfg.get(path) != val for path, val in flat):
                cfg.set("scan.mode", "custom")

    def save(self) -> None:
        if self.state.busy:
            QMessageBox.information(self, "설정", "탐지/검증이 실행 중에는 저장할 수 없습니다.")
            return
        self._collect()
        self.state.save_config()
        self.state.reload_plugins()
        self.window().statusBar().showMessage("설정을 저장했습니다. (OCR/sLLM 모델은 다음 실행 때 다시 불러옵니다)", 6000)

    def _reset(self) -> None:
        if QMessageBox.question(self, "초기화", "사용자 설정을 모두 지우고 기본값으로 되돌릴까요?\n(탐지기 사용 여부·가중치 포함)") != QMessageBox.Yes:
            return
        self.state.config.reset_user()
        self.state.save_config()
        self.state.reload_plugins()
        self.load()

    # ------------------------------------------------------------------
    def _diagnose(self) -> None:
        if self.state.busy:
            QMessageBox.information(self, "진단", "다른 작업이 실행 중입니다.")
            return
        cfg, services = self.state.config, self.state.services
        self.diag_text.setPlainText("진단 중… (OCR/sLLM 모델을 불러오고 속도를 측정합니다. 최대 1~2분)")

        def job(w: Worker) -> dict[str, Any]:
            info = system_info()
            comp = component_status(cfg)
            bench = benchmark(cfg, services=services)
            return {"info": info, "components": comp, "bench": bench, "recommend": recommend(info, bench)}

        worker = Worker(job)
        worker.finished.connect(self._diag_done)
        worker.failed.connect(self._diag_failed)
        self.state.set_busy(True)
        self._dthread = start_worker(self, worker)

    def _diag_failed(self, msg: str) -> None:
        self.state.set_busy(False)
        self.diag_text.setPlainText("진단 실패: " + msg)

    def _diag_done(self, res: dict[str, Any]) -> None:
        self.state.set_busy(False)
        self._recommendation = res["recommend"]
        rec = res["recommend"]
        text = [
            "[시스템]", json.dumps(res["info"], ensure_ascii=False, indent=2),
            "\n[구성요소]", json.dumps(res["components"], ensure_ascii=False, indent=2),
            "\n[속도 측정]", json.dumps(res["bench"], ensure_ascii=False, indent=2, default=str),
            "\n[권장 설정]",
            f"  모드: {rec['mode']} · 동시 처리 {rec['workers']} · sLLM {'사용' if rec['llm_enabled'] else '끔'}"
            f" · 페이지당 OCR 이미지 {rec['ocr_max_images']}개",
            f"  근거: {rec['reason']}",
        ]
        self.diag_text.setPlainText("\n".join(text))
        self.btn_apply_rec.setEnabled(True)

    def _apply_recommendation(self) -> None:
        rec = self._recommendation
        if not rec:
            return
        cfg = self.state.config
        cfg.apply_preset(rec["mode"], persist=True)
        cfg.set("app.max_workers", int(rec["workers"]))
        cfg.set("llm.enabled", bool(rec["llm_enabled"]))
        cfg.set("ocr.max_images_per_page", int(rec["ocr_max_images"]))
        self.state.save_config()
        self.load()
        self.window().statusBar().showMessage("권장 설정을 적용했습니다.", 6000)
