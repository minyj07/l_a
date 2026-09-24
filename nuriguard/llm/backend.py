"""sLLM 백엔드.

- ``LlamaCppBackend``: 내장 llama.cpp(GGUF) 엔진. 기본은 별도 프로세스에서 실행(격리).
- ``OpenAICompatBackend``: OpenAI 호환 서버(llama-server, Ollama, LM Studio 등) 사용.

모델 파일 위치: 설정 ``llm.model_path`` 또는 ``models/llm/*.gguf`` 중 첫 번째 파일.
"""

from __future__ import annotations

import itertools
import logging
import multiprocessing as mp
import threading
import time
from pathlib import Path
from typing import Any

from .. import app_paths

log = logging.getLogger("nuriguard.llm")


def find_model(config: Any) -> Path | None:
    configured = app_paths.resolve_model_path(config.get("llm.model_path", ""))
    if configured is not None:
        return configured if configured.exists() else None
    llm_dir = app_paths.models_dir() / "llm"
    if llm_dir.is_dir():
        files = sorted(llm_dir.glob("*.gguf"), key=lambda p: p.name.lower())
        if files:
            return files[0]
    return None


def llama_cpp_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("llama_cpp") is not None
    except Exception:
        return False


class LlmBackend:
    name = "base"

    def start(self) -> None:
        pass

    def classify(self, system: str, user: str, choices: list[str], timeout: float) -> dict[str, Any]:
        raise NotImplementedError

    def info(self) -> dict[str, Any]:
        return {"backend": self.name}

    def close(self) -> None:
        pass


class LlamaCppBackend(LlmBackend):
    name = "llama_cpp"

    def __init__(self, model_path: Path, n_ctx: int = 2048, n_threads: int = 0, isolate: bool = True) -> None:
        self.model_path = str(model_path)
        self.n_ctx = n_ctx
        self.n_threads = n_threads
        self.isolate = isolate
        self._lock = threading.Lock()
        self._proc: Any = None
        self._conn: Any = None
        self._ready = False
        self._ready_event = threading.Event()
        self._info: dict[str, Any] = {"backend": self.name, "model": Path(model_path).name}
        self._inproc: Any = None
        self._ids = itertools.count(1)
        self.failures = 0
        self.disabled_reason = ""

    # ------------------------------------------------------------------
    def start(self) -> None:
        """모델 로드를 백그라운드에서 시작 (첫 요청 대기 시간 단축)."""
        if self.isolate:
            with self._lock:
                self._spawn()
        else:
            threading.Thread(target=self._load_inproc, daemon=True).start()

    def _load_inproc(self) -> None:
        with self._lock:
            if self._inproc is None and not self.disabled_reason:
                try:
                    from .worker import LlamaClassifier

                    self._inproc = LlamaClassifier(self.model_path, self.n_ctx, self.n_threads)
                    self._info.update(self._inproc.info())
                    self._ready = True
                except Exception as exc:
                    self.disabled_reason = f"모델 로드 실패: {exc}"
                finally:
                    self._ready_event.set()

    def _spawn(self) -> None:
        if self._proc is not None and self._proc.is_alive():
            return
        if self.disabled_reason:
            return
        from .worker import worker_main

        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=worker_main, args=(child, self.model_path, self.n_ctx, self.n_threads),
                           daemon=True, name="nuriguard-llm")
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent
        self._ready = False
        self._ready_event.clear()

    def _await_ready(self, timeout: float) -> bool:
        if self._ready:
            return True
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._conn.poll(0.1):
                try:
                    msg = self._conn.recv()
                except (EOFError, OSError):
                    msg = {"ok": False, "error": "LLM 프로세스가 비정상 종료되었습니다."}
                if msg.get("ready"):
                    self._ready = True
                    self._info.update(msg.get("info") or {})
                    return True
                self.disabled_reason = msg.get("error") or "모델 로드 실패"
                log.warning("sLLM 모델 로드 실패: %s", self.disabled_reason)
                self._kill()
                return False
            if not self._proc.is_alive():
                self.disabled_reason = f"LLM 프로세스가 종료되었습니다 (종료 코드 {self._proc.exitcode}). CPU 호환성(AVX2) 또는 모델 파일을 확인하세요."
                self._kill()
                return False
        return False

    def _kill(self) -> None:
        try:
            if self._proc is not None and self._proc.is_alive():
                self._proc.terminate()
                self._proc.join(2)
        except Exception:
            pass
        self._proc, self._conn, self._ready = None, None, False

    # ------------------------------------------------------------------
    def classify(self, system: str, user: str, choices: list[str], timeout: float) -> dict[str, Any]:
        if self.disabled_reason:
            return {"ok": False, "error": self.disabled_reason, "disabled": True}
        if not self.isolate:
            if self._inproc is None:
                self._load_inproc()
            if self._inproc is None:
                return {"ok": False, "error": self.disabled_reason or "모델 없음", "disabled": True}
            if not self._lock.acquire(timeout=max(0.05, timeout)):
                return {"ok": False, "error": "sLLM 대기 시간 초과", "timeout": True}
            try:
                return self._inproc.classify(system, user, choices)
            finally:
                self._lock.release()

        start = time.monotonic()
        if not self._lock.acquire(timeout=max(0.05, timeout)):
            return {"ok": False, "error": "sLLM 대기 시간 초과", "timeout": True}
        try:
            self._spawn()
            if self._proc is None:
                return {"ok": False, "error": self.disabled_reason or "LLM 프로세스를 시작할 수 없습니다.", "disabled": True}
            remaining = timeout - (time.monotonic() - start)
            # 모델 로딩이 아직 끝나지 않았으면 이번 대상은 건너뛰고(로딩은 계속 진행) 다음 대상부터 사용
            if not self._await_ready(max(0.1, remaining)):
                if self.disabled_reason:
                    return {"ok": False, "error": self.disabled_reason, "disabled": True}
                return {"ok": False, "error": "sLLM 모델 로딩 중", "loading": True}
            req_id = next(self._ids)
            self._conn.send({"cmd": "classify", "id": req_id, "system": system, "user": user, "choices": choices})
            remaining = max(0.5, timeout - (time.monotonic() - start))
            if not self._conn.poll(remaining):
                # 추론이 너무 오래 걸리면 프로세스를 재시작 (다음 요청에서 다시 로드)
                self.failures += 1
                self._kill()
                return {"ok": False, "error": f"sLLM 추론 시간 초과({remaining:.1f}초)", "timeout": True}
            try:
                res = self._conn.recv()
            except (EOFError, OSError):
                self.failures += 1
                self._kill()
                if self.failures >= 3:
                    self.disabled_reason = "LLM 프로세스가 반복적으로 종료되어 비활성화했습니다."
                return {"ok": False, "error": "LLM 프로세스가 비정상 종료되었습니다."}
            return res
        finally:
            self._lock.release()

    def info(self) -> dict[str, Any]:
        d = dict(self._info)
        d.update({"isolated_process": self.isolate, "ready": self._ready, "disabled_reason": self.disabled_reason})
        return d

    def close(self) -> None:
        try:
            if self._conn is not None:
                self._conn.send({"cmd": "stop"})
        except Exception:
            pass
        if self._proc is not None:
            self._proc.join(1)
        self._kill()


