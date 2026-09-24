"""OCR 엔진 백엔드 (CPU 전용).

- ``RapidOcrBackend``: PaddleOCR(PP-OCR) 모델을 ONNX Runtime 으로 실행하는 rapidocr 라이브러리 사용.
  rapidocr 3.x(권장) 와 rapidocr_onnxruntime 1.x 를 모두 지원합니다.
  한국어 인식 모델: ``models/ocr/rec_korean.onnx`` (PP-OCRv5 korean mobile, 빌드 시 자동 다운로드)

새 OCR 엔진을 추가하려면 ``OcrBackend`` 를 상속해 ``recognize`` 를 구현하고
``register_backend`` 로 등록하면 설정의 ``ocr.backend`` 에서 선택할 수 있습니다.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import app_paths

log = logging.getLogger("nuriguard.ocr")


@dataclass
class OcrLine:
    text: str
    score: float
    box: list[list[float]] | None = None


class OcrBackend:
    name = "base"

    def recognize(self, image: Any) -> list[OcrLine]:
        raise NotImplementedError

    def close(self) -> None:
        pass


_BACKENDS: dict[str, Callable[[Any], OcrBackend]] = {}


def register_backend(name: str, factory: Callable[[Any], OcrBackend]) -> None:
    _BACKENDS[name] = factory


def _auto_threads(parallel: int) -> int:
    cpus = os.cpu_count() or 4
    return max(1, cpus // max(1, parallel))


class RapidOcrBackend(OcrBackend):
    name = "rapidocr"

    def __init__(self, config: Any, threads: int = 0) -> None:
        self.config = config
        det = app_paths.resolve_model_path(config.get("ocr.det_model", ""))
        rec = app_paths.resolve_model_path(config.get("ocr.rec_model", ""))
        cls = app_paths.resolve_model_path(config.get("ocr.cls_model", ""))
        use_cls = bool(config.get("ocr.use_cls", False))
        threads = int(threads or config.get("ocr.threads", 0) or 0) or _auto_threads(1)
        self.version = ""
        self.korean = False
        self._engine: Any = None
        self._v3 = False
        try:
            from rapidocr import RapidOCR  # rapidocr 3.x

            params: dict[str, Any] = {
                "Global.log_level": "error",
                "Global.use_cls": use_cls,
                "Global.text_score": float(config.get("ocr.min_confidence", 0.5)),
                "EngineConfig.onnxruntime.intra_op_num_threads": threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                "Det.limit_type": "max",
            }
            if det is not None and det.exists():
                params["Det.model_path"] = str(det)
            if rec is not None and rec.exists():
                params["Rec.model_path"] = str(rec)
                self.korean = "korean" in rec.name.lower() or "ko" in rec.stem.lower().split("_")
            if cls is not None and cls.exists():
                params["Cls.model_path"] = str(cls)
            self._engine = RapidOCR(params=params)
            self._v3 = True
            self.version = "rapidocr3"
        except ImportError:
            from rapidocr_onnxruntime import RapidOCR as RapidOCRv1  # rapidocr_onnxruntime 1.x

            kwargs: dict[str, Any] = {"intra_op_num_threads": threads, "inter_op_num_threads": 1}
            if det is not None and det.exists():
                kwargs["det_model_path"] = str(det)
            if rec is not None and rec.exists():
                kwargs["rec_model_path"] = str(rec)
                self.korean = "korean" in rec.name.lower()
            if cls is not None and cls.exists():
                kwargs["cls_model_path"] = str(cls)
            self._engine = RapidOCRv1(**kwargs)
            self._use_cls = use_cls
            self.version = "rapidocr_onnxruntime1"
        if not self.korean:
            log.warning("한국어 OCR 모델(models/ocr/rec_korean.onnx)이 없어 기본(중국어/영문) 모델을 사용합니다. 한글 인식률이 낮습니다.")

    def recognize(self, image: Any) -> list[OcrLine]:
        if self._v3:
            out = self._engine(image)
            txts = getattr(out, "txts", None) or ()
            scores = getattr(out, "scores", None) or ()
            boxes = getattr(out, "boxes", None)
            lines = []
            for i, t in enumerate(txts):
                box = boxes[i].tolist() if boxes is not None and len(boxes) > i else None
                lines.append(OcrLine(text=str(t), score=float(scores[i]) if i < len(scores) else 0.0, box=box))
            return lines
        result, _ = self._engine(image, use_cls=getattr(self, "_use_cls", False))
        return [OcrLine(text=str(r[1]), score=float(r[2]), box=r[0]) for r in (result or [])]


register_backend("rapidocr", lambda cfg: RapidOcrBackend(cfg))


def available_backends() -> list[str]:
    names = []
    for mod, name in (("rapidocr", "rapidocr"), ("rapidocr_onnxruntime", "rapidocr")):
        try:
            __import__(mod)
            if name not in names:
                names.append(name)
        except ImportError:
            continue
    for n in _BACKENDS:
        if n not in names and n != "rapidocr":
            names.append(n)
    return names


class OcrPool:
    """OCR 엔진 인스턴스 풀: 동시에 실행할 OCR 수를 제한하고 스레드를 나눠 씁니다."""

    def __init__(self, config: Any) -> None:
        backend = str(config.get("ocr.backend", "auto") or "auto")
        if backend == "none":
            raise RuntimeError("OCR 이 비활성화되어 있습니다.")
        cpus = os.cpu_count() or 4
        parallel = int(config.get("ocr.max_parallel", 0) or 0) or (2 if cpus >= 8 else 1)
        threads = int(config.get("ocr.threads", 0) or 0) or _auto_threads(parallel)
        name = "rapidocr" if backend == "auto" else backend
        factory = _BACKENDS.get(name)
        if factory is None:
            raise RuntimeError(f"알 수 없는 OCR 백엔드: {name}")
        self._q: queue.Queue[OcrBackend] = queue.Queue()
        self.instances: list[OcrBackend] = []
        first = RapidOcrBackend(config, threads) if name == "rapidocr" else factory(config)
        self.instances.append(first)
        self._q.put(first)
        self.parallel = parallel
        self._config = config
        self._threads = threads
        self._name = name
        self._lock = threading.Lock()
        self.info = {
            "backend": getattr(first, "version", name),
            "korean_model": bool(getattr(first, "korean", False)),
            "parallel": parallel,
            "threads": threads,
        }

    def _grow(self) -> None:
        with self._lock:
            if len(self.instances) >= self.parallel:
                return
            inst = RapidOcrBackend(self._config, self._threads) if self._name == "rapidocr" else _BACKENDS[self._name](self._config)
            self.instances.append(inst)
            self._q.put(inst)

    def recognize(self, image: Any, timeout: float = 30.0) -> list[OcrLine] | None:
        if self._q.empty() and len(self.instances) < self.parallel:
            self._grow()
        try:
            inst = self._q.get(timeout=max(0.05, timeout))
        except queue.Empty:
            return None
        try:
            return inst.recognize(image)
        finally:
            self._q.put(inst)

    def close(self) -> None:
        for inst in self.instances:
            try:
                inst.close()
            except Exception:
                pass
