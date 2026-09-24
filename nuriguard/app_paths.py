"""실행 환경(개발/설치/포터블)에 따른 경로 결정.

설치본(PyInstaller)의 폴더 구조::

    NuriGuard/
      NuriGuard.exe          GUI 실행 파일
      nuriguard-cli.exe      명령줄 실행 파일
      _internal/             파이썬 런타임과 라이브러리
      models/                OCR / sLLM 모델 (교체 가능)
        ocr/  llm/
      plugins/               외부 탐지 알고리즘 폴더 (.py 또는 폴더를 넣으면 자동 인식)
      data/                  설정, 캐시, 평가 결과 (쓰기 가능할 때)

환경변수로 경로를 바꿀 수 있습니다: ``NURIGUARD_DATA_DIR``, ``NURIGUARD_MODELS_DIR``,
``NURIGUARD_PLUGINS_DIR`` (``os.pathsep`` 로 여러 개 지정 가능).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def resources_dir() -> Path:
    return package_dir() / "resources"


def app_dir() -> Path:
    """실행 파일(설치본) 또는 저장소 루트(개발 모드)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return package_dir().parent


def models_dir() -> Path:
    env = os.environ.get("NURIGUARD_MODELS_DIR")
    if env:
        return Path(env)
    return app_dir() / "models"


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _user_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "NuriGuard"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "NuriGuard"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "nuriguard"


_DATA_DIR: Path | None = None


def data_dir() -> Path:
    """설정·캐시·평가 결과 저장 위치 (쓰기 가능한 곳)."""
    global _DATA_DIR
    if _DATA_DIR is not None:
        return _DATA_DIR
    env = os.environ.get("NURIGUARD_DATA_DIR")
    if env:
        _DATA_DIR = Path(env)
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        return _DATA_DIR
    local = app_dir() / "data"
    if _is_writable_dir(local):
        _DATA_DIR = local
    else:
        _DATA_DIR = _user_data_dir()
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
    return _DATA_DIR


def set_data_dir(path: Path | str) -> None:
    """테스트 등에서 데이터 폴더를 강제로 지정."""
    global _DATA_DIR
    _DATA_DIR = Path(path)
    _DATA_DIR.mkdir(parents=True, exist_ok=True)


def plugin_dirs() -> list[Path]:
    """외부 플러그인 검색 폴더 목록 (앞쪽이 우선 표시)."""
    dirs: list[Path] = []
    env = os.environ.get("NURIGUARD_PLUGINS_DIR")
    if env:
        dirs.extend(Path(p) for p in env.split(os.pathsep) if p)
    dirs.append(app_dir() / "plugins")
    dirs.append(data_dir() / "plugins")
    unique: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        key = str(d.resolve()) if d.exists() else str(d)
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def user_plugin_dir() -> Path:
    """GUI에서 '플러그인 추가' 시 파일을 복사할 폴더."""
    primary = app_dir() / "plugins"
    if _is_writable_dir(primary):
        return primary
    fallback = data_dir() / "plugins"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def resolve_model_path(value: str | os.PathLike[str] | None) -> Path | None:
    """설정값의 모델 경로를 절대 경로로 변환 (상대 경로는 models 폴더 기준)."""
    if not value:
        return None
    p = Path(value)
    if not p.is_absolute():
        p = models_dir() / p
    return p
