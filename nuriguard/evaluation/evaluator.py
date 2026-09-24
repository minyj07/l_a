"""검증 실행기: 정답 데이터셋으로 전체 파이프라인과 탐지기별 성능을 측정.

측정 항목
---------
- 전체: 정밀도, 재현율, F1, 정확도, 오탐률, AUC, 최적 임계값, 처리시간(평균/중앙/p95/최대)
- 유형별 재현율과 유형 판정 정확도
- 탐지기별: 단독 성능(점수 ≥ 0.5), 양성/음성 평균 점수, **기여도(해당 탐지기를 뺐을 때 F1 변화)**, 평균 실행시간
- 가중치 자동 보정: 탐지기 점수로 로지스틱 결합 가중치를 학습 (교차검증 F1 함께 제시)
- 기준선 비교: 이전 검증 결과 대비 지표 변화, 새로 맞힌/틀린 항목

새 탐지 알고리즘을 추가했을 때 '정말 좋아졌는지'를 수치로 확인하는 용도입니다.
"""

from __future__ import annotations

import csv
import json
import logging
import random
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import __version__, app_paths
from ..core.categories import category_label
from ..core.context import Services
from ..core.models import TargetResult
from ..core.pipeline import Engine, ScanCallbacks
from ..core.registry import PluginRegistry
from .dataset import Dataset
from .metrics import BinaryMetrics, best_threshold, binary_metrics, fit_logistic, timing_stats

log = logging.getLogger("nuriguard.eval")


@dataclass
class ItemResult:
    id: str
    target: str
    label: int
    category: str | None
    score: float
    pred: int
    pred_category: str | None
    elapsed_sec: float
    error: str | None
    note: str
    top_findings: list[str]
    detector_scores: dict[str, float]
    prelim_score: float | None = None
    llm_probability: float | None = None

    @property
    def outcome(self) -> str:
        if self.error:
            return "ERROR"
        if self.label == 1:
            return "TP" if self.pred else "FN"
        return "FP" if self.pred else "TN"


@dataclass
class DetectorEval:
    id: str
    name: str
    kind: str
    weight: float
    available: bool
    reason: str = ""
    standalone: dict[str, Any] | None = None
    mean_pos: float = 0.0
    mean_neg: float = 0.0
    ablation_f1: float | None = None
    delta_f1: float | None = None
    ablation_recall: float | None = None
    ablation_precision: float | None = None
    avg_ms: float = 0.0
    runs: int = 0
    errors: int = 0
    skipped: int = 0


