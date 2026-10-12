"""NuriGuard - 공공 웹사이트 불법광고 탐지 도구.

구성
----
- ``nuriguard.core``        : 데이터 모델, 탐지기(플러그인) 인터페이스, 레지스트리, 파이프라인
- ``nuriguard.loaders``     : URL/HTML/이미지/텍스트 입력 로더와 HTML 분석(숨김 콘텐츠 등)
- ``nuriguard.detectors``   : 기본 탐지 알고리즘(키워드, 연락처, 숨김, 링크, 스크립트, ML, sLLM)
- ``nuriguard.enrichers``   : 이미지 OCR 등 페이지 정보를 보강하는 단계
- ``nuriguard.evaluation``  : 검증(정답 데이터셋 평가, 기여도 분석, 가중치 보정, 플러그인 계약 테스트)
- ``nuriguard.gui``         : PySide6 기반 윈도우 GUI
- ``nuriguard.sdk``         : 외부 탐지 알고리즘(플러그인) 작성자를 위한 공개 API
"""

__version__ = "0.4.0"
APP_NAME = "NuriGuard"
APP_TITLE = "NuriGuard 공공 웹사이트 불법광고 탐지기"
