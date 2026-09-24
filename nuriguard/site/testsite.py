"""점검 도구 검증용 로컬 테스트 사이트 (프로그램에 포함).

실행:  nuriguard testsite --port 8765   (또는 python -m nuriguard.site.testsite)
주소:  http://127.0.0.1:8765/
정답:  nuriguard/resources/test_site/answers.json (모집요강 예시 문구 21건 + 추가 사례 11건, 4종 32건)

라우팅
- /board/list?page=N  → www/board/list_N.html (page 생략 시 1)
- /board/view?id=N    → www/board/view_N.html
- /api/NAME?id=N&page=P → www/api/NAME_N_P.json (없는 값은 생략: comments_1180.json, news_2.json)
- /board/gallery, /board/news → www/board/*.html ('더보기'·AJAX 페이지 번호로만 찾을 수 있는 글 검증용)
- /board/delete…      → 403 (도구가 삭제 링크를 따라가지 않는지 확인용, 방문 기록을 남김)
- 그 밖의 경로          → www/ 아래 정적 파일
"""

from __future__ import annotations

import argparse
import http.server
import mimetypes
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import app_paths

SITE_DIR = app_paths.resources_dir() / "test_site"
WWW = SITE_DIR / "www"
ANSWERS = SITE_DIR / "answers.json"


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "NuriGuardTestSite/1.0"
    hits: list[str] = []
    forbidden_hits: list[str] = []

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

    def _file(self, path: Path) -> None:
        if not path.is_file():
            self._send(404, "<h1>404</h1>".encode(), "text/html; charset=utf-8")
            return
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, path.read_bytes(), ctype)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        q = parse_qs(parts.query)
        path = parts.path
        Handler.hits.append(self.path)
        if path == "/go":
            # 다른 호스트 이름으로 이동하는 진입 주소 (localhost → 127.0.0.1) 검증용
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if "delete" in path:
            Handler.forbidden_hits.append(self.path)
            self._send(403, "<h1>forbidden</h1>".encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") == "/board/list":
            page = (q.get("page") or ["1"])[0]
            return self._file(WWW / "board" / f"list_{page}.html")
        if path.rstrip("/") == "/board/view":
            pid = (q.get("id") or [""])[0]
            return self._file(WWW / "board" / f"view_{pid}.html")
        if path.startswith("/api/"):
            # /api/comments?id=1180 → comments_1180.json, /api/comments?id=1250&page=2 → comments_1250_2.json
            name = "_".join([path[5:].strip("/")] + [q[k][0] for k in ("id", "page") if q.get(k)])
            return self._file(WWW / "api" / f"{name}.json")
        rel = path.lstrip("/") or "index.html"
        if "." not in rel.rsplit("/", 1)[-1] and (WWW / f"{rel.rstrip('/')}.html").is_file():
            rel = f"{rel.rstrip('/')}.html"  # /board/gallery → board/gallery.html
        www = WWW.resolve()
        target = (www / rel).resolve()
        if www not in target.parents and target != www:
            self._send(403, b"forbidden", "text/plain")
            return
        if target.is_dir():
            target = target / "index.html"
        self._file(target)


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def start(port: int = 0, host: str = "127.0.0.1") -> tuple[_Server, str]:
    """백그라운드 스레드로 서버 시작 → (서버, 기본 주소)."""
    Handler.hits = []
    Handler.forbidden_hits = []
    srv = _Server((host, port), Handler)
    t = threading.Thread(target=srv.serve_forever, name="test-site", daemon=True)
    t.start()
    return srv, f"http://{host}:{srv.server_address[1]}"


def answers_for(base: str) -> list[dict]:
    """answers.json 의 {BASE} 를 실제 주소로 바꾼 정답 목록."""
    import json

    data = json.loads(ANSWERS.read_text(encoding="utf-8"))
    out = []
    for item in data["items"]:
        url = item["url"]
        out.append({
            "url": base + url if url.startswith("/") else url,
            "location": item["location"].replace("{BASE}", base),
            "technique": item["technique"],
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="NuriGuard 테스트 사이트")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv, base = start(args.port, args.host)
    print(f"테스트 사이트: {base}/  (Ctrl+C 로 종료)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
