"""백그라운드 작업 (탐지, 검증, 플러그인 검증, ML 학습, 진단) - GUI 가 멈추지 않도록 QThread 에서 실행."""

from __future__ import annotations

import logging
import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot

log = logging.getLogger("nuriguard.gui")


class Worker(QObject):
    progress = Signal(int, int, str)
    message = Signal(str, str)      # level, text
    item = Signal(object)           # 중간 결과 (예: 대상 1건 결과)
    finished = Signal(object)       # 최종 결과
    failed = Signal(str)            # 오류 메시지

    def __init__(self, fn: Callable[["Worker"], Any]) -> None:
        super().__init__()
        self._fn = fn
        self.cancel_event = threading.Event()

    @Slot()
    def run(self) -> None:
        try:
            result = self._fn(self)
        except Exception as exc:  # noqa: BLE001
            log.error("작업 실패: %s\n%s", exc, traceback.format_exc())
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.finished.emit(result)

    def cancel(self) -> None:
        self.cancel_event.set()


def start_worker(parent: QObject, worker: Worker) -> QThread:
    """worker 를 새 QThread 에서 실행. 완료/실패 시 스레드 정리."""
    thread = QThread(parent)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(thread.deleteLater)
    # 참조 유지 (가비지 컬렉션 방지)
    thread._worker = worker  # type: ignore[attr-defined]
    thread.start()
    return thread
