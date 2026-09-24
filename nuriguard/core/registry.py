"""플러그인(탐지 알고리즘) 레지스트리.

탐지 알고리즘을 쉽게 추가/제거할 수 있도록 다음 경로를 자동으로 검색합니다.

1. 기본 내장 탐지기 (``nuriguard.detectors``, ``nuriguard.enrichers``)
2. 플러그인 폴더 (설치 폴더의 ``plugins/``, 데이터 폴더의 ``plugins/``)
   - ``*.py`` 단일 파일
   - ``폴더/__init__.py`` 패키지 (폴더 안 ``vendor/`` 는 import 경로에 자동 추가)
   - ``폴더/plugin.yaml`` (type: command) → 다른 언어로 만든 외부 실행 파일 연동
   - 이름이 ``_`` 또는 ``.`` 로 시작하는 파일/폴더는 무시 (예: ``_examples``, ``_disabled``)
3. pip 로 설치된 패키지의 entry point (``nuriguard.plugins`` 그룹)

같은 ID 의 플러그인이 여러 개면 나중에 로드된 것(플러그인 폴더)이 내장 탐지기를 대체합니다.
"""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import logging
import shutil
import sys
import threading
import time
import traceback
import types
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .. import app_paths
from .detector import PLUGIN_ID_RE, PluginBase, PluginKind

log = logging.getLogger("nuriguard.registry")

# 데코레이터/register() 로 등록된 클래스 (모듈 로드 중 수집)
_REGISTERED: list[type[PluginBase]] = []
_REGISTER_LOCK = threading.RLock()

PLUGIN_NAMESPACE = "nuriguard_plugins"

# 내장 플러그인 모듈 (PyInstaller 가 확실히 포함하도록 명시적으로 나열)
BUILTIN_MODULES: tuple[str, ...] = (
    "nuriguard.detectors.keyword",
    "nuriguard.detectors.contact",
    "nuriguard.detectors.hidden_content",
    "nuriguard.detectors.link_reputation",
    "nuriguard.detectors.script_injection",
    "nuriguard.detectors.cloaking",
    "nuriguard.detectors.ngram_classifier",
    "nuriguard.enrichers.ocr",
    "nuriguard.detectors.llm_verifier",
    "nuriguard.detectors.site_core",
    "nuriguard.detectors.site_extras",
)


def register(cls: type[PluginBase]) -> type[PluginBase]:
    """플러그인 클래스를 등록 (클래스 데코레이터로도 사용 가능)."""
    if not isinstance(cls, type) or not issubclass(cls, PluginBase):
        raise TypeError("register() 에는 PluginBase(Detector/TextDetector/Verifier/Enricher) 하위 클래스만 전달할 수 있습니다.")
    with _REGISTER_LOCK:
        if cls not in _REGISTERED:
            _REGISTERED.append(cls)
    return cls


@dataclass
class PluginEntry:
    id: str
    cls: type[PluginBase] | None
    origin: str  # builtin | plugin | entrypoint
    module: str
    path: str | None = None
    error: str | None = None
    replaced: str | None = None  # 이 항목이 대체한 기존 항목 설명
    order: int = 0

    @property
    def ok(self) -> bool:
        return self.cls is not None and self.error is None

    @property
    def kind(self) -> str:
        return self.cls.kind.value if self.cls else "?"

    @property
    def name(self) -> str:
        return self.cls.display_name() if self.cls else self.id

    @property
    def version(self) -> str:
        return self.cls.version if self.cls else ""

    @property
    def description(self) -> str:
        return self.cls.description if self.cls else ""

    @property
    def author(self) -> str:
        return self.cls.author if self.cls else ""


