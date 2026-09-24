"""GUI 진입점."""

from __future__ import annotations

import logging
import multiprocessing
import sys
from logging.handlers import RotatingFileHandler


def _file_logging() -> None:
    from .. import app_paths

    try:
        log_dir = app_paths.data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(log_dir / "nuriguard.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(name)s: %(message)s"))
        h.setLevel(logging.INFO)
        logging.getLogger().addHandler(h)
    except OSError:
        pass


def _selftest(model: str, out: str) -> int:
    """설치본(콘솔 없는 GUI 실행 파일) 자체 점검: sLLM(별도 프로세스/같은 프로세스), OCR, 점검용 브라우저 동작 확인.

    NuriGuard.exe --selftest <모델.gguf> <결과.json>
    """
    import json
    import traceback
    from pathlib import Path

    res: dict = {}
    try:
        from ..llm.backend import LlamaCppBackend
        from ..llm.prompts import CHOICES, SYSTEM_PROMPT

        for isolate in (True, False):
            b = LlamaCppBackend(Path(model).resolve(), n_ctx=1024, n_threads=2, isolate=isolate)
            b.start()
            r = b.classify(SYSTEM_PROMPT, "자체 점검", list(CHOICES), timeout=180)
            res["llm_isolated" if isolate else "llm_inprocess"] = {"ok": bool(r.get("ok")), "error": r.get("error")}
            b.close()
    except Exception:
        res["llm_error"] = traceback.format_exc()[-1500:]
    try:
        import numpy as np

        from ..config import Config
        from ..enrichers.ocr_backends import OcrPool

        pool = OcrPool(Config())
        img = np.full((96, 480, 3), 255, dtype=np.uint8)
        img[40:56, 40:440] = 0
        pool.recognize(img)
        res["ocr"] = {"ok": True, "info": pool.info}
    except Exception:
        res["ocr"] = {"ok": False, "error": traceback.format_exc()[-1500:]}
    try:
        from ..config import Config
        from ..site.browser import browser_diagnose

        res["browser"] = browser_diagnose(Config())
    except Exception:
        res["browser"] = {"ok": False, "error": traceback.format_exc()[-1500:]}
    ok = all(v.get("ok") for k, v in res.items() if isinstance(v, dict)) and "llm_error" not in res
    res["ok"] = ok
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if ok else 1


def main() -> int:
    multiprocessing.freeze_support()
    from .._compat import ensure_std_streams

    ensure_std_streams()
    if len(sys.argv) >= 4 and sys.argv[1] == "--selftest":
        return _selftest(sys.argv[2], sys.argv[3])
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication

    from .. import APP_NAME, app_paths
    from ..envfile import load_env
    from .main_window import MainWindow

    _file_logging()
    load_env()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    icon = app_paths.resources_dir() / "icon.png"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    if sys.platform.startswith("win"):
        app.setFont(QFont("Malgun Gothic", 9))
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
