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
        self.max_workers = int(config.get("audit.max_tabs", 8))
        self.clicked: set[str] = set()

    async def start(self) -> None:
        await self.session.start()
        self.label = f"{self.session.label} {self.session.version}".strip()

    async def open_worker(self) -> Any:
        return await self.session.new_page()

    async def close_worker(self, handle: Any) -> None:
        try:
            await handle.close()
        except Exception:
            pass

    async def visit(self, handle: Any, url: str, depth: int, referrer: str) -> PageSnapshot:
        from .browser import snapshot_page

        return await snapshot_page(handle, url, self.config, depth, referrer)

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

    async def discover(self, handle: Any, snap: PageSnapshot) -> None:
        """분석이 끝난 뒤 스크립트 링크를 눌러 숨은 이동 주소를 찾음 (결과에 영향 없도록 마지막에 실행)."""
        from .browser import discover_js_links

        snap.discovered = await discover_js_links(handle, self.config, self.clicked)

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
