"""sLLM 연동 테스트 (초소형 무작위 GGUF 사용 - 판정 품질이 아니라 연동 경로를 검증)."""

import pytest

pytest.importorskip("llama_cpp", reason="llama-cpp-python 미설치")
pytest.importorskip("gguf", reason="gguf 미설치")

from nuriguard.core.models import Target, TargetKind  # noqa: E402
from nuriguard.core.pipeline import Engine  # noqa: E402
from nuriguard.llm.backend import LlamaCppBackend  # noqa: E402
from nuriguard.llm.prompts import CHOICES, SYSTEM_PROMPT, probs_to_result  # noqa: E402

from .tiny_gguf import make_tiny_llama  # noqa: E402


@pytest.fixture(scope="module")
def tiny_model(tmp_path_factory):
    return make_tiny_llama(tmp_path_factory.mktemp("llm") / "tiny.gguf")


@pytest.mark.parametrize("isolate", [False, True])
def test_backend_classify(tiny_model, isolate):
    b = LlamaCppBackend(tiny_model, n_ctx=1024, n_threads=2, isolate=isolate)
    b.start()
    r = b.classify(SYSTEM_PROMPT, "테스트 페이지 내용", list(CHOICES), timeout=60)
    assert r["ok"], r
    assert set(r["probs"]) == set(CHOICES)
    assert abs(sum(r["probs"].values()) - 1.0) < 1e-6
    p, cat, top = probs_to_result(r["probs"])
    assert 0.0 <= p <= 1.0 and top in CHOICES
    r2 = b.classify(SYSTEM_PROMPT, "테스트 페이지 내용 2", list(CHOICES), timeout=60)
    assert r2["ok"] and r2.get("reused_tokens", 0) > 0  # 시스템 프롬프트 KV 캐시 재사용
    b.close()


def test_bad_model_disables_cleanly(tmp_path):
    bad = tmp_path / "bad.gguf"
    bad.write_bytes(b"not a model")
    b = LlamaCppBackend(bad, isolate=True)
    r = b.classify(SYSTEM_PROMPT, "x", list(CHOICES), timeout=30)
    assert not r["ok"] and r.get("disabled")
    b.close()


def test_verifier_in_pipeline(config, tiny_model):
    cfg = config.copy({"llm": {"enabled": True, "model_path": str(tiny_model), "isolate_process": False,
                               "gray_zone": [0.0, 1.0], "min_remaining_sec": 0}})
    eng = Engine(cfg, only=["keyword", "llm_verifier"])
    st = eng.prepare()
    assert st["llm_verifier"].available, st["llm_verifier"].reason
    res, _ = eng.scan_target(Target(TargetKind.RAW_TEXT, "", raw_text="토토 안내"))
    v = res.detector_results.get("llm_verifier")
    assert v is not None and not v.error, v
    assert res.llm_probability is not None
    eng.close()


def test_site_audit_gray_candidates_verified_by_llm(tiny_model, tmp_path):
    """사이트 점검: 애매한 후보 문구만 sLLM 으로 재확인 (탐지 완료 전, 시간 예산 안)."""
    from nuriguard.config import Config
    from nuriguard.site.auditor import SiteAuditor
    from nuriguard.site.model import ElementFinding

    cfg = Config()
    cfg.set_runtime("llm.model_path", str(tiny_model))
    cfg.set_runtime("llm.n_ctx", 1024)
    cfg.set_runtime("llm.isolate_process", False)
    cfg.set_runtime("audit.llm_threshold", 0.0)  # 무작위 모델이므로 확률과 무관하게 확인되도록
    aud = SiteAuditor(cfg)
    aud.prepare()
    assert aud.llm is not None and aud.llm.available(wait=60)
    gray = ElementFinding(technique="OFFSCREEN", evidence="회원 가입 이벤트 상담 문의", frame=0, element=1,
                          location="div.x", url="http://x/", detail={"gray": True})
    sure = ElementFinding(technique="JAMO", evidence="ㅋㅏㅈㅣㄴㅗ", frame=0, element=2, location="p.y", url="http://x/",
                          detail={"gray": False})
    import time

    out = aud._verify_gray([gray, sure], time.monotonic(), None)
    assert sure in out and gray in out
    assert "llm" in gray.detail and gray.detail["gray"] is False
    aud.close()
