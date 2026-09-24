# models 폴더

빌드 시 `python packaging/download_models.py` 가 이 폴더에 모델을 내려받고, 설치본의 `models/` 로 복사됩니다.
(대용량 파일이라 저장소에는 포함하지 않습니다 - .gitignore)

| 파일 | 용도 | 받는 방법 |
|---|---|---|
| `ocr/det.onnx` | OCR 글자 영역 검출 (PP-OCRv5 mobile) | `--ocr` |
| `ocr/rec_korean.onnx` | OCR 한국어 인식 (PP-OCRv5 korean mobile) | `--ocr` |
| `llm/*.gguf` | sLLM 재검증 모델 (첫 번째 파일 사용) | `--llm` 또는 `--llm-url <주소>` |

설치된 프로그램에서도 이 폴더의 파일을 바꾸면 다음 실행부터 새 모델을 사용합니다.
