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


def main() -> int:
    multiprocessing.freeze_support()
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from .. import APP_NAME
    from .main_window import MainWindow

    _file_logging()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    if sys.platform.startswith("win"):
        app.setFont(QFont("Malgun Gothic", 9))
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