class OpenAICompatBackend(LlmBackend):
    name = "openai"

    def __init__(self, base_url: str, model: str = "", api_key: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key

    def classify(self, system: str, user: str, choices: list[str], timeout: float) -> dict[str, Any]:
        import requests

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {
            "model": self.model or "local",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": 1,
            "temperature": 0,
            "logprobs": True,
            "top_logprobs": 20,
        }
        t0 = time.time()
        try:
            r = requests.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except Exception as exc:
            return {"ok": False, "error": f"OpenAI 호환 서버 요청 실패: {exc}"}
        choice = (data.get("choices") or [{}])[0]
        probs: dict[str, float] = {}
        try:
            import math

            for item in choice["logprobs"]["content"][0]["top_logprobs"]:
                tok = str(item.get("token", "")).strip()
                if tok in choices:
                    probs[tok] = probs.get(tok, 0.0) + math.exp(float(item["logprob"]))
        except (KeyError, IndexError, TypeError):
            probs = {}
        if not probs:
            text = str((choice.get("message") or {}).get("content") or choice.get("text") or "").strip()
            letter = text[:1].upper()
            if letter in choices:
                probs = {c: (0.9 if c == letter else 0.1 / max(1, len(choices) - 1)) for c in choices}
        if not probs:
            return {"ok": False, "error": "응답에서 선택지를 찾지 못했습니다."}
        return {"ok": True, "probs": probs, "elapsed": time.time() - t0}

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "base_url": self.base_url, "model": self.model}


def create_backend(config: Any) -> tuple[LlmBackend | None, str]:
    """(백엔드, 사용 불가 사유)"""
    if not config.get("llm.enabled", True):
        return None, "설정에서 sLLM 이 꺼져 있습니다."
    kind = str(config.get("llm.backend", "auto") or "auto")
    if kind == "none":
        return None, "sLLM 백엔드가 'none' 입니다."
    if kind == "openai":
        import os

        # 키·주소·모델은 .env(환경변수)가 우선 (소스·설정 파일에 키를 넣지 않도록)
        key_env = str(config.get("llm.openai_api_key_env", "NURIGUARD_LLM_API_KEY") or "NURIGUARD_LLM_API_KEY")
        api_key = os.environ.get(key_env, "") or os.environ.get("OPENAI_API_KEY", "")
        base_url = os.environ.get("NURIGUARD_LLM_BASE_URL", "") or str(config.get("llm.openai_base_url", ""))
        model = os.environ.get("NURIGUARD_LLM_MODEL", "") or str(config.get("llm.openai_model", ""))
        return OpenAICompatBackend(base_url, model, api_key), ""
    model = find_model(config)
    if model is None:
        return None, "GGUF 모델 파일이 없습니다 (models/llm 폴더에 .gguf 파일을 넣으세요)."
    if not llama_cpp_available():
        return None, "llama-cpp-python 라이브러리가 설치되어 있지 않습니다."
    return LlamaCppBackend(
        model,
        n_ctx=int(config.get("llm.n_ctx", 2048)),
        n_threads=int(config.get("llm.n_threads", 0) or 0),
        isolate=bool(config.get("llm.isolate_process", True)),
    ), ""
