"""탐색 엔진 선택: 브라우저(기본) → 실패 시 정적 분석.

엔진 인터페이스 (async)
- ``label`` / ``max_workers``
- ``open_worker()`` / ``close_worker(handle)``: 동시에 쓰는 작업 단위 (브라우저 탭 등)
- ``visit(handle, url, depth, referrer) -> PageSnapshot``
- ``resolve(snap, frame_index, ids) -> {요소 인덱스: 선택자}``
- ``prepare_deferred(snap)``: 탐지 완료 뒤 분석(OCR 등)에 필요한 정보를 페이지가 열려 있을 때 미리 계산
- ``detach(snap)``: 브라우저 객체 참조 해제

보안 확인 화면(Cloudflare 등, ``challenge.py``)
- 브라우저가 스스로 확인을 마치면 이어서 점검합니다 (``snapshot_page``).
- 그렇지 않으면 다른 탭의 새 페이지 열기를 멈추고, **창이 보이는 브라우저**로 그 페이지를 열어
  사용자가 직접 확인을 마칠 때까지 기다립니다 (``notify`` 로 화면에 안내, ``skip_event`` 로 건너뛰기).
  통과하면 같은 브라우저(확인 쿠키가 있는 창)로 모든 탭을 옮겨 이어서 점검합니다.
- 자동 풀이·브라우저 위장 같은 우회는 하지 않습니다.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Callable

from .challenge import BLOCKED, CHALLENGE
from .model import PageSnapshot

log = logging.getLogger("nuriguard.site.engines")

IMAGE_MIN_AREA = 2500


class BrowserEngine:
    name = "browser"

    def __init__(self, config: Any) -> None:
        from .browser import BrowserSession

        self.config = config
        self.session = BrowserSession(config)
        self.label = ""
        self.max_workers = int(config.get("audit.max_tabs", 12))
        self.clicked: set[str] = set()
        # 보안 확인: 화면 안내(종류, 정보) · 사용자의 [건너뛰기] · 점검 중지
        self.notify: Callable[[str, dict[str, Any]], None] | None = None
        self.skip_event: threading.Event | None = None
        self.cancel_event: threading.Event | None = None
        # 0 = 제한 없음. 보안 확인 때문에 창을 띄운 뒤에는 탭 수를 줄임 (audit.challenge_tabs)
        self.worker_limit = 0
        self.challenge_stats: dict[str, Any] = {"pages": 0, "auto": 0, "user": 0, "failed": 0, "blocked": 0,
                                                "user_wait_sec": 0.0, "window": False}
        self._manual = bool(config.get("audit.challenge_manual", True))
        self._declined = False      # 사용자가 건너뛰었거나 통과하지 못함 → 다시 묻지 않음
        self._auto_fail = 0         # 브라우저 스스로 넘어가지 못한 횟수
        self._passes = 0            # 사용자가 확인을 마친 횟수
        self._repeat = 0            # 사용자가 확인을 마쳤는데도 다시 확인 화면이 나온 횟수
        self._retired: list[Any] = []     # 창을 띄운 브라우저로 바꾸기 전 브라우저 (분석 중인 탭이 끝나도록 점검 끝에 닫음)
        self._user_pages: list[Any] = []  # 사용자가 확인을 마친 탭 (창을 유지)

    async def start(self) -> None:
        await self.session.start()
        self.label = f"{self.session.label} {self.session.version}".strip()
        self.restarts = 0
        self._restart_lock = asyncio.Lock()
        self._challenge_lock = asyncio.Lock()
        self._gate = asyncio.Event()   # 사용자가 확인하는 동안 닫힘 (새 페이지 열기 멈춤)
        self._gate.set()

    async def open_worker(self) -> Any:
        # 작업 단위 = 탭을 담은 상자 (탭이 죽으면 새 탭으로 바꿔 끼움)
        return {"page": await self.session.new_page(), "session": self.session}

    async def _swap(self, handle: Any) -> None:
        """탭을 지금 브라우저(보안 확인을 마친 창)의 새 탭으로 교체."""
        try:
            await handle["page"].close()
        except Exception:
            pass
        handle["page"] = await self.session.new_page()
        handle["session"] = self.session

    async def close_worker(self, handle: Any) -> None:
        try:
            await handle["page"].close()
        except Exception:
            pass

    async def _recover(self, handle: Any) -> None:
        """탭이 멈췄거나 브라우저가 종료된 경우 새 탭(필요하면 브라우저 재실행)으로 교체."""
        async with self._restart_lock:
            browser = self.session.browser
            if browser is None or not browser.is_connected():
                if self.restarts >= int(self.config.get("audit.max_browser_restarts", 3)):
                    raise RuntimeError("브라우저가 반복해서 종료되어 다시 실행하지 않습니다")
                self.restarts += 1
                log.warning("브라우저가 종료되어 다시 실행합니다 (%d회)", self.restarts)
                try:
                    await self.session.close()
                except Exception:
                    pass
                from .browser import BrowserSession

                self.session = BrowserSession(self.config, headless=self.session.headless)
                await self.session.start()
            try:
                await handle["page"].close()
            except Exception:
                pass
            handle["page"] = await self.session.new_page()
            handle["session"] = self.session

    def _stopped(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def _auto_wait(self) -> float | None:
        """브라우저 스스로 확인을 마치기를 기다리는 시간 (None = 설정값).

        사용자 통과를 쓰지 않는데 두 번 넘게 넘어가지 못했으면 페이지마다 기다리지 않음."""
        if (self._declined or not self._manual) and self._auto_fail >= 2:
            return 0.0
        return None

    def _emit(self, kind: str, info: dict[str, Any]) -> None:
        if self.notify is not None:
            try:
                self.notify(kind, info)
            except Exception:
                log.debug("보안 확인 안내 실패", exc_info=True)

    async def _snapshot(self, handle: Any, url: str, depth: int, referrer: str) -> PageSnapshot:
        from .browser import snapshot_page

        if handle.get("session") is not self.session:  # 보안 확인을 마친 창으로 옮겨 감
            await self._swap(handle)
        page = handle["page"]
        if page.is_closed() or getattr(page, "_ng_crashed", False):
            await self._recover(handle)
            page = handle["page"]
        snap = await snapshot_page(page, url, self.config, depth, referrer, challenge_wait=self._auto_wait())
        err = snap.error or ""
        if ("has been closed" in err or "crash" in err.lower() or "Target closed" in err) and not snap.frames:
            # 탭/브라우저 이상 → 복구 후 한 번 더 시도
            await self._recover(handle)
            snap = await snapshot_page(handle["page"], url, self.config, depth, referrer, challenge_wait=self._auto_wait())
        return snap

    async def visit(self, handle: Any, url: str, depth: int, referrer: str) -> PageSnapshot:
        await self._gate.wait()  # 사용자가 보안 확인을 하는 동안은 새 페이지를 열지 않음
        if self._stopped():
            return PageSnapshot(url=url, requested_url=url, depth=depth, referrer=referrer, error="점검 중지")
        passes = self._passes
        snap = await self._snapshot(handle, url, depth, referrer)
        if snap.challenge_passed == "auto":
            self.challenge_stats["pages"] += 1
            self.challenge_stats["auto"] += 1
        if snap.challenge:
            self.challenge_stats["pages"] += 1
            if snap.challenge == CHALLENGE:
                self._auto_fail += 1
                snap = await self._challenge(handle, snap, url, depth, referrer, passes)
            if snap.challenge == BLOCKED:
                self.challenge_stats["blocked"] += 1
            elif snap.challenge:
                self.challenge_stats["failed"] += 1
        return snap

    async def _challenge(self, handle: Any, snap: PageSnapshot, url: str, depth: int, referrer: str,
                         passes: int) -> PageSnapshot:
        """보안 확인 화면을 사용자가 직접 통과하도록 기다린 뒤 다시 열기 (한 번에 한 페이지만)."""
        async with self._challenge_lock:
            if self._passes != passes:
                # 기다리는 동안 다른 탭에서 사용자가 확인을 마침 → 확인을 마친 창에서 다시 열기
                snap = await self._snapshot(handle, url, depth, referrer)
                if snap.challenge != CHALLENGE:
                    return snap
            if not self._manual or self._declined or self._stopped():
                return snap
            self._gate.clear()
            try:
                ok = await self._user_pass(url)
            finally:
                self._gate.set()
            if not ok:
                self._declined = True
                return snap
            self._passes += 1
            again = await self._snapshot(handle, url, depth, referrer)
            if not again.challenge:
                again.challenge_passed = "user"
                self.challenge_stats["user"] += 1
            else:
                # 확인을 마쳤는데도 점검 탭에 다시 확인 화면이 나옴 → 페이지마다 묻지 않도록 두 번째부터는 멈춤
                self._repeat += 1
                if self._repeat >= 2:
                    self._declined = True
                    self._emit("challenge_repeat", {"url": url})
                    log.warning("보안 확인을 마쳤는데도 사이트가 다시 확인을 요구해 더 묻지 않습니다: %s", url)
            return again

    def _skip_or_stop(self) -> bool:
        return self._stopped() or (self.skip_event is not None and self.skip_event.is_set())

    async def _user_pass(self, url: str) -> bool:
        """창이 보이는 브라우저로 보안 확인 화면을 열고 사용자가 확인을 마칠 때까지 기다림."""
        from .browser import BrowserSession, bounded, wait_challenge

        timeout = float(self.config.get("audit.challenge_manual_sec", 300))
        if self.skip_event is not None:
            self.skip_event.clear()
        if self.session.headless:
            self._emit("challenge_opening", {"url": url})
            visible = BrowserSession(self.config, headless=False)
            try:
                await asyncio.wait_for(visible.start(), timeout=90.0)
            except Exception as exc:
                try:
                    await visible.close()
                except Exception:
                    pass
                reason = "브라우저 창을 띄울 수 없음: " + (str(exc).splitlines() or [""])[0][:160]
                log.warning("보안 확인: %s", reason)
                self._emit("challenge_done", {"url": url, "passed": False, "reason": reason, "waited": 0.0})
                return False
            self._retired.append(self.session)
            self.session = visible
            self.challenge_stats["window"] = True
            tabs = int(self.config.get("audit.challenge_tabs", 4) or 0)
            if tabs > 0:
                self.worker_limit = tabs
        try:
            page = await asyncio.wait_for(self.session.new_page(plain=True), timeout=30.0)
        except Exception as exc:
            reason = "브라우저 창에 탭을 열 수 없음: " + (str(exc).splitlines() or [""])[0][:160]
            log.warning("보안 확인: %s", reason)
            self._emit("challenge_done", {"url": url, "passed": False, "reason": reason, "waited": 0.0})
            return False
        self._user_pages.append(page)
        nav_timeout = int(float(self.config.get("audit.nav_timeout_sec", 15)) * 1000)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout)
        except Exception:
            pass
        await bounded(page.bring_to_front(), 10.0)
        self._emit("challenge", {"url": url, "timeout": timeout})
        log.info("보안 확인: 사용자가 창에서 확인을 마칠 때까지 기다림 (최대 %.0f초) %s", timeout, url)
        t0 = time.monotonic()
        ok = await wait_challenge(page, timeout, stop=self._skip_or_stop, poll=0.5)
        waited = time.monotonic() - t0
        self.challenge_stats["user_wait_sec"] = round(self.challenge_stats["user_wait_sec"] + waited, 1)
        reason = ""
        if not ok:
            if self._stopped():
                reason = "점검 중지"
            elif self.skip_event is not None and self.skip_event.is_set():
                reason = "건너뜀"
            elif page.is_closed():
                reason = "창을 닫음"
            else:
                reason = f"{timeout:.0f}초 안에 확인을 마치지 않음"
        log.info("보안 확인 %s (%.1f초) %s", "통과" if ok else f"실패: {reason}", waited, url)
        self._emit("challenge_done", {"url": url, "passed": ok, "reason": reason, "waited": waited})
        return ok

    async def resolve(self, snap: PageSnapshot, frame_index: int, ids: list[int]) -> dict[int, str]:
        from .browser import resolve_selectors

        frame = snap.frame(frame_index)
        if frame is None:
            return {}
        res = await resolve_selectors(frame, ids)
        for i, sel in res.items():
            rec = frame.elements.get(i)
            if rec is not None and not rec.sel:
                rec.sel = sel
        return res

    async def occluded(self, snap: PageSnapshot, frame_index: int, ids: list[int]) -> dict[int, str]:
        """다른 요소 뒤에 가려진 글 → {요소 인덱스: 가린 요소 선택자}."""
        from .browser import occluded_elements

        frame = snap.frame(frame_index)
        if frame is None:
            return {}
        return await occluded_elements(frame, ids)

    async def prepare_deferred(self, snap: PageSnapshot) -> None:
        for frame in snap.frames:
            ids = [img["i"] for img in frame.images
                   if (img.get("w", 0) * img.get("h", 0) >= IMAGE_MIN_AREA or img.get("nw", 0) * img.get("nh", 0) >= IMAGE_MIN_AREA * 2)]
            if not ids:
                continue
            res = await self.resolve(snap, frame.index, ids[:60])
            for img in frame.images:
                if img["i"] in res:
                    img["sel"] = res[img["i"]]

    async def expand(self, handle: Any, snap: PageSnapshot) -> PageSnapshot | None:
        """'더보기'·'이전 댓글'로 같은 페이지에 덧붙는 댓글·목록을 불러와 메인 문서를 다시 추출.

        돌려주는 스냅샷의 ``frames[0].new_elements`` 로 새로 생긴 요소만 골라 분석합니다
        (이미 분석한 요소는 다시 기록하지 않음). 누를 버튼이 없으면 None.
        """
        from .browser import expand_more, extract_frames
        from .urls import same_page

        page = handle["page"]
        info = await expand_more(page, self.config)
        if not info:
            return None
        more = PageSnapshot(url=snap.url, requested_url=snap.requested_url, title=snap.title, status=snap.status,
                            depth=snap.depth, referrer=snap.referrer, engine=snap.engine)
        more.discovered = list(info.get("links") or [])
        # 주소가 바뀐 경우(pushState 페이지 넘김)는 새 주소를 따로 방문해 분석
        if not same_page(info.get("url") or snap.url, snap.url):
            more.discovered.append(info["url"])
        elif info.get("added", 0) > 0:
            more.frames = await extract_frames(page, self.config, main_only=True, mark_new=True)
        log.debug("더보기 %s: %s", snap.url, {k: v for k, v in info.items() if k != "links"})
        return more

    async def relocate(self, handle: Any, items: list[tuple[Any, int, str]]) -> dict[Any, str]:
        """'더보기' 뒤 두 곳 이상을 가리키게 된 (메인 문서) 선택자를 다시 계산."""
        from .browser import relocate_selectors

        return await relocate_selectors(handle["page"], items)

    async def discover(self, handle: Any, snap: PageSnapshot) -> None:
        """분석이 끝난 뒤 스크립트 링크를 눌러 숨은 이동 주소를 찾음 (결과에 영향 없도록 마지막에 실행)."""
        from .browser import discover_js_links

        # (페이지를 열 때 뜬 팝업 창 주소는 스냅숏을 만들 때 이미 들어 있음)
        snap.discovered = list(snap.discovered or []) + await discover_js_links(handle["page"], self.config, self.clicked)

    def detach(self, snap: PageSnapshot) -> None:
        from .browser import release_frames

        release_frames(snap)

    async def close(self) -> None:
        for page in self._user_pages:
            try:
                await page.close()
            except Exception:
                pass
        for sess in [self.session, *self._retired]:
            try:
                await sess.close()
            except Exception:
                pass


async def open_engine(config: Any, engine: str = "auto", status: Callable[[str], None] | None = None) -> Any:
    engine = (engine or "auto").lower()
    errors = []
    if engine in ("auto", "browser"):
        try:
            eng = BrowserEngine(config)
            if status:
                status("브라우저 준비 중…")
            await eng.start()
            return eng
        except Exception as exc:
            errors.append(str(exc))
            log.warning("브라우저 엔진 사용 불가: %s", exc)
            if engine == "browser":
                raise
    from .static_engine import StaticEngine

    eng = StaticEngine(config)
    await eng.start()
    if errors:
        eng.label += " (브라우저 사용 불가: " + errors[0][:120] + ")"
    if status:
        status("정적 분석 엔진으로 점검합니다")
    return eng
