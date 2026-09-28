"""테스트용 가짜 보안 확인(Cloudflare 식) 서버.

실제 Cloudflare 에 접속하지 않고 확인 화면 신호(403 + ``cf-mitigated: challenge`` + 'Just a moment...')만 흉내 냅니다.
- auto  : 브라우저가 스스로 확인을 마침 (스크립트가 쿠키를 넣고 다시 불러옴)
- human : 사용자가 확인을 마쳐야 넘어감 → 테스트가 '사용자' 역할로 ``Handler.human_ok = True``
- never : 끝내 넘어가지 않음
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AD = "ｍｅｇａ－ＢＥＴ 첫충 30％ 지급"  # 모집요강 예시 문구

CHALLENGE_PAGE = """<!doctype html><html lang="en"><head><title>Just a moment...</title>
<script>window._cf_chl_opt = {cType: 'managed'};</script></head>
<body><div id="challenge-stage">Verifying you are human. This may take a few seconds.</div>
<script>
function pass() { document.cookie = 'ng_ok=1; path=/'; location.reload(); }
if ('%(mode)s' === 'auto') setTimeout(pass, 400);
if ('%(mode)s' === 'human') setInterval(() => fetch('/__human').then(r => r.text()).then(t => { if (t === 'ok') pass(); }), 200);
</script></body></html>"""

PAGES = {
    "/": "<h1>기관 누리집</h1><a href='/a'>공지</a> <a href='/b'>안내</a>",
    "/a": f"<h1>공지</h1><p>공지 내용입니다.</p><div class='ad' style='display:none'>{AD}</div>",
    "/b": "<h1>안내</h1><p>민원 안내입니다.</p>",
}


class Handler(BaseHTTPRequestHandler):
    mode = "auto"
    human_ok = False
    challenged: list[str] = []

    def log_message(self, *a) -> None:  # noqa: D401
        pass

    def _send(self, status: int, body: str, headers: dict[str, str] | None = None) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/__human":
            self._send(200, "ok" if type(self).human_ok else "wait")
            return
        if path not in PAGES:
            self._send(404, "not found")
            return
        if "ng_ok=1" not in (self.headers.get("Cookie") or ""):
            type(self).challenged.append(path)
            self._send(403, CHALLENGE_PAGE % {"mode": type(self).mode},
                       {"cf-mitigated": "challenge", "Server": "cloudflare", "Cache-Control": "no-store"})
            return
        self._send(200, f"<!doctype html><html lang='ko'><head><title>누리집 {path}</title></head><body>{PAGES[path]}</body></html>")


def start() -> tuple[ThreadingHTTPServer, str]:
    Handler.mode, Handler.human_ok, Handler.challenged = "auto", False, []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
