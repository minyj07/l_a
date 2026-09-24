"""PyInstaller 빌드 후처리: 모델·플러그인·예제·설명서·VC 런타임을 dist/NuriGuard 에 배치.

    python packaging/postbuild.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "NuriGuard"
VC_DLLS = ["msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll",
           "concrt140.dll", "vcomp140.dll"]


def copy_tree(src: Path, dst: Path, patterns: tuple[str, ...] = ("*",)) -> int:
    n = 0
    for pat in patterns:
        for f in src.rglob(pat):
            if f.is_file() and not f.name.endswith(".part") and "__pycache__" not in f.parts:
                target = dst / f.relative_to(src)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target)
                n += 1
    return n


def render_readme() -> None:
    md = (ROOT / "README.md").read_text(encoding="utf-8")
    shutil.copy2(ROOT / "README.md", DIST / "README.md")
    try:
        import markdown

        body = markdown.markdown(md, extensions=["tables", "fenced_code", "toc"])
    except ImportError:
        import html

        body = f"<pre>{html.escape(md)}</pre>"
    (DIST / "README.html").write_text(
        "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>NuriGuard 사용 설명서</title>"
        "<style>body{font-family:'Malgun Gothic',sans-serif;max-width:980px;margin:24px auto;padding:0 16px;"
        "line-height:1.6;color:#222}code,pre{background:#f4f5f7;border-radius:4px}pre{padding:10px;overflow:auto}"
        "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px}</style></head><body>"
        f"{body}</body></html>",
        encoding="utf-8",
    )


def main() -> int:
    if not DIST.exists():
        print(f"빌드 결과가 없습니다: {DIST}", file=sys.stderr)
        return 1
    internal = DIST / "_internal"
    models = ROOT / "models"
    n = copy_tree(models, DIST / "models", ("*.onnx", "*.gguf", "*.txt", "*.md")) if models.exists() else 0
    print(f"모델 {n}개 복사")
    (DIST / "models" / "ocr").mkdir(parents=True, exist_ok=True)
    (DIST / "models" / "llm").mkdir(parents=True, exist_ok=True)
    plugins = DIST / "plugins"
    plugins.mkdir(exist_ok=True)
    copy_tree(ROOT / "plugins", plugins)
    copy_tree(ROOT / "samples" / "demo_dataset", DIST / "samples" / "demo_dataset")
    (DIST / "data").mkdir(exist_ok=True)
    render_readme()
    from importlib import util

    spec = util.spec_from_file_location("nuriguard_version", ROOT / "nuriguard" / "__init__.py")
    mod = util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    (DIST / "VERSION.txt").write_text(f"NuriGuard {mod.__version__}\n", encoding="utf-8")

    # VC++ 런타임을 앱 폴더에 함께 배포 (별도 설치 없이 실행되도록)
    if sys.platform.startswith("win"):
        system32 = Path(r"C:\Windows\System32")
        existing = {p.name.lower() for p in DIST.rglob("*.dll")}
        for dll in VC_DLLS:
            src = system32 / dll
            if src.exists() and dll.lower() not in existing:
                shutil.copy2(src, internal / dll)
                print(f"VC 런타임 복사: {dll}")
    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"완료: {DIST} ({size / 1024 / 1024:.0f}MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
