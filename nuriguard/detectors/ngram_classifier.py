"""ML 텍스트 분류기 탐지기 (문자 n-gram 로지스틱 회귀, CPU 1ms 수준).

모델 우선순위: 옵션 ``model_path`` → ``data/models/ngram.npz`` (사용자 재학습) → 내장 시드 모델.
검증 탭 또는 ``nuriguard-cli train-ngram`` 으로 정답 데이터를 학습시켜 교체할 수 있습니다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from .. import app_paths
from ..core.detector import Phase, PluginKind, PluginUnavailable, TextDetector
from ..core.models import SOURCE_LABELS, DetectorResult, Finding, PageContent, SegmentSource
from ..ml.ngram_model import NgramLogReg

SEED_MODEL = "models/ngram_seed.npz"


def default_model_path() -> Path | None:
    user = app_paths.data_dir() / "models" / "ngram.npz"
    if user.exists():
        return user
    seed = app_paths.resources_dir() / SEED_MODEL
    return seed if seed.exists() else None


class NgramClassifierDetector(TextDetector):
    id = "ngram_classifier"
    name = "ML 텍스트 분류기 (n-gram)"
    version = "1.0.0"
    author = "NuriGuard"
    description = (
        "문자 n-gram 해싱 특징과 로지스틱 회귀로 텍스트 구간별 불법광고 확률을 계산합니다. "
        "키워드 사전에 없는 변형 표현도 일부 잡아내며, 정답 데이터로 즉시 재학습할 수 있습니다."
    )
    kind: ClassVar[PluginKind] = PluginKind.TEXT
    phase: ClassVar[Phase] = Phase.FINAL
    default_weight = 0.6
    cost = "low"
    sources = (
        SegmentSource.VISIBLE, SegmentSource.TITLE, SegmentSource.META, SegmentSource.HIDDEN,
        SegmentSource.COMMENT, SegmentSource.OCR, SegmentSource.CLOAKED, SegmentSource.PLAIN,
        SegmentSource.ATTACHMENT,
    )
    default_options: ClassVar[dict[str, Any]] = {"model_path": "", "min_report": 0.5}

    def setup(self, env: Any) -> None:
        path = Path(self.options["model_path"]) if self.options.get("model_path") else default_model_path()
        if path is None or not path.exists():
            raise PluginUnavailable("n-gram 모델 파일이 없습니다 (검증 탭에서 학습하거나 모델을 지정하세요).")
        self.model = NgramLogReg.load(path)
        self.model_path = str(path)

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        best, best_src, best_chunk = 0.0, "", ""
        for source in self.allowed_sources():
            text = page.text([source])
            if not text.strip():
                continue
            p, chunk = self.model.predict_chunks(text[:200000])
            if p > best:
                best, best_src, best_chunk = p, source.value, chunk
        findings = []
        if best >= float(self.options.get("min_report", 0.5)):
            findings.append(
                Finding(detector=self.id, category="other", score=round(best, 3),
                        message=f"[{SOURCE_LABELS.get(best_src, best_src)}] ML 분류기 불법광고 확률 {best:.2f}",
                        evidence=best_chunk, source=best_src)
            )
        return DetectorResult(detector=self.id, score=best, category=None, findings=findings,
                              meta={"model": Path(self.model_path).name, "source": best_src})
