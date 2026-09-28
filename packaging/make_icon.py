"""앱 아이콘 만들기: 파란 둥근 사각형 + 흰 방패(Lucide shield-check).

    python packaging/make_icon.py

→ nuriguard/resources/icon.png (256px, 창·작업 표시줄), packaging/nuriguard.ico (16~256px, 실행 파일·설치 프로그램)
프로그램 사이드바 로고와 같은 모양입니다.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    m = max(0.5, size * 0.03)
    rect = QRectF(m, m, size - 2 * m, size - 2 * m)
    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.22, size * 0.22)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#4B9BFF"))
    grad.setColorAt(1.0, QColor("#1B64DA"))
    p.fillPath(path, grad)
    svg = (ROOT / "nuriguard" / "resources" / "icons" / "shield-check.svg").read_text(encoding="utf-8")
    # 작은 크기에서는 선을 조금 굵게
    width = "2.6" if size <= 24 else ("2.3" if size <= 48 else "2")
    svg = svg.replace("currentColor", "#FFFFFF").replace('stroke-width="2"', f'stroke-width="{width}"')
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    inner = size * 0.62
    r.render(p, QRectF((size - inner) / 2, (size - inner) / 2 + size * 0.01, inner, inner))
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_ico(path: Path, images: list[QImage]) -> None:
    """PNG 를 담은 ICO (Windows Vista 이상)."""
    import struct

    entries = [png_bytes(im) for im in images]
    out = io.BytesIO()
    out.write(struct.pack("<HHH", 0, 1, len(entries)))
    offset = 6 + 16 * len(entries)
    for im, data in zip(images, entries):
        w = im.width() if im.width() < 256 else 0
        h = im.height() if im.height() < 256 else 0
        out.write(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    for data in entries:
        out.write(data)
    path.write_bytes(out.getvalue())


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    images = [render(s) for s in SIZES]
    images[-1].save(str(ROOT / "nuriguard" / "resources" / "icon.png"), "PNG")
    write_ico(ROOT / "packaging" / "nuriguard.ico", images)
    print("icon.png, nuriguard.ico 생성")


if __name__ == "__main__":
    main()
