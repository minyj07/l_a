"""탐지기 점수 결합 (Aggregation).

- ``noisy_or`` (기본): ``1 - Π(1 - wᵢ·sᵢ)``  여러 탐지기가 독립적인 근거를 낼수록 점수가 올라감
- ``max``: ``max(wᵢ·sᵢ)``
- ``learned``: 검증 데이터로 학습한 로지스틱 회귀 ``σ(b + Σ wᵢ·sᵢ)``
  (검증 탭의 '가중치 자동 보정' 결과가 ``aggregation.learned`` 에 저장됨)
"""

from __future__ import annotations

import math
from typing import Mapping

from .models import AggregateResult, DetectorResult


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


class Aggregator:
    def __init__(
        self,
        method: str = "noisy_or",
        weights: Mapping[str, float] | None = None,
        learned: Mapping[str, object] | None = None,
    ) -> None:
        self.method = method
        self.weights = dict(weights or {})
        learned = dict(learned or {})
        self.learned_bias = float(learned.get("bias", 0.0) or 0.0)  # type: ignore[arg-type]
        self.learned_weights = {k: float(v) for k, v in dict(learned.get("weights") or {}).items()}  # type: ignore[union-attr]
        if self.method == "learned" and not self.learned_weights:
            # 학습된 가중치가 없으면 안전하게 noisy_or 로 동작
            self.method = "noisy_or"

    @classmethod
    def from_config(cls, config, weights: Mapping[str, float]) -> "Aggregator":
        return cls(
            method=str(config.get("aggregation.method", "noisy_or")),
            weights=weights,
            learned=config.get("aggregation.learned", {}) or {},
        )

    def weight(self, detector_id: str) -> float:
        return float(self.weights.get(detector_id, 1.0))

    def aggregate(self, results: Mapping[str, DetectorResult]) -> AggregateResult:
        usable = {
            k: r for k, r in results.items() if not r.skipped and r.error is None and self.weight(k) > 0
        }
        contributions: dict[str, float] = {}
        if self.method == "learned":
            z = self.learned_bias
            for det_id, res in usable.items():
                w = self.learned_weights.get(det_id, 0.0)
                contributions[det_id] = w * res.score
                z += w * res.score
            score = _sigmoid(z)
        elif self.method == "max":
            score = 0.0
            for det_id, res in usable.items():
                v = self.weight(det_id) * res.score
                contributions[det_id] = v
                score = max(score, v)
        else:  # noisy_or
            prod = 1.0
            for det_id, res in usable.items():
                v = min(1.0, max(0.0, self.weight(det_id) * res.score))
                contributions[det_id] = v
                prod *= 1.0 - v
            score = 1.0 - prod

        category_scores = self.category_scores(usable)
        category = None
        if category_scores:
            category = max(category_scores.items(), key=lambda kv: kv[1])[0]
            if category_scores[category] <= 0:
                category = None
        return AggregateResult(
            score=min(1.0, max(0.0, score)),
            category=category,
            category_scores=category_scores,
            contributions=contributions,
        )

    def category_scores(self, results: Mapping[str, DetectorResult]) -> dict[str, float]:
        """유형별 점수 (noisy-or). 탐지기가 category_scores 를 주면 그것을, 아니면 대표 유형 사용."""
        prods: dict[str, float] = {}
        for det_id, res in results.items():
            w = self.weight(det_id) if self.method != "learned" else 1.0
            cats = dict(res.category_scores)
            if not cats and res.category and res.score > 0:
                cats = {res.category: res.score}
            for cat, s in cats.items():
                v = min(1.0, max(0.0, w * float(s)))
                prods[cat] = prods.get(cat, 1.0) * (1.0 - v)
        scores = {cat: 1.0 - p for cat, p in prods.items()}
        # 'other' 는 구체적 유형이 있으면 후순위
        if "other" in scores and len(scores) > 1:
            best_specific = max(v for k, v in scores.items() if k != "other")
            if best_specific >= 0.2:
                scores["other"] = min(scores["other"], best_specific * 0.99)
        return scores


def blend(prelim: float, verifier_prob: float, weight: float) -> float:
    w = min(1.0, max(0.0, weight))
    return min(1.0, max(0.0, (1.0 - w) * prelim + w * verifier_prob))