class PluginRegistry:
    def __init__(
        self,
        config: Any,
        plugin_dirs: Iterable[Path] | None = None,
        include_builtins: bool = True,
        include_entrypoints: bool = True,
    ) -> None:
        self.config = config
        self.plugin_dirs = list(plugin_dirs) if plugin_dirs is not None else app_paths.plugin_dirs()
        self.include_builtins = include_builtins
        self.include_entrypoints = include_entrypoints
        self._entries: dict[str, PluginEntry] = {}
        self._failures: list[PluginEntry] = []
        self._lock = threading.RLock()
        self._loaded_plugin_modules: list[str] = []
        self._counter = 0

    # ------------------------------------------------------------------
    # 검색 / 로드
    # ------------------------------------------------------------------
    def discover(self) -> "PluginRegistry":
        importlib.invalidate_caches()
        with self._lock:
            self._entries.clear()
            self._failures.clear()
            self._counter = 0
            self._unload_plugin_modules()
            if self.include_builtins:
                for mod_name in BUILTIN_MODULES:
                    self._load_builtin(mod_name)
            if self.include_entrypoints and not app_paths.is_frozen():
                self._load_entrypoints()
            for directory in self.plugin_dirs:
                self._load_dir(directory)
        return self

    def _unload_plugin_modules(self) -> None:
        names = list(self._loaded_plugin_modules)
        for name in names:
            for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
                sys.modules.pop(key, None)
        # 다시 로드할 때 예전 클래스가 섞이지 않도록 전역 등록 목록에서도 제거
        with _REGISTER_LOCK:
            _REGISTERED[:] = [
                c for c in _REGISTERED
                if not any(c.__module__ == n or c.__module__.startswith(n + ".") for n in names)
            ]
        self._loaded_plugin_modules.clear()

    def _collect(
        self, module: types.ModuleType, before: int, include_existing: bool = False
    ) -> list[type[PluginBase]]:
        with _REGISTER_LOCK:
            classes = list(_REGISTERED[before:])
        own = module.__name__
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, PluginBase)
                and getattr(value, "id", "")
                # 모듈 자신 또는 플러그인 패키지 내부 하위 모듈에서 정의된 클래스만 (SDK 기반 클래스 제외)
                and (value.__module__ == own or value.__module__.startswith(own + "."))
                and value not in classes
            ):
                classes.append(value)
        if include_existing:
            # 이미 import 되어 있던 내장 모듈: 예전에 등록된 클래스도 포함
            with _REGISTER_LOCK:
                for cls in _REGISTERED:
                    if cls.__module__ == module.__name__ and cls not in classes:
                        classes.append(cls)
        return classes

    def _add(self, classes: list[type[PluginBase]], origin: str, module: str, path: str | None) -> None:
        if not classes:
            self._failures.append(
                PluginEntry(
                    id=Path(path).stem if path else module,
                    cls=None,
                    origin=origin,
                    module=module,
                    path=path,
                    error="플러그인 클래스를 찾지 못했습니다 (Detector 상속 클래스 또는 @text_detector 데코레이터 필요).",
                )
            )
            return
        for cls in classes:
            pid = getattr(cls, "id", "")
            if not pid or not PLUGIN_ID_RE.match(pid):
                self._failures.append(
                    PluginEntry(
                        id=str(pid or cls.__name__),
                        cls=None,
                        origin=origin,
                        module=module,
                        path=path,
                        error=f"잘못된 플러그인 ID '{pid}' (영문 소문자/숫자/_/- 2~64자)",
                    )
                )
                continue
            replaced = None
            if pid in self._entries:
                prev = self._entries[pid]
                replaced = f"{prev.origin}:{prev.path or prev.module}"
                log.info("플러그인 '%s' 이(가) 기존 항목(%s)을 대체합니다.", pid, replaced)
            self._counter += 1
            self._entries[pid] = PluginEntry(
                id=pid, cls=cls, origin=origin, module=module, path=path, replaced=replaced, order=self._counter
            )

    def _load_builtin(self, mod_name: str) -> None:
        with _REGISTER_LOCK:
            before = len(_REGISTERED)
        try:
            module = importlib.import_module(mod_name)
        except Exception as exc:  # pragma: no cover - 내장 모듈 오류는 치명적이지 않게 처리
            log.exception("내장 탐지기 로드 실패: %s", mod_name)
            self._failures.append(
                PluginEntry(id=mod_name.rsplit(".", 1)[-1], cls=None, origin="builtin", module=mod_name, error=repr(exc))
            )
            return
        self._add(self._collect(module, before, include_existing=True), "builtin", mod_name, None)

    def _load_entrypoints(self) -> None:
        try:
            from importlib.metadata import entry_points

            eps = entry_points()
            group = eps.select(group="nuriguard.plugins") if hasattr(eps, "select") else eps.get("nuriguard.plugins", [])
        except Exception:  # pragma: no cover
            return
        for ep in group:
            with _REGISTER_LOCK:
                before = len(_REGISTERED)
            try:
                obj = ep.load()
            except Exception as exc:
                self._failures.append(
                    PluginEntry(id=ep.name, cls=None, origin="entrypoint", module=str(ep.value), error=repr(exc))
                )
                continue
            if isinstance(obj, types.ModuleType):
                classes = self._collect(obj, before)
            elif isinstance(obj, type) and issubclass(obj, PluginBase):
                classes = [obj]
            else:
                with _REGISTER_LOCK:
                    classes = list(_REGISTERED[before:])
            self._add(classes, "entrypoint", str(ep.value), None)

    def _ensure_namespace(self) -> None:
        if PLUGIN_NAMESPACE not in sys.modules:
            ns = types.ModuleType(PLUGIN_NAMESPACE)
            ns.__path__ = []  # type: ignore[attr-defined]
            sys.modules[PLUGIN_NAMESPACE] = ns

    def _load_dir(self, directory: Path) -> None:
        if not directory.is_dir():
            return
        for item in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if item.name.startswith(("_", ".")) or item.name == "README.md":
                continue
            if item.is_file() and item.suffix == ".py":
                self._load_file(item)
            elif item.is_dir():
                if (item / "plugin.yaml").exists():
                    self._load_manifest(item / "plugin.yaml")
                elif (item / "__init__.py").exists():
                    self._load_package(item)

    def _module_name_for(self, path: Path) -> str:
        safe = "".join(ch if ch.isascii() and ch.isalnum() else "_" for ch in path.stem)
        digest = zlib.crc32(str(path.resolve()).encode("utf-8")) % 1000000
        return f"{PLUGIN_NAMESPACE}.{safe}_{digest}"

    def _exec_module(self, name: str, spec: Any, path: Path) -> types.ModuleType | None:
        with _REGISTER_LOCK:
            before = len(_REGISTERED)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        # 플러그인 폴더에 .pyc 를 만들지 않음 (수정 직후 다시 불러올 때 오래된 바이트코드 사용 방지)
        prev_dont_write = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(module)  # type: ignore[union-attr]
        except Exception as exc:
            # 일부만 불러와진 하위 모듈도 제거 (사용자가 고친 뒤 다시 불러올 때 예전 코드가 섞이지 않도록)
            for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
                sys.modules.pop(key, None)
            detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            self._failures.append(
                PluginEntry(id=path.stem, cls=None, origin="plugin", module=name, path=str(path), error=detail)
            )
            log.warning("플러그인 로드 실패 %s: %s", path, detail)
            return None
        finally:
            sys.dont_write_bytecode = prev_dont_write
        self._loaded_plugin_modules.append(name)
        self._add(self._collect(module, before), "plugin", name, str(path))
        return module

    def _load_file(self, path: Path) -> None:
        self._ensure_namespace()
        name = self._module_name_for(path)
        spec = importlib.util.spec_from_file_location(name, path, loader=_FreshSourceLoader(name, str(path)))
        if spec is None or spec.loader is None:
            return
        self._exec_module(name, spec, path)

    def _load_package(self, directory: Path) -> None:
        self._ensure_namespace()
        vendor = directory / "vendor"
        if vendor.is_dir() and str(vendor) not in sys.path:
            sys.path.insert(0, str(vendor))
        name = self._module_name_for(directory)
        init = directory / "__init__.py"
        spec = importlib.util.spec_from_file_location(
            name, init, loader=_FreshSourceLoader(name, str(init)), submodule_search_locations=[str(directory)]
        )
        if spec is None or spec.loader is None:
            return
        self._exec_module(name, spec, directory)

    def _load_manifest(self, manifest: Path) -> None:
        from ..detectors.command_adapter import build_command_plugin

        try:
            cls = build_command_plugin(manifest)
        except Exception as exc:
            self._failures.append(
                PluginEntry(
                    id=manifest.parent.name,
                    cls=None,
                    origin="plugin",
                    module="plugin.yaml",
                    path=str(manifest.parent),
                    error=str(exc),
                )
            )
            return
        self._add([cls], "plugin", "plugin.yaml", str(manifest.parent))

    # ------------------------------------------------------------------
    # 조회
    # ------------------------------------------------------------------
    def entries(self, kinds: Iterable[PluginKind | str] | None = None) -> list[PluginEntry]:
        with self._lock:
            items = sorted(self._entries.values(), key=lambda e: e.order)
        if kinds is None:
            return items
        wanted = {PluginKind(k).value for k in kinds}
        return [e for e in items if e.kind in wanted]

    def failures(self) -> list[PluginEntry]:
        with self._lock:
            return list(self._failures)

    def get(self, plugin_id: str) -> PluginEntry | None:
        with self._lock:
            return self._entries.get(plugin_id)

    def ids(self) -> list[str]:
        return [e.id for e in self.entries()]

    def settings(self, plugin_id: str) -> dict[str, Any]:
        return self.config.plugin_settings(plugin_id) if self.config is not None else {}

    def is_enabled(self, plugin_id: str) -> bool:
        entry = self.get(plugin_id)
        if not entry or not entry.cls:
            return False
        value = self.settings(plugin_id).get("enabled")
        return bool(entry.cls.default_enabled if value is None else value)

    def weight(self, plugin_id: str) -> float:
        entry = self.get(plugin_id)
        if not entry or not entry.cls:
            return 0.0
        value = self.settings(plugin_id).get("weight")
        try:
            return float(entry.cls.default_weight if value is None else value)
        except (TypeError, ValueError):
            return float(entry.cls.default_weight)

    def options(self, plugin_id: str) -> dict[str, Any]:
        entry = self.get(plugin_id)
        base = dict(entry.cls.default_options) if entry and entry.cls else {}
        base.update(self.settings(plugin_id).get("options") or {})
        return base

    def create(self, plugin_id: str) -> PluginBase:
        entry = self.get(plugin_id)
        if entry is None or entry.cls is None:
            raise KeyError(f"플러그인을 찾을 수 없습니다: {plugin_id}")
        return entry.cls(self.options(plugin_id))

    # ------------------------------------------------------------------
    # 추가 / 제거 (GUI 에서 사용)
    # ------------------------------------------------------------------
    def import_plugin(self, source: Path | str, target_dir: Path | None = None) -> list[str]:
        """외부 플러그인(.py / 폴더 / .zip)을 플러그인 폴더에 복사하고 다시 로드.

        반환값: 새로 추가된 플러그인 ID 목록
        """
        src = Path(source)
        dest_root = Path(target_dir) if target_dir else app_paths.user_plugin_dir()
        dest_root.mkdir(parents=True, exist_ok=True)
        before = set(self.ids())
        if src.is_file() and src.suffix == ".py":
            dest = dest_root / src.name
            if dest.resolve() != src.resolve():
                shutil.copy2(src, dest)
        elif src.is_file() and src.suffix == ".zip":
            with zipfile.ZipFile(src) as zf:
                _safe_extract(zf, dest_root / src.stem)
            dest = dest_root / src.stem
            # zip 안에 폴더가 하나만 있으면 한 단계 위로
            inner = [p for p in dest.iterdir() if not p.name.startswith(".")]
            if len(inner) == 1 and inner[0].is_dir():
                tmp = dest_root / f".tmp_{int(time.time())}"
                inner[0].rename(tmp)
                shutil.rmtree(dest)
                tmp.rename(dest)
        elif src.is_dir():
            dest = dest_root / src.name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
        else:
            raise ValueError("플러그인은 .py 파일, 폴더 또는 .zip 파일이어야 합니다.")
        if dest_root not in self.plugin_dirs:
            self.plugin_dirs.append(dest_root)
        self.discover()
        return [pid for pid in self.ids() if pid not in before]

    def remove_plugin(self, plugin_id: str) -> Path:
        """플러그인 파일을 플러그인 폴더의 ``_removed`` 로 이동 (복구 가능)."""
        entry = self.get(plugin_id)
        if entry is None:
            raise KeyError(plugin_id)
        if entry.origin != "plugin" or not entry.path:
            raise ValueError("내장 탐지기는 삭제할 수 없습니다. 대신 '사용' 체크를 해제하세요.")
        path = Path(entry.path)
        trash = path.parent / "_removed"
        trash.mkdir(exist_ok=True)
        target = trash / f"{path.stem}_{time.strftime('%Y%m%d_%H%M%S')}{path.suffix}"
        shutil.move(str(path), str(target))
        self.discover()
        return target

    def plugin_files(self, plugin_id: str) -> Path | None:
        entry = self.get(plugin_id)
        return Path(entry.path) if entry and entry.path else None


class _FreshSourceLoader(importlib.machinery.SourceFileLoader):
    """항상 소스에서 컴파일 (파일을 고친 직후 다시 불러와도 변경 내용이 반영되도록)."""

    def get_code(self, fullname: str) -> Any:
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        if not str(target).startswith(str(root)):
            raise ValueError(f"안전하지 않은 zip 경로: {member.filename}")
    zf.extractall(dest)
