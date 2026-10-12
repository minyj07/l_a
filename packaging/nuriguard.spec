# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 빌드 설정: NuriGuard.exe (GUI) + nuriguard-cli.exe (명령줄) 를 하나의 폴더로 묶음
#   pyinstaller packaging/nuriguard.spec --noconfirm --clean
# 모델/플러그인/예제는 packaging/postbuild.py 가 dist/NuriGuard 옆에 복사합니다.

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ICON = str(ROOT / "packaging" / "nuriguard.ico")

datas = collect_data_files("nuriguard", includes=["resources/**/*"])
datas += collect_data_files("rapidocr")  # config.yaml, default_models.yaml, 기본 모델
binaries = []
hiddenimports = collect_submodules("nuriguard")
hiddenimports += collect_submodules(
    "rapidocr",
    filter=lambda n: not any(x in n for x in ("pytorch", "paddle", "openvino", "mnn", "tensorrt")),
)

# 사이트 점검 브라우저 제어 (Playwright 드라이버: node + 패키지). 브라우저 자체는 Windows 기본 Edge 사용
try:
    import playwright  # noqa: F401

    datas += collect_data_files("playwright", includes=["driver/**"])
    hiddenimports += collect_submodules("playwright", filter=lambda n: "._impl.__pyinstaller" not in n)
except ImportError:
    print("경고: playwright 가 없어 사이트 점검은 정적 분석 엔진으로만 동작합니다.")

# sLLM (llama-cpp-python) - 설치되어 있으면 포함
try:
    import llama_cpp  # noqa: F401

    binaries += collect_dynamic_libs("llama_cpp")
    datas += collect_data_files("llama_cpp", excludes=["**/*.dll", "**/*.so", "**/*.dylib", "**/server/**"])
    hiddenimports += collect_submodules("llama_cpp", filter=lambda n: ".server" not in n)
    hiddenimports += ["jinja2", "jinja2.sandbox", "jinja2.ext", "diskcache"]
except ImportError:
    print("경고: llama-cpp-python 이 없어 sLLM 기능 없이 빌드합니다.")

EXCLUDES = [
    "tkinter", "matplotlib", "scipy", "pandas", "torch", "tensorflow", "IPython", "notebook", "pytest",
    "gguf", "PyInstaller",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngine", "PySide6.QtQuick",
    "PySide6.QtQml", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtMultimedia",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth", "PySide6.QtNetworkAuth", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner",
]

common = dict(
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    noarchive=False,
)

a_gui = Analysis([str(ROOT / "packaging" / "entry_gui.py")], excludes=EXCLUDES, **common)
a_cli = Analysis([str(ROOT / "packaging" / "entry_cli.py")], excludes=EXCLUDES + ["PySide6", "shiboken6"], **common)


def _slim(toc):
    """불필요한 대용량 파일 제외 (동영상 코덱, Qt 번역 등)."""
    drop = ("opencv_videoio_ffmpeg", "Qt6WebEngine", "Qt6Quick", "Qt6Qml", "Qt6Pdf", "qt_", "opengl32sw")
    out = []
    for entry in toc:
        name = os.path.basename(entry[0]).lower()
        if name == "qtbase_ko.qm":  # 대화상자 단추(확인/예/아니요) 한국어 표시용
            out.append(entry)
            continue
        if any(name.startswith(d.lower()) for d in drop) or "/translations/" in entry[0].replace("\\", "/").lower():
            continue
        out.append(entry)
    return out


a_gui.binaries = _slim(a_gui.binaries)
a_gui.datas = _slim(a_gui.datas)
a_cli.binaries = _slim(a_cli.binaries)
a_cli.datas = _slim(a_cli.datas)

pyz_gui = PYZ(a_gui.pure)
pyz_cli = PYZ(a_cli.pure)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="NuriGuard",
    console=False,
    icon=ICON,
    upx=False,
)
exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name="nuriguard-cli",
    console=True,
    icon=ICON,
    upx=False,
)
coll = COLLECT(
    exe_gui,
    a_gui.binaries,
    a_gui.datas,
    exe_cli,
    a_cli.binaries,
    a_cli.datas,
    strip=False,
    upx=False,
    name="NuriGuard",
)
