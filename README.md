# NuriGuard — 공공 웹사이트 불법광고 탐지 도구

공공 웹사이트의 **진입 URL 하나**를 입력하면 하위 페이지·게시글·댓글·iframe 을 자동으로 탐색해
화면에서 **숨기거나 변형한 불법광고**(도박·성인물 등)를 요소 단위로 찾아내고,
공모전 표준 스키마의 **`result.json` / `result_extra.json`** 과 업무용 결과 화면·보고서를 만드는 **Windows 프로그램**입니다.

> **결과 파일 위치**: `result.json`, `result_extra.json` 은 **구동 파일(`NuriGuard.exe`)이 있는 폴더**에 생성됩니다.
> (설치본 기본: `%LOCALAPPDATA%\Programs\NuriGuard\`, 포터블: 압축을 푼 폴더. 그 폴더에 쓸 수 없을 때만
> `%APPDATA%\NuriGuard\` — 화면 상태 줄에 실제 경로 표시) → 자세한 내용: [사용설명서](docs/사용설명서.md)
>
> **상용 AI API 를 사용하지 않습니다.** 모든 분석은 평가 PC 의 CPU·RAM 에서 실행되며 API 키가 필요 없습니다.

![사이트 점검 화면](docs/images/audit.png)

- **주요 탐지 유형 4종** — 닮은꼴 글자 위장(`HOMOGLYPH`) · 자모 분해(`JAMO`) · 투명 텍스트(`TRANSPARENT`) · 화면 밖 은닉(`OFFSCREEN`)
- **실제 브라우저 기준 판정** — 동봉 Chromium 또는 Windows 11 기본 **Edge** 를 화면 없이 띄워 외부 CSS·상속·자바스크립트로
  불러온 댓글까지 반영된 **계산 스타일**로 은닉 여부를 판단. 브라우저를 쓸 수 없으면 정적 분석으로 자동 전환
- **고유 CSS 선택자** — 모집요강 표기 규칙(태그·클래스, 클래스 없는 요소 `nth-of-type`, `iframe[src="절대주소"] >>> 선택자`)을 따르고
  문서 안에서 **정확히 한 요소**만 가리키는지 확인
- **정확도 우선** — 숨김·변형이 있어도 문구가 불법광고가 아니면 기록하지 않음 (접근성 '본문 바로가기', 닫힌 메뉴, '（주）' 등).
  '카지노'·'토토' 같은 **유형 단어가 하나만** 있고 광고 신호·연락처가 없는 문구(접힌 댓글의 '카지노 관련 기사 봤어요' 등)는
  숨겨져 있어도 바로 광고로 보지 않고 sLLM 재확인 후보로 둠
- **숨은 페이지·늦게 뜨는 글까지** — 링크가 끊긴 옛 글은 사이트맵(`sitemap.xml`)으로, 무한 스크롤·지연 불러오기 글은
  스크롤해서(페이지 안 댓글 상자처럼 **상자 안을 스크롤**해야 나오는 글 포함), '댓글 더보기' 글은 눌러서 불러온 뒤 분석.
  페이지가 여는 **팝업 창**(`window.open`)과 **폼을 POST 로 보내 여는 게시글**(전자정부 게시판)도 따라감
- **빠름** — 탭 여러 개 동시 탐색, 느린 추가 분석(OCR)은 '탐지 완료' 뒤 실행. 테스트 사이트(17쪽) 약 5초, 330쪽 사이트 약 19초
- **추가 탐지 유형 14종**(`result_extra.json`) — 이미지 속 광고(OCR), 보이지 않는 문자, 구분자 삽입, 주석·CSS·속성값·`<noscript>` 은닉,
  다른 요소 뒤에 가려진 문구, 불법 링크, 자동 이동 등
- **추가 설치 없음** — 설치 프로그램 하나에 파이썬·브라우저 제어 드라이버·OCR 모델·VC++ 런타임 포함 (관리자 권한 불필요)
- **탐지 알고리즘 추가·제거가 쉬운 플러그인 구조**와 **정답셋 채점(적격평가 방식) 검증 도구** 내장

---

## 목차

1. [빠른 시작](#빠른-시작)
2. [동작 방식](#동작-방식)
3. [탐지 유형과 위치(location) 규칙](#탐지-유형과-위치location-규칙)
4. [시간 안에 끝내기 (CPU 전용)](#시간-안에-끝내기-cpu-전용)
5. [검증: 정답셋 채점](#검증-정답셋-채점)
6. [탐지 알고리즘 추가·제거 (플러그인)](#탐지-알고리즘-추가제거-플러그인)
7. [명령줄(CLI)](#명령줄cli)
8. [설치본 빌드](#설치본-빌드)
9. [모집요강 대응표와 주최 측 확인 사항](#모집요강-대응표와-주최-측-확인-사항)
10. [그 밖의 기능: 페이지·파일 검사, sLLM](#그-밖의-기능-페이지파일-검사-sllm)

문서: [사용설명서](docs/사용설명서.md) · [실행·빌드 매뉴얼](docs/실행_빌드_매뉴얼.md) · [플러그인 만들기](plugins/README.md) · [기획서 초안(서식4)](docs/기획서_초안.md)

---

## 빠른 시작

1. GitHub **Actions → "Windows 설치본 빌드"** 결과(Artifacts) 또는 릴리스에서 받습니다.
   - `NuriGuard-Setup-<버전>.exe` (sLLM 포함) / `…-lite.exe` (sLLM 제외) / `NuriGuard-portable-<버전>.zip`
2. 설치 후 **NuriGuard 불법광고 탐지기** 실행 → 왼쪽 메뉴 **사이트 점검**
3. 첫 화면 가운데 캡슐에 진입 URL 입력 → **[▶]**(또는 Enter) → 캡슐이 위로 올라가며 결과 화면이 열리고, 상태 줄에 **탐지 완료**가 나오면 `result.json` 저장 완료
4. 표에서 결과를 선택하면 오른쪽에 **근거 원문·판단 근거·위치·조치 방법**이 나오고, **[근거 화면]** 으로 숨김을 풀어 강조한
   화면을 저장할 수 있습니다. 처리 상태(불법광고 확인/오탐/조치 완료)·메모, 보고서(HTML/엑셀/CSV), 점검 이력,
   **이전 점검 대비 신규·계속·재발** 표시(처리 상태 이어받기)로 결과를 관리합니다.
5. **[테스트 사이트로 검증]** 을 누르면 내장 테스트 사이트(정답 32건)를 점검하고 바로 채점합니다.

소스에서 실행:

```bash
pip install -r requirements-dev.txt && pip install --no-deps rapidocr==3.9.2
python -m nuriguard                                   # GUI
python -m nuriguard.cli audit https://www.example.go.kr/   # 명령줄 점검 → ./result.json
python -m pytest -q                                   # 테스트
```

---

## 동작 방식

```
진입 URL
  │  [탐지 시작] ─ 시작 시각 기록, 요소 탐지기 준비, (있으면) sLLM 로드를 백그라운드로 시작
  ▼
탐색 엔진 (브라우저 탭 N개 동시)                       브라우저를 못 쓰면 → 정적 분석 엔진(lxml + CSS 계산, CSS 변수·옛 표현 속성 포함)
  │  페이지 열기 → 로딩·네트워크 안정 대기(AJAX 댓글) → 모든 프레임(iframe 중첩)에서 요소 추출기 실행
  │   · 텍스트 요소별 원문, 계산 스타일로 판정한 은닉 정보 [기법, 사유, 기법이 적용된 요소]
  │   · 고유 CSS 선택자, 링크·이미지·주석·CSS content·속성값·스크립트
  │  스크롤에 반응하는 긴 페이지·스크롤 상자는 한 화면씩 내려 무한 스크롤·지연 불러오기 글까지, '더보기'는 눌러서 불러온 뒤 분석
  │  같은 호스트 링크만 따라감 (삭제·로그아웃·파일 제외, 쿼리 값이 다르면 다른 페이지, 같은 내용은 1번만)
  │  스크립트 링크는 눌러 이동할 주소만 알아냄: location 이동·팝업 창(window.open)·POST 폼 이동(폼 값을 붙인 GET 주소로)
  │  링크를 다 따라간 뒤 사이트맵(robots.txt 의 Sitemap:, /sitemap.xml)에만 있는 주소도 방문 (링크가 끊긴 옛 글)
  │  보안 확인 화면(Cloudflare 등) → 우회하지 않고 브라우저 창을 띄워 사용자가 직접 통과 → 같은 창으로 이어서 탐색
  ▼
요소 탐지기 (플러그인) ─ HOMOGLYPH / JAMO / TRANSPARENT / OFFSCREEN + 추가 유형(ETC)
  │   └ '불법광고 문구인가' 판정: 키워드 사전(정규화·자모 조합·전각/동형 치환·정상 맥락 감쇠) + 사용자 텍스트 탐지기
  ▼
애매한 후보만 sLLM(CPU) 일괄 재확인 (모델이 없으면 후보 제외 = 정확도 우선)
  ▼
result.json / result_extra.json 작성 ─ [탐지 완료] (meta.elapsed_sec)
  ▼
(탐지 완료 뒤) 이미지 OCR 등 느린 추가 유형 → result_extra.json 갱신, 점검 이력·보고서
```

---

## 탐지 유형과 위치(location) 규칙

| 코드 | 이름 | 판정 (브라우저 계산 스타일 기준) |
|---|---|---|
| `HOMOGLYPH` | 닮은꼴 글자 위장 | 키릴·그리스·전각·수학 영숫자·원문자 등 닮은 문자, 모음 대신 쓴 영문(ㅋr), 숫자 섞은 영단어(c4sino), 악센트 붙은 라틴 문자(mégà), 원 안의 한글(㉸지노), 라틴 문자 닮은 체로키·리수 문자 → 정규화하면 불법광고 문구 |
| `JAMO` | 자모 분해 | 음절을 자모로 쪼갠 문구(호환·조합형·반각 자모) → 조합하면 불법광고 문구. 자음만의 ㅋㅋ·ㅎㅎ 제외. 초성 줄임말(ㅋㅈㄴ=카지노)은 자모 분해가 아니므로 광고 판정에만 사용 |
| `TRANSPARENT` | 투명 텍스트 | 배경색과 같은 글자색(명암 대비 ≤ 1.15:1, 배경은 조상 요소 배경색 합성), `color:transparent`/알파 ≤ 0.1, `opacity` < 0.1(겹친 opacity 의 곱 포함), `visibility:hidden`, 완전히 투명한 `mask-image`, 한 가지 색 그라데이션 배경 위 같은 색 글자, `<font color>`·CSS 변수·시스템 색(`Canvas`)·최신 색 표기(`oklch()`·`lab()`·`color()`·`color-mix()`)로 지정한 색, `background:currentColor`, 애니메이션 끝 상태(`opacity:0` 으로 멈춤), SVG 글자의 `fill`(none·투명·`fill-opacity:0`·뒤 도형/배경과 같은 색). 그라데이션 글자(`background-clip:text`)·테두리 글자(`-webkit-text-stroke`)·그림자 글자는 보이므로 제외 |
| `OFFSCREEN` | 화면 밖 은닉 | `display:none`(조상 포함), `content-visibility:hidden`, 3px 미만 글자, 자간을 줄여 글자를 한 자리에 겹침(`letter-spacing:-1em`), 글자 영역이 문서 밖(`left:-9999px`, `top`, `margin`, `transform`)·화면 밖에 고정(`position:fixed; bottom:-500px`), `text-indent`, 0~1px 상자+overflow·`clip`·넓이 0 `clip-path`(sr-only·점이 한 곳인 polygon), 크기 0 SVG, 변형으로 그리는 크기가 0(`scale:0`, `rotateY(90deg)` 등)·`zoom` 으로 아주 작아진 글자, 부모 overflow 잘림(absolute·fixed 로 상자 밖에 나와 보이는 글은 제외), 닫힌 `<details>`, 그려지지 않는 `<canvas>`·`<video>` 대체 내용, 그 밖에 브라우저가 그리지 않는 요소 |

- **location = 기법이 적용된 요소**: 투명/화면 밖은 숨김 스타일이 지정된 요소(상속된 경우 지정한 조상),
  자모/닮은꼴은 변형 글자를 직접 담은 요소. 같은 요소에 두 기법이 겹치면 기법별로 따로 기록.
  메뉴·탭처럼 큰 정상 컨테이너가 숨겨진 경우에는 그 안의 광고 요소만 기록합니다.
- **선택자**: `div.notice-board > span.visually-hidden`, `table.tbl tr:nth-of-type(5) > td.title > a:nth-of-type(1)`,
  `iframe[src="https://…/widget/notice"] >>> div.wrap > span.hidden-link`. 브라우저가 자동으로 넣는 `tbody` 는
  후손 결합자(공백)로 건너뛰어 원본 HTML 기준으로도 같은 요소를 가리키게 하고, ID 가 있으면 짧게 고정합니다.
- **url**: 요소가 있는 페이지의 최종 주소(`#`·세션 ID `;jsessionid=…` 제거). iframe 안 요소는 바깥 페이지 주소.
- 추가 유형(`result_extra.json`, `technique: "ETC"`): `PLAIN_AD`, `ZERO_WIDTH`, `SEPARATOR`, `LOW_CONTRAST`,
  `HTML_COMMENT`, `NOSCRIPT`, `CSS_CONTENT`, `ATTRIBUTE_TEXT`, `OVERLAP`(다른 요소 뒤에 가려짐), `ILLEGAL_LINK`, `AUTO_REDIRECT`,
  `SCRIPT_INJECTION`, `HIDDEN_IFRAME`, `IMAGE_AD`(OCR) — 설명은 [사용설명서 6장](docs/사용설명서.md#6-탐지-유형)
- 유형 단어 하나 규칙: 숨기거나 변형한 문구라도 유형 단어(카지노·토토 등)가 하나뿐이고 광고 신호(가입·지급·코드 등)·연락 채널이
  없으면 광고로 기록하지 않고 sLLM 재확인 후보로 둡니다. 숨긴 영역 안 여러 문장에 단어가 하나씩 흩어진 경우도 같습니다
  (설정 `audit.single_term_max`, 0 = 끔). 모집요강 예시 문구는 모두 그대로 광고로 판정합니다.

---

## 시간 안에 끝내기 (CPU 전용)

| 방법 | 설명 |
|---|---|
| 동시 탐색 | 브라우저 탭 4~12개(CPU 코어 수의 3배)로 페이지를 동시에 열고 분석 (추천 설정 찾기 결과: 4코어에서 8탭 → 12탭이 16% 빠름) |
| 함정 피하기 | 달력의 '다음 달'처럼 날짜만 바뀌며 끝없이 이어지는 링크는 연속 12번까지만 (게시글 300개 + 달력 사이트: 435쪽 → 361쪽) |
| 필요한 것만 계산 | 요소 추출기는 텍스트 요소의 스타일만 계산하고, 선택자는 검출된 요소만 추가 계산 |
| 가벼운 판정 | 불법광고 문구 판정은 키워드 엔진(수 ms). sLLM 은 **애매한 후보만** 탐색이 끝난 뒤 일괄로, 모델 로드는 탐색과 동시에 |
| 느린 작업 분리 | 이미지 OCR 은 result.json 작성(탐지 완료) **뒤** 실행 → 검출 시간에 포함되지 않음 |
| 짧은 대기 | 고정 대기 대신 문서·스크립트·XHR 요청을 직접 세어 200ms 조용하면 바로 분석 (이미지·글꼴·롱 폴링 제외) |
| 불필요한 자원 차단 | 글꼴·동영상 요청 차단, 팝업·대화상자 자동 닫기, 삭제/로그아웃/파일 링크 제외 |
| 시간 예산 | 전체 예산(기본 20분, 상한 30분)을 넘기면 탐색을 멈추고 그때까지의 결과로 result.json 작성 |
| 모드 | 빠름(sLLM·OCR 끔) / 균형(권장) / 정밀 |

---

## 검증: 정답셋 채점

적격평가와 같은 방식으로 `result.json` 을 채점해 **정답 검출 수·정확도(정밀도)·미탐·오탐 목록과 추정 점수**를 보여 줍니다.

- URL: 끝 `/`·http/https·`#` 무시, 쿼리 순서 무시(값이 다르면 다른 페이지)
- location: 표기가 달라도 **같은 요소**면 정답 — 브라우저로 페이지를 열어 두 선택자가 가리키는 요소를 비교
  (iframe 경로 `>>>` 포함). 두 곳 이상을 가리키면 오답. 브라우저가 없으면 정적 HTML 로 비교
- 중복 제출은 1건, 스키마 위반 항목은 제외

사용 방법: 사이트 점검 화면 **[테스트 사이트로 검증]** / **[정답셋 채점]**, 또는

```bash
nuriguard-cli audit https://대상/ --answers 정답.json            # 점검 + 채점
nuriguard-cli score result.json 정답.json [--base https://대상]  # 채점만
nuriguard-cli testsite --port 8765                                # 내장 테스트 사이트 (정답: test)
```

정답 파일: `{"items": [{"url": "...", "location": "...", "technique": "JAMO"}]}`, result.json 형식, 또는 CSV(`url,location,technique`).

### 벤치마크 사이트 8종과 추천 설정 찾기

![검증 - 벤치마크 채점 결과 화면](docs/images/validate.png)

**검증 → 사이트 점검 · 추천 설정** 화면(또는 `nuriguard-cli bench` / `tune`)에서 형태가 서로 다른 벤치마크 사이트 8종
(정답 144건: 사이트맵에만 있는 옛 글·팝업 창이 있는 기관 누리집, `javascript:` 링크·세션 ID 주소·POST 로만 여는 자료실이 있는 전자정부 게시판,
iframe 위젯, CSS·SVG 은닉 변형 60여 가지(최신 색 표기·애니메이션·CSS 중첩 포함), 문자 변형(악센트·원 한글·체로키·첫가끝 자모 포함),
AJAX 댓글·무한 스크롤·스크롤 상자 커뮤니티, 게시글 300개 + 달력 함정의 대형 사이트,
**광고 없는 정상 사이트**)를 실제로 점검해 채점하고,
판정 기준·대기 시간·동시 탭 수를 하나씩 바꿔 보며 **검출·정확도가 가장 높고 (같으면) 더 빠른 추천 설정**을 찾습니다.
설정마다 "같은 결과가 나온 값의 범위"도 보여 주므로 기본값이 얼마나 여유 있는지 알 수 있습니다.
벤치마크로 찾은 문제(스크립트 링크 클릭 뒤 오류 화면, 늦게 끼워 넣는 문구, 높이 0 상자 중복 기록, 도박 예방 안내 오탐,
달력 함정, 유형 단어 하나뿐인 정상 언급, 90도 돌린 글·잘림 상자 밖에 나온 글·그라데이션 글자 오탐, 세션 ID 주소 중복)는 고쳤고,
현재 기본 설정은 8종 모두 **정답 144건 검출·오탐 0건**입니다
(CI 에서 매번 확인).

```bash
nuriguard-cli bench                    # 현재 설정으로 8종 채점 (추정 점수, 사이트별 검출·오탐·시간)
nuriguard-cli bench --set audit.idle_ms=400 --sites egov,community   # 설정을 바꿔 일부 사이트만
nuriguard-cli tune --full --apply      # 추천 설정 찾기 (모든 항목) → 이 PC 설정에 저장
nuriguard-cli benchsite                # 사이트 직접 열어 보기 (http://127.0.0.1:8766/)
```
내장 테스트 사이트([`nuriguard/resources/test_site`](nuriguard/resources/test_site))는 모집요강 예시 문구로 만든 21건과 추가 사례 11건(띄어 쓴 자모·text-fill-color·먼 위치·지연 로딩 iframe·스크립트 전용 링크·'댓글 더보기'·'더보기'/AJAX 페이지 번호로만 갈 수 있는 글 등)
(게시판 표·AJAX 댓글·중첩 iframe·tbody 없는 표·sr-only·text-indent·same-color·visibility 등)과
정상 숨김 텍스트(본문 바로가기, 닫힌 메뉴, 불법도박 예방 안내 등)로 구성되어 있습니다.

---

## 탐지 알고리즘 추가·제거 (플러그인)

![탐지기 관리 화면](docs/images/detectors.png)

`plugins/` 폴더에 파일을 넣거나 **탐지기 관리** 화면에서 추가(.py / 폴더 / .zip)·제거·사용 여부·옵션을 관리합니다.
사이트 점검용 요소 탐지기는 함수 하나로 만들 수 있습니다.

```python
from nuriguard.sdk import element_detector

@element_detector(id="reversed_text", name="거꾸로 쓴 광고", extra_name="REVERSED(거꾸로 쓴 광고 문구)")
def detect(text, rec):
    return "거꾸로 쓴 '카지노'" if "노지카" in text else None
```

- 기본 4종 탐지기(`homoglyph`, `jamo`, `transparent_text`, `offscreen_text`)와 **같은 ID** 로 넣으면 개선 버전으로 교체됩니다.
- 텍스트 탐지기(`@text_detector`)를 추가하면 요소 탐지기의 불법광고 문구 판정에도 함께 반영됩니다.
- 추가하면 **계약 검증**(형식·시간·결정성·테스트 사이트 정답 대비 검출 수)이 자동 실행되고,
  **[테스트 사이트로 검증]** / 정답셋 채점으로 전체 성능 변화를 확인합니다.
- 자세한 방법: [plugins/README.md](plugins/README.md), 예시: [plugins/_examples](plugins/_examples)

---

## 명령줄(CLI)

설치본의 `nuriguard-cli.exe` 는 **터미널에서 명령을 붙여** 실행하는 프로그램입니다 (설치 폴더는 PATH 에 추가되지 않음).

- 시작 메뉴의 **NuriGuard 명령줄 (nuriguard-cli)** 을 열면 설치 폴더에서 명령 프롬프트가 열립니다 → `nuriguard-cli audit https://…`
- 직접 열 때: PowerShell 에서 `cd $env:LOCALAPPDATA\Programs\NuriGuard` (포터블은 압축을 푼 폴더) 뒤 `.\nuriguard-cli audit https://…`
- 탐색기에서 `nuriguard-cli.exe` 를 두 번 누르면 도움말과 함께 `nuriguard-cli>` 입력줄이 나오며, 명령을 입력해 실행할 수 있습니다
  (v0.3.4 이전에는 도움말만 찍고 창이 바로 닫혔습니다)

```text
nuriguard-cli audit <진입URL> [--out 폴더] [--mode fast|balanced|thorough] [--engine auto|browser|static]
                    [--channel msedge|chrome] [--budget 초] [--max-pages N] [--no-llm] [--no-deferred]
                    [--show-browser] [--no-challenge-window] [--answers 정답파일 --base 주소] [--json]
nuriguard-cli score <result.json> <정답파일|test> [--base 주소] [--resolver browser|static|string]
nuriguard-cli testsite [--port 8765]
nuriguard-cli benchsite [--port 8766] [--export 폴더]          # 벤치마크 사이트 8종
nuriguard-cli bench [--sites …] [--set 설정=값 …] [--json]      # 벤치마크 채점
nuriguard-cli tune [--full] [--sites …] [--apply] [--json]      # 추천 설정 찾기
nuriguard-cli plugins list | validate [ID…] | add 파일.py | remove ID | enable ID | disable ID
nuriguard-cli diagnose --bench
```

---

## 설치본 빌드

- **GitHub Actions** `Windows 설치본 빌드`: PyInstaller(구동 파일 2개) + Inno Setup(설치 프로그램) + 포터블 zip.
  빌드한 설치본으로 **테스트 사이트 점검 → result.json → 채점(정답 모두·오탐 0)** 을 Edge·동봉 Chromium·정적 분석으로
  확인하고, 콘솔 없는 GUI 실행 파일 자체 점검(sLLM·OCR·브라우저)까지 통과해야 성공합니다.
- 로컬: `powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 [-WithLlm]`
- 자세한 절차와 산출물 구성: [실행·빌드 매뉴얼](docs/실행_빌드_매뉴얼.md)

---

## 모집요강 대응표와 주최 측 확인 사항

| 모집요강 | 대응 |
|---|---|
| 진입 URL 1개 입력, 하위 페이지·게시글·댓글·iframe 탐지 | 같은 호스트 링크 탐색(쿼리별 페이지 구분), 스크립트 링크·AJAX 페이지 번호, AJAX 댓글 대기, '댓글 더보기', 중첩 iframe 포함 |
| 결과 안내 화면 + 업무 활용 관리 기능 | 유형별 요약, 근거·판단 근거·조치 안내, 근거 화면 캡처, 처리 상태·메모, 이전 점검 비교(신규·계속·재발), 보고서(HTML/엑셀/CSV), 점검 이력 |
| result.json (UTF-8 BOM 없음, meta+findings, findings:[] 필수) | `nuriguard/site/result.py` + 스키마 검증 테스트 |
| result_extra.json (ETC + extra_finding) | 추가 유형 12종 |
| 구동 파일 폴더에 생성 (다른 곳이면 설명서 첫 장에 경로) | 구동 파일 폴더 원칙, 예외 경로를 사용설명서 첫 장·README 첫머리에 명시 |
| (url + location + technique) 단위, 기법별 별도 객체, 같은 요소 같은 기법 1건 | 요소 탐지기 + 중복 제거(URL 비교 규칙 적용) |
| location CSS 선택자 규칙 (tag.class, nth-of-type, 큰따옴표, iframe >>>, 절대 주소, 유일성) | 브라우저 안에서 유일성 확인, tbody 건너뛰기 |
| 검출 시간 (30분 상한) | 동시 탐색·작업 분리·시간 예산(기본 20분) |
| Windows 11, GPU 없음, CPU·RAM | 전부 CPU 동작, Edge(기본 설치) 사용, 추가 설치 불필요 |
| 상용 AI API 키는 .env, 서비스·모델·환경변수 명시 | 기본 미사용. 선택 기능은 `.env`(`NURIGUARD_LLM_API_KEY` 등) — [사용설명서 11장](docs/사용설명서.md#11-ai-모델api-사용-안내) |
| 제출물: 구동 파일, 소스 전체, 실행/빌드 매뉴얼, 사용설명서 | 설치본·포터블, 이 저장소, `docs/실행_빌드_매뉴얼.md`, `docs/사용설명서.md` (+ 신청서류 서식 1~4 는 별도 작성) |

**주최 측(1555-6365, gongmo@aipubcon.kr)에 확인하면 좋은 점**

1. `meta.topic` 값: 작성 예시의 `"TOPIC"` 을 그대로 쓰는지, `"불법광고"` 인지 (설정 → 사이트 점검 → 'meta.topic 값' 으로 변경 가능)
2. `visibility:hidden` 을 투명 텍스트(TRANSPARENT)로 보는지, 화면 밖 은닉(OFFSCREEN)으로 보는지
   (현재 TRANSPARENT, 설정 → 사이트 점검 → 'visibility:hidden 분류' 로 바꿀 수 있음)
3. `visually-hidden`/`sr-only`(1px + clip) 로 숨긴 광고를 OFFSCREEN 으로 보는지 (현재 OFFSCREEN 으로 기록)
4. 숨김 스타일이 **부모**에 있고 광고 문구가 **자식**에 있을 때 location 을 어느 요소로 보는지 (현재 스타일이 지정된 요소)
5. 여러 페이지에 공통으로 들어간 요소(머리말·꼬리말·위젯)는 페이지마다 기록하는지 (현재 페이지마다 기록)

---

## 그 밖의 기능: 페이지·파일 검사, sLLM

- **페이지·파일 검사** 화면: URL 목록·저장한 HTML/MHT·이미지·텍스트 파일을 페이지 단위로 불법광고 여부(점수·유형·근거)를
  판정합니다 (키워드·연락처·숨김·링크·스크립트·클로킹·ML·OCR·sLLM 결합). 검증 화면에서 정답 데이터셋으로 탐지기별 기여도·가중치 보정.
- **sLLM**: GGUF 소형 언어모델(기본 Qwen2.5-1.5B-Instruct Q4_K_M)을 llama.cpp 로 CPU 추론. 생성 없이 '다음 한 글자' 확률로
  판정해 1회 추론으로 끝나며 별도 프로세스에서 실행되어 모델 오류가 프로그램을 멈추지 않습니다.
  실제 데이터로 파인튜닝하는 방법: [training/README.md](training/README.md)

```
NuriGuard/                      (설치 폴더 · 포터블 폴더)
├─ NuriGuard.exe                GUI (구동 파일) — result.json / result_extra.json 생성 위치
├─ nuriguard-cli.exe            명령줄
├─ browser/                     (선택) 동봉 Chromium
├─ models/ocr, models/llm       OCR·sLLM 모델
├─ plugins/                     외부 탐지 알고리즘
├─ docs/                        사용설명서, 실행·빌드 매뉴얼
└─ data/                        설정(config.yaml), 로그, 점검 이력(audits/), 캐시
```

라이선스: Apache-2.0 (동봉 모델은 각 모델의 라이선스를 따릅니다 — PP-OCR: Apache-2.0, Qwen2.5-Instruct: Apache-2.0,
Chromium: BSD 계열, Playwright: Apache-2.0)
