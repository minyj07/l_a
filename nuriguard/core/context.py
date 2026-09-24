"""탐지 실행 컨텍스트: 시간 예산, 취소, 공유 자원."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from .. import app_paths

if TYPE_CHECKING:  # pragma: no cover
    from ..config import Config

T = TypeVar("T")


class ScanCancelled(Exception):
    """사용자가 작업을 중지했을 때."""


class Services:
    """탐지기들이 공유하는 무거운 자원 저장소 (지연 초기화, 스레드 안전).

    플러그인에서도 ``ctx.services.get("내_모델", lambda: load_model())`` 형태로
    한 번만 로드되는 자원을 만들 수 있습니다.
    """

    def __init__(self, config: "Config", log: logging.Logger | None = None) -> None:
        self.config = config
        self.log = log or logging.getLogger("nuriguard")
        self._lock = threading.RLock()
        self._items: dict[str, Any] = {}
        self._locks: dict[str, threading.Lock] = {}

    def get(self, name: str, factory: Callable[[], T]) -> T:
        with self._lock:
            if name in self._items:
                return self._items[name]
            item_lock = self._locks.setdefault(name, threading.Lock())
        with item_lock:
            with self._lock:
                if name in self._items:
                    return self._items[name]
            value = factory()
            with self._lock:
                self._items[name] = value
            return value

    def peek(self, name: str) -> Any:
        with self._lock:
            return self._items.get(name)

    def set(self, name: str, value: Any) -> None:
        with self._lock:
            self._items[name] = value

    # 자주 쓰는 공유 자원 ---------------------------------------------------
    @property
    def keywords(self):  # -> KeywordMatcher
        from .keywords import KeywordMatcher

        return self.get("keywords", lambda: KeywordMatcher.load_default(self.config))

    @property
    def fetcher(self):  # -> Fetcher
        from ..loaders.fetch import Fetcher

        return self.get("fetcher", lambda: Fetcher(self.config))

    @property
    def cache(self):  # -> KVCache
        from .cache import KVCache

        def make():
            enabled = bool(self.config.get("cache.enabled", True))
            return KVCache(app_paths.data_dir() / "cache.sqlite", enabled=enabled)

        return self.get("cache", make)

    @property
    def domains(self):  # -> DomainLists
        from .domains import DomainLists

        return self.get("domains", lambda: DomainLists.load_default())

    def close(self) -> None:
        with self._lock:
            items = list(self._items.items())
            self._items.clear()
        for _name, item in items:
            closer = getattr(item, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # pragma: no cover - 정리 중 오류는 무시
                    pass


@dataclass
class SetupEnv:
    """플러그인 setup() 에 전달되는 환경."""

    config: "Config"
    services: Services
    log: logging.Logger
    models_dir: Path = field(default_factory=app_paths.models_dir)
    resources_dir: Path = field(default_factory=app_paths.resources_dir)
    data_dir: Path = field(default_factory=app_paths.data_dir)


class DetectionContext:
    """대상 1건을 처리하는 동안 탐지기에 전달되는 컨텍스트."""

    def __init__(
        self,
        config: "Config",
        services: Services,
        log: logging.Logger,
        deadline: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.config = config
        self.services = services
        self.log = log
        self.deadline = deadline
        self.cancel_event = cancel_event or threading.Event()
        self.started = time.monotonic()
        # 같은 대상 처리 중 탐지기 간 공유 메모 (예: 키워드 매칭 결과 재사용)
        self.shared: dict[str, Any] = {}
        self.notes: list[str] = []

    def remaining(self) -> float:
        """남은 시간(초). 제한이 없으면 매우 큰 값."""
        if self.deadline is None:
            return 1e9
        return self.deadline - time.monotonic()

    def time_up(self, margin: float = 0.0) -> bool:
        return self.remaining() <= margin

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise ScanCancelled()

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def note(self, message: str) -> None:
        self.notes.append(message)
