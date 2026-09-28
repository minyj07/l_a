from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "samples" / "demo_dataset"


@pytest.fixture(scope="session", autouse=True)
def _isolated_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """테스트가 사용자 데이터 폴더를 건드리지 않도록 임시 폴더 사용."""
    from nuriguard import app_paths

    d = tmp_path_factory.mktemp("nuriguard_data")
    os.environ["NURIGUARD_DATA_DIR"] = str(d)
    app_paths.set_data_dir(d)
    return d


@pytest.fixture()
def config():
    """OCR/sLLM 을 끈 빠른 설정 (개별 테스트에서 필요 시 켬)."""
    from nuriguard.config import Config

    return Config(user={}, runtime={"ocr": {"enabled": False}, "llm": {"enabled": False},
                                     "network": {"per_host_delay_sec": 0}})


@pytest.fixture()
def engine(config):
    from nuriguard.core.pipeline import Engine

    eng = Engine(config)
    eng.prepare()
    yield eng
    eng.close()


def make_page(html: str, url: str = "https://www.gaon.go.kr/board/view?id=1"):
    from nuriguard.core.models import PageContent, Target, TargetKind
    from nuriguard.loaders.html_parser import parse_html

    target = Target(TargetKind.URL, url)
    page = PageContent(target=target, url=url, host="www.gaon.go.kr")
    return parse_html(html, url, target, None, page=page)


@pytest.fixture()
def cf_site():
    """가짜 보안 확인(Cloudflare 식) 사이트 (tests/cf_fake.py)."""
    from .cf_fake import start

    srv, base = start()
    yield base
    srv.shutdown()


def _free_display() -> int:
    for n in range(90, 120):
        if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"):
            return n
    return 99


@pytest.fixture(scope="module")
def display():
    """창이 보이는 브라우저를 띄울 화면 (리눅스에 화면이 없으면 Xvfb 가상 화면)."""
    proc = None
    old = os.environ.get("DISPLAY")
    if sys.platform.startswith("linux") and not old:
        if not shutil.which("Xvfb"):
            pytest.skip("화면(DISPLAY)도 Xvfb 도 없음")
        n = _free_display()
        proc = subprocess.Popen(["Xvfb", f":{n}", "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)
        os.environ["DISPLAY"] = f":{n}"
    try:
        yield os.environ.get("DISPLAY", "")
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait(timeout=10)
            os.environ.pop("DISPLAY", None)
