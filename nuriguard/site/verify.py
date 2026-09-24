"""애매한(gray) 후보 문구의 sLLM 재확인.

점검 중에는 키워드 점수가 기준에 조금 못 미치는 문구를 '후보'로만 모아 두고,
모든 페이지 탐색이 끝난 뒤 한꺼번에 sLLM(GGUF, CPU)으로 확인합니다.
같은 문구는 한 번만 추론하고, 전체 시간 예산을 넘기면 남은 후보는 제외합니다.
모델이 없으면 후보는 결과에 넣지 않습니다(정확도 우선).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from ..llm.prompts import ANSWER_GUIDE, CHOICES, SYSTEM_PROMPT, probs_to_result

log = logging.getLogger("nuriguard.site.verify")

CONTEXT_LABELS = {
    "hidden": "화면에서 숨겨진 문구",
    "obfuscated": "글자를 변형한 문구",
    "visible": "화면에 보이는 문구",
    "attribute": "HTML 속성값",
    "comment": "HTML 주석",
    "ocr": "이미지에서 읽은 글자",
    "link": "링크",
}


def build_text_prompt(text: str, context: str, normalized: str = "", max_chars: int = 600) -> str:
    text = " ".join((text or "").split())[:max_chars]
    lines = [f"[검사 대상: 공공기관 웹사이트의 {CONTEXT_LABELS.get(context, '문구')}]", text]
    if normalized and normalized != text:
        lines.append(f"[변형을 풀어 쓴 문구] {normalized[:max_chars]}")
    lines.append("")
    lines.append(ANSWER_GUIDE)
    return "\n".join(lines)


class LlmTextVerifier:
    """백엔드는 Services 의 'llm_backend' 를 공유 (다른 기능과 모델을 한 번만 로드)."""

    def __init__(self, config: Any, services: Any) -> None:
        self.config = config
        self.services = services
        self.backend: Any = None
        self.reason = ""
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    def start_async(self) -> None:
        """모델 로드를 백그라운드에서 시작 (점검과 동시에 진행)."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._load, name="llm-load", daemon=True)
        self._thread.start()

    def _load(self) -> None:
        try:
            from ..llm.backend import create_backend

            def make() -> Any:
                backend, reason = create_backend(self.config)
                if backend is None:
                    raise RuntimeError(reason)
                backend.start()
                return backend

            self.backend = self.services.get("llm_backend", make)
        except Exception as exc:
            self.reason = str(exc)
            self.backend = None
            log.info("sLLM 사용 불가: %s", exc)
        finally:
            self._ready.set()

    def available(self, wait: float = 0.0) -> bool:
        if self._thread is None:
            self.start_async()
        self._ready.wait(timeout=max(0.0, wait))
        return self.backend is not None and not getattr(self.backend, "disabled_reason", "")

    def verify(self, items: list[tuple[str, str, str]], budget_sec: float) -> dict[tuple[str, str], tuple[float, str | None]]:
        """items: (text, context, normalized) → {(text, context): (불법광고 확률, 유형)}"""
        out: dict[tuple[str, str], tuple[float, str | None]] = {}
        if not items:
            return out
        if not self.available(wait=min(budget_sec, float(self.config.get("llm.load_wait_sec", 20)))):
            return out
        t0 = time.monotonic()
        timeout = float(self.config.get("llm.timeout_sec", 30))
        for text, context, normalized in items:
            left = budget_sec - (time.monotonic() - t0)
            if left <= 0.5:
                log.info("sLLM 재확인 시간 예산 초과: 남은 후보 %d건 제외", len(items) - len(out))
                break
            key = (text, context)
            if key in out:
                continue
            user = build_text_prompt(text, context, normalized)
            try:
                res = self.backend.classify(SYSTEM_PROMPT, user, list(CHOICES), timeout=min(timeout, left))
            except Exception as exc:  # pragma: no cover
                log.debug("sLLM 오류: %s", exc)
                continue
            if not res.get("ok"):
                if res.get("loading"):
                    time.sleep(0.2)
                continue
            p, category, _top = probs_to_result(res["probs"])
            out[key] = (float(p), category)
        return out
