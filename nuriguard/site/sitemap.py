"""사이트맵(sitemap.xml)에서 페이지 주소 모으기.

메뉴·목록에서 링크가 끊긴 옛 게시글처럼 링크를 따라가서는 닿지 않는 페이지를 찾기 위해,
링크 탐색이 끝난 뒤(대기열이 비었을 때) 사이트맵에 있는 주소를 이어서 방문합니다.

찾는 순서: robots.txt 의 ``Sitemap:`` 줄 → 없으면 ``/sitemap.xml`` 과 진입 주소 폴더의 ``sitemap.xml``.
사이트맵 색인(sitemapindex)은 안쪽 사이트맵까지 따라가며(최대 ``max_files`` 개), 압축(.gz) 사이트맵도 읽습니다.
"""

from __future__ import annotations

import gzip
import html
import logging
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

log = logging.getLogger("nuriguard.site.sitemap")

_LOC_RE = re.compile(r"<loc>\s*(.*?)\s*</loc>", re.I | re.S)
_SITEMAP_LINE_RE = re.compile(r"^\s*sitemap\s*:\s*(\S+)", re.I | re.M)


def _body(res: Any) -> str:
    data = res.content or b""
    if data[:2] == b"\x1f\x8b":  # 압축 사이트맵
        try:
            return gzip.decompress(data).decode("utf-8", errors="replace")
        except (OSError, EOFError):
            return ""
    return res.text or data.decode("utf-8", errors="replace")


def candidates(entry: str, robots_text: str = "") -> list[str]:
    """확인할 사이트맵 주소 (robots.txt 에 적힌 것 우선)."""
    parts = urlsplit(entry)
    origin = f"{parts.scheme}://{parts.netloc}"
    listed = [urljoin(origin + "/", m.group(1)) for m in _SITEMAP_LINE_RE.finditer(robots_text or "")]
    if listed:
        return list(dict.fromkeys(listed))
    out = [origin + "/sitemap.xml"]
    folder = parts.path.rsplit("/", 1)[0] if "/" in parts.path else ""
    if folder and folder != "/":
        out.append(origin + folder.rstrip("/") + "/sitemap.xml")
    return out


def sitemap_urls(entry: str, fetcher: Any, limit: int = 2000, max_files: int = 10, timeout: float = 8.0) -> list[str]:
    """사이트맵에 적힌 페이지 주소 (중복 제거, 최대 limit 개)."""
    parts = urlsplit(entry)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return []
    robots = ""
    try:
        res = fetcher.get(f"{parts.scheme}://{parts.netloc}/robots.txt", timeout=timeout, max_bytes=500_000)
        if res.ok and "html" not in (res.content_type or ""):
            robots = res.text or ""
    except Exception:  # noqa: BLE001 - 사이트맵은 보조 수단이라 실패해도 점검은 계속
        log.debug("robots.txt 읽기 실패: %s", entry, exc_info=True)
    queue = candidates(entry, robots)
    seen_maps: set[str] = set()
    urls: list[str] = []
    seen: set[str] = set()
    while queue and len(seen_maps) < max_files and len(urls) < limit:
        sm = queue.pop(0)
        if sm in seen_maps:
            continue
        seen_maps.add(sm)
        try:
            res = fetcher.get(sm, timeout=timeout, max_bytes=20_000_000)
        except Exception:  # noqa: BLE001
            continue
        if not res.ok:
            continue
        text = _body(res)
        if "<urlset" not in text and "<sitemapindex" not in text:
            continue
        index = "<sitemapindex" in text[:5000]
        for m in _LOC_RE.finditer(text):
            loc = html.unescape(m.group(1)).strip()
            if not loc:
                continue
            loc = urljoin(sm, loc)
            if index:
                queue.append(loc)
            elif loc not in seen:
                seen.add(loc)
                urls.append(loc)
                if len(urls) >= limit:
                    break
    if urls:
        log.info("사이트맵에서 주소 %d개 (%s)", len(urls), ", ".join(sorted(seen_maps))[:200])
    return urls
