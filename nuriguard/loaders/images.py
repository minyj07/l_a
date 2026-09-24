"""이미지 가져오기/디코딩 (OCR 전처리)."""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

log = logging.getLogger("nuriguard.images")

try:
    import numpy as np
    from PIL import Image, ImageOps, ImageSequence

    Image.MAX_IMAGE_PIXELS = 60_000_000
except Exception:  # pragma: no cover
    np = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]


def fetch_image_bytes(src: str, services: Any, max_bytes: int, timeout: float) -> bytes | None:
    """http(s):// 또는 file:// 이미지 바이트 가져오기."""
    parts = urlsplit(src)
    if parts.scheme in ("http", "https"):
        res = services.fetcher.get(src, max_bytes=max_bytes, timeout=timeout, decode=False)
        if res.error or not res.content or (res.status and res.status >= 400):
            return None
        ctype = res.content_type
        if ctype and not (ctype.startswith("image/") or ctype == "application/octet-stream"):
            return None
        return res.content
    if parts.scheme == "file":
        path = Path(url2pathname(unquote(parts.path)))
        if parts.netloc and parts.netloc not in ("", "localhost"):
            path = Path("//" + parts.netloc + url2pathname(unquote(parts.path)))
        try:
            if path.stat().st_size > max_bytes * 3:
                return None
            return path.read_bytes()
        except OSError:
            return None
    if not parts.scheme:
        try:
            return Path(src).read_bytes()
        except OSError:
            return None
    return None


def image_size(data: bytes) -> tuple[int, int] | None:
    if Image is None:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None


def decode_frames(data: bytes, max_side: int = 1280, max_frames: int = 1) -> list["np.ndarray"]:
    """이미지 바이트 → RGB numpy 배열 목록 (움직이는 GIF 는 여러 프레임)."""
    if Image is None or np is None:
        return []
    try:
        im = Image.open(io.BytesIO(data))
    except Exception:
        return []
    frames: list[Any] = []
    try:
        n = getattr(im, "n_frames", 1) or 1
        if n > 1 and max_frames > 1:
            idxs = sorted({int(i * (n - 1) / (max_frames - 1)) for i in range(max_frames)}) if max_frames > 1 else [0]
            for i, frame in enumerate(ImageSequence.Iterator(im)):
                if i in idxs:
                    frames.append(frame.convert("RGBA"))
                if i >= max(idxs):
                    break
        else:
            frames.append(im.convert("RGBA") if im.mode in ("P", "LA", "RGBA", "PA") else im.convert("RGB"))
    except Exception as exc:
        log.debug("이미지 디코딩 실패: %s", exc)
        return []
    out = []
    for fr in frames:
        try:
            fr = ImageOps.exif_transpose(fr) if fr.mode == "RGB" else fr
            if fr.mode == "RGBA":
                bg = Image.new("RGB", fr.size, (255, 255, 255))
                bg.paste(fr, mask=fr.split()[-1])
                fr = bg
            w, h = fr.size
            scale = min(1.0, float(max_side) / max(w, h)) if max(w, h) > 0 else 1.0
            if scale < 1.0:
                fr = fr.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.BILINEAR)
            # 너무 작은 글자 배너는 확대 (OCR 인식률 개선)
            w, h = fr.size
            if h < 40 and w < 1600:
                factor = min(3.0, 48.0 / max(1, h))
                fr = fr.resize((int(w * factor), int(h * factor)), Image.BICUBIC)
            out.append(np.asarray(fr, dtype=np.uint8))
        except Exception:
            continue
    return out
