"""여러 형태의 벤치마크(테스트) 사이트 모음 - 점검 성능 측정과 추천 설정 찾기에 사용.

    nuriguard-cli benchsite            # 모든 사이트 실행 (http://127.0.0.1:8766/)
    nuriguard-cli bench                # 현재 설정으로 모든 사이트를 점검·채점
    nuriguard-cli tune                 # 추천 설정 찾기

사이트 8종: 기관 누리집(gov), 전자정부 게시판(egov), iframe 위젯(frames), CSS 은닉 기법(css), 문자 변형(text),
커뮤니티 AJAX 댓글(community), 대형 사이트(large), 정상 사이트(clean, 정답 0건).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .builder import Answer, Page, Site
from .server import BenchServer, start as _start

__all__ = ["Answer", "BenchServer", "Page", "Site", "all_sites", "export_answers", "get_site", "site_ids", "start"]

_LOCK = threading.Lock()
_SITES: dict[str, Site] | None = None


def all_sites() -> dict[str, Site]:
    """모든 벤치마크 사이트 (처음 한 번 만들고 재사용)."""
    global _SITES
    with _LOCK:
        if _SITES is None:
            from .sites import BUILDERS

            _SITES = {sid: fn() for sid, fn in BUILDERS}
        return _SITES


def site_ids() -> list[str]:
    return list(all_sites().keys())


def get_site(sid: str) -> Site:
    sites = all_sites()
    if sid not in sites:
        raise KeyError(f"알 수 없는 벤치마크 사이트: {sid} (가능: {', '.join(sites)})")
    return sites[sid]


def start(port: int = 0, host: str = "127.0.0.1", latency: bool = True) -> BenchServer:
    """모든 사이트를 제공하는 서버를 백그라운드로 시작 (srv.base 가 기본 주소)."""
    return _start(all_sites(), port, host, latency)


def export_answers(out_dir: str | Path, base: str = "{BASE}") -> list[Path]:
    """사이트별 정답 파일(answers_<id>.json) 저장. base 를 주면 URL 을 그 주소로 채움."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for sid, site in all_sites().items():
        items: list[dict[str, Any]] = []
        for a in site.answers:
            d = a.to_dict()
            if base != "{BASE}":
                d["url"] = base.rstrip("/") + a.url
                d["location"] = a.location.replace("{BASE}", base.rstrip("/"))
            # base 를 주지 않으면 url 은 '/s/<id>/…' 경로, location 의 {BASE} 는 그대로
            # → nuriguard-cli score result.json answers_<id>.json --base http://127.0.0.1:8766 으로 채점
            items.append(d)
        p = out / f"answers_{sid}.json"
        p.write_text(json.dumps({"site": site.summary(), "items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        paths.append(p)
    return paths
