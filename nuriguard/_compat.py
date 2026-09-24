"""실행 환경 호환 처리."""

from __future__ import annotations

import os
import sys


def ensure_std_streams() -> None:
    """콘솔 없는 윈도우 GUI 실행 파일에서는 표준출력/오류(sys.stdout, 파일 디스크립터 1·2)가 없습니다.
    일부 라이브러리(llama-cpp-python 등)가 이를 복제(dup)하다 실패하지 않도록 devnull 로 연결합니다.
    """
    for fd in (1, 2):
        try:
            os.fstat(fd)
        except OSError:
            try:
                null_fd = os.open(os.devnull, os.O_WRONLY)
                os.dup2(null_fd, fd)
                os.close(null_fd)
            except OSError:
                pass
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
