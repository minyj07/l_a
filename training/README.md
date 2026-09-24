# sLLM · ML 분류기 학습 가이드

NuriGuard 의 학습 가능한 구성요소는 두 가지입니다.

| 구성요소 | 학습 위치 | 소요 | 설명 |
|---|---|---|---|
| **ML 텍스트 분류기** (`ngram_classifier`) | 앱 안에서 (CPU) | 수 초~수 분 | 문자 n-gram + 로지스틱 회귀. 검증 탭 **ML 분류기 학습** 또는 `nuriguard-cli train-ngram 데이터셋` |
| **sLLM 재검증기** (`llm_verifier`) | GPU PC / Colab | 수십 분~ | 소형 언어모델을 LoRA 로 파인튜닝 → GGUF 변환 → 평가 PC 에서는 CPU 로 추론 |

두 경우 모두 **검증과 같은 정답 데이터셋 형식**(labels.csv 폴더 / positive·negative 폴더 / JSONL)을 씁니다.
이 저장소에는 학습용 데이터가 들어 있지 않습니다. 실제 불법광고 게시물과 정상 게시물(특히 '불법도박 예방 교육',
'대출 지원 사업'처럼 위험 단어가 들어간 정상 글)을 수집해 사용하세요. 데이터가 많을수록, 실제 평가와 비슷할수록 좋습니다.

## 1. ML 텍스트 분류기

```bash
nuriguard-cli train-ngram 데이터셋폴더 [--ocr]      # → data/models/ngram.npz
nuriguard-cli evaluate 데이터셋폴더 --compare-baseline  # 기여도 확인
```

- 25건 이상이면 20% 를 떼어 검증 점수(F1)도 알려줍니다.
- 학습 후에는 ML 분류기가 자동으로 활성화됩니다. 검증 탭에서 가중치 보정을 다시 하세요.

## 2. sLLM 파인튜닝

### 2-1. 학습 데이터 만들기 (NuriGuard 가 설치된 PC)

```bash
python training/build_sllm_dataset.py 데이터셋폴더 --ocr --out training/sllm_train.jsonl
# → sllm_train.jsonl, sllm_val.jsonl (10%)
```

앱이 실제 재검증 때 쓰는 것과 **똑같은 프롬프트**(페이지 제목, 탐지 근거, OCR·숨김·본문 발췌)를 만들고,
정답을 한 글자(A 도박, B 음란, C 대출, D 마약, E 의약품, F 위조·사기, G 기타, N 정상)로 붙입니다.

### 2-2. LoRA 파인튜닝 (GPU PC 또는 Google Colab)

```bash
pip install "torch>=2.2" "transformers>=4.44" "peft>=0.12" accelerate
python training/finetune_lora.py --train training/sllm_train.jsonl --val training/sllm_val.jsonl \
    --base Qwen/Qwen2.5-1.5B-Instruct --out training/out --merge
```

- 기반 모델 후보: `Qwen/Qwen2.5-1.5B-Instruct`, `Qwen/Qwen2.5-0.5B-Instruct`(더 빠름) 등.
  **라이선스를 반드시 확인**하세요(공공기관 배포 가능 여부). 한국어 특화 모델을 써도 됩니다.
- 정답 글자에만 손실을 주므로 수백~수천 건으로도 효과가 있습니다. 불법/정상 비율을 너무 치우치지 않게 하세요.

### 2-3. GGUF 변환 + 양자화 (llama.cpp)

```bash
git clone https://github.com/ggml-org/llama.cpp
pip install -r llama.cpp/requirements.txt
python llama.cpp/convert_hf_to_gguf.py training/out/merged --outfile my-sllm-f16.gguf --outtype f16
cmake -S llama.cpp -B llama.cpp/build && cmake --build llama.cpp/build --target llama-quantize -j
llama.cpp/build/bin/llama-quantize my-sllm-f16.gguf my-sllm-q4_k_m.gguf Q4_K_M
```

Q4_K_M 기준 1.5B 모델은 약 1GB, 0.5B 는 약 0.4GB 입니다.

### 2-4. 적용과 비교

```bash
nuriguard-cli evaluate 데이터셋 --model my-sllm-q4_k_m.gguf --compare-baseline
```

- 좋아졌으면 설치 폴더 `models/llm/` 에 넣고(다른 .gguf 는 치우기) 설정의 GGUF 모델 파일을 지정합니다.
- 설치본에 포함하려면 GitHub Actions **Windows 설치본 빌드** 를 수동 실행하면서 `include_llm` 켜고
  `llm_url` 에 모델 다운로드 주소를 넣거나, 로컬 빌드에서 `-LlmUrl` 을 지정합니다.
- 평가 PC 에서 **설정 → 진단 및 속도 측정** 으로 1회 추론 시간을 확인하세요. 너무 느리면 0.5B 모델,
  `llm.max_input_chars` 축소, 재검증 구간(`llm.gray_zone`) 축소를 고려합니다.
