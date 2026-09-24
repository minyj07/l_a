"""llama.cpp(GGUF) 추론 코드. 별도 프로세스(기본) 또는 같은 프로세스에서 실행됩니다.

별도 프로세스로 실행하면, 모델/CPU 명령어 호환 문제로 추론 엔진이 비정상 종료되더라도
프로그램 전체는 계속 동작하고 sLLM 단계만 비활성화됩니다.
"""

from __future__ import annotations

import math
import os
import time
import traceback
from typing import Any


class LlamaClassifier:
    """GGUF 모델로 '다음 토큰 확률' 기반 분류를 수행."""

    def __init__(self, model_path: str, n_ctx: int = 2048, n_threads: int = 0) -> None:
        from .._compat import ensure_std_streams

        ensure_std_streams()  # 콘솔 없는 GUI 실행 파일에서도 모델 로드가 실패하지 않도록
        from llama_cpp import Llama  # 무거운 import 는 여기서

        threads = n_threads or max(1, (os.cpu_count() or 4) // 2)
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=threads,
            n_threads_batch=threads,
            n_batch=512,
            logits_all=False,
            verbose=False,
            use_mmap=True,
        )
        self.model_path = model_path
        self.n_ctx = n_ctx
        self.threads = threads
        self._formatter = self._make_formatter()
        self._choice_tokens: dict[str, list[int]] = {}

    # ------------------------------------------------------------------
    def _make_formatter(self) -> Any:
        meta = getattr(self.llm, "metadata", {}) or {}
        template = meta.get("tokenizer.chat_template")
        if not template:
            return None
        try:
            from llama_cpp import llama_chat_format

            model = self.llm._model
            try:
                eos_id = int(meta.get("tokenizer.ggml.eos_token_id", self.llm.token_eos()))
            except (TypeError, ValueError):
                eos_id = self.llm.token_eos()
            try:
                bos_id = int(meta.get("tokenizer.ggml.bos_token_id", self.llm.token_bos()))
            except (TypeError, ValueError):
                bos_id = self.llm.token_bos()
            eos = model.token_get_text(eos_id) if eos_id >= 0 else ""
            bos = model.token_get_text(bos_id) if bos_id >= 0 else ""
            self._thinking = "<think>" in template
            return llama_chat_format.Jinja2ChatFormatter(template=template, eos_token=eos, bos_token=bos)
        except Exception:
            return None

    def format_prompt(self, system: str, user: str) -> tuple[str, bool]:
        """(프롬프트, 특수토큰 포함 여부)"""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if self._formatter is not None:
            try:
                res = self._formatter(messages=messages, enable_thinking=False)
                prompt = res.prompt
                if getattr(self, "_thinking", False) and not prompt.rstrip().endswith("</think>"):
                    prompt += "<think>\n\n</think>\n\n"
                return prompt, True
            except Exception:
                pass
        return f"{system}\n\n{user}\n답: ", False

    def _tokens_for(self, choice: str) -> list[int]:
        if choice in self._choice_tokens:
            return self._choice_tokens[choice]
        ids: list[int] = []
        for variant in (choice, " " + choice):
            toks = self.llm.tokenize(variant.encode("utf-8"), add_bos=False, special=False)
            if toks:
                if toks[0] not in ids:
                    ids.append(toks[0])
        self._choice_tokens[choice] = ids
        return ids

    def _last_logits(self) -> Any:
        import numpy as np
        import llama_cpp

        n_vocab = self.llm.n_vocab()
        ctx = self.llm._ctx.ctx
        ptr = None
        try:
            ptr = llama_cpp.llama_get_logits_ith(ctx, -1)
        except Exception:
            ptr = None
        if not ptr:
            ptr = llama_cpp.llama_get_logits(ctx)
        return np.ctypeslib.as_array(ptr, shape=(n_vocab,)).copy()

    def classify(self, system: str, user: str, choices: list[str]) -> dict[str, Any]:
        t0 = time.time()
        prompt, has_special = self.format_prompt(system, user)
        tokens = self.llm.tokenize(prompt.encode("utf-8"), add_bos=not has_special, special=True)
        max_prompt = self.n_ctx - 8
        if len(tokens) > max_prompt:
            # 앞쪽(시스템 프롬프트)과 뒤쪽(답변 안내)을 살리고 가운데를 잘라냄
            head = tokens[: max_prompt // 3]
            tail = tokens[-(max_prompt - len(head)):]
            tokens = head + tail
        # 이전 요청과 공통 접두부(시스템 프롬프트)는 KV 캐시를 재사용
        prev = list(self.llm.input_ids[: self.llm.n_tokens]) if self.llm.n_tokens > 0 else []
        prefix = 0
        for a, b in zip(prev, tokens[:-1]):
            if a != b:
                break
            prefix += 1
        if prefix > 0:
            self.llm.n_tokens = prefix
        else:
            self.llm.reset()
        self.llm.eval(tokens[prefix:])
        logits = self._last_logits()
        scores: dict[str, float] = {}
        for c in choices:
            ids = self._tokens_for(c)
            if ids:
                scores[c] = max(float(logits[i]) for i in ids)
        if not scores:
            return {"ok": False, "error": "선택지 토큰을 찾지 못했습니다."}
        m = max(scores.values())
        exp = {k: math.exp(v - m) for k, v in scores.items()}
        z = sum(exp.values())
        probs = {k: v / z for k, v in exp.items()}
        return {
            "ok": True,
            "probs": probs,
            "n_prompt_tokens": len(tokens),
            "reused_tokens": prefix,
            "elapsed": time.time() - t0,
        }

    def info(self) -> dict[str, Any]:
        meta = getattr(self.llm, "metadata", {}) or {}
        return {
            "model": os.path.basename(self.model_path),
            "arch": meta.get("general.architecture", ""),
            "name": meta.get("general.name", ""),
            "n_ctx": self.n_ctx,
            "threads": self.threads,
            "chat_template": self._formatter is not None,
        }


def worker_main(conn: Any, model_path: str, n_ctx: int, n_threads: int) -> None:
    """별도 프로세스 진입점: 파이프로 요청을 받아 처리."""
    try:
        clf = LlamaClassifier(model_path, n_ctx=n_ctx, n_threads=n_threads)
        conn.send({"ok": True, "ready": True, "info": clf.info()})
    except Exception as exc:
        try:
            conn.send({"ok": False, "ready": False, "error": f"{type(exc).__name__}: {exc}",
                       "trace": traceback.format_exc()[-2000:]})
        finally:
            return
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        if not msg or msg.get("cmd") == "stop":
            break
        if msg.get("cmd") == "classify":
            try:
                res = clf.classify(msg["system"], msg["user"], list(msg["choices"]))
            except Exception as exc:
                res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            res["id"] = msg.get("id")
            try:
                conn.send(res)
            except (EOFError, OSError):
                break
        elif msg.get("cmd") == "ping":
            conn.send({"ok": True, "pong": True, "id": msg.get("id")})
