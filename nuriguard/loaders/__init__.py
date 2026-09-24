"""입력 해석과 대상 로드.

지원 입력
---------
- URL (``http(s)://``, ``www.`` 로 시작하는 주소)
- HTML 파일 (``.html``, ``.htm``, ``.xhtml``), 단일 파일 웹페이지 (``.mht``, ``.mhtml``)
- 이미지 파일 (``.png``, ``.jpg``, ``.jpeg``, ``.gif``, ``.bmp``, ``.webp``)
- 텍스트 파일 (``.txt``) - 줄 대부분이 URL 이면 URL 목록으로 처리
- CSV 파일 - ``url``/``주소`` 열 또는 첫 열의 URL 목록
- 폴더 - 하위의 위 파일들을 모두 대상에 추가
"""

from __future__ import annotations

import csv
import email
import email.policy
import io
import logging
import re
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

from ..core.domains import host_of
from ..core.models import ImageInfo, PageContent, SegmentSource, Target, TargetKind
from .fetch import decode_bytes
from .html_parser import parse_html

log = logging.getLogger("nuriguard.loaders")

HTML_EXT = {".html", ".htm", ".xhtml", ".shtml", ".php", ".asp", ".aspx", ".jsp"}
MHTML_EXT = {".mht", ".mhtml"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
TEXT_EXT = {".txt", ".text", ".md"}
URL_RE = re.compile(r"^(https?://|www\.)\S+$", re.IGNORECASE)
DOMAIN_LIKE_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*(\.[a-z0-9\-]+)+(/\S*)?$", re.IGNORECASE)


def _normalize_url(s: str) -> str:
    s = s.strip()
    if s.lower().startswith("www."):
        return "http://" + s
    return s


def looks_like_url(s: str) -> bool:
    s = s.strip()
    return bool(URL_RE.match(s)) or (bool(DOMAIN_LIKE_RE.match(s)) and "." in s and not Path(s).exists())


def _read_url_list(path: Path) -> list[str] | None:
    """텍스트/CSV 파일이 URL 목록이면 URL 들을, 아니면 None."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    text, _ = decode_bytes(raw)
    if path.suffix.lower() == ".csv":
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return []
        header = [h.strip().lower() for h in rows[0]]
        col = None
        for name in ("url", "urls", "주소", "링크", "link", "target", "path"):
            if name in header:
                col = header.index(name)
                break
        body = rows[1:] if col is not None else rows
        col = col or 0
        urls = [r[col].strip() for r in body if len(r) > col and r[col].strip()]
        urls = [u for u in urls if looks_like_url(u)]
        return [_normalize_url(u) for u in urls]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return None
    urls = [ln for ln in lines if looks_like_url(ln)]
    if len(urls) >= max(1, int(len(lines) * 0.6)):
        return [_normalize_url(u) for u in urls]
    return None


def expand_inputs(items: Iterable[str], recursive: bool = True) -> list[Target]:
    """사용자 입력(URL/경로/텍스트 줄)을 탐지 대상 목록으로 변환."""
    targets: list[Target] = []
    seen: set[str] = set()

    def add(t: Target) -> None:
        key = f"{t.kind.value}:{t.location}" if t.kind != TargetKind.RAW_TEXT else f"raw:{t.raw_text}"
        if key not in seen:
            seen.add(key)
            targets.append(t)

    for raw in items:
        item = (raw or "").strip().strip('"')
        if not item:
            continue
        p = Path(item)
        if p.exists():
            if p.is_dir():
                pattern = "**/*" if recursive else "*"
                for f in sorted(p.glob(pattern)):
                    if f.is_file() and not f.name.startswith("."):
                        t = _file_target(f, allow_lists=False)
                        if t:
                            add(t)
                continue
            if p.suffix.lower() in TEXT_EXT | {".csv"}:
                urls = _read_url_list(p)
                if urls is not None:
                    for u in urls:
                        add(Target(TargetKind.URL, u))
                    continue
            t = _file_target(p, allow_lists=True)
            if t:
                add(t)
            continue
        if looks_like_url(item):
            add(Target(TargetKind.URL, _normalize_url(item)))
            continue
        add(Target(TargetKind.RAW_TEXT, "", raw_text=item))
    return targets


def _file_target(f: Path, allow_lists: bool) -> Target | None:
    ext = f.suffix.lower()
    if ext in HTML_EXT or ext in MHTML_EXT:
        return Target(TargetKind.HTML_FILE, str(f))
    if ext in IMAGE_EXT:
        return Target(TargetKind.IMAGE_FILE, str(f))
    if ext in TEXT_EXT:
        return Target(TargetKind.TEXT_FILE, str(f))
    return None


# ---------------------------------------------------------------------------
# 로드
# ---------------------------------------------------------------------------
def load_target(target: Target, config: Any, services: Any) -> PageContent:
    kind = target.kind
    if kind == TargetKind.URL:
        return _load_url(target, config, services)
    if kind == TargetKind.HTML_FILE:
        return _load_html_file(target, config, services)
    if kind == TargetKind.IMAGE_FILE:
        return _load_image_file(target)
    if kind == TargetKind.TEXT_FILE:
        page = PageContent(target=target, url=target.location)
        try:
            text, _ = decode_bytes(Path(target.location).read_bytes())
            page.add_segment(text[:500000], SegmentSource.PLAIN, locator=target.location)
        except OSError as exc:
            page.load_error = f"파일을 읽을 수 없습니다: {exc}"
        return page
    page = PageContent(target=target, url=target.location or "(입력 텍스트)")
    page.add_segment(target.raw_text or "", SegmentSource.PLAIN, locator="input")
    return page


def _load_url(target: Target, config: Any, services: Any) -> PageContent:
    fetcher = services.fetcher
    res = fetcher.get(target.location)
    page = PageContent(target=target, url=res.final_url or target.location, status=res.status,
                       headers=res.headers, redirect_chain=res.redirect_chain, insecure_ssl=res.insecure)
    page.host = host_of(page.url)
    if res.error:
        page.load_error = res.error
        return page
    ctype = res.content_type
    if ctype.startswith("image/"):
        page.images.append(ImageInfo(src=page.url, data=res.content, priority=100.0))
        return page
    if res.status and res.status >= 400:
        page.extra["http_error"] = res.status
    if ctype and not any(t in ctype for t in ("html", "xml", "text", "javascript", "json")):
        page.load_error = f"지원하지 않는 형식: {ctype}"
        return page
    if "html" in ctype or "xml" in ctype or not ctype or "<html" in res.text[:2000].lower():
        page = parse_html(res.text, page.url, target, config, css_fetcher=fetcher, page=page)
    else:
        page.add_segment(res.text[:500000], SegmentSource.PLAIN, locator=page.url)
    if config.get("network.cloaking_check", False):
        try:
            _cloaking_probe(page, target, config, fetcher)
        except Exception as exc:  # 부가 기능 실패는 무시
            log.debug("클로킹 확인 실패 %s: %s", target.location, exc)
    return page


def _cloaking_probe(page: PageContent, target: Target, config: Any, fetcher: Any) -> None:
    """검색봇/검색유입으로 위장해 다시 요청하고, 일반 요청과 다른 내용을 CLOAKED 로 추가."""
    headers = {
        "User-Agent": config.get("network.cloaking_user_agent", "Googlebot/2.1"),
        "Referer": config.get("network.cloaking_referer", "https://www.google.com/"),
    }
    res = fetcher.get(target.location, headers=headers)
    if res.error or not res.text:
        return
    bot = parse_html(res.text, res.final_url or page.url, target, config)
    normal_text = set(re.split(r"\s+", page.text()))
    bot_only_words = [w for w in re.split(r"\s+", bot.text()) if w and w not in normal_text]
    normal_links = {l.href for l in page.links}
    bot_only_links = [l for l in bot.links if l.href not in normal_links]
    redirected = (res.final_url or "") and host_of(res.final_url) != host_of(page.url)
    page.extra["cloaking"] = {
        "bot_only_words": len(bot_only_words),
        "bot_only_links": len(bot_only_links),
        "bot_final_url": res.final_url,
        "redirected_elsewhere": bool(redirected),
    }
    if len(bot_only_words) >= 5:
        page.add_segment(" ".join(bot_only_words)[:20000], SegmentSource.CLOAKED, locator="bot-view",
                         technique="cloaking")
    for l in bot_only_links[:200]:
        l.hidden = True
        l.technique = "cloaking"
        page.links.append(l)
    if redirected:
        page.extra["cloaking_redirect"] = res.final_url


def _load_html_file(target: Target, config: Any, services: Any) -> PageContent:
    path = Path(target.location)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        page = PageContent(target=target, url=str(path))
        page.load_error = f"파일을 읽을 수 없습니다: {exc}"
        return page
    base_uri = path.resolve().as_uri()
    if path.suffix.lower() in MHTML_EXT:
        html, resources, location = _parse_mhtml(raw)
        page = PageContent(target=target, url=str(path))
        if location:
            page.host = host_of(location)
        page = parse_html(html, location or base_uri, target, config, page=page)
        for img in page.images:
            data = resources.get(img.src)
            if data is not None:
                img.data = data
        return page
    text, _ = decode_bytes(raw)
    page = PageContent(target=target, url=str(path))
    return parse_html(text, base_uri, target, config, page=page)


def _parse_mhtml(raw: bytes) -> tuple[str, dict[str, bytes], str]:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    html, location = "", ""
    resources: dict[str, bytes] = {}
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        loc = str(part.get("Content-Location") or "")
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:
            continue
        if ctype == "text/html" and not html:
            charset = part.get_content_charset()
            try:
                html = payload.decode(charset or "utf-8", errors="replace") if charset else decode_bytes(payload)[0]
            except LookupError:
                html = decode_bytes(payload)[0]
            location = loc
        elif ctype.startswith("image/") and loc:
            resources[loc] = payload
    return html, resources, location


def _load_image_file(target: Target) -> PageContent:
    path = Path(target.location)
    page = PageContent(target=target, url=str(path))
    try:
        data = path.read_bytes()
    except OSError as exc:
        page.load_error = f"파일을 읽을 수 없습니다: {exc}"
        return page
    page.images.append(ImageInfo(src=path.resolve().as_uri(), data=data, priority=100.0, alt=path.name))
    return page


def is_http_url(url: str) -> bool:
    return urlsplit(url).scheme in ("http", "https")
