"""HTTP 가져오기: 인코딩 판별(EUC-KR/CP949 포함), 인증서 오류 대응, 호스트별 요청 간격."""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import requests

log = logging.getLogger("nuriguard.fetch")

_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_\-]+)""", re.IGNORECASE)
_ENCODING_ALIASES = {
    "euc-kr": "cp949",
    "euckr": "cp949",
    "ks_c_5601-1987": "cp949",
    "ks_c_5601": "cp949",
    "x-windows-949": "cp949",
    "windows-949": "cp949",
    "ms949": "cp949",
    "uhc": "cp949",
    "iso-8859-1": "cp1252",  # 서버 기본값인 경우가 많아 실제 판별로 넘김
}


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    content: bytes = b""
    text: str = ""
    encoding: str = ""
    error: str | None = None
    insecure: bool = False
    redirect_chain: list[str] = field(default_factory=list)
    elapsed: float = 0.0
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and self.status < 400

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()


def detect_encoding(content: bytes, header_ct: str = "") -> str:
    """HTTP 헤더 → BOM → meta charset → UTF-8 시도 → CP949 순서로 판별."""
    m = re.search(r"charset=([A-Za-z0-9_\-]+)", header_ct or "", re.IGNORECASE)
    declared = m.group(1).lower() if m else ""
    if content.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    head = content[:8192]
    mm = _META_CHARSET_RE.search(head)
    meta = mm.group(1).decode("ascii", "ignore").lower() if mm else ""
    for cand in (declared, meta):
        if not cand:
            continue
        cand = _ENCODING_ALIASES.get(cand, cand)
        if cand == "cp1252":
            continue
        try:
            content[:65536].decode(cand)
            return cand
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        content.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        content[:65536].decode("cp949")
        return "cp949"
    except UnicodeDecodeError:
        return "utf-8"


def decode_bytes(content: bytes, header_ct: str = "") -> tuple[str, str]:
    enc = detect_encoding(content, header_ct)
    return content.decode(enc, errors="replace"), enc


class Fetcher:
    """스레드마다 별도 requests.Session 을 사용하는 HTTP 클라이언트."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self._local = threading.local()
        self._host_lock = threading.Lock()
        self._host_next: dict[str, float] = {}

    # 설정값 --------------------------------------------------------------
    def _cfg(self, key: str, default: Any) -> Any:
        return self.config.get(f"network.{key}", default) if self.config is not None else default

    def _session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=0)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
            proxy = self._cfg("proxy", "")
            if proxy:
                sess.proxies.update({"http": proxy, "https": proxy})
            self._local.session = sess
        return sess

    def _polite_wait(self, host: str) -> None:
        delay = float(self._cfg("per_host_delay_sec", 0.2) or 0)
        if delay <= 0 or not host:
            return
        with self._host_lock:
            now = time.monotonic()
            nxt = self._host_next.get(host, now)
            wait = max(0.0, nxt - now)
            self._host_next[host] = max(now, nxt) + delay
        if wait > 0:
            time.sleep(min(wait, 5.0))

    # 요청 -----------------------------------------------------------------
    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        max_bytes: int | None = None,
        timeout: float | None = None,
        decode: bool = True,
    ) -> FetchResult:
        from urllib.parse import urlsplit

        result = FetchResult(url=url)
        timeout = float(timeout or self._cfg("timeout_sec", 10))
        max_bytes = int(max_bytes or self._cfg("max_bytes", 5_000_000))
        hdrs = {
            "User-Agent": self._cfg("user_agent", "Mozilla/5.0"),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.6,en;q=0.4",
        }
        if headers:
            hdrs.update(headers)
        verify = bool(self._cfg("verify_ssl", True))
        retries = int(self._cfg("retries", 1))
        host = (urlsplit(url).hostname or "").lower()
        start = time.monotonic()
        attempt = 0
        while True:
            attempt += 1
            self._polite_wait(host)
            try:
                resp = self._session().get(
                    url, headers=hdrs, timeout=(min(timeout, 6.0), timeout), stream=True,
                    verify=verify, allow_redirects=True,
                )
                try:
                    chunks = []
                    size = 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        chunks.append(chunk)
                        size += len(chunk)
                        if size >= max_bytes:
                            result.truncated = True
                            break
                        if time.monotonic() - start > timeout * 2:
                            result.truncated = True
                            break
                    content = b"".join(chunks)[:max_bytes]
                finally:
                    resp.close()
                result.status = resp.status_code
                result.headers = {k.lower(): v for k, v in resp.headers.items()}
                result.final_url = resp.url
                result.redirect_chain = [r.url for r in resp.history]
                result.content = content
                result.insecure = not verify
                if decode:
                    result.text, result.encoding = decode_bytes(content, result.headers.get("content-type", ""))
                result.error = None
                break
            except requests.exceptions.SSLError as exc:
                if verify and bool(self._cfg("insecure_ssl_fallback", True)):
                    log.info("인증서 오류로 검증 없이 재시도: %s", url)
                    verify = False
                    _silence_insecure_warning()
                    continue
                result.error = f"SSL 오류: {exc}"
                break
            except requests.exceptions.RequestException as exc:
                result.error = f"{type(exc).__name__}: {exc}"
                if attempt <= retries and not isinstance(exc, requests.exceptions.InvalidURL):
                    time.sleep(0.5)
                    continue
                break
        result.elapsed = time.monotonic() - start
        if result.error:
            log.debug("가져오기 실패 %s: %s", url, result.error)
        return result

    def close(self) -> None:
        sess = getattr(self._local, "session", None)
        if sess is not None:
            sess.close()


_WARN_SILENCED = False


def _silence_insecure_warning() -> None:
    global _WARN_SILENCED
    if _WARN_SILENCED:
        return
    try:
        import urllib3

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:  # pragma: no cover
        pass
    _WARN_SILENCED = True
