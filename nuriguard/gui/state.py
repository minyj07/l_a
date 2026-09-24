"""GUI 전체가 공유하는 상태 (설정, 플러그인 레지스트리, 모델 등 공유 자원)."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal

from ..config import Config
from ..core.context import Services
from ..core.registry import PluginRegistry

log = logging.getLogger("nuriguard.gui")


class AppState(QObject):
    config_changed = Signal()
    plugins_changed = Signal()
    busy_changed = Signal(bool)
    status_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.config = Config.load()
        self.registry = PluginRegistry(self.config).discover()
        self.services = Services(self.config)
        self._busy = False
        # 마지막으로 확인한 플러그인 사용 가능 여부 (id → PluginStatus)
        self.plugin_status: dict = {}

    # 작업 중 여부 (탐지/검증 실행 중에는 설정 변경을 막음)
    @property
    def busy(self) -> bool:
        return self._busy

    def set_busy(self, value: bool) -> None:
        if self._busy != value:
            self._busy = value
            self.busy_changed.emit(value)

    def set_plugin_status(self, status: dict) -> None:
        if status:
            self.plugin_status = dict(status)
            self.status_changed.emit()

    def reload_plugins(self) -> None:
        self.registry.config = self.config
        self.registry.discover()
        self.plugins_changed.emit()

    def reset_services(self) -> None:
        """설정이 바뀌면 OCR/sLLM 등 공유 자원을 다시 만든다 (다음 실행 시 지연 로드)."""
        try:
            self.services.close()
        except Exception:
            log.exception("공유 자원 정리 실패")
        self.services = Services(self.config)

    def save_config(self) -> None:
        self.config.save()
        self.reset_services()
        self.config_changed.emit()

    def shutdown(self) -> None:
        try:
            self.services.close()
        except Exception:
            pass
