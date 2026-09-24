from __future__ import annotations

import os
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
