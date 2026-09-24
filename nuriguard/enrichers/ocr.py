"""이미지 OCR 보강 단계: 배너/첨부 이미지 속 글자를 읽어 텍스트 탐지기에 전달.

시간 예산을 지키기 위해
- 광고 가능성이 높은 이미지부터 처리 (외부 링크가 걸린 배너, 숨긴 이미지, 의심 파일명 등)
- 아이콘·로고·버튼 등 작은 이미지는 제외, 같은 이미지는 1회만 처리 (내용 해시 캐시)
- 남은 시간이 부족하면 나머지 이미지를 건너뜁니다.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any, ClassVar

from ..core.cache import make_key
from ..core.detector import Enricher, PluginUnavailable
from ..core.models import ImageInfo, PageContent, SegmentSource
from ..loaders.images import decode_frames, fetch_image_bytes

SKIP_NAME_RE = re.compile(
    r"(?:^|[/_\-.])(icon|ico|logo|btn|button|bullet|arrow|blank|spacer|pixel|bg_|line|dot|arr|close|search|"
    r"sns|facebook|twitter|instagram|youtube|kakao|naver_?blog|top_?btn|gnb|lnb|tab_|loading|spinner|favicon)",
    re.I,
)
SUSPICIOUS_NAME_RE = re.compile(r"casino|toto|bet|slot|bacar|poker|holdem|event|banner|popup|pop_|ad_|ads|promo|bnr", re.I)


class OcrEnricher(Enricher):
    id = "ocr"
    name = "이미지 OCR (한국어)"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "페이지 이미지(배너, 게시글 첨부 이미지, 배경 이미지)의 글자를 CPU OCR(PP-OCR, ONNX Runtime)로 읽어 "
        "텍스트 탐지기(키워드·ML·sLLM)가 함께 분석하도록 합니다. 우선순위가 높은 이미지부터 시간 예산 안에서 처리합니다."
    )
    default_weight = 0.0
    cost = "high"
    requires = ("rapidocr", "onnxruntime")

    def setup(self, env: Any) -> None:
        if not env.config.get("ocr.enabled", True):
            raise PluginUnavailable("설정에서 OCR 이 꺼져 있습니다.")
        from .ocr_backends import OcrPool

        try:
            self.pool: Any = env.services.get("ocr_pool", lambda: OcrPool(env.config))
        except ImportError as exc:
            raise PluginUnavailable(f"OCR 라이브러리를 불러올 수 없습니다: {exc}") from exc
        except Exception as exc:
            raise PluginUnavailable(f"OCR 엔진 초기화 실패: {exc}") from exc
        self.avg_sec = 0.6
        info = getattr(self.pool, "info", {})
        self.model_tag = f"{info.get('backend', 'ocr')}:{'ko' if info.get('korean_model') else 'default'}"

    # ------------------------------------------------------------------
    def _priority(self, img: ImageInfo, page: PageContent) -> float:
        if img.priority >= 100:
            return img.priority
        p = 0.0
        name = img.src.rsplit("/", 1)[-1] if not img.src.startswith("data:") else ""
        if img.link_external:
            p += 3.0
        if img.hidden:
            p += 1.5
        if SUSPICIOUS_NAME_RE.search(name) or SUSPICIOUS_NAME_RE.search(img.alt or ""):
            p += 1.5
        if img.from_css:
            p += 0.3
        if img.src.startswith("data:"):
            p += 0.5
        if img.width and img.height:
            if img.width < 50 or img.height < 16:
                p -= 5.0
            ratio = img.width / max(1, img.height)
            if ratio >= 2.5:
                p += 1.0  # 가로형 배너
            if img.width * img.height >= 200 * 150:
                p += 0.5
        loc = img.locator.lower()
        if any(k in loc for k in ("content", "board", "view", "article", "bbs", "cont", "txt", "post")):
            p += 0.8
        if SKIP_NAME_RE.search(name):
            p -= 3.0
        return p

    def enrich(self, page: PageContent, ctx: Any) -> dict[str, Any]:
        cfg = ctx.config
        max_images = int(cfg.get("ocr.max_images_per_page", 10))
        min_w = int(cfg.get("ocr.min_width", 60))
        min_h = int(cfg.get("ocr.min_height", 18))
        max_side = int(cfg.get("ocr.max_side", 1280))
        min_conf = float(cfg.get("ocr.min_confidence", 0.5))
        gif_frames = max(1, int(cfg.get("ocr.gif_frames", 2)))
        min_remaining = float(cfg.get("ocr.min_remaining_sec", 0.8))
        img_max_bytes = int(cfg.get("network.image_max_bytes", 3_000_000))
        cache = ctx.services.cache

        # 후보 정리 (중복 src 제거, 우선순위 정렬)
        seen: set[str] = set()
        candidates: list[tuple[float, ImageInfo]] = []
        for img in page.images:
            key = img.src[:300]
            if key in seen or img.src.lower().endswith((".svg", ".ico")) or "image/svg" in img.src[:40]:
                continue
            seen.add(key)
            pr = self._priority(img, page)
            if pr <= -3:
                continue
            candidates.append((pr, img))
        candidates.sort(key=lambda x: -x[0])
        stats = {"candidates": len(candidates), "ocr": 0, "cached": 0, "skipped_time": 0, "failed": 0, "added": 0}
        start = time.monotonic()
        done_hashes: set[str] = set()
        for pr, img in candidates[:max_images]:
            ctx.check_cancelled()
            if ctx.remaining() < max(min_remaining, self.avg_sec):
                stats["skipped_time"] += 1
                continue
            data = img.data
            if data is None:
                timeout = max(1.0, min(8.0, ctx.remaining() - min_remaining))
                data = fetch_image_bytes(img.src, ctx.services, img_max_bytes, timeout)
            if not data:
                stats["failed"] += 1
                continue
            digest = hashlib.sha1(data).hexdigest()
            if digest in done_hashes:
                continue
            done_hashes.add(digest)
            ckey = make_key(digest, self.model_tag, max_side, gif_frames)
            cached = cache.get("ocr", ckey)
            if cached is not None:
                lines = cached
                stats["cached"] += 1
            else:
                frames = decode_frames(data, max_side=max_side, max_frames=gif_frames)
                if not frames:
                    stats["failed"] += 1
                    continue
                h, w = frames[0].shape[:2]
                if (w < min_w or h < min_h) and pr < 100:
                    continue
                lines = []
                t0 = time.monotonic()
                for fr in frames:
                    res = self.pool.recognize(fr, timeout=max(0.1, ctx.remaining() - min_remaining))
                    if res is None:
                        stats["skipped_time"] += 1
                        break
                    lines.extend([[l.text, round(l.score, 4)] for l in res])
                dt = time.monotonic() - t0
                self.avg_sec = 0.7 * self.avg_sec + 0.3 * (dt / max(1, len(frames)))
                stats["ocr"] += 1
                cache.set("ocr", ckey, lines)
            texts, confs = [], []
            for text, score in lines:
                if score >= min_conf and text.strip() and text not in texts:
                    texts.append(text)
                    confs.append(score)
            if texts:
                stats["added"] += 1
                page.add_segment(
                    "\n".join(texts), SegmentSource.OCR,
                    locator=img.src if not img.src.startswith("data:") else f"data-uri:{digest[:10]}",
                    technique="ocr" + ("+hidden" if img.hidden else "") + ("+ext-link" if img.link_external else ""),
                    confidence=sum(confs) / len(confs),
                    meta={"alt": img.alt, "link": img.link_href or "", "image_hidden": img.hidden},
                )
        stats["ms"] = round((time.monotonic() - start) * 1000, 1)
        page.extra["ocr"] = stats
        return stats
