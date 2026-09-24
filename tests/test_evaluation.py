import json

import pytest

from nuriguard.evaluation.dataset import load_dataset, parse_label
from nuriguard.evaluation.evaluator import EvalReport, Evaluator, apply_tuning
from nuriguard.evaluation.metrics import best_threshold, binary_metrics, roc_auc

from .conftest import DEMO


def test_metrics_basic():
    y = [1, 1, 0, 0]
    s = [0.9, 0.4, 0.3, 0.1]
    m = binary_metrics(y, s, 0.5)
    assert (m.tp, m.fn, m.tn, m.fp) == (1, 1, 2, 0)
    assert m.precision == 1.0 and m.recall == 0.5
    assert roc_auc(y, s) == 1.0
    t, f1 = best_threshold(y, s)
    assert f1 == 1.0 and 0.3 < t <= 0.4


def test_parse_label():
    assert parse_label("불법") == 1 and parse_label("정상") == 0 and parse_label("1") == 1
    assert parse_label("ad") == 1 and parse_label("0.2") == 0 and parse_label("???") is None


def test_dataset_formats(tmp_path):
    ds = load_dataset(DEMO)
    assert len(ds.items) == 17 and ds.n_pos == 10 and ds.n_neg == 7 and not ds.warnings
    # 폴더 구조
    root = tmp_path / "ds"
    (root / "positive" / "gambling").mkdir(parents=True)
    (root / "negative").mkdir(parents=True)
    (root / "positive" / "gambling" / "a.txt").write_text("바카라사이트", encoding="utf-8")
    (root / "negative" / "b.txt").write_text("공지사항", encoding="utf-8")
    ds2 = load_dataset(root)
    assert {(t.label, t.category) for t in ds2.items} == {(1, "gambling"), (0, None)}
    # JSONL
    j = tmp_path / "t.jsonl"
    j.write_text('{"text": "바카라사이트 가입코드", "label": 1}\n{"text": "공지사항", "label": 0}\n', encoding="utf-8")
    assert len(load_dataset(j).items) == 2


def test_evaluator_on_demo(config):
    ev = Evaluator(config)
    rep = ev.run(load_dataset(DEMO), ablation=True, tune=True)
    assert rep.n == 17
    assert rep.overall["precision"] == 1.0          # 정상 페이지 오탐 없음
    assert rep.overall["recall"] >= 0.8             # OCR 없이 이미지 2건만 미탐
    kw = next(d for d in rep.detectors if d.id == "keyword")
    assert kw.delta_f1 is not None and kw.delta_f1 > 0
    assert rep.tuned and rep.tuned["weights"]
    out = rep.save()
    assert (out / "report.html").exists() and (out / "predictions.csv").exists()
    again = EvalReport.load(out)
    assert again.overall == rep.overall
    comp = rep.compare(again)
    assert comp["deltas"]["f1"] == 0 and not comp["broken"]
    apply_tuning(config, rep.tuned)
    assert config.get("aggregation.method") == "learned"
