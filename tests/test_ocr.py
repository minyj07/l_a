"""OCR 테스트. 한국어 모델(models/ocr/rec_korean.onnx)이 있으면 한글 배너 인식까지 검증."""

import pytest

from nuriguard import app_paths
from nuriguard.core.models import Target, TargetKind
from nuriguard.core.pipeline import Engine

from .conftest import DEMO

ocr_lib = pytest.importorskip("rapidocr", reason="rapidocr 미설치")


def _korean_model_available() -> bool:
    return (app_paths.models_dir() / "ocr" / "rec_korean.onnx").exists()


def test_ocr_pipeline_runs_on_banner(config):
    cfg = config.copy({"ocr": {"enabled": True}})
    eng = Engine(cfg, only=["ocr", "keyword"])
    st = eng.prepare()
    assert st["ocr"].available, st["ocr"].reason
    res, page = eng.scan_target(Target(TargetKind.IMAGE_FILE, str(DEMO / "images" / "pos_banner.png")))
    ocr_text = page.text() if page else ""
    assert "CASINO" in ocr_text.upper() or "카지노" in ocr_text
    eng.close()


@pytest.mark.skipif(not _korean_model_available(), reason="한국어 OCR 모델 없음 (packaging/download_models.py --ocr)")
def test_korean_banner_detected(config):
    cfg = config.copy({"ocr": {"enabled": True}})
    eng = Engine(cfg)
    eng.prepare()
    res, page = eng.scan_target(Target(TargetKind.IMAGE_FILE, str(DEMO / "images" / "pos_banner.png")))
    assert "카지노" in page.text(), page.text()
    assert res.is_illegal and res.category == "gambling", res.to_dict()
    res2, _ = eng.scan_target(Target(TargetKind.IMAGE_FILE, str(DEMO / "images" / "neg_banner.png")))
    assert not res2.is_illegal
    res3, _ = eng.scan_target(Target(TargetKind.HTML_FILE, str(DEMO / "pages" / "pos_banner_image.html")))
    assert res3.is_illegal
    eng.close()
