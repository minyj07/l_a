"""실행 환경 진단: CPU/메모리/AVX2, 구성요소(OCR·sLLM) 상태, 속도 측정과 권장 모드.

평가 PC(GPU 없음)에서 제한 시간 안에 처리할 수 있는 설정을 고르는 데 사용합니다.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__, app_paths


def _ram_bytes() -> tuple[int | None, int | None]:
    try:
        if sys.platform.startswith("win"):
            class MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMSTAT()
            st.dwLength = ctypes.sizeof(MEMSTAT)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))  # type: ignore[attr-defined]
            return int(st.ullTotalPhys), int(st.ullAvailPhys)
        info = {}
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0]) * 1024
        return info.get("MemTotal"), info.get("MemAvailable")
    except Exception:
        return None, None


def _cpu_name() -> str:
    try:
        if sys.platform.startswith("win"):
            import winreg

            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        with open("/proc/cpuinfo", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine()


def _avx2() -> bool | None:
    try:
        if sys.platform.startswith("win"):
            # PF_AVX2_INSTRUCTIONS_AVAILABLE = 40
            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))  # type: ignore[attr-defined]
        with open("/proc/cpuinfo", encoding="utf-8", errors="ignore") as fh:
            return " avx2" in fh.read()
    except Exception:
        return None


def system_info() -> dict[str, Any]:
    total, avail = _ram_bytes()
    return {
        "app_version": __version__,
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "python": platform.python_version(),
        "frozen": app_paths.is_frozen(),
        "cpu": _cpu_name(),
        "logical_cores": os.cpu_count(),
        "avx2": _avx2(),
        "ram_total_gb": round(total / 1024**3, 1) if total else None,
        "ram_available_gb": round(avail / 1024**3, 1) if avail else None,
        "app_dir": str(app_paths.app_dir()),
        "data_dir": str(app_paths.data_dir()),
        "models_dir": str(app_paths.models_dir()),
    }


def component_status(config: Any) -> dict[str, Any]:
    from .llm.backend import find_model, llama_cpp_available

    out: dict[str, Any] = {}
    try:
        import rapidocr  # noqa: F401

        ocr_lib = "rapidocr " + getattr(__import__("rapidocr"), "__version__", "")
    except ImportError:
        try:
            import rapidocr_onnxruntime  # noqa: F401

            ocr_lib = "rapidocr_onnxruntime"
        except ImportError:
            ocr_lib = ""
    det = app_paths.resolve_model_path(config.get("ocr.det_model", ""))
    rec = app_paths.resolve_model_path(config.get("ocr.rec_model", ""))
    out["ocr"] = {
        "library": ocr_lib or "없음",
        "enabled": bool(config.get("ocr.enabled", True)),
        "det_model": str(det) if det and det.exists() else "(라이브러리 기본)",
        "korean_rec_model": str(rec) if rec and rec.exists() else "없음 - 한글 인식률 낮음",
    }
    model = find_model(config)
    out["llm"] = {
        "library": "llama-cpp-python" if llama_cpp_available() else "없음",
        "enabled": bool(config.get("llm.enabled", True)),
        "model": str(model) if model else "없음 (models/llm/*.gguf)",
        "model_size_mb": round(Path(model).stat().st_size / 1024**2, 1) if model else None,
    }
    try:
        from .ml.ngram_model import NgramLogReg  # noqa: F401
        from .detectors.ngram_classifier import default_model_path

        mp = default_model_path()
        out["ngram"] = {"model": str(mp) if mp else "없음 (검증 탭에서 학습 필요)"}
    except Exception as exc:  # pragma: no cover
        out["ngram"] = {"model": f"오류: {exc}"}
    return out


def benchmark(config: Any, services: Any = None, with_llm: bool = True) -> dict[str, Any]:
    """간단한 속도 측정 (초)."""
    from .core.context import Services
    from .evaluation.validator import fixture_pages

    services = services or Services(config)
    res: dict[str, Any] = {}
    t0 = time.perf_counter()
    pages = fixture_pages(config)
    res["html_parse_ms"] = round((time.perf_counter() - t0) * 1000 / max(1, len(pages)), 2)
    km = services.keywords
    text = pages[0][2].text() * 20
    t0 = time.perf_counter()
    for _ in range(5):
        km.analyze_text(text)
    res["keyword_ms_per_10kchars"] = round((time.perf_counter() - t0) * 1000 / 5 / max(1, len(text) / 10000), 2)

    try:
        import numpy as np
        from PIL import Image, ImageDraw

        from .enrichers.ocr_backends import OcrPool

        img = Image.new("RGB", (640, 160), (250, 250, 250))
        d = ImageDraw.Draw(img)
        d.text((20, 40), "SAMPLE BANNER TEXT 2026", fill=(20, 20, 20))
        d.text((20, 90), "OCR SPEED TEST 12345", fill=(20, 20, 20))
        arr = np.asarray(img.resize((1280, 320)))
        t0 = time.perf_counter()
        pool = services.get("ocr_pool", lambda: OcrPool(config))
        res["ocr_init_sec"] = round(time.perf_counter() - t0, 3)
        pool.recognize(arr)
        t0 = time.perf_counter()
        for _ in range(3):
            pool.recognize(arr)
        res["ocr_sec_per_image"] = round((time.perf_counter() - t0) / 3, 3)
        res["ocr_info"] = getattr(pool, "info", {})
    except Exception as exc:
        res["ocr_error"] = f"{type(exc).__name__}: {exc}"

    if with_llm and config.get("llm.enabled", True):
        try:
            from .llm.backend import create_backend
            from .llm.prompts import CHOICES, SYSTEM_PROMPT

            backend, reason = services.peek("llm_backend"), ""
            if backend is None:
                backend, reason = create_backend(config)
                if backend is not None:
                    services.set("llm_backend", backend)  # 탐지 단계와 같은 모델 프로세스를 공유
            if backend is None:
                res["llm_error"] = reason
            else:
                backend.start()
                user = "다음은 공공기관 웹사이트 한 페이지에서 추출한 내용입니다.\n[본문] 2026년 문화행사 개최 안내입니다.\n답:"
                t0 = time.perf_counter()
                r = backend.classify(SYSTEM_PROMPT, user, list(CHOICES), timeout=120)
                res["llm_first_sec"] = round(time.perf_counter() - t0, 3)
                t0 = time.perf_counter()
                r = backend.classify(SYSTEM_PROMPT, user + " ", list(CHOICES), timeout=60)
                res["llm_sec"] = round(time.perf_counter() - t0, 3)
                res["llm_ok"] = bool(r.get("ok"))
                if not r.get("ok"):
                    res["llm_error"] = r.get("error")
                res["llm_info"] = backend.info()
        except Exception as exc:
            res["llm_error"] = f"{type(exc).__name__}: {exc}"
    return res


def recommend(info: dict[str, Any], bench: dict[str, Any]) -> dict[str, Any]:
    cores = int(info.get("logical_cores") or 2)
    ram = float(info.get("ram_total_gb") or 8)
    ocr_s = float(bench.get("ocr_sec_per_image") or 0.8)
    llm_s = bench.get("llm_sec")
    rec: dict[str, Any] = {"workers": max(1, min(4, cores // 2 or 1))}
    if llm_s is None or bench.get("llm_error"):
        rec["mode"] = "balanced" if ocr_s < 1.0 else "fast"
        rec["llm_enabled"] = False
    elif float(llm_s) <= 3.0 and ram >= 8:
        rec["mode"] = "balanced"
        rec["llm_enabled"] = True
    else:
        rec["mode"] = "fast"
        rec["llm_enabled"] = False
    rec["ocr_max_images"] = int(max(2, min(12, 6.0 / max(0.15, ocr_s))))
    rec["reason"] = (
        f"OCR 이미지당 {ocr_s:.2f}초"
        + (f", sLLM 1회 {float(llm_s):.2f}초" if llm_s is not None else ", sLLM 사용 불가")
        + f", 논리 코어 {cores}개, RAM {ram:.0f}GB"
    )
    return rec
