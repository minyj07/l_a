"""탐색 엔진 선택: 브라우저(기본) → 실패 시 정적 분석.

엔진 인터페이스 (async)
- ``label`` / ``max_workers``
- ``open_worker()`` / ``close_worker(handle)``: 동시에 쓰는 작업 단위 (브라우저 탭 등)
- ``visit(handle, url, depth, referrer) -> PageSnapshot``
- ``resolve(snap, frame_index, ids) -> {요소 인덱스: 선택자}``
- ``prepare_deferred(snap)``: 탐지 완료 뒤 분석(OCR 등)에 필요한 정보를 페이지가 열려 있을 때 미리 계산
- ``detach(snap)``: 브라우저 객체 참조 해제
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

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

    async def start(self) -> None:
        await self.session.start()
        self.label = f"{self.session.label} {self.session.version}".strip()
        self.restarts = 0
        self._restart_lock = asyncio.Lock()

    async def open_worker(self) -> Any:
        # 작업 단위 = 탭을 담은 상자 (탭이 죽으면 새 탭으로 바꿔 끼움)
        return {"page": await self.session.new_page()}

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

                self.session = BrowserSession(self.config)
                await self.session.start()
            try:
                await handle["page"].close()
            except Exception:
                pass
            handle["page"] = await self.session.new_page()

    async def visit(self, handle: Any, url: str, depth: int, referrer: str) -> PageSnapshot:
        from .browser import snapshot_page

        page = handle["page"]
        if page.is_closed() or getattr(page, "_ng_crashed", False):
            await self._recover(handle)
            page = handle["page"]
        snap = await snapshot_page(page, url, self.config, depth, referrer)
        err = snap.error or ""
        if ("has been closed" in err or "crash" in err.lower() or "Target closed" in err) and not snap.frames:
            # 탭/브라우저 이상 → 복구 후 한 번 더 시도
            await self._recover(handle)
            snap = await snapshot_page(handle["page"], url, self.config, depth, referrer)
        return snap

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

        snap.discovered = await discover_js_links(handle["page"], self.config, self.clicked)

    def detach(self, snap: PageSnapshot) -> None:
        from .browser import release_frames

        release_frames(snap)

    async def close(self) -> None:
        await self.session.close()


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
