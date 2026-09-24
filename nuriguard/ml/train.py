"""정답 데이터셋으로 n-gram ML 분류기 학습.

데이터셋 형식은 검증과 동일합니다 (labels.csv 폴더 / positive·negative 폴더 / JSONL 텍스트).
HTML 은 보이는 본문·숨김 영역·제목 등을, 이미지 파일은 (선택 시) OCR 텍스트를 학습 텍스트로 사용합니다.
학습 결과는 ``data/models/ngram.npz`` 에 저장되며 ML 분류기 탐지기가 자동으로 사용합니다.
"""

from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import Any, Callable

from .. import app_paths
from ..core.context import DetectionContext, Services
from ..core.models import SegmentSource, TargetKind
from ..evaluation.dataset import Dataset, load_dataset
from ..loaders import load_target
from .ngram_model import NgramLogReg, evaluate_binary

log = logging.getLogger("nuriguard.train")

TEXT_SOURCES = (
    SegmentSource.TITLE, SegmentSource.META, SegmentSource.VISIBLE, SegmentSource.HIDDEN, SegmentSource.COMMENT,
    SegmentSource.OCR, SegmentSource.PLAIN, SegmentSource.CLOAKED, SegmentSource.ATTACHMENT,
)


def default_output_path() -> Path:
    return app_paths.data_dir() / "models" / "ngram.npz"


def dataset_texts(
    dataset: Dataset,
    config: Any,
    services: Services | None = None,
    use_ocr: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[tuple[str, int]]:
    services = services or Services(config)
    ocr = None
    if use_ocr:
        try:
            from ..core.context import SetupEnv
            from ..enrichers.ocr import OcrEnricher

            ocr = OcrEnricher()
            ocr.setup(SetupEnv(config=config, services=services, log=log))
        except Exception as exc:
            log.warning("OCR 을 사용할 수 없어 텍스트만 학습합니다: %s", exc)
            ocr = None
    out: list[tuple[str, int]] = []
    n = len(dataset.items)
    for i, target in enumerate(dataset.items, 1):
        if progress:
            progress(i, n, target.display)
        if target.kind == TargetKind.RAW_TEXT:
            out.append((target.raw_text or "", int(target.label or 0)))
            continue
        try:
            page = load_target(target, config, services)
            if ocr is not None and page.images:
                ctx = DetectionContext(config, services, log, deadline=None)
                ocr.enrich(page, ctx)
            text = page.text(TEXT_SOURCES)
        except Exception as exc:
            log.warning("학습 텍스트 추출 실패 %s: %s", target.display, exc)
            continue
        if text.strip():
            out.append((text[:100000], int(target.label or 0)))
    return out


def train_ngram(
    source: str | Path | Dataset,
    config: Any,
    out_path: str | Path | None = None,
    epochs: int = 300,
    use_ocr: bool = False,
    holdout: float = 0.2,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    dataset = source if isinstance(source, Dataset) else load_dataset(source)
    pairs = dataset_texts(dataset, config, use_ocr=use_ocr, progress=progress)
    if len(pairs) < 4 or len({y for _, y in pairs}) < 2:
        raise ValueError("학습에는 불법/정상 예시가 각각 2건 이상 필요합니다.")
    rng = random.Random(42)
    idx = list(range(len(pairs)))
    rng.shuffle(idx)
    metrics = None
    if holdout > 0 and len(pairs) >= 25:
        n_test = max(5, int(len(pairs) * holdout))
        test_idx, train_idx = idx[:n_test], idx[n_test:]
        m = NgramLogReg()
        m.fit([pairs[i][0] for i in train_idx], [pairs[i][1] for i in train_idx], epochs=epochs)
        probs = [m.predict_chunks(pairs[i][0])[0] for i in test_idx]
        metrics = evaluate_binary([pairs[i][1] for i in test_idx], probs)
        metrics["n_test"] = len(test_idx)
    model = NgramLogReg()
    report = model.fit([t for t, _ in pairs], [y for _, y in pairs], epochs=epochs)
    model.meta["dataset"] = dataset.name
    if metrics:
        model.meta["holdout"] = metrics
    path = Path(out_path) if out_path else default_output_path()
    model.save(path)
    return {
        "model_path": str(path),
        "n_train": report.n_train,
        "n_pos": report.n_pos,
        "seconds": round(report.seconds, 2),
        "holdout": metrics,
    }
