# 탐지 알고리즘 플러그인 만들기

이 폴더(설치본에서는 `NuriGuard\plugins\`)에 넣은 파일/폴더는 프로그램 시작 시(또는 탐지기 관리 탭의
**다시 불러오기**) 자동으로 인식됩니다. 이름이 `_` 로 시작하는 파일·폴더는 무시합니다
(`_examples` = 예시, `_removed` = 제거된 플러그인 보관).

추가한 뒤에는 **탐지기 관리 → 선택 검증**(계약 검증)과 **검증 탭**(정답 데이터로 기여도 확인)을 꼭 실행하세요.

## 1. 함수 하나로 (가장 쉬움)

```python
# plugins/my_keywords.py
from nuriguard.sdk import text_detector

@text_detector(id="my_keywords", name="나의 키워드", category="gambling", weight=0.8,
               description="추가 키워드 목록으로 도박 광고를 찾습니다.")
def detect(text):          # def detect(text, ctx) 도 가능
    hits = [w for w in ("단어1", "단어2") if w in text]
    return min(1.0, 0.5 * len(hits))
```

반환값은 다음 중 아무거나 가능합니다.

| 반환 | 의미 |
|---|---|
| `0.87` (float) | 불법광고 가능성 0~1 |
| `True` / `False` | 1.0 / 0.0 |
| `(0.87, "gambling")` | 점수 + 유형 |
| `(0.87, "gambling", "근거 설명")` | 점수 + 유형 + 근거 |
| `{"score": 0.87, "category": "loan", "message": "...", "evidence": "..."}` | 사전 |
| `DetectorResult(...)` | 전체 제어 (여러 근거, 유형별 점수 등) |

페이지 전체(링크·이미지·숨김 영역 등)를 보려면 `@page_detector` 를 쓰고 `def detect(page)` 로 받습니다.

## 2. 클래스로 (옵션·모델 로드·여러 근거)

```python
from nuriguard.sdk import Detector, DetectorResult, Finding, Phase, PluginUnavailable, SegmentSource

class MyModelDetector(Detector):
    id = "my_model"                 # 영문 소문자/숫자/_/- , 다른 탐지기와 겹치지 않게
    name = "나의 모델 탐지기"
    version = "1.0.0"
    author = "홍길동"
    description = "ONNX 분류 모델로 숨김 영역 텍스트를 판정"
    phase = Phase.FINAL             # STATIC: OCR 전 / FINAL: OCR 텍스트까지 받은 뒤
    default_weight = 0.8            # 결합 가중치 (GUI 에서 조정 가능)
    cost = "medium"                 # low / medium / high → 시간이 부족하면 high 는 건너뛸 수 있음
    default_options = {"threshold": 0.5}
    thread_safe = True              # 여러 스레드에서 동시에 호출해도 안전하지 않으면 False

    def setup(self, env):
        path = env.models_dir / "my_model.onnx"      # 설치 폴더 models/ 아래
        if not path.exists():
            raise PluginUnavailable("my_model.onnx 가 없습니다")
        import onnxruntime as ort
        self.sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])

    def detect(self, page, ctx):
        text = page.text([SegmentSource.HIDDEN, SegmentSource.OCR])
        if not text or ctx.time_up(1.0):           # 남은 시간 확인
            return 0.0
        score = ...                                 # 모델 추론
        return DetectorResult(detector=self.id, score=score, category="gambling",
                              findings=[Finding(self.id, "gambling", score, "모델 판정", evidence=text[:100])])
```

`page` 에서 쓸 수 있는 정보 (`nuriguard/core/models.py` 의 `PageContent`)

| 속성 | 내용 |
|---|---|
| `page.url`, `page.host`, `page.title` | 주소, 호스트, 제목 |
| `page.segments` / `page.text([소스...])` | 텍스트 구간. 소스: VISIBLE(본문), HIDDEN(숨김), COMMENT(주석), META, TITLE, ATTRIBUTE(alt 등), SCRIPT, OCR, CLOAKED, PLAIN |
| `page.links` | `href, text, host, is_external, hidden, technique` |
| `page.images` | `src, alt, width, height, link_href, hidden` |
| `page.scripts`, `page.frames`, `page.meta_refresh`, `page.redirect_chain` | 스크립트, iframe, 자동 이동 |
| `page.html` | 원본 HTML |

`ctx` (DetectionContext): `ctx.remaining()` 남은 초, `ctx.time_up(여유초)`, `ctx.config.get("설정.경로")`,
`ctx.services.keywords` (키워드 엔진), `ctx.services.get("이름", 생성함수)` (무거운 자원 공유),
`ctx.shared["detector_results"]` (앞서 실행된 탐지기 결과).

그 밖의 종류: `TextDetector`(`detect_text(text, ctx)` 만 구현), `Verifier`(애매한 경우 재검증, sLLM 같은 역할),
`Enricher`(페이지에 텍스트 추가 — 예: 첨부파일 본문 추출).

## 3. 폴더(패키지)로 — 여러 파일, 모델 파일, 추가 라이브러리 동봉

```
plugins/my_package/
  __init__.py          ← 여기서 탐지기 클래스를 import (from .detector import MyDetector)
  detector.py
  model.onnx
  vendor/              ← 순수 파이썬 추가 라이브러리를 넣으면 자동으로 import 경로에 추가
```

설치본에 포함된 라이브러리: numpy, lxml, Pillow, requests, PyYAML, onnxruntime, opencv(headless), openpyxl.
그 외 C 확장이 필요한 라이브러리는 4번(외부 프로그램) 방식을 권장합니다.

## 4. 외부 프로그램 연동 (어떤 언어든)

```yaml
# plugins/my_tool/plugin.yaml
id: my_tool
name: 외부 탐지 프로그램
version: 0.1.0
type: command
kind: text                    # text: 텍스트만 / page: 링크·이미지·구간 정보까지
command: ["detector.exe", "--json"]   # 상대 경로는 이 폴더 기준, {python} = 파이썬 실행 파일
timeout_sec: 10
category: gambling
weight: 0.8
```

프로그램은 **표준입력**으로 UTF-8 JSON `{"text": "...", "url": "...", "title": "..."}`
(`kind: page` 면 `segments`, `links`, `images`, `scripts` 추가)를 받고, **표준출력 마지막 줄**에
`{"score": 0.9, "category": "gambling", "message": "근거"}` 를 출력하면 됩니다. 예시: `_examples/example_command_plugin`.

## 5. 기본 탐지기 교체

기본 탐지기와 **같은 ID**(예: `keyword`)로 플러그인을 만들면 기본 탐지기를 대체합니다
(탐지기 관리 탭의 출처가 '플러그인'으로 표시). 되돌리려면 플러그인을 제거하세요.

## 계약 검증 항목 (자동 실행)

메타데이터 · 초기화 · 실행 계약(예외 없음, 0~1 점수, 근거 형식) · 처리 시간 · 결정성(같은 입력 → 같은 점수) ·
변별력(불법 표본 > 정상 표본) · 스레드 안전성 · 입력 불변성(페이지 데이터를 수정하지 않음)
