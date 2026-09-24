"""정답 데이터셋 → sLLM 파인튜닝용 대화(JSONL) 데이터 변환.

앱이 실제 추론 때 쓰는 것과 **같은 프롬프트 생성기**(nuriguard.llm.prompts)를 사용하므로
학습/추론 입력 형식이 정확히 일치합니다. 정답 글자: A~G(유형) 또는 N(정상).

    python training/build_sllm_dataset.py 데이터셋폴더 --out training/sllm_train.jsonl [--ocr] [--val 0.1]

데이터셋 형식은 검증과 같습니다 (labels.csv / positive·negative 폴더 / JSONL 텍스트).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nuriguard.config import Config  # noqa: E402
from nuriguard.core.pipeline import Engine  # noqa: E402
from nuriguard.evaluation.dataset import load_dataset  # noqa: E402
from nuriguard.llm.prompts import CHOICES, SYSTEM_PROMPT, build_user_prompt  # noqa: E402

LETTER_FOR = {cat: letter for letter, cat in CHOICES.items() if cat}


def answer_letter(label: int, category: str | None) -> str:
    if not label:
        return "N"
    return LETTER_FOR.get(category or "other", "G")


def main() -> int:
    ap = argparse.ArgumentParser(description="sLLM 파인튜닝 데이터 만들기")
    ap.add_argument("dataset")
    ap.add_argument("--out", default=str(ROOT / "training" / "sllm_train.jsonl"))
    ap.add_argument("--val", type=float, default=0.1, help="검증용으로 떼어낼 비율 (sllm_val.jsonl)")
    ap.add_argument("--ocr", action="store_true", help="이미지 OCR 텍스트 포함 (실제 추론과 동일하게 하려면 권장)")
    ap.add_argument("--max-chars", type=int, default=None, help="프롬프트 최대 글자 수 (기본: 설정 llm.max_input_chars)")
    args = ap.parse_args()

    cfg = Config.load().copy({"llm": {"enabled": False}, "ocr": {"enabled": bool(args.ocr)},
                              "crawl": {"enabled": False}, "scan": {"early_exit_score": 1.01}})
    max_chars = args.max_chars or int(cfg.get("llm.max_input_chars", 1200))
    ds = load_dataset(args.dataset)
    print(ds.summary())
    engine = Engine(cfg)
    engine.prepare()
    rows = []
    try:
        for i, target in enumerate(ds.items, 1):
            res, page = engine.scan_target(target)
            if page is None or res.error:
                print(f"  건너뜀 ({res.error}): {target.display}")
                continue
            prelim = engine.combine(res.detector_results)
            user = build_user_prompt(page, prelim, res.detector_results, max_chars=max_chars)
            rows.append({
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user},
                    {"role": "assistant", "content": answer_letter(int(target.label or 0), target.category)},
                ],
                "meta": {"id": target.meta.get("id", target.location), "label": target.label,
                         "category": target.category, "prelim_score": round(prelim.score, 4)},
            })
            if i % 20 == 0:
                print(f"  {i}/{len(ds.items)}")
    finally:
        engine.close()

    random.Random(42).shuffle(rows)
    n_val = int(len(rows) * args.val) if len(rows) >= 20 else 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        for r in rows[n_val:]:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    if n_val:
        val_stem = out.stem.replace("train", "val") if "train" in out.stem else out.stem + "_val"
        with open(out.with_name(val_stem + out.suffix), "w", encoding="utf-8") as fh:
            for r in rows[:n_val]:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    dist: dict[str, int] = {}
    for r in rows:
        a = r["messages"][-1]["content"]
        dist[a] = dist.get(a, 0) + 1
    print(f"완료: 학습 {len(rows) - n_val}건, 검증 {n_val}건 → {out}")
    print("정답 분포:", dict(sorted(dist.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
