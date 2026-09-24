# NuriGuard — 공공 웹사이트 불법광고 탐지기

공공기관 누리집(홈페이지·게시판)에 게시되거나 **숨겨진** 불법광고(도박, 음란·성매매, 불법 대출·현금화,
마약류, 불법 의약품, 위조·불법거래·투자사기)를 찾아내는 **윈도우 GUI 프로그램**입니다.

- **GPU 없이 CPU·RAM 만으로** 제한 시간 안에 동작하도록 단계별 시간 예산을 둔 **단계적(cascade) 탐지** 구조
- **HTML 숨김 분석 + 키워드/ML + 이미지 OCR + sLLM(소형 언어모델) 재검증**을 결합해 탐지율을 높임
- **설치 프로그램 하나로 끝** — 파이썬·OCR 모델·sLLM 엔진이 모두 포함되어 추가 설치 없이 실행
- 다른 사람이 만든 탐지 알고리즘을 **파일 하나 넣는 것으로 추가/제거**하는 플러그인 구조
- 정답 데이터로 성능을 재고, 새 알고리즘이 **실제로 도움이 되는지 수치로 확인**하는 검증 도구 내장

> ⚠️ 공모전 모집요강(PDF)의 세부 규정(입력·출력 형식, 제한 시간, 평가 PC 사양, 제출물 형식)은 이 저장소 작성 시
> 직접 확인하지 못했습니다. 아래 [공모전 요건 대응](#공모전-요건-대응과-확인할-점) 표의 **확인 필요** 항목을
> 모집요강과 대조해 주세요. 형식이 다르면 내보내기(exporters)·입력 로더만 맞추면 됩니다.

![탐지 화면](docs/images/scan.png)

---

## 목차

1. [빠른 시작](#빠른-시작)
2. [탐지 방식](#탐지-방식)
3. [CPU 에서 시간 안에 처리하기](#cpu-에서-시간-안에-처리하기)
4. [검증 프로세스 (탐지 성능 확인)](#검증-프로세스-탐지-성능-확인)
5. [탐지 알고리즘 추가·제거 (플러그인)](#탐지-알고리즘-추가제거-플러그인)
6. [sLLM 만들기 (파인튜닝)](#sllm-만들기-파인튜닝)
7. [설치본 빌드](#설치본-빌드)
8. [명령줄(CLI) 사용법](#명령줄cli-사용법)
9. [폴더 구조와 설정](#폴더-구조와-설정)
10. [공모전 요건 대응과 확인할 점](#공모전-요건-대응과-확인할-점)
11. [한계와 다음 단계](#한계와-다음-단계)

---

## 빠른 시작

### 설치본 사용 (권장)

1. GitHub **Actions → "Windows 설치본 빌드"** 실행 결과(또는 `v*` 태그 릴리스)에서 설치 파일을 받습니다.
   - `NuriGuard-Setup-<버전>.exe` : sLLM 모델 포함 설치본 (약 1.3GB)
   - `NuriGuard-Setup-<버전>-lite.exe` : sLLM 모델 제외 (OCR 포함, 약 200MB)
   - `NuriGuard-portable-<버전>.zip` : 설치 없이 압축만 풀어 실행하는 포터블 버전
2. 설치(관리자 권한 불필요) 후 **NuriGuard 불법광고 탐지기** 를 실행합니다.
3. **탐지** 탭에 URL(한 줄에 하나)을 입력하거나 저장된 HTML·MHT·이미지 파일/폴더를 끌어다 놓고 **▶ 탐지 시작**.
4. 결과 표에서 행을 선택하면 아래에 **탐지 근거**(어떤 탐지기가, 어디서, 무엇을 찾았는지)가 표시됩니다.
5. **결과 저장 ▼** 으로 Excel / CSV / HTML 보고서 / JSON 으로 내보냅니다.

처음 실행하는 PC(특히 평가 PC)에서는 **설정 → 진단 및 속도 측정** 을 한 번 눌러 CPU/메모리/AVX2 와
OCR·sLLM 처리 속도를 확인하고 **권장값 적용** 을 누르세요.

### 소스에서 실행 (개발자)

```bash
python -m venv .venv && .venv\Scripts\activate          # (리눅스/맥: source .venv/bin/activate)
pip install -r requirements-dev.txt
pip install --no-deps rapidocr==3.9.2                    # OCR
pip install llama-cpp-python                             # (선택) sLLM
python packaging/download_models.py --ocr                # 한국어 OCR 모델
python -m nuriguard                                      # GUI 실행 (인자가 있으면 CLI)
python -m pytest                                         # 테스트
```

---

## 탐지 방식

```
입력(URL/HTML/MHT/이미지/텍스트/폴더/URL목록)
   │
   ▼
[1] 로드·HTML 분석 ──── 보이는 본문 / 숨김 영역 / 주석 / 메타태그 / alt 속성 / 스크립트 문자열
   │                    링크 · 이미지 · iframe · meta refresh · 리다이렉트 (· 선택: 검색봇 위장 재요청)
   ▼
[2] 1차 탐지 (수 ms)  ─ 키워드 사전 · 연락처 · 숨김 콘텐츠 · 링크 평판 · 스크립트 · 클로킹 · ML 분류기
   │                    → 가중 결합 점수 (noisy-OR 또는 학습된 가중치)
   ├─ 점수가 매우 높으면 조기 판정 (OCR·sLLM 생략 → 시간 절약)
   ▼
[3] 보강: 이미지 OCR (우선순위 높은 배너부터, 시간 예산 안에서)  → 새 텍스트로 텍스트 탐지기 재실행
   ▼
[4] 재검증: 점수가 애매한 구간(기본 0.15~0.85)일 때만 sLLM 이 '불법광고 여부 + 유형'을 확률로 재판정
   ▼
[5] 최종 점수 ≥ 임계값(기본 0.5) → 불법광고 판정, 유형·근거·단계별 처리시간 기록
```

### 기본 탐지기

| ID | 이름 | 무엇을 보나 |
|---|---|---|
| `keyword` | 불법광고 키워드 사전 | 유형별 강/중/약 키워드. 띄어쓰기·기호 삽입(`카.지.노`), 자모 분리(`ㅋr지노`), 전각(`ＣＡＳＩＮＯ`), 동형 문자, leet(`c4sino`), 폭0 문자 등 **난독화 해제** 후 매칭. 주변에 '예방·단속·캠페인' 같은 **정상 맥락**이 있으면 감쇠해 계도성 게시물 오탐을 줄임 (`마약김밥`, `근무 일수`, `지역화폐 페이백` 등도 처리) |
| `contact` | 연락처·유도 채널 | 텔레그램/카카오톡/라인 ID, 오픈채팅·t.me 링크, 가입/추천 코드, `xx 쩜 com` 식 난독화 도메인, '도메인 변경' 안내, 숨김/이미지 속 휴대전화 번호 |
| `hidden_content` | 숨김 콘텐츠 분석 | `display:none`·화면 밖 배치·`font-size:0`·배경색과 같은 글자색·`clip`·`<style>` 클래스 규칙·`noscript`·HTML 주석·크기 0 iframe 등 **숨김 + 의심 내용/의심 링크** 조합 (접근성 숨김 텍스트, 드롭다운 메뉴는 정상 처리) |
| `link_reputation` | 외부 링크·이동 평판 | 의심 최상위도메인(.xyz 등), 단축 URL, 도메인 속 의심 단어(casino, toto…), 차단 목록, 배너 이미지 링크, **meta refresh 자동 이동**, 다른 사이트로의 리다이렉트 |
| `script_injection` | 스크립트 삽입·클로킹 | 검색 유입(referrer)·봇(userAgent) 조건부 리다이렉트, 외부 자동 이동, eval+디코딩 난독화, `document.write` 숨김 링크 삽입, 의심 도메인 스크립트 |
| `cloaking` | 클로킹 비교 | (옵션) 검색봇으로 위장해 다시 요청했을 때만 보이는 불법광고·리다이렉트 |
| `ngram_classifier` | ML 텍스트 분류기 | 문자 n-gram 해싱 + 로지스틱 회귀 (CPU 1ms 수준). **정답 데이터로 학습해야 활성화**(검증 탭 → ML 분류기 학습) |
| `ocr` | 이미지 OCR | PP-OCRv5 한국어 모델(ONNX Runtime, CPU). 외부 링크 배너·숨긴 이미지·의심 파일명 등 우선순위 순으로 처리, 움직이는 GIF 는 여러 프레임 확인, 결과 캐시 |
| `llm_verifier` | sLLM 재검증 | GGUF 소형 언어모델(llama.cpp CPU 추론). **생성 없이 '다음 한 글자' 확률**(A~G 유형 / N 정상)로 판정 → 1회 추론으로 빠름. 별도 프로세스에서 실행되어 모델 오류가 프로그램을 멈추지 않음 |

키워드 사전은 `nuriguard/resources/keywords/ko_illegal_ads.yaml` 이며, `data/keywords/*.yaml` 에 같은 형식으로
사용자 사전을 추가할 수 있습니다. 허용/차단 도메인 목록은 `data/domains/allowlist.txt`, `blocklist.txt` 에 추가합니다.

---

## CPU 에서 시간 안에 처리하기

| 방법 | 설명 |
|---|---|
| 단계적 탐지 | 수 ms 짜리 규칙/구조 분석을 먼저 하고, 비싼 OCR·sLLM 은 필요한 경우에만 |
| 조기 판정 | 1차 점수 ≥ `early_exit_score`(기본 0.95)면 OCR·sLLM 생략 |
| 대상별 시간 예산 | `scan.per_target_timeout_sec`(기본 20초). 남은 시간이 부족하면 남은 이미지 OCR·sLLM 을 건너뛰고 그때까지의 근거로 판정 (결과의 '생략된 단계'에 기록) |
| OCR 우선순위 | 외부 링크 배너 > 숨긴 이미지 > 의심 파일명 > 본문 이미지 순. 아이콘·로고·작은 이미지 제외, 같은 이미지는 1회만 |
| sLLM 최소 사용 | 애매한 구간만, 핵심 근거 위주의 짧은 프롬프트, 1회 추론(생성 없음), 시스템 프롬프트 KV 캐시 재사용 |
| 병렬 처리 | 대상 여러 개를 동시에 처리(네트워크 대기 활용), OCR 은 인스턴스 풀로 동시 실행 수 제한 |
| 캐시 | OCR·sLLM 결과를 내용 해시로 캐시 (`data/cache.sqlite`) |
| 모드 | **빠름**(OCR 최소, sLLM 끔) / **균형**(권장) / **정밀**(OCR 많이, 클로킹 확인) |
| 호환성 | sLLM 엔진은 AVX2 기준으로 빌드(최신 AVX-512 전용 명령 미사용). 모델 오류·CPU 비호환 시 해당 단계만 비활성화 |

---

## 검증 프로세스 (탐지 성능 확인)

![검증 화면](docs/images/validate.png)

**검증** 탭(또는 `nuriguard-cli evaluate`)에서 정답이 있는 데이터셋으로 성능을 측정합니다.

### 데이터셋 형식 (셋 중 하나)

1. `labels.csv` 가 있는 폴더 — 예시: [`samples/demo_dataset`](samples/demo_dataset/labels.csv)
   ```csv
   path,label,category,note
   pages/post_001.html,1,gambling,숨김 링크 삽입
   pages/notice_002.html,0,,정상 공지
   https://www.example.go.kr/board/view?id=3,1,loan,실제 URL 도 가능
   ```
   `label`: 1=불법광고 / 0=정상 (불법/정상, ad/normal 도 가능) · `category`: gambling, adult, loan, drug, medicine, fraud, other
2. `positive/`(불법) · `negative/`(정상) 하위 폴더 — `positive/gambling/…` 처럼 유형 폴더를 두면 유형도 인식
3. JSONL 텍스트 — 한 줄에 `{"text": "...", "label": 1, "category": "gambling"}`

### 측정 결과

- 전체 **F1 · 정밀도 · 재현율 · 정확도 · 오탐률 · AUC**, TP/FP/TN/FN, 최적 임계값
- **처리시간** 평균·p95·최대, 단계별(로드·1차탐지·OCR·sLLM) 시간 → 평가 PC 제한시간 대비 여유 확인
- **탐지기별 단독 성능**과 **기여도(ΔF1)** = 전체 F1 − 그 탐지기를 뺀 F1 (음수면 오히려 방해)
- 유형별 탐지율, **오탐·미탐 목록**(근거 포함)
- **가중치 자동 보정**: 탐지기 점수를 로지스틱 회귀로 결합하는 가중치를 학습해 제안 (5-겹 교차검증 F1 제시) → '보정 결과 적용'
- **기준선 비교**: 이전 결과를 기준선으로 저장해 두고, 변경 후 지표 변화와 '새로 맞힌/틀린 항목'을 비교
- 결과는 `data/eval_runs/<시각>_<데이터셋>/` 에 `report.html`, `predictions.csv`, `summary.json` 으로 저장

### 새 알고리즘을 추가할 때의 권장 절차

1. **기준선 만들기**: 현재 상태로 검증 실행 → *기준선으로 저장*
2. **플러그인 추가**: 탐지기 관리 → *플러그인 추가* (자동으로 **계약 검증** 실행: 형식·예외·시간·결정성·변별력·스레드 안전성·입력 불변성)
3. **다시 검증**: 새 탐지기의 단독 성능·기여도(ΔF1)·실행시간 확인 → *기준선과 비교* 로 새로 틀린 항목이 없는지 확인
4. **가중치 보정**: 도움이 되면 *보정 결과 적용*, 해가 되면 *사용* 체크 해제 또는 가중치 낮추기
5. **기준선 갱신**

---

## 탐지 알고리즘 추가·제거 (플러그인)

![탐지기 관리 화면](docs/images/detectors.png)

플러그인 폴더(설치 폴더의 `plugins/`)에 넣으면 자동으로 인식됩니다. GUI 의 **탐지기 관리** 탭에서
추가(.py / 폴더 / .zip)·제거(`_removed` 폴더로 이동, 복구 가능)·사용 여부·가중치·옵션을 관리합니다.

가장 간단한 형태 — 함수 하나:

```python
from nuriguard.sdk import text_detector

@text_detector(id="my_rule", name="나의 규칙", category="gambling", weight=0.8)
def detect(text):
    return 0.9 if "바카라" in text else 0.0
```

- **클래스형**(옵션·모델 로드·근거 반환), **패키지 폴더형**(여러 파일·모델 동봉), **외부 프로그램형**
  (`plugin.yaml` — C#/Java/별도 파이썬 등 어떤 언어든 표준입력 JSON → 표준출력 JSON) 모두 지원
- 같은 ID 로 넣으면 기본 탐지기를 **교체**할 수 있습니다.
- 자세한 방법과 예시: [plugins/README.md](plugins/README.md), [plugins/_examples](plugins/_examples)

---

## sLLM 만들기 (파인튜닝)

기본 설치본에는 범용 소형 모델(Qwen2.5-1.5B-Instruct, Apache-2.0, Q4_K_M 양자화)이 들어가며,
**실제 불법광고/정상 데이터로 파인튜닝한 전용 sLLM** 으로 교체하면 재검증 정확도가 크게 올라갑니다.

1. 정답 데이터셋 준비(검증과 같은 형식)
2. `python training/build_sllm_dataset.py 데이터셋 --ocr` — 앱이 실제로 쓰는 것과 **같은 프롬프트**로 학습 데이터 생성
3. GPU PC/Colab 에서 `python training/finetune_lora.py --train … --merge` (LoRA)
4. llama.cpp 로 GGUF 변환·Q4_K_M 양자화 → `models/llm/` 에 넣기
5. `nuriguard-cli evaluate 데이터셋 --model models/llm/내모델.gguf` 로 기존 모델과 비교

자세한 절차: [training/README.md](training/README.md)

---

## 설치본 빌드

### GitHub Actions (권장 — 빌드 PC 불필요)

- **CI** (`.github/workflows/ci.yml`): 테스트 + 한국어 OCR 모델로 데모 데이터셋 검증
- **Windows 설치본 빌드** (`.github/workflows/build-windows.yml`)
  - PR: OCR 포함 *lite* 설치본 빌드 + 설치본 자체 동작 검사(명령줄 검사·검증·진단, sLLM 별도 프로세스 동작, GUI 실행)
  - 수동 실행(workflow_dispatch): `include_llm` 을 켜면 sLLM 모델 포함, `llm_url` 로 직접 만든 GGUF 지정
  - `v*` 태그 push: sLLM 포함 설치본을 릴리스에 첨부
  - 결과물: Actions 실행 페이지의 **Artifacts** → `NuriGuard-windows`

### 로컬 PC 에서 빌드

필요: Python 3.12, Visual Studio Build Tools(C++), CMake, Inno Setup 6

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1            # lite (sLLM 모델 제외)
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -WithLlm   # sLLM 모델 포함
```

결과: `installer_output\NuriGuard-Setup-*.exe`, `NuriGuard-portable-*.zip`

---

## 명령줄(CLI) 사용법

설치 폴더의 `nuriguard-cli.exe` (소스에서는 `python -m nuriguard <명령>`)

```bash
nuriguard-cli scan https://www.example.go.kr/board/list.do --crawl --depth 1 --out 결과.xlsx
nuriguard-cli scan 저장폴더 urls.txt --mode fast --timeout-per-target 10 --out result.csv
nuriguard-cli evaluate 검증데이터셋 --set-baseline            # 검증 + 기준선 저장
nuriguard-cli evaluate 검증데이터셋 --compare-baseline --apply-tuning
nuriguard-cli plugins list | validate [ID…] | add 파일.py | remove ID | enable ID | disable ID
nuriguard-cli train-ngram 검증데이터셋 [--ocr]
nuriguard-cli diagnose --bench                                 # 평가 PC 속도 측정 + 권장 설정
```

---

## 폴더 구조와 설정

```
NuriGuard/                      (설치 폴더 · 포터블 폴더)
├─ NuriGuard.exe                GUI
├─ nuriguard-cli.exe            명령줄
├─ models/ocr/                  det.onnx, rec_korean.onnx (교체 가능)
├─ models/llm/                  *.gguf (첫 번째 파일 사용, 설정에서 지정 가능)
├─ plugins/                     외부 탐지 알고리즘 (_examples 는 예시, _removed 는 제거된 플러그인)
├─ samples/demo_dataset/        데모 검증 데이터셋
└─ data/                        config.yaml(사용자 설정), cache.sqlite, eval_runs/, models/ngram.npz, logs/
```

저장소 구조:

```
nuriguard/core/        데이터 모델, 플러그인 인터페이스, 레지스트리, 파이프라인, 결합, 키워드 엔진
nuriguard/loaders/     URL·파일 로더, HTML 숨김 분석, 크롤러, 이미지 처리
nuriguard/detectors/   기본 탐지기, 외부 프로그램 어댑터, sLLM 재검증기
nuriguard/enrichers/   OCR
nuriguard/llm/         sLLM 백엔드(별도 프로세스), 프롬프트
nuriguard/ml/          n-gram 분류기 학습/추론
nuriguard/evaluation/  데이터셋, 지표, 검증 실행기, 보고서, 플러그인 계약 검증
nuriguard/gui/         PySide6 GUI
nuriguard/sdk.py       플러그인 작성용 공개 API
packaging/             PyInstaller·Inno Setup·모델 다운로드·빌드 스크립트
training/              sLLM 파인튜닝 도구
```

설정 기본값은 `nuriguard/resources/default_config.yaml` 에 주석과 함께 있으며, GUI 에서 바꾼 값은 `data/config.yaml` 에 저장됩니다.

---

## 공모전 요건 대응과 확인할 점

| 항목 | 현재 구현 | 확인 필요 |
|---|---|---|
| 실행 환경 | 윈도우 10/11 x64, GPU 불필요, 관리자 권한 불필요 설치 | 평가 PC OS·CPU·RAM (진단 기능으로 확인) |
| 추가 설치 없음 | 파이썬·Qt·OCR·sLLM 엔진·모델·VC++ 런타임 동봉, 포터블 zip 제공 | 인터넷 차단 환경 여부 (모델은 모두 동봉되어 오프라인 동작) |
| 제한 시간 | 대상별/전체 제한 시간, 모드 프리셋, 조기 판정, 단계 생략 기록 | 모집요강의 시간 기준(건당/전체)에 맞춰 설정값 조정 |
| 입력 형식 | URL, URL 목록(txt/csv), HTML/MHT/이미지/텍스트 파일, 폴더, 크롤링 | 평가용 데이터가 URL 인지 저장 파일인지, 스크린샷인지 |
| 출력 형식 | Excel/CSV/HTML/JSON (판정·점수·유형·근거·시간) | 요구하는 결과 파일 양식(열 이름 등) → `nuriguard/exporters.py` 에서 맞춤 |
| 탐지 대상 | 도박·음란·불법대출·마약·불법의약품·위조/사기 + 숨김/클로킹/리다이렉트 | 모집요강의 불법광고 정의·유형 분류 |
| 제출물 | 설치 파일 + 소스 + 설명서 | 제출 형식(실행파일/소스/문서) |

---

## 한계와 다음 단계

- **실제 데이터 확보가 가장 중요**합니다. 키워드 사전·가중치는 일반적인 불법광고 패턴을 기준으로 했고,
  ML 분류기와 sLLM 은 실제 수집 데이터로 학습해야 제 성능이 나옵니다. (데모 데이터셋은 절차 확인용 최소 예시)
- 자바스크립트로 나중에 그려지는 내용은 원본 HTML·스크립트 분석으로만 판단합니다 (브라우저 렌더링 미사용 —
  필요하면 렌더링 로더를 플러그인으로 추가 가능).
- OCR 은 장식이 심한 글꼴·아주 작은 글씨에서 인식률이 떨어질 수 있습니다 (정밀 모드·모델 교체로 보완).
- 첨부파일(HWP/PDF) 본문 분석은 아직 없습니다 (`Enricher` 플러그인으로 추가 가능).

라이선스: Apache-2.0 (동봉 모델은 각 모델의 라이선스를 따릅니다 — PP-OCR: Apache-2.0, Qwen2.5-1.5B/0.5B-Instruct: Apache-2.0)
