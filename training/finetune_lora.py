"""sLLM LoRA 파인튜닝 (GPU PC 또는 Google Colab 에서 실행).

평가 PC 에는 GPU 가 없지만, **학습**은 GPU 가 있는 곳에서 한 번만 하면 되고
결과를 GGUF 로 변환해 CPU 에서 추론합니다.

    pip install "torch>=2.2" "transformers>=4.44" "peft>=0.12" "datasets>=2.20" accelerate
    python training/finetune_lora.py --train training/sllm_train.jsonl --val training/sllm_val.jsonl \
        --base Qwen/Qwen2.5-1.5B-Instruct --out training/out --merge

- 입력: build_sllm_dataset.py 가 만든 대화 JSONL (system/user/assistant, 정답은 한 글자)
- 손실은 정답 글자(assistant) 토큰에만 계산 → 적은 데이터로도 분류 능력을 빠르게 학습
- --merge: LoRA 를 원본 모델에 합쳐 ``out/merged`` 에 저장 (GGUF 변환용)
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def load_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", required=True)
    ap.add_argument("--val")
    ap.add_argument("--base", default="Qwen/Qwen2.5-1.5B-Instruct", help="기반 모델 (라이선스 확인 필수)")
    ap.add_argument("--out", default="training/out")
    ap.add_argument("--epochs", type=float, default=3)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--grad-accum", type=int, default=4)
    ap.add_argument("--max-len", type=int, default=1536)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--merge", action="store_true")
    args = ap.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments

    tok = AutoTokenizer.from_pretrained(args.base)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    # Qwen3 처럼 '생각(thinking)' 모드가 있는 템플릿은 끔 (앱 추론과 동일)
    template_kwargs = {"enable_thinking": False} if "enable_thinking" in (tok.chat_template or "") else {}

    def encode(example: dict) -> dict:
        msgs = example["messages"]
        prompt_ids = tok.apply_chat_template(msgs[:-1], add_generation_prompt=True, tokenize=True, **template_kwargs)
        answer_ids = tok(msgs[-1]["content"], add_special_tokens=False)["input_ids"]
        eos = [tok.eos_token_id] if tok.eos_token_id is not None else []
        # 프롬프트가 너무 길면 앞(시스템)과 뒤(답변 안내)를 살리고 가운데를 자름 - 앱의 추론 방식과 동일
        budget = args.max_len - len(answer_ids) - len(eos)
        if len(prompt_ids) > budget:
            head = prompt_ids[: budget // 3]
            prompt_ids = head + prompt_ids[-(budget - len(head)):]
        ids = prompt_ids + answer_ids + eos
        labels = [-100] * len(prompt_ids) + answer_ids + eos
        return {"input_ids": ids, "labels": labels, "attention_mask": [1] * len(ids)}

    train = [encode(x) for x in load_jsonl(args.train)]
    val = [encode(x) for x in load_jsonl(args.val)] if args.val else None
    print(f"학습 {len(train)}건" + (f", 검증 {len(val)}건" if val else ""))

    def collate(batch: list[dict]) -> dict:
        n = max(len(b["input_ids"]) for b in batch)
        pad = tok.pad_token_id
        return {
            "input_ids": torch.tensor([b["input_ids"] + [pad] * (n - len(b["input_ids"])) for b in batch]),
            "labels": torch.tensor([b["labels"] + [-100] * (n - len(b["labels"])) for b in batch]),
            "attention_mask": torch.tensor([b["attention_mask"] + [0] * (n - len(b["attention_mask"])) for b in batch]),
        }

    dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float16
    model = AutoModelForCausalLM.from_pretrained(args.base, torch_dtype=dtype, device_map="auto")
    model = get_peft_model(model, LoraConfig(
        r=args.lora_r, lora_alpha=args.lora_alpha, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    ))
    model.print_trainable_parameters()
    steps_per_epoch = math.ceil(len(train) / (args.batch * args.grad_accum))
    targs = TrainingArguments(
        output_dir=args.out,
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        warmup_steps=max(1, steps_per_epoch // 5),
        lr_scheduler_type="cosine",
        logging_steps=max(1, steps_per_epoch // 5),
        eval_strategy="epoch" if val else "no",
        save_strategy="epoch",
        save_total_limit=2,
        bf16=dtype == torch.bfloat16,
        fp16=dtype == torch.float16,
        report_to=[],
        remove_unused_columns=False,
    )
    trainer = Trainer(model=model, args=targs, train_dataset=train, eval_dataset=val, data_collator=collate)
    trainer.train()
    adapter_dir = Path(args.out) / "adapter"
    model.save_pretrained(adapter_dir)
    tok.save_pretrained(adapter_dir)
    print(f"LoRA 어댑터 저장: {adapter_dir}")

    if val:
        # 간단한 정확도 확인: 정답 글자 토큰의 예측 정확도
        model.eval()
        correct = 0
        for ex in val:
            n_ans = sum(1 for l in ex["labels"] if l != -100)
            ids = torch.tensor([ex["input_ids"][: len(ex["input_ids"]) - n_ans]]).to(model.device)
            with torch.no_grad():
                logits = model(input_ids=ids).logits[0, -1]
            target = [l for l in ex["labels"] if l != -100][0]
            correct += int(int(logits.argmax()) == target)
        print(f"검증 정답 글자 정확도: {correct / len(val):.3f}")

    if args.merge:
        merged = model.merge_and_unload()
        out = Path(args.out) / "merged"
        merged.save_pretrained(out, safe_serialization=True)
        tok.save_pretrained(out)
        print(f"병합 모델 저장: {out}  → training/README.md 의 GGUF 변환 절차를 따르세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