@dataclass
class EvalReport:
    dataset: str
    dataset_path: str
    created_at: str
    version: str
    threshold: float
    n: int
    n_pos: int
    n_neg: int
    overall: dict[str, Any]
    best_threshold: float
    best_f1: float
    category_recall: dict[str, dict[str, Any]]
    category_accuracy: float | None
    timing: dict[str, float]
    stage_timing: dict[str, dict[str, float]]
    detectors: list[DetectorEval]
    items: list[ItemResult]
    tuned: dict[str, Any] | None = None
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    run_dir: str = ""
    warnings: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "EvalReport":
        d = dict(d)
        d["detectors"] = [DetectorEval(**x) for x in d.get("detectors", [])]
        d["items"] = [ItemResult(**x) for x in d.get("items", [])]
        return cls(**d)

    @classmethod
    def load(cls, path: str | Path) -> "EvalReport":
        p = Path(path)
        if p.is_dir():
            p = p / "summary.json"
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def save(self, run_dir: str | Path | None = None) -> Path:
        if run_dir is None:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in self.dataset)[:40]
            run_dir = app_paths.data_dir() / "eval_runs" / f"{stamp}_{safe}"
        out = Path(run_dir)
        out.mkdir(parents=True, exist_ok=True)
        self.run_dir = str(out)
        (out / "summary.json").write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        with open(out / "predictions.csv", "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["id", "정답", "정답유형", "예측", "예측유형", "점수", "1차점수", "sLLM확률", "결과", "시간(초)", "근거", "오류", "비고"])
            for it in self.items:
                w.writerow([it.id, it.label, it.category or "", it.pred, it.pred_category or "", round(it.score, 4),
                            "" if it.prelim_score is None else round(it.prelim_score, 4),
                            "" if it.llm_probability is None else round(it.llm_probability, 4),
                            it.outcome, round(it.elapsed_sec, 3), " / ".join(it.top_findings), it.error or "", it.note])
        from .report import render_eval_html

        (out / "report.html").write_text(render_eval_html(self), encoding="utf-8")
        return out

    # ------------------------------------------------------------------
    def compare(self, baseline: "EvalReport") -> dict[str, Any]:
        keys = ["precision", "recall", "f1", "accuracy", "fpr", "auc"]
        deltas = {}
        for k in keys:
            a, b = self.overall.get(k), baseline.overall.get(k)
            if a is not None and b is not None:
                deltas[k] = round(a - b, 4)
        deltas["mean_sec"] = round(self.timing.get("mean", 0) - baseline.timing.get("mean", 0), 4)
        deltas["p95_sec"] = round(self.timing.get("p95", 0) - baseline.timing.get("p95", 0), 4)
        base_items = {it.id: it for it in baseline.items}
        fixed, broken = [], []
        for it in self.items:
            b = base_items.get(it.id)
            if b is None:
                continue
            ok_now = it.outcome in ("TP", "TN")
            ok_before = b.outcome in ("TP", "TN")
            if ok_now and not ok_before:
                fixed.append(it.id)
            elif ok_before and not ok_now:
                broken.append(it.id)
        return {"deltas": deltas, "fixed": fixed, "broken": broken, "baseline": baseline.created_at}


# ---------------------------------------------------------------------------
class Evaluator:
    def __init__(self, config: Any, registry: PluginRegistry | None = None, services: Services | None = None) -> None:
        # 평가 중에는 크롤링을 끄고 정답 목록만 검사
        self.config = config.copy({"crawl": {"enabled": False}})
        self.registry = registry
        self.services = services

    def run(
        self,
        dataset: Dataset,
        progress: Callable[[int, int, str], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
        cancel: threading.Event | None = None,
        ablation: bool = True,
        tune: bool = True,
        engine: Engine | None = None,
    ) -> EvalReport:
        if not dataset.items:
            raise ValueError("데이터셋에 평가할 항목이 없습니다.")
        own_engine = engine is None
        registry = self.registry or PluginRegistry(self.config).discover()
        eng = engine or Engine(self.config, registry=registry, services=self.services)
        if not eng.prepared:
            eng.prepare(progress=(lambda m: on_log("INFO", m)) if on_log else None)
        try:
            summary = eng.scan(dataset.items, ScanCallbacks(on_progress=progress, on_log=on_log), cancel)
            report = self._build(dataset, eng, summary.results, ablation, tune)
        finally:
            if own_engine:
                eng.close()
        report.warnings.extend(dataset.warnings)
        return report

    # ------------------------------------------------------------------
    def _build(self, dataset: Dataset, eng: Engine, results: list[TargetResult], ablation: bool,
               tune: bool) -> EvalReport:
        threshold = float(self.config.get("scan.decision_threshold", 0.5))
        # 데이터셋 순서대로 정렬
        order = {id(t): i for i, t in enumerate(dataset.items)}
        results = sorted(results, key=lambda r: order.get(id(r.target), 1 << 30))
        valid = [r for r in results if not r.error]
        y = [int(r.target.label or 0) for r in valid]
        scores = [r.score for r in valid]
        overall = binary_metrics(y, scores, threshold)
        bt, bf = best_threshold(y, scores) if valid else (threshold, 0.0)

        # 유형별
        cat_recall: dict[str, dict[str, Any]] = {}
        cat_hits = cat_total = 0
        for r in valid:
            if r.target.label != 1:
                continue
            c = r.target.category or "other"
            d = cat_recall.setdefault(c, {"label": category_label(c), "total": 0, "detected": 0, "category_correct": 0})
            d["total"] += 1
            if r.score >= threshold:
                d["detected"] += 1
                if r.target.category:
                    cat_total += 1
                    if r.category == r.target.category:
                        d["category_correct"] += 1
                        cat_hits += 1
        for d in cat_recall.values():
            d["recall"] = round(d["detected"] / d["total"], 4) if d["total"] else 0.0

        # 시간
        timing = timing_stats([r.elapsed_ms / 1000 for r in valid])
        stages: dict[str, list[float]] = {}
        for r in valid:
            for k, v in r.stage_ms.items():
                stages.setdefault(k, []).append(v / 1000)
        stage_timing = {k: timing_stats(v) for k, v in stages.items()}

        # 탐지기별
        det_evals: list[DetectorEval] = []
        ids = [p.id for p in eng.active_plugins()]
        for pid, st in eng.status.items():
            de = DetectorEval(id=pid, name=st.name, kind=st.kind, weight=st.weight, available=st.available,
                              reason=st.reason)
            if st.available and st.kind != "enricher":
                ds_scores, ds_y, times = [], [], []
                for r in valid:
                    res = r.detector_results.get(pid)
                    if res is None:
                        continue
                    if res.skipped:
                        de.skipped += 1
                        continue
                    if res.error:
                        de.errors += 1
                        continue
                    ds_scores.append(res.score)
                    ds_y.append(int(r.target.label or 0))
                    times.append(res.elapsed_ms)
                de.runs = len(ds_scores)
                if ds_scores:
                    de.standalone = binary_metrics(ds_y, ds_scores, 0.5).to_dict()
                    pos = [s for s, t in zip(ds_scores, ds_y) if t == 1]
                    neg = [s for s, t in zip(ds_scores, ds_y) if t == 0]
                    de.mean_pos = round(sum(pos) / len(pos), 4) if pos else 0.0
                    de.mean_neg = round(sum(neg) / len(neg), 4) if neg else 0.0
                    de.avg_ms = round(sum(times) / len(times), 2)
                if ablation and pid in ids and valid:
                    abl = []
                    for r in valid:
                        agg = eng.combine(r.detector_results, exclude={pid})
                        s, _, _ = eng.apply_verifiers(agg, r.detector_results, exclude={pid})
                        abl.append(s)
                    m = binary_metrics(y, abl, threshold, with_auc=False)
                    de.ablation_f1 = round(m.f1, 4)
                    de.ablation_recall = round(m.recall, 4)
                    de.ablation_precision = round(m.precision, 4)
                    de.delta_f1 = round(overall.f1 - m.f1, 4)
            det_evals.append(de)

        items = []
        for r in results:
            items.append(
                ItemResult(
                    id=str(r.target.meta.get("id") or r.target.location),
                    target=r.target.display,
                    label=int(r.target.label or 0),
                    category=r.target.category,
                    score=round(r.score, 4),
                    pred=int(r.score >= threshold) if not r.error else 0,
                    pred_category=r.category if r.score >= threshold else None,
                    elapsed_sec=round(r.elapsed_ms / 1000, 4),
                    error=r.error,
                    note=str(r.target.meta.get("note", "")),
                    top_findings=[f.message for f in r.top_findings(3)],
                    detector_scores={k: round(v.score, 4) for k, v in r.detector_results.items() if not v.skipped},
                    prelim_score=r.prelim_score,
                    llm_probability=r.llm_probability,
                )
            )

        report = EvalReport(
            dataset=dataset.name,
            dataset_path=str(dataset.root),
            created_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            version=__version__,
            threshold=threshold,
            n=len(results),
            n_pos=dataset.n_pos,
            n_neg=dataset.n_neg,
            overall=overall.to_dict(),
            best_threshold=round(bt, 4),
            best_f1=round(bf, 4),
            category_recall=cat_recall,
            category_accuracy=round(cat_hits / cat_total, 4) if cat_total else None,
            timing=timing,
            stage_timing=stage_timing,
            detectors=det_evals,
            items=items,
            config_snapshot={
                "mode": self.config.get("scan.mode"),
                "per_target_timeout_sec": self.config.get("scan.per_target_timeout_sec"),
                "aggregation": self.config.get("aggregation.method"),
                "ocr_enabled": self.config.get("ocr.enabled"),
                "llm_enabled": self.config.get("llm.enabled"),
                "weights": dict(eng.weights),
            },
        )
        if sum(1 for r in results if r.error):
            report.warnings.append(f"오류로 평가에서 제외된 항목 {sum(1 for r in results if r.error)}건")
        if tune and valid and 0 < sum(y) < len(y):
            report.tuned = self._tune(eng, valid, y)
        return report

    # ------------------------------------------------------------------
    def _tune(self, eng: Engine, valid: list[TargetResult], y: list[int]) -> dict[str, Any]:
        verifier_ids = {v.id for v in eng.verifiers}
        feat_ids = [pid for pid, st in eng.status.items()
                    if st.available and st.kind not in ("enricher", "verifier") and pid not in verifier_ids]
        X = [[(r.detector_results[p].score if p in r.detector_results and not r.detector_results[p].skipped
               and not r.detector_results[p].error else 0.0) for p in feat_ids] for r in valid]
        weights, bias = fit_logistic(X, y)

        def predict(ws: list[float], b: float, rows: list[list[float]]) -> list[float]:
            import math

            out = []
            for row in rows:
                z = b + sum(w * x for w, x in zip(ws, row))
                out.append(1 / (1 + math.exp(-max(-30, min(30, z)))))
            return out

        fitted = predict(weights, bias, X)
        m_fit = binary_metrics(y, fitted, 0.5)
        t_best, f_best = best_threshold(y, fitted)
        cv = None
        n = len(y)
        if n >= 20 and min(sum(y), n - sum(y)) >= 4:
            k = 5
            idx = list(range(n))
            random.Random(7).shuffle(idx)
            preds = [0.0] * n
            for fold in range(k):
                test = idx[fold::k]
                test_set = set(test)
                train = [i for i in idx if i not in test_set]
                wt, bt = fit_logistic([X[i] for i in train], [y[i] for i in train])
                for i, p in zip(test, predict(wt, bt, [X[i] for i in test])):
                    preds[i] = p
            cvm = binary_metrics(y, preds, 0.5)
            cv = {"f1": round(cvm.f1, 4), "precision": round(cvm.precision, 4), "recall": round(cvm.recall, 4),
                  "auc": None if cvm.auc is None else round(cvm.auc, 4), "folds": k}
        return {
            "method": "learned",
            "bias": round(bias, 4),
            "weights": {p: round(w, 4) for p, w in zip(feat_ids, weights)},
            "fit": m_fit.to_dict(),
            "suggested_threshold": round(t_best, 4),
            "suggested_threshold_f1": round(f_best, 4),
            "cross_validation": cv,
            "note": "학습 데이터와 같은 데이터로 측정한 값(fit)은 낙관적입니다. 교차검증(cross_validation) 값을 참고하세요.",
        }


def apply_tuning(config: Any, tuned: dict[str, Any], use_threshold: bool = False) -> None:
    """가중치 자동 보정 결과를 사용자 설정에 반영 (save() 는 호출자가)."""
    config.set("aggregation.method", "learned")
    config.set("aggregation.learned", {"bias": tuned["bias"], "weights": dict(tuned["weights"])})
    if use_threshold and tuned.get("suggested_threshold"):
        config.set("scan.decision_threshold", float(tuned["suggested_threshold"]))


def baseline_path() -> Path:
    return app_paths.data_dir() / "eval_runs" / "baseline.json"


def set_baseline(report: EvalReport) -> Path:
    p = baseline_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_baseline() -> EvalReport | None:
    p = baseline_path()
    if not p.exists():
        return None
    try:
        return EvalReport.load(p)
    except Exception:
        return None
