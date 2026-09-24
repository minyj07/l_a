"""문자 n-gram 해싱 + 로지스틱 회귀 분류기 (numpy 만 사용).

- CPU 에서 문서 1건당 1ms 수준으로 동작하므로 모든 페이지에 적용 가능한 1차 ML 필터입니다.
- 학습도 numpy 로 수행하므로 설치본(GUI)에서 바로 재학습할 수 있습니다.
- 모델 파일(.npz): 가중치 ``w``, 편향 ``b``, 메타데이터 ``meta`` (JSON)
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from ..core.textnorm import compose_jamo, normalize

DEFAULT_DIM = 1 << 18
DEFAULT_NGRAMS = (1, 2, 3, 4)
_MULT = np.uint64(1000003)
_SALT = [np.uint64((0x9E3779B97F4A7C15 * (n + 1)) & 0xFFFFFFFFFFFFFFFF) for n in range(8)]


def preprocess(text: str) -> str:
    t = compose_jamo(normalize(text))
    return " ".join(t.split())


def featurize(text: str, dim: int = DEFAULT_DIM, ngrams: Sequence[int] = DEFAULT_NGRAMS,
              preprocessed: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """텍스트 → (특징 인덱스, 값) 희소 벡터. 값은 log(1+count) 후 L2 정규화."""
    t = text if preprocessed else preprocess(text)
    if not t:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)
    t = f" {t} "
    cps = np.frombuffer(t.encode("utf-32-le"), dtype=np.uint32).astype(np.uint64)
    parts = []
    L = len(cps)
    with np.errstate(over="ignore"):
        for n in ngrams:
            if L < n:
                continue
            h = np.zeros(L - n + 1, dtype=np.uint64)
            for k in range(n):
                h = h * _MULT + cps[k : L - n + 1 + k]
            h ^= _SALT[n]
            h ^= h >> np.uint64(29)
            parts.append((h % np.uint64(dim)).astype(np.int64))
    if not parts:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)
    idx = np.concatenate(parts)
    uniq, counts = np.unique(idx, return_counts=True)
    vals = np.log1p(counts.astype(np.float32))
    norm = float(np.sqrt(np.sum(vals * vals)))
    if norm > 0:
        vals /= norm
    return uniq, vals


def split_chunks(text: str, window: int = 240, stride: int = 160) -> list[str]:
    """줄 단위로 묶어 window 이하 길이의 구간 목록을 만든다 (전처리 포함)."""
    chunks: list[str] = []
    buf = ""
    for raw_line in text.split("\n"):
        line = preprocess(raw_line)
        if not line:
            continue
        if len(line) > window:
            if buf:
                chunks.append(buf)
                buf = ""
            for s in range(0, max(1, len(line) - window // 3), stride):
                chunks.append(line[s : s + window])
            continue
        if len(buf) + len(line) + 1 > window:
            chunks.append(buf)
            buf = line
        else:
            buf = f"{buf} {line}" if buf else line
    if buf:
        chunks.append(buf)
    return chunks


def _sigmoid(z: np.ndarray | float) -> np.ndarray | float:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


@dataclass
class TrainReport:
    n_train: int
    n_pos: int
    epochs: int
    seconds: float
    train_loss: float
    metrics: dict[str, float] = field(default_factory=dict)


class NgramLogReg:
    def __init__(self, dim: int = DEFAULT_DIM, ngrams: Sequence[int] = DEFAULT_NGRAMS) -> None:
        self.dim = int(dim)
        self.ngrams = tuple(int(n) for n in ngrams)
        self.w = np.zeros(self.dim, dtype=np.float32)
        self.b = 0.0
        self.meta: dict[str, object] = {}

    # ------------------------------------------------------------------
    def predict_proba(self, text: str) -> float:
        idx, vals = featurize(text, self.dim, self.ngrams)
        if idx.size == 0:
            return float(_sigmoid(self.b))
        return float(_sigmoid(self.b + float(np.dot(self.w[idx], vals))))

    def predict_many(self, texts: Iterable[str]) -> list[float]:
        return [self.predict_proba(t) for t in texts]

    def predict_chunks(self, text: str, window: int = 240, stride: int = 160,
                       max_chunks: int = 80) -> tuple[float, str]:
        """긴 텍스트는 줄/구간 단위로 나눠 가장 높은 확률과 그 구간을 반환.

        게시판 목록처럼 정상 글 사이에 광고 글 한 줄이 섞인 경우를 잡기 위해
        줄 경계를 살려 짧은 구간(기본 240자)으로 나눕니다.
        """
        chunks = split_chunks(text, window, stride)
        if len(chunks) > max_chunks:
            step = len(chunks) / max_chunks
            chunks = [chunks[int(i * step)] for i in range(max_chunks)]
        best, best_chunk = 0.0, ""
        for chunk in chunks:
            p = self._proba_pre(chunk)
            if p > best:
                best, best_chunk = p, chunk
        return best, best_chunk[:200]

    def _proba_pre(self, t: str) -> float:
        idx, vals = featurize(t, self.dim, self.ngrams, preprocessed=True)
        if idx.size == 0:
            return float(_sigmoid(self.b))
        return float(_sigmoid(self.b + float(np.dot(self.w[idx], vals))))

    # ------------------------------------------------------------------
    def fit(
        self,
        texts: Sequence[str],
        labels: Sequence[int],
        epochs: int = 300,
        lr: float = 0.05,
        l2: float = 1e-5,
        balance: bool = True,
        verbose: bool = False,
    ) -> TrainReport:
        start = time.time()
        rows = [featurize(t, self.dim, self.ngrams) for t in texts]
        keep = [i for i, (idx, _) in enumerate(rows) if idx.size > 0]
        rows = [rows[i] for i in keep]
        y = np.array([1.0 if labels[i] else 0.0 for i in keep], dtype=np.float64)
        if len(rows) == 0 or y.min() == y.max():
            raise ValueError("학습 데이터에 양성/음성 샘플이 모두 필요합니다.")
        indptr = np.zeros(len(rows) + 1, dtype=np.int64)
        indptr[1:] = np.cumsum([r[0].size for r in rows])
        indices = np.concatenate([r[0] for r in rows])
        values = np.concatenate([r[1] for r in rows]).astype(np.float64)
        row_len = np.diff(indptr)
        row_of = np.repeat(np.arange(len(rows)), row_len)

        if balance:
            pos = y.sum()
            neg = len(y) - pos
            sw = np.where(y > 0, len(y) / (2.0 * pos), len(y) / (2.0 * neg))
        else:
            sw = np.ones_like(y)
        sw = sw / sw.sum()

        w = np.zeros(self.dim, dtype=np.float64)
        b = float(math.log((y.mean() + 1e-6) / (1 - y.mean() + 1e-6)))
        m_w = np.zeros_like(w)
        v_w = np.zeros_like(w)
        m_b = v_b = 0.0
        beta1, beta2, eps = 0.9, 0.999, 1e-8
        loss = 0.0
        for epoch in range(1, epochs + 1):
            z = np.bincount(row_of, weights=values * w[indices], minlength=len(rows)) + b
            p = _sigmoid(z)
            loss = float(-np.sum(sw * (y * np.log(p + 1e-12) + (1 - y) * np.log(1 - p + 1e-12))))
            g = (p - y) * sw
            grad_w = np.bincount(indices, weights=values * g[row_of], minlength=self.dim) + l2 * w
            grad_b = float(g.sum())
            m_w = beta1 * m_w + (1 - beta1) * grad_w
            v_w = beta2 * v_w + (1 - beta2) * grad_w * grad_w
            m_b = beta1 * m_b + (1 - beta1) * grad_b
            v_b = beta2 * v_b + (1 - beta2) * grad_b * grad_b
            bc1 = 1 - beta1 ** epoch
            bc2 = 1 - beta2 ** epoch
            w -= lr * (m_w / bc1) / (np.sqrt(v_w / bc2) + eps)
            b -= lr * (m_b / bc1) / (math.sqrt(v_b / bc2) + eps)
            if verbose and epoch % 50 == 0:
                print(f"epoch {epoch} loss {loss:.4f}")
        self.w = w.astype(np.float32)
        self.b = float(b)
        report = TrainReport(
            n_train=len(rows), n_pos=int(y.sum()), epochs=epochs, seconds=time.time() - start, train_loss=loss
        )
        self.meta.update({
            "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "n_train": report.n_train,
            "n_pos": report.n_pos,
            "epochs": epochs,
            "lr": lr,
            "l2": l2,
        })
        return report

    # ------------------------------------------------------------------
    def save(self, path: Path | str) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        meta = dict(self.meta)
        meta.update({"dim": self.dim, "ngrams": list(self.ngrams), "format": "nuriguard-ngram-v1"})
        # 0 에 가까운 가중치는 0 으로 만들어 압축률을 높임
        w = self.w.copy()
        w[np.abs(w) < 1e-4] = 0
        np.savez_compressed(p, w=w.astype(np.float16), b=np.array([self.b]), meta=np.array(json.dumps(meta, ensure_ascii=False)))
        return p

    @classmethod
    def load(cls, path: Path | str) -> "NgramLogReg":
        with np.load(Path(path), allow_pickle=False) as data:
            meta = json.loads(str(data["meta"]))
            model = cls(dim=int(meta.get("dim", DEFAULT_DIM)), ngrams=meta.get("ngrams", DEFAULT_NGRAMS))
            model.w = data["w"].astype(np.float32)
            model.b = float(data["b"][0])
            model.meta = meta
        return model


def evaluate_binary(y_true: Sequence[int], probs: Sequence[float], threshold: float = 0.5) -> dict[str, float]:
    tp = sum(1 for y, p in zip(y_true, probs) if y and p >= threshold)
    fp = sum(1 for y, p in zip(y_true, probs) if not y and p >= threshold)
    fn = sum(1 for y, p in zip(y_true, probs) if y and p < threshold)
    tn = sum(1 for y, p in zip(y_true, probs) if not y and p < threshold)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    acc = (tp + tn) / max(1, tp + tn + fp + fn)
    return {"precision": prec, "recall": rec, "f1": f1, "accuracy": acc, "tp": tp, "fp": fp, "fn": fn, "tn": tn}
