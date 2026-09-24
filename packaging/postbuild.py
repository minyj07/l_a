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


def _md_to_html(md_path: Path, out_path: Path, title: str) -> None:
    md = md_path.read_text(encoding="utf-8")
    try:
        import markdown

        body = markdown.markdown(md, extensions=["tables", "fenced_code", "toc"])
    except ImportError:
        import html

        body = f"<pre>{html.escape(md)}</pre>"
    # 문서 안의 .md 링크를 변환된 .html 로
    body = body.replace('.md"', '.html"').replace(".md#", ".html#")
    out_path.write_text(
        f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>{title}</title>"
        "<style>body{font-family:'Malgun Gothic',sans-serif;max-width:980px;margin:24px auto;padding:0 16px;"
        "line-height:1.6;color:#222}code,pre{background:#f4f5f7;border-radius:4px}pre{padding:10px;overflow:auto}"
        "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px}img{max-width:100%}</style></head><body>"
        f"{body}</body></html>",
        encoding="utf-8",
    )


def render_readme() -> None:
    shutil.copy2(ROOT / "README.md", DIST / "README.md")
    _md_to_html(ROOT / "README.md", DIST / "README.html", "NuriGuard 안내")
    docs = DIST / "docs"
    docs.mkdir(exist_ok=True)
    for name, title in (("사용설명서", "NuriGuard 사용설명서"), ("실행_빌드_매뉴얼", "NuriGuard 실행·빌드 매뉴얼")):
        src = ROOT / "docs" / f"{name}.md"
        if src.exists():
            _md_to_html(src, docs / f"{name}.html", title)


def bundle_browser() -> None:
    """(선택) Playwright 용 Chromium headless shell 을 browser/ 에 동봉 - Edge 를 쓸 수 없는 PC 대비.

    NURIGUARD_BUNDLE_BROWSER=0 이면 건너뜁니다. 미리 `python -m playwright install chromium-headless-shell` 필요.
    """
    import os

    if os.environ.get("NURIGUARD_BUNDLE_BROWSER", "1") != "1":
        print("내장 Chromium 동봉 안 함")
        return
    roots = [Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])] if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") else []
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    roots.append(Path.home() / ".cache" / "ms-playwright")
    for base in roots:
        cands = sorted(base.glob("chromium_headless_shell-*")) if base.is_dir() else []
        if cands:
            src = cands[-1]
            dst = DIST / "browser" / src.name
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
            print(f"내장 Chromium 동봉: {src} → {dst}")
            return
    print("내장 Chromium 을 찾지 못해 동봉하지 않습니다 (Windows 기본 Edge 사용)")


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
    bundle_browser()
    docs = ROOT / "docs"
    if docs.is_dir():
        copy_tree(docs, DIST / "docs", ("*.md", "*.png", "*.html", "*.pdf"))
    env_example = ROOT / ".env.example"
    if env_example.exists():
        shutil.copy2(env_example, DIST / ".env.example")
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
