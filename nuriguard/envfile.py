""".env 파일 읽기 (상용 AI API 키 등 비밀값).

모집요강: API KEY 는 소스코드에 넣지 않고 외부 설정 파일(.env)에서 실행 시점에 읽어야 하며,
재빌드 없이 키 교체만으로 동작해야 합니다.

읽는 위치 (앞의 것이 우선, 이미 설정된 환경변수는 덮어쓰지 않음)
1. 실행 파일 폴더의 .env
2. 현재 작업 폴더의 .env
3. 데이터 폴더의 .env

사용하는 환경변수 (모두 선택 사항 - 기본 동작에는 상용 API 를 쓰지 않음)
- NURIGUARD_LLM_API_KEY   : OpenAI 호환 API 키 (llm.backend=openai 일 때)
- NURIGUARD_LLM_BASE_URL  : OpenAI 호환 API 주소 (예: https://api.openai.com/v1)
- NURIGUARD_LLM_MODEL     : 모델 이름 (예: gpt-4o-mini)
- NURIGUARD_BROWSER       : 점검에 쓸 브라우저 실행 파일 경로
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("nuriguard.env")

_LOADED: list[str] = []


def _parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        if key:
            out[key] = val
    return out


def load_env(extra_dirs: list[Path] | None = None) -> list[str]:
    """.env 를 읽어 os.environ 에 없는 값만 채움. 읽은 파일 목록 반환."""
    from . import app_paths

    dirs: list[Path] = [app_paths.app_dir(), Path.cwd()]
    try:
        dirs.append(app_paths.data_dir())
    except Exception:
        pass
    dirs.extend(extra_dirs or [])
    loaded = []
    seen = set()
    for d in dirs:
        p = (d / ".env").resolve()
        if p in seen or not p.is_file():
            continue
        seen.add(p)
        try:
            values = _parse(p.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            log.warning(".env 읽기 실패 %s: %s", p, exc)
            continue
        for k, v in values.items():
            os.environ.setdefault(k, v)
        loaded.append(str(p))
    _LOADED[:] = loaded
    if loaded:
        log.info(".env 읽음: %s", ", ".join(loaded))
    return loaded


def loaded_files() -> list[str]:
    return list(_LOADED)
