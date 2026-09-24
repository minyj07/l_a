"""설정 관리: 기본값(resources/default_config.yaml) + 사용자 설정(data/config.yaml)."""

from __future__ import annotations

import copy
import os
import threading
from pathlib import Path
from typing import Any

import yaml

from . import app_paths

_MISSING = object()


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """override 를 base 위에 재귀적으로 덮어쓴 새 dict 반환."""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _get_path(data: dict[str, Any], dotted: str, default: Any = _MISSING) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return default
    return node


def _set_path(data: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"설정 파일 형식이 올바르지 않습니다: {path}")
    return data


def default_config_path() -> Path:
    return app_paths.resources_dir() / "default_config.yaml"


def user_config_path() -> Path:
    return app_paths.data_dir() / "config.yaml"


class Config:
    """계층형 설정. ``get("ocr.max_images_per_page")`` 처럼 점 경로로 접근."""

    def __init__(
        self,
        defaults: dict[str, Any] | None = None,
        user: dict[str, Any] | None = None,
        path: Path | None = None,
        runtime: dict[str, Any] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.defaults = defaults if defaults is not None else load_yaml(default_config_path())
        self.user = user or {}
        # 저장되지 않는 일시적 덮어쓰기 (CLI 옵션, 평가용 변형 등)
        self.runtime = runtime or {}
        self.path = path
        self._merged: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: Path | str | None = None) -> "Config":
        p = Path(path) if path else user_config_path()
        user = {}
        try:
            user = load_yaml(p)
        except Exception:  # 손상된 사용자 설정은 무시하고 기본값으로 시작
            user = {}
        return cls(user=user, path=p)

    def save(self, path: Path | str | None = None) -> Path:
        with self._lock:
            p = Path(path) if path else (self.path or user_config_path())
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                yaml.safe_dump(self.user, fh, allow_unicode=True, sort_keys=False)
            os.replace(tmp, p)
            self.path = p
            return p

    # ------------------------------------------------------------------
    def _invalidate(self) -> None:
        self._merged = None

    def merged(self) -> dict[str, Any]:
        with self._lock:
            if self._merged is None:
                self._merged = deep_merge(deep_merge(self.defaults, self.user), self.runtime)
            return self._merged

    def get(self, dotted: str, default: Any = None) -> Any:
        value = _get_path(self.merged(), dotted, _MISSING)
        return default if value is _MISSING else value

    def section(self, name: str) -> dict[str, Any]:
        value = self.get(name, {})
        return copy.deepcopy(value) if isinstance(value, dict) else {}

    def set(self, dotted: str, value: Any) -> None:
        """사용자 설정 변경 (save() 호출 시 파일에 저장)."""
        with self._lock:
            _set_path(self.user, dotted, copy.deepcopy(value))
            self._invalidate()

    def set_runtime(self, dotted: str, value: Any) -> None:
        with self._lock:
            _set_path(self.runtime, dotted, copy.deepcopy(value))
            self._invalidate()

    def reset_user(self) -> None:
        with self._lock:
            self.user = {}
            self._invalidate()

    def copy(self, runtime_overrides: dict[str, Any] | None = None) -> "Config":
        """현재 설정의 복사본 (runtime 덮어쓰기 추가 가능)."""
        with self._lock:
            runtime = deep_merge(self.runtime, runtime_overrides or {})
            return Config(
                defaults=copy.deepcopy(self.defaults),
                user=copy.deepcopy(self.user),
                path=self.path,
                runtime=runtime,
            )

    # ------------------------------------------------------------------
    # 프리셋 (fast / balanced / thorough)
    def preset_names(self) -> list[str]:
        return list((self.get("presets") or {}).keys())

    def preset(self, name: str) -> dict[str, Any]:
        presets = self.get("presets") or {}
        if name not in presets:
            raise KeyError(f"알 수 없는 모드입니다: {name}")
        return copy.deepcopy(presets[name])

    def apply_preset(self, name: str, persist: bool = True) -> None:
        values = self.preset(name)
        with self._lock:
            if persist:
                self.user = deep_merge(self.user, values)
            else:
                self.runtime = deep_merge(self.runtime, values)
            self._invalidate()

    # ------------------------------------------------------------------
    # 탐지기(플러그인)별 설정
    def plugin_settings(self, plugin_id: str) -> dict[str, Any]:
        value = self.get(f"detectors.{plugin_id}", {}) or {}
        return copy.deepcopy(value) if isinstance(value, dict) else {}

    def set_plugin_enabled(self, plugin_id: str, enabled: bool) -> None:
        self.set(f"detectors.{plugin_id}.enabled", bool(enabled))

    def set_plugin_weight(self, plugin_id: str, weight: float) -> None:
        self.set(f"detectors.{plugin_id}.weight", float(weight))

    def set_plugin_option(self, plugin_id: str, key: str, value: Any) -> None:
        self.set(f"detectors.{plugin_id}.options.{key}", value)
