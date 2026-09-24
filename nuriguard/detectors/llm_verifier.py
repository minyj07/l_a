"""sLLM 재검증기: 1차 결합 점수가 애매한 구간(gray zone)일 때만 소형 언어모델로 재판정.

CPU 만으로 시간 안에 처리하기 위해
- 애매한 페이지에만 호출 (확실한 정상/불법은 건너뜀)
- 페이지 전체가 아니라 탐지 근거·OCR·숨김 텍스트 위주로 짧은 프롬프트 구성
- 텍스트 생성 없이 '다음 한 글자' 확률만 계산 (1회 추론)
- 같은 입력은 캐시
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..core.cache import make_key
from ..core.categories import category_label
from ..core.detector import PluginUnavailable, Verifier
from ..core.models import AggregateResult, DetectorResult, Finding, PageContent
from ..llm.prompts import CHOICES, SYSTEM_PROMPT, build_user_prompt, probs_to_result


class LlmVerifier(Verifier):
    id = "llm_verifier"
    name = "sLLM 재검증 (CPU)"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "1차 점수가 애매한 페이지만 소형 언어모델(GGUF, llama.cpp CPU 추론)로 다시 판정해 "
        "예방 캠페인 글 같은 오탐과 변형 광고 미탐을 줄입니다. 모델은 models/llm 폴더의 .gguf 파일을 사용합니다."
    )
    default_weight = 0.6
    cost = "high"
    requires = ("llama_cpp",)

    def setup(self, env: Any) -> None:
        from ..llm.backend import create_backend

        def make() -> Any:
            backend, reason = create_backend(env.config)
            if backend is None:
                raise PluginUnavailable(reason)
            backend.start()
            return backend

        try:
            self.backend = env.services.get("llm_backend", make)
        except PluginUnavailable:
            raise
        except Exception as exc:
            raise PluginUnavailable(f"sLLM 초기화 실패: {exc}") from exc

    def should_verify(self, prelim: AggregateResult, ctx: Any) -> bool:
        if getattr(self.backend, "disabled_reason", ""):
            return False
        lo, hi = ctx.config.get("llm.gray_zone", [0.15, 0.85])
        if not (float(lo) <= prelim.score <= float(hi)):
            return False
        return ctx.remaining() >= float(ctx.config.get("llm.min_remaining_sec", 2.0))

    def verify(self, page: PageContent, prelim: AggregateResult, ctx: Any) -> DetectorResult:
        max_chars = int(ctx.config.get("llm.max_input_chars", 1200))
        user = build_user_prompt(page, prelim, ctx.shared.get("detector_results"), max_chars=max_chars)
        choices = list(CHOICES)
        info = self.backend.info() if hasattr(self.backend, "info") else {}
        key = make_key(info.get("model", ""), info.get("backend", ""), SYSTEM_PROMPT, user)
        cached = ctx.services.cache.get("llm", key)
        res = cached
        if res is None:
            timeout = min(float(ctx.config.get("llm.timeout_sec", 30)), max(0.5, ctx.remaining() - 0.3))
            res = self.backend.classify(SYSTEM_PROMPT, user, choices, timeout=timeout)
            if res.get("ok"):
                ctx.services.cache.set("llm", key, {"ok": True, "probs": res["probs"], "elapsed": res.get("elapsed", 0)})
        if not res.get("ok"):
            return DetectorResult(detector=self.id, skipped=True, skip_reason=str(res.get("error", "실패")),
                                  meta={"loading": bool(res.get("loading"))})
        p_illegal, category, top = probs_to_result(res["probs"])
        verdict = "불법광고" if p_illegal >= 0.5 else "정상"
        return DetectorResult(
            detector=self.id,
            score=p_illegal,
            category=category if p_illegal >= 0.5 else None,
            category_scores={category: p_illegal} if category and p_illegal >= 0.5 else {},
            findings=[
                Finding(
                    detector=self.id,
                    category=category or "other",
                    score=round(p_illegal, 3),
                    message=f"sLLM 판정: {verdict} (불법광고 확률 {p_illegal:.2f}"
                    + (f", 유형 {category_label(category)}" if category and p_illegal >= 0.5 else "") + ")",
                    source="llm",
                )
            ],
            meta={
                "probs": {k: round(v, 4) for k, v in res["probs"].items()},
                "top_choice": top,
                "elapsed_sec": round(float(res.get("elapsed", 0.0)), 3),
                "cached": cached is not None,
                "prompt_chars": len(user),
                "prompt_tokens": res.get("n_prompt_tokens"),
            },
        )
