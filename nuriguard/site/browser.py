"""브라우저 엔진 (Playwright + Windows 기본 Edge / Chrome / 내장 Chromium).

실제 브라우저로 페이지를 열어 자바스크립트로 불러오는 댓글, 외부 CSS, 상속된 스타일까지
반영한 '계산된 스타일'로 은닉 여부를 판정합니다. Windows 11 에는 Edge 가 기본 설치되어 있으므로
추가 설치 없이 동작합니다. 브라우저를 찾지 못하면 정적 분석 엔진으로 자동 전환됩니다.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from .. import app_paths
from .model import FrameSnapshot, PageSnapshot, element_from_js
from .urls import strip_fragment

log = logging.getLogger("nuriguard.site.browser")

_EXTRACT_JS: str | None = None

IFRAME_INFO_JS = """(e) => {
  const s = e.getAttribute('src');
  let abs = '';
  if (s !== null && s !== '') { try { abs = new URL(s, e.ownerDocument.baseURI).href; } catch (x) { abs = s; } }
  const g = window.__ngx;
  let sel = '', idx = -1;
  if (g) { idx = g.elems.indexOf(e); sel = g.selectorFor(e); }
  // 같은 주소의 iframe 이 여러 개면 src 만으로는 특정할 수 없음
  let dup = 0;
  for (const f of e.ownerDocument.querySelectorAll('iframe, frame')) {
    const fs = f.getAttribute('src');
    if (fs === null) continue;
    try { if (new URL(fs, e.ownerDocument.baseURI).href === abs) dup++; } catch (x) { if (fs === s) dup++; }
  }
  return { tag: e.localName, src: s, abs: abs, srcdoc: e.hasAttribute('srcdoc'), sel: sel, idx: idx, dup: dup };
}"""

SELECTORS_JS = """(ids) => {
  const g = window.__ngx;
  if (!g) return {};
  const out = {};
  for (const i of ids) { const el = g.elems[i]; if (el) out[i] = g.selectorFor(el); }
  return out;
}"""

STABLE_JS = """() => document.getElementsByTagName('*').length + ':' + (document.body ? document.body.innerText.length : 0)"""

# 화면 아래쪽에 있어 지연 로딩(loading=lazy)되는 iframe·이미지를 바로 불러오게 함
EAGER_JS = """() => {
  let n = 0;
  for (const e of document.querySelectorAll('iframe[loading], img[loading]')) {
    if ((e.getAttribute('loading') || '').toLowerCase() === 'lazy') { e.loading = 'eager'; n++; }
  }
  return n;
}"""

# 스크립트로만 이동하는 링크(javascript:fn_view('1024'), onclick) 찾기 - 누르면 안 되는 것은 제외
_CLICK_BAD = (r"(삭제|탈퇴|로그아웃|log ?out|delete|remove|\bdel\(|추천|신고|좋아요|투표|구매|결제|전송|저장|등록|수정|쓰기|"
              r"write|submit|print|인쇄|닫기|close|share|공유|스크랩|facebook|twitter|kakao|카카오|네이버|blog|블로그|band|밴드|"
              r"download|다운로드|첨부|copy|복사|scrap|history\.(back|go)|window\.close|self\.close|확대|축소|zoom|login|로그인|"
              r"join|회원가입|agree|동의|reset|초기화|mailto|tel:)")

DISCOVER_JS = r"""(opts) => {
  const bad = new RegExp(opts.bad, 'i');
  const skip = new Set(opts.skip || []);
  const out = [];
  window.__ngClick = [];
  const cands = document.querySelectorAll('a[href^="javascript:" i], a[href="#"], a[href=""], a:not([href])[onclick], [onclick]');
  for (const el of cands) {
    if (out.length >= opts.max) break;
    const code = ((el.getAttribute('onclick') || '') + ' ' + (el.getAttribute('href') || '')).replace(/\s+/g, ' ').trim();
    if (!code || code === '#' || skip.has(code)) continue;
    const text = (el.textContent || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    if (bad.test(text) || bad.test(code)) continue;
    if (!/[A-Za-z_$][\w$.]*\s*\(|location|href/.test(code)) continue;
    skip.add(code);
    window.__ngClick.push(el);
    out.push({ k: window.__ngClick.length - 1, code: code.slice(0, 300), text: text });
  }
  return out;
}"""

CLICK_JS = r"""(k) => {
  const el = (window.__ngClick || [])[k];
  if (!el) return false;
  if (!window.__ngOpenPatched) {
    window.__ngOpened = [];
    window.open = function (u) { try { window.__ngOpened.push(String(u || '')); } catch (e) {} return null; };
    window.__ngOpenPatched = true;
  }
  try { el.click(); } catch (e) { return false; }
  return true;
}"""

BLOCKED_URL_PATTERNS = ["*.woff", "*.woff2", "*.ttf", "*.otf", "*.eot", "*.mp4", "*.webm", "*.mp3", "*.m4a",
                        "*.avi", "*.mov", "*.wmv", "*.flv", "*.ogg", "*.wav"]


class BrowserUnavailable(RuntimeError):
    pass


def extract_js() -> str:
    global _EXTRACT_JS
    if _EXTRACT_JS is None:
        _EXTRACT_JS = (app_paths.resources_dir() / "js" / "extract.js").read_text(encoding="utf-8")
        # 파일 앞 주석 제거 (evaluate 는 함수 식만 받음)
        idx = _EXTRACT_JS.find("(opts) =>")
        _EXTRACT_JS = _EXTRACT_JS[idx:]
    return _EXTRACT_JS


def playwright_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("playwright") is not None
    except Exception:
        return False


def _windows_browser_paths() -> list[tuple[str, str]]:
    out = []
    pf = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files"),
          os.environ.get("LOCALAPPDATA", "")]
    for base in pf:
        if not base:
            continue
        out.append(("Microsoft Edge", os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")))
        out.append(("Google Chrome", os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")))
    return out


def find_browser_candidates(config: Any) -> list[dict[str, str]]:
    """시도할 브라우저 목록 (순서대로)."""
    cands: list[dict[str, str]] = []
    configured = str(config.get("audit.browser_path", "") or os.environ.get("NURIGUARD_BROWSER", "") or "").strip()
    if configured:
        cands.append({"label": f"지정 브라우저 ({configured})", "executable": configured})
    channel = str(config.get("audit.browser_channel", "auto") or "auto")
    if channel not in ("auto", ""):
        cands.append({"label": channel, "channel": channel})
    # 내장(동봉) Chromium: 설치 폴더의 browser/
    for sub in ("browser", "chromium"):
        base = app_paths.app_dir() / sub
        if base.is_dir():
            for name in ("chrome-headless-shell.exe", "chrome.exe", "headless_shell.exe", "chrome-headless-shell", "chrome", "headless_shell"):
                for p in base.rglob(name):
                    if p.is_file():
                        cands.append({"label": f"내장 Chromium ({p.name})", "executable": str(p)})
                        break
    if sys.platform.startswith("win"):
        cands.append({"label": "Microsoft Edge", "channel": "msedge"})
        cands.append({"label": "Google Chrome", "channel": "chrome"})
        for label, path in _windows_browser_paths():
            if os.path.isfile(path):
                cands.append({"label": label, "executable": path})
    else:
        cands.append({"label": "Playwright Chromium", "channel": ""})
        for path in ("/opt/pw-browsers/chromium", shutil.which("chromium") or "", shutil.which("chromium-browser") or "",
                     shutil.which("google-chrome") or "", shutil.which("microsoft-edge") or ""):
            if path and os.path.exists(path):
                cands.append({"label": f"Chromium ({path})", "executable": path})
        if sys.platform == "darwin":
            for path in ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                         "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
                if os.path.exists(path):
                    cands.append({"label": path.split("/")[2], "executable": path})
    # 중복 제거
    seen = set()
    uniq = []
    for c in cands:
        key = (c.get("channel"), c.get("executable"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(c)
    return uniq


class NetTracker:
    """탭 1개의 진행 중인 요청 수 (문서·스크립트·XHR 만, 이미지·글꼴·장시간 연결 제외)."""

    IGNORE = {"image", "media", "font", "websocket", "eventsource", "ping", "manifest", "texttrack", "beacon"}
    LONG_POLL_SEC = 2.5

    def __init__(self, page: Any) -> None:
        self.pending: dict[Any, float] = {}
        self.last = time.monotonic()
        page.on("request", self._start)
        page.on("requestfinished", self._end)
        page.on("requestfailed", self._end)

    def _start(self, req: Any) -> None:
        try:
            if req.resource_type in self.IGNORE:
                return
        except Exception:
            return
        self.pending[req] = time.monotonic()
        self.last = time.monotonic()

    def _end(self, req: Any) -> None:
        if self.pending.pop(req, None) is not None:
            self.last = time.monotonic()

    def busy(self) -> bool:
        now = time.monotonic()
        # 오래 열린 연결(롱 폴링 등)은 기다리지 않음
        return any(now - t < self.LONG_POLL_SEC for t in self.pending.values())

    def quiet_for(self) -> float:
        return time.monotonic() - self.last


class BrowserSession:
    """브라우저 1개 + 컨텍스트 1개 (탭 여러 개를 동시에 사용)."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self._pw_cm: Any = None
        self.pw: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.label = ""
        self.version = ""
        self._our_pages: set[Any] = set()

    async def start(self) -> None:
        if not playwright_available():
            raise BrowserUnavailable("playwright 모듈이 없습니다")
        from playwright.async_api import async_playwright

        self._pw_cm = async_playwright()
        self.pw = await self._pw_cm.__aenter__()
        errors = []
        headless = bool(self.config.get("audit.headless", True))
        args = ["--disable-extensions", "--disable-background-networking", "--no-first-run",
                "--disable-sync", "--disable-default-apps", "--mute-audio", "--disable-features=Translate,msEdgeSidebar"]
        for cand in find_browser_candidates(self.config):
            kwargs: dict[str, Any] = {"headless": headless, "args": args, "timeout": 30000}
            if cand.get("executable"):
                kwargs["executable_path"] = cand["executable"]
            elif cand.get("channel"):
                kwargs["channel"] = cand["channel"]
            try:
                self.browser = await self.pw.chromium.launch(**kwargs)
                self.label = cand["label"]
                self.version = self.browser.version
                break
            except Exception as exc:  # 다음 후보 시도
                msg = str(exc).splitlines()[0][:200]
                errors.append(f"{cand['label']}: {msg}")
                log.info("브라우저 실행 실패 %s: %s", cand["label"], msg)
        if self.browser is None:
            await self.close()
            raise BrowserUnavailable("사용 가능한 브라우저를 찾지 못했습니다: " + " | ".join(errors[-4:]))
        vw, vh = self.config.get("audit.viewport", [1920, 1080])
        # 'HeadlessChrome' 이 들어간 기본 값 대신 일반 데스크톱 브라우저 값 (사용자에게 보이는 화면과 같게)
        ua = str(self.config.get("audit.user_agent", "") or "") or str(self.config.get("network.user_agent", "") or "") or None
        self.context = await self.browser.new_context(
            viewport={"width": int(vw), "height": int(vh)},
            ignore_https_errors=True,
            java_script_enabled=True,
            accept_downloads=False,
            user_agent=ua,
            locale="ko-KR",
            timezone_id="Asia/Seoul",
        )
        self.context.set_default_timeout(15000)
        log.info("브라우저: %s %s", self.label, self.version)

    @staticmethod
    async def _close_quiet(page: Any) -> None:
        try:
            await asyncio.sleep(0)
            await page.close()
        except Exception:
            pass

    async def new_page(self) -> Any:
        page = await self.context.new_page()
        self._our_pages.add(page)
        page._ng_net = NetTracker(page)  # type: ignore[attr-defined]
        page._ng_crashed = False  # type: ignore[attr-defined]

        def _crashed(_p: Any = None, pg: Any = page) -> None:
            pg._ng_crashed = True

        page.on("crash", _crashed)
        page.on("dialog", lambda d: asyncio.ensure_future(self._dismiss(d)))
        # 페이지가 연 새 창(팝업)은 바로 닫음
        page.on("popup", lambda p: asyncio.ensure_future(self._close_quiet(p)))
        try:
            cdp = await self.context.new_cdp_session(page)
            await cdp.send("Network.enable")
            await cdp.send("Network.setBlockedURLs", {"urls": BLOCKED_URL_PATTERNS})
        except Exception:
            pass
        return page

    @staticmethod
    async def _dismiss(dialog: Any) -> None:
        try:
            await dialog.dismiss()
        except Exception:
            pass

    async def close(self) -> None:
        for obj in (self.context, self.browser):
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
        if self._pw_cm is not None:
            try:
                await self._pw_cm.__aexit__(None, None, None)
            except Exception:
                pass
        self.context = self.browser = self.pw = self._pw_cm = None


async def _frame_depth(frame: Any) -> int:
    d = 0
    f = frame.parent_frame
    while f is not None and d < 20:
        d += 1
        f = f.parent_frame
    return d


def _attr_value(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"')


async def settle(page: Any, idle_ms: int, max_wait_ms: int) -> None:
    """네트워크가 잠잠해지고 DOM 이 더 이상 바뀌지 않을 때까지 짧게 대기."""
    t0 = time.monotonic()
    try:
        for fr in page.frames:
            await fr.evaluate(EAGER_JS)
    except Exception:
        pass
    try:
        await page.wait_for_load_state("load", timeout=max(1000, max_wait_ms))
    except Exception:
        pass
    # 네트워크(문서·스크립트·XHR)가 idle_ms 동안 조용해질 때까지 (AJAX 로 불러오는 댓글 등)
    tracker = getattr(page, "_ng_net", None)
    quiet = max(0.05, idle_ms / 1000)
    deadline = t0 + max_wait_ms / 1000
    if tracker is not None:
        while time.monotonic() < deadline:
            if not tracker.busy() and tracker.quiet_for() >= quiet:
                break
            await asyncio.sleep(0.05)
    else:
        remaining = deadline - time.monotonic()
        if remaining > 0.2:
            try:
                await page.wait_for_load_state("networkidle", timeout=int(min(remaining, quiet + 1.5) * 1000))
            except Exception:
                pass
    # DOM 이 더 바뀌지 않는지 짧게 확인
    last = None
    for _ in range(4):
        try:
            cur = await page.evaluate(STABLE_JS)
        except Exception:
            break
        if cur == last:
            break
        last = cur
        if time.monotonic() > deadline:
            break
        await asyncio.sleep(0.08)


async def snapshot_page(page: Any, url: str, config: Any, depth: int = 0, referrer: str = "") -> PageSnapshot:
    """URL 을 열어 모든 프레임의 요소 정보를 추출."""
    t0 = time.monotonic()
    snap = PageSnapshot(url=strip_fragment(url), requested_url=url, depth=depth, referrer=referrer, engine="browser")
    nav_timeout = int(float(config.get("audit.nav_timeout_sec", 15)) * 1000)
    resp = None
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout)
    except Exception as exc:
        msg = str(exc).splitlines()[0][:300]
        if "Download is starting" in msg or "net::ERR_ABORTED" in msg:
            snap.error = "페이지가 아닌 파일"
            return snap
        if "Timeout" not in msg:
            snap.error = f"접속 실패: {msg}"
            return snap
        # 시간 초과여도 지금까지 그려진 내용은 분석
        snap.error = f"로딩 시간 초과(일부 분석): {msg[:120]}"
    if resp is not None:
        snap.status = resp.status
        ctype = (resp.headers or {}).get("content-type", "")
        if ctype and "html" not in ctype and "xml" not in ctype and "text/plain" not in ctype:
            snap.error = f"페이지가 아님 ({ctype})"
            return snap
    await settle(page, int(float(config.get("audit.idle_ms", 200))), int(float(config.get("audit.settle_max_sec", 4)) * 1000))
    snap.url = strip_fragment(page.url or url)
    try:
        snap.title = await page.title()
    except Exception:
        pass
    if resp is not None:
        try:
            body = await resp.body()
            snap.html = body.decode(resp.headers.get("content-type", "").split("charset=")[-1].strip() if "charset=" in resp.headers.get("content-type", "") else "utf-8", errors="replace")[:3_000_000]
        except Exception:
            snap.html = ""
    snap.frames = await extract_frames(page, config)
    snap.load_ms = int((time.monotonic() - t0) * 1000)
    snap.content_hash = content_hash(snap)
    return snap


async def extract_frames(page: Any, config: Any) -> list[FrameSnapshot]:
    js = extract_js()
    opts = {
        "maxElements": int(config.get("audit.max_elements_per_frame", 8000)),
        "opacityMin": float(config.get("audit.opacity_threshold", 0.1)),
        "contrastMax": float(config.get("audit.contrast_threshold", 1.15)),
        "lowContrastMax": float(config.get("audit.low_contrast_threshold", 1.4)),
        "visibilityAs": str(config.get("audit.visibility_hidden_as", "TRANSPARENT") or "TRANSPARENT"),
    }
    max_depth = int(config.get("audit.max_frame_depth", 5))
    frames = [f for f in page.frames if not f.is_detached()]
    depths = {}
    for f in frames:
        depths[f] = await _frame_depth(f)
    frames.sort(key=lambda f: depths[f])
    index_of: dict[Any, int] = {}
    out: list[FrameSnapshot] = []
    for f in frames:
        if depths[f] > max_depth or len(out) >= int(config.get("audit.max_frames", 40)):
            continue
        parent = f.parent_frame
        if parent is not None and parent not in index_of:
            continue  # 상위 프레임을 분석하지 못했으면 경로를 만들 수 없음
        prefix = ""
        iframe_idx = None
        if parent is not None:
            try:
                el = await f.frame_element()
                info = await el.evaluate(IFRAME_INFO_JS)
            except Exception as exc:
                log.debug("iframe 정보 실패: %s", exc)
                continue
            iframe_idx = info.get("idx") if isinstance(info.get("idx"), int) and info.get("idx") >= 0 else None
            abs_src = info.get("abs") or ""
            tag = info.get("tag") or "iframe"
            if abs_src and not abs_src.startswith(("about:", "javascript:", "data:")) and not info.get("srcdoc") \
                    and int(info.get("dup") or 1) <= 1:
                step = f'{tag}[src="{_attr_value(abs_src)}"]'
            else:
                # src 가 없거나(srcdoc) 같은 주소 iframe 이 여러 개면 문서 안 고유 선택자로 지정
                step = info.get("sel") or tag
            prefix = out[index_of[parent]].prefix + step + " >>> "
        try:
            data = await asyncio.wait_for(f.evaluate(js, opts), timeout=float(config.get("audit.extract_timeout_sec", 20)))
        except Exception as exc:
            log.debug("프레임 추출 실패 %s: %s", f.url, exc)
            continue
        if not data or not data.get("ok"):
            continue
        fs = frame_from_js(len(out), data, prefix, depths[f])
        fs.parent = index_of.get(parent) if parent is not None else None
        fs.iframe_element = iframe_idx
        fs.selector_resolver = None
        index_of[f] = len(out)
        out.append(fs)
        fs._pw_frame = f  # type: ignore[attr-defined]
    return out


def frame_from_js(index: int, data: dict[str, Any], prefix: str, depth: int) -> FrameSnapshot:
    fs = FrameSnapshot(index=index, url=strip_fragment(data.get("url") or ""), prefix=prefix, depth=depth,
                       title=data.get("title") or "")
    for r in data.get("elements") or []:
        try:
            rec = element_from_js(r)
        except (KeyError, TypeError, ValueError):
            continue
        fs.elements[rec.i] = rec
    for key in ("links", "images", "iframes", "comments", "pseudo", "attrs", "meta", "scripts"):
        setattr(fs, key, list(data.get(key) or []))
    fs.parents = [int(p) if p is not None else -1 for p in (data.get("parents") or [])]
    fs.tags = [str(t) for t in (data.get("tags") or [])]
    fs.truncated = bool(data.get("truncated"))
    fs.extract_ms = int(data.get("ms") or 0)
    return fs


async def resolve_selectors(frame: FrameSnapshot, ids: list[int]) -> dict[int, str]:
    pw_frame = getattr(frame, "_pw_frame", None)
    if pw_frame is None or not ids:
        return {}
    try:
        res = await asyncio.wait_for(pw_frame.evaluate(SELECTORS_JS, ids), timeout=10)
    except Exception as exc:
        log.debug("선택자 계산 실패: %s", exc)
        return {}
    return {int(k): str(v) for k, v in (res or {}).items() if v}


def content_hash(snap: PageSnapshot) -> str:
    h = hashlib.sha1()
    for f in snap.frames:
        h.update(f.prefix.encode("utf-8", "ignore"))
        for rec in f.elements.values():
            if rec.has_text:
                h.update(rec.own.encode("utf-8", "ignore"))
                h.update(json.dumps([[x.technique, x.reason] for x in rec.hide], ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def release_frames(snap: PageSnapshot) -> None:
    for f in snap.frames:
        if hasattr(f, "_pw_frame"):
            try:
                delattr(f, "_pw_frame")
            except AttributeError:
                pass


def browser_diagnose(config: Any) -> dict[str, Any]:
    """설정 화면/진단용: 실제로 브라우저를 띄워 확인."""

    async def run() -> dict[str, Any]:
        s = BrowserSession(config)
        t0 = time.monotonic()
        try:
            await s.start()
            page = await s.new_page()
            await page.set_content("<p style='color:#fff'>test</p>")
            data = await page.evaluate(extract_js(), {})
            ok = bool(data.get("ok"))
            return {"ok": ok, "browser": s.label, "version": s.version, "elapsed_sec": round(time.monotonic() - t0, 2)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:500]}
        finally:
            await s.close()

    return asyncio.run(run())


def installed_browser_label(config: Any) -> str:
    cands = find_browser_candidates(config)
    return ", ".join(c["label"] for c in cands[:3])


def default_viewport() -> list[int]:
    return [1920, 1080]


def _unused() -> Path:  # pragma: no cover - PyInstaller 가 모듈을 수집하도록
    return Path(".")


async def discover_js_links(page: Any, config: Any, clicked: set[str]) -> list[str]:
    """스크립트 링크를 눌러 이동하려는 주소만 알아내고 실제 이동·상태 변경 요청은 막음."""
    if not config.get("audit.click_discovery", True):
        return []
    max_clicks = int(config.get("audit.max_clicks_per_page", 30))
    try:
        cands = await page.evaluate(DISCOVER_JS, {"bad": _CLICK_BAD, "max": max_clicks, "skip": list(clicked)[:3000]})
    except Exception:
        return []
    if not cands:
        return []
    found: list[str] = []

    async def handler(route: Any, request: Any) -> None:
        try:
            if request.is_navigation_request():
                if request.method == "GET":
                    found.append(request.url)
                await route.abort()
            elif request.method != "GET":
                await route.abort()  # 추천·신고 같은 상태 변경 요청 차단
            else:
                await route.continue_()
        except Exception:
            pass

    try:
        await page.route("**/*", handler)
    except Exception:
        return []
    try:
        for c in cands:
            clicked.add(c["code"])
            try:
                await page.evaluate(CLICK_JS, c["k"])
            except Exception:
                pass
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.25)
        try:
            found.extend(await page.evaluate("() => window.__ngOpened || []"))
        except Exception:
            pass
    finally:
        try:
            await page.unroute("**/*", handler)
        except Exception:
            pass
    return [u for u in found if u and not u.lower().startswith(("javascript:", "about:", "data:"))]
