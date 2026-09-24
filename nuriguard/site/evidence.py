"""근거 화면 캡처: 검출된 요소를 브라우저에서 찾아 숨김을 풀고 강조해 화면을 저장.

담당자가 '어디에 무엇이 숨겨져 있었는지' 눈으로 확인하고 보고서에 붙일 수 있도록 합니다.
(iframe 안 요소는 location 의 'iframe[src="…"] >>> 선택자' 경로를 따라 찾음)
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("nuriguard.site.evidence")

# 요소와 조상의 숨김을 풀고 빨간 테두리로 강조
REVEAL_JS = r"""(el) => {
  const fixes = [];
  const reveal = (e, isTarget) => {
    const cs = getComputedStyle(e);
    const set = (k, v) => { e.style.setProperty(k, v, 'important'); };
    if (cs.display === 'none') { set('display', /^(span|a|b|i|em|strong|font|label)$/.test(e.localName) ? 'inline' : 'block'); fixes.push('display'); }
    if (cs.visibility !== 'visible') { set('visibility', 'visible'); fixes.push('visibility'); }
    if (parseFloat(cs.opacity) < 1) { set('opacity', '1'); fixes.push('opacity'); }
    if (cs.clip && cs.clip !== 'auto') { set('clip', 'auto'); fixes.push('clip'); }
    if (cs.clipPath && cs.clipPath !== 'none') { set('clip-path', 'none'); fixes.push('clip-path'); }
    if (cs.position === 'absolute' || cs.position === 'fixed') {
      const r = e.getBoundingClientRect();
      if (r.right <= 0 || r.bottom <= 0 || r.left > innerWidth + 1000 || r.top > document.documentElement.scrollHeight - 10 || r.width <= 2 || r.height <= 2) {
        set('position', 'static'); set('left', 'auto'); set('top', 'auto'); set('right', 'auto'); set('bottom', 'auto');
        set('margin', '0'); set('transform', 'none'); fixes.push('position');
      }
    }
    if (Math.abs(parseFloat(cs.textIndent)) > 100) { set('text-indent', '0'); fixes.push('text-indent'); }
    if ((cs.overflowX !== 'visible' || cs.overflowY !== 'visible')) {
      const r = e.getBoundingClientRect();
      if (r.width <= 2 || r.height <= 2) { set('overflow', 'visible'); set('width', 'auto'); set('height', 'auto'); set('max-height', 'none'); fixes.push('size'); }
    }
    if (cs.transform && cs.transform !== 'none' && isTarget) { set('transform', 'none'); }
    if (isTarget) {
      if (parseFloat(cs.fontSize) < 12) { set('font-size', '16px'); fixes.push('font-size'); }
      set('color', '#d92d20'); set('-webkit-text-fill-color', '#d92d20');
      set('background', '#fffbe6'); set('outline', '3px solid #d92d20'); set('outline-offset', '2px');
    }
  };
  let cur = el, first = true;
  while (cur && cur.nodeType === 1 && cur !== document.documentElement) { reveal(cur, first); first = false; cur = cur.parentElement; }
  // 큰 글자 크기 0 조상의 영향 제거
  for (const d of el.querySelectorAll('*')) { const cs = getComputedStyle(d); if (parseFloat(cs.fontSize) < 2) d.style.setProperty('font-size', '16px', 'important'); if (cs.display === 'none') d.style.setProperty('display', 'inline', 'important'); }
  el.scrollIntoView({ block: 'center', inline: 'center' });
  return fixes;
}"""


async def _find_frame(page: Any, parts: list[str]) -> Any:
    from .scoring import FIND_FRAME_JS

    frame = page.main_frame
    for part in parts:
        info = await frame.evaluate(FIND_FRAME_JS, part)
        if info.get("count") != 1:
            raise LookupError(f"iframe 을 찾지 못함: {part}")
        idx = int(info["index"])
        child = None
        for f in frame.child_frames:
            try:
                el = await f.frame_element()
                fi = await el.evaluate("(e) => Array.from(document.getElementsByTagName('*')).indexOf(e)")
            except Exception:
                continue
            if fi == idx:
                # 바깥 문서에서 iframe 을 화면 안으로
                try:
                    await el.evaluate(REVEAL_JS)
                except Exception:
                    pass
                child = f
                break
        if child is None:
            raise LookupError("iframe 문서를 찾지 못함")
        frame = child
    return frame


async def _capture(config: Any, url: str, location: str, out: Path) -> dict[str, Any]:
    from .browser import BrowserSession, settle

    session = BrowserSession(config)
    await session.start()
    try:
        page = await session.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        await settle(page, 300, 5000)
        parts = [p.strip() for p in location.split(">>>")]
        frame = await _find_frame(page, parts[:-1])
        handles = await frame.query_selector_all(parts[-1])
        if len(handles) != 1:
            raise LookupError(f"요소를 특정할 수 없음 ({len(handles)}개)")
        fixes = await handles[0].evaluate(REVEAL_JS)
        await asyncio.sleep(0.2)
        out.parent.mkdir(parents=True, exist_ok=True)
        clip = None
        try:
            box = await handles[0].bounding_box()  # 화면 좌표 (iframe 안 요소도 바깥 화면 기준)
            vp = page.viewport_size or {"width": 1920, "height": 1080}
            if box and box["width"] > 0 and box["height"] > 0:
                w = max(900.0, box["width"] + 400)
                h = max(420.0, box["height"] + 260)
                x = max(0.0, min(box["x"] + box["width"] / 2 - w / 2, vp["width"] - w))
                y = max(0.0, min(box["y"] + box["height"] / 2 - h / 2, vp["height"] - h))
                clip = {"x": x, "y": y, "width": min(w, vp["width"]), "height": min(h, vp["height"])}
        except Exception:
            clip = None
        await page.screenshot(path=str(out), full_page=False, clip=clip) if clip else await page.screenshot(path=str(out))
        return {"ok": True, "path": str(out), "revealed": fixes}
    finally:
        await session.close()


def capture_evidence(config: Any, url: str, location: str, out: Path) -> dict[str, Any]:
    """검출 요소의 근거 화면을 PNG 로 저장. 결과: {ok, path, revealed(풀어 준 숨김 속성) | error}"""
    try:
        return asyncio.run(_capture(config, url, location, Path(out)))
    except Exception as exc:
        log.info("근거 화면 캡처 실패: %s", exc)
        return {"ok": False, "error": str(exc)[:300]}
