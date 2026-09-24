"""평가 지표: 정밀도/재현율/F1/정확도/AUC/최적 임계값/처리시간 통계."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Sequence


@dataclass
class BinaryMetrics:
    n: int
    tp: int
    fp: int
    tn: int
    fn: int
    precision: float
    recall: float
    f1: float
    accuracy: float
    specificity: float
    fpr: float
    auc: float | None
    threshold: float

    def to_dict(self) -> dict[str, float | int | None]:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 4)
        return d


def _safe_div(a: float, b: float) -> float:
    return a / b if b else 0.0


def roc_auc(y: Sequence[int], scores: Sequence[float]) -> float | None:
    """순위 기반(Mann-Whitney) AUC. 양/음성 중 하나가 없으면 None."""
    pairs = sorted(zip(scores, y), key=lambda x: x[0])
    n_pos = sum(1 for _, t in pairs if t == 1)
    n_neg = len(pairs) - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    rank_sum = 0.0
    i = 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        rank_sum += avg_rank * sum(1 for k in range(i, j + 1) if pairs[k][1] == 1)
        i = j + 1
    return (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def binary_metrics(y: Sequence[int], scores: Sequence[float], threshold: float = 0.5,
                   with_auc: bool = True) -> BinaryMetrics:
    tp = fp = tn = fn = 0
    for t, s in zip(y, scores):
        pred = s >= threshold
        if t == 1 and pred:
            tp += 1
        elif t == 1:
            fn += 1
        elif pred:
            fp += 1
        else:
            tn += 1
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * precision * recall, precision + recall)
    return BinaryMetrics(
        n=len(y), tp=tp, fp=fp, tn=tn, fn=fn, precision=precision, recall=recall, f1=f1,
        accuracy=_safe_div(tp + tn, len(y)), specificity=_safe_div(tn, tn + fp), fpr=_safe_div(fp, fp + tn),
        auc=roc_auc(y, scores) if with_auc else None, threshold=threshold,
    )


def best_threshold(y: Sequence[int], scores: Sequence[float], metric: str = "f1") -> tuple[float, float]:
    """F1(기본)이 최대가 되는 임계값 (동점이면 0.5 에 가까운 값)."""
    cands = sorted(set([round(s, 4) for s in scores] + [0.5]))
    best_t, best_v = 0.5, -1.0
    for t in cands:
        m = binary_metrics(y, scores, t, with_auc=False)
        v = getattr(m, metric)
        if v > best_v + 1e-9 or (abs(v - best_v) <= 1e-9 and abs(t - 0.5) < abs(best_t - 0.5)):
            best_t, best_v = t, v
    return best_t, best_v


def timing_stats(values_sec: Sequence[float]) -> dict[str, float]:
    vals = sorted(v for v in values_sec if v is not None and not math.isnan(v))
    if not vals:
        return {"count": 0, "mean": 0.0, "median": 0.0, "p95": 0.0, "max": 0.0, "total": 0.0}
    n = len(vals)
    p95 = vals[min(n - 1, int(math.ceil(0.95 * n)) - 1)]
    return {
        "count": n,
        "mean": round(sum(vals) / n, 4),
        "median": round(vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2, 4),
        "p95": round(p95, 4),
        "max": round(vals[-1], 4),
        "total": round(sum(vals), 4),
    }


def fit_logistic(X: Sequence[Sequence[float]], y: Sequence[int], l2: float = 0.01, epochs: int = 2000,
                 lr: float = 0.1, nonneg: bool = True) -> tuple[list[float], float]:
    """탐지기 점수 → 최종 판정 결합 가중치 학습 (numpy, 클래스 균형 가중)."""
    import numpy as np

    Xa = np.asarray(X, dtype=np.float64)
    ya = np.asarray(y, dtype=np.float64)
    n, d = Xa.shape
    pos = max(1.0, ya.sum())
    neg = max(1.0, n - ya.sum())
    sw = np.where(ya > 0, n / (2 * pos), n / (2 * neg))
    sw /= sw.sum()
    w = np.full(d, 1.0)
    b = -1.0
    for _ in range(epochs):
        z = Xa @ w + b
        p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
        g = (p - ya) * sw
        gw = Xa.T @ g + l2 * w
        gb = g.sum()
        w -= lr * gw * 5
        b -= lr * gb * 5
        if nonneg:
            w = np.maximum(w, 0.0)
    return [float(v) for v in w], float(b)
