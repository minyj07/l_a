"""벤치마크 사이트 서버: 모든 사이트를 /s/<사이트 ID>/ 아래에서 제공하고 사이트별 응답 지연을 흉내 냅니다."""

from __future__ import annotations

import http.server
import random
import re
import threading
import time
from urllib.parse import urlsplit

from .builder import Site, esc

_SITE_RE = re.compile(r"^/s/([a-z0-9_-]+)(/.*)?$")


class BenchHandler(http.server.BaseHTTPRequestHandler):
    server_version = "NuriGuardBench/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # 조용히
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        """폼을 POST 로 보낸 요청: 폼 값을 쿼리에 합쳐 GET 과 같은 페이지를 돌려줌 (전자정부 게시판처럼 둘 다 받음)."""
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode("utf-8", errors="replace") if n > 0 else ""
        if body and "x-www-form-urlencoded" in (self.headers.get("Content-Type") or ""):
            self.path += ("&" if "?" in self.path else "?") + body
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        srv: BenchServer = self.server  # type: ignore[assignment]
        parts = urlsplit(self.path)
        srv.hits += 1
        if parts.path in ("", "/"):
            items = "".join(f'<li><a href="{s.prefix}/">{esc(s.name)}</a> - {esc(s.description)} (정답 {len(s.answers)}건)</li>'
                            for s in srv.sites.values())
            body = f'<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8"><title>NuriGuard 벤치마크 사이트</title></head><body><ul>{items}</ul></body></html>'
            return self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
        m = _SITE_RE.match(parts.path)
        site = srv.sites.get(m.group(1)) if m else None
        if site is None:
            return self._send(404, b"<h1>404</h1>", "text/html; charset=utf-8")
        if "delete" in parts.path.lower():
            srv.forbidden.append(self.path)
            return self._send(403, b"<h1>forbidden</h1>", "text/html; charset=utf-8")
        # 자바 서버처럼 경로의 세션 ID(;jsessionid=…)는 페이지를 찾을 때 무시
        path = re.sub(r";jsessionid=[^/?#]*", "", m.group(2) or "/", flags=re.I)
        rest = path + ("?" + parts.query if parts.query else "")
        page = site.lookup(rest)
        if page is None:
            return self._send(404, "<h1>404</h1>".encode(), "text/html; charset=utf-8")
        delay = page.delay if page.delay is not None else site.latency
        if srv.latency and delay and delay[1] > 0:
            time.sleep(random.uniform(delay[0], delay[1]) / 1000.0)
        self._send(200, page.body.encode("utf-8"), page.ctype)


class BenchServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], sites: dict[str, Site], latency: bool = True) -> None:
        super().__init__(addr, BenchHandler)
        self.sites = sites
        self.latency = latency
        self.hits = 0
        self.forbidden: list[str] = []

    @property
    def base(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


def start(sites: dict[str, Site], port: int = 0, host: str = "127.0.0.1", latency: bool = True) -> BenchServer:
    srv = BenchServer((host, port), sites, latency)
    threading.Thread(target=srv.serve_forever, name="bench-site", daemon=True).start()
    return srv
