"""적격평가용 결과 파일(result.json) / 추가 탐지 결과 파일(result_extra.json) 작성·검증.

모집요강 붙임4 표준 스키마:
- 최상위: meta(topic, entry_url, started_at, finished_at, elapsed_sec, tool_version) + findings
- findings[]: id, url, is_violation, location, evidence_text, technique (+ extra_finding: 추가 유형)
- UTF-8 (BOM 없음), 검출이 없어도 findings: []
- 검출 1건 = (url + location + technique), 같은 조합은 1건
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .. import __version__, app_paths
from .model import CORE_TECHNIQUES, ETC, SiteFinding
from .urls import compare_key

log = logging.getLogger("nuriguard.site.result")

RESULT_FILE = "result.json"
EXTRA_FILE = "result_extra.json"
REQUIRED_META = ("topic", "entry_url", "started_at", "finished_at", "elapsed_sec")
REQUIRED_FINDING = ("id", "url", "is_violation", "location", "evidence_text", "technique")


def iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def iso_from_ts(ts: float) -> str:
    # 기준 시각(UTC)으로 만든 뒤 PC 의 지역 시간대로 변환 (Windows 에서 1970년 근처 값의 localtime 오류 방지)
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".nuriguard_", dir=str(d))
        os.close(fd)
        os.unlink(tmp)
        return True
    except OSError:
        return False


def output_dir(config: Any = None) -> Path:
    """결과 파일 위치: 설정값 → 실행 파일 폴더(원칙) → 데이터 폴더(쓰기 불가 시)."""
    configured = str(config.get("audit.output_dir", "") or "") if config is not None else ""
    if configured:
        p = Path(os.path.expandvars(os.path.expanduser(configured)))
        if _writable(p):
            return p
        log.warning("결과 폴더에 쓸 수 없어 기본 위치를 사용합니다: %s", p)
    exe_dir = app_paths.app_dir()
    if _writable(exe_dir):
        return exe_dir
    fallback = app_paths.data_dir()
    log.warning("실행 파일 폴더(%s)에 쓸 수 없어 %s 에 결과를 만듭니다", exe_dir, fallback)
    return fallback


def make_meta(entry_url: str, started: float, finished: float, config: Any = None) -> dict[str, Any]:
    topic = str(config.get("audit.topic", "TOPIC")) if config is not None else "TOPIC"
    return {
        "topic": topic,
        "entry_url": entry_url,
        "started_at": iso_from_ts(started),
        "finished_at": iso_from_ts(finished),
        "elapsed_sec": round(max(0.0, finished - started), 2),
        "tool_version": __version__,
    }


def assign_ids(core: list[SiteFinding], extra: list[SiteFinding]) -> None:
    total = len(core) + len(extra)
    width = max(3, len(str(total)))
    n = 0
    for f in list(core) + list(extra):
        n += 1
        f.id = f"f_{n:0{width}d}"


def dedupe(findings: Iterable[SiteFinding]) -> list[SiteFinding]:
    """(url + location + technique[+extra_finding]) 중복 제거 (URL 비교 규칙 적용)."""
    out: list[SiteFinding] = []
    seen: dict[tuple[str, str, str], SiteFinding] = {}
    for f in findings:
        tech = f.technique if f.technique != ETC else f"ETC:{f.extra_finding}"
        key = (compare_key(f.url), " ".join(f.location.split()), tech)
        prev = seen.get(key)
        if prev is not None:
            if f.confidence > prev.confidence:
                prev.confidence = f.confidence
            if f.detector and f.detector not in prev.detector.split(","):
                prev.detector = f"{prev.detector},{f.detector}"
            continue
        seen[key] = f
        out.append(f)
    return out


def build_document(meta: dict[str, Any], findings: list[SiteFinding]) -> dict[str, Any]:
    return {"meta": dict(meta), "findings": [f.to_result() for f in findings]}


def write_json(path: Path, data: dict[str, Any]) -> Path:
    """UTF-8(BOM 없음)으로 원자적 저장."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def write_results(out_dir: Path, meta: dict[str, Any], core: list[SiteFinding],
                  extra: list[SiteFinding] | None) -> tuple[Path, Path | None]:
    result_path = write_json(out_dir / RESULT_FILE, build_document(meta, core))
    extra_path = None
    if extra is not None:
        extra_path = write_json(out_dir / EXTRA_FILE, build_document(meta, extra))
    return result_path, extra_path


def validate_document(data: Any, extra: bool = False) -> list[str]:
    """스키마 점검. 문제 목록(없으면 빈 목록)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["최상위가 객체가 아닙니다"]
    extra_keys = set(data) - {"meta", "findings"}
    if extra_keys:
        errors.append(f"최상위에 정의되지 않은 키: {sorted(extra_keys)}")
    meta = data.get("meta")
    if not isinstance(meta, dict):
        errors.append("meta 가 없거나 객체가 아닙니다")
    else:
        for k in REQUIRED_META:
            if k not in meta:
                errors.append(f"meta.{k} 누락")
        for k in ("topic", "entry_url", "started_at", "finished_at"):
            if k in meta and not isinstance(meta[k], str):
                errors.append(f"meta.{k} 는 문자열이어야 합니다")
        if "elapsed_sec" in meta and (not isinstance(meta["elapsed_sec"], (int, float)) or isinstance(meta["elapsed_sec"], bool)):
            errors.append("meta.elapsed_sec 는 숫자여야 합니다")
        for k in ("started_at", "finished_at"):
            v = meta.get(k)
            if isinstance(v, str):
                try:
                    datetime.fromisoformat(v)
                except ValueError:
                    errors.append(f"meta.{k} 가 ISO 8601 형식이 아닙니다: {v}")
    findings = data.get("findings")
    if not isinstance(findings, list):
        errors.append("findings 가 없거나 배열이 아닙니다")
        return errors
    ids: set[str] = set()
    for n, f in enumerate(findings):
        where = f"findings[{n}]"
        if not isinstance(f, dict):
            errors.append(f"{where} 가 객체가 아닙니다")
            continue
        for k in REQUIRED_FINDING:
            if k not in f:
                errors.append(f"{where}.{k} 누락")
        for k in ("id", "url", "location", "evidence_text", "technique"):
            if k in f and not isinstance(f[k], str):
                errors.append(f"{where}.{k} 는 문자열이어야 합니다")
        if "is_violation" in f and not isinstance(f["is_violation"], bool):
            errors.append(f"{where}.is_violation 은 true/false 여야 합니다")
        tech = f.get("technique")
        if extra:
            if tech not in (*CORE_TECHNIQUES, ETC):
                errors.append(f"{where}.technique 값 오류: {tech}")
            if tech == ETC and not f.get("extra_finding"):
                errors.append(f"{where}.extra_finding 누락 (ETC)")
        elif tech not in CORE_TECHNIQUES:
            errors.append(f"{where}.technique 는 HOMOGLYPH/JAMO/TRANSPARENT/OFFSCREEN 중 하나여야 합니다: {tech}")
        fid = f.get("id")
        if isinstance(fid, str):
            if fid in ids:
                errors.append(f"{where}.id 중복: {fid}")
            ids.add(fid)
        if isinstance(f.get("location"), str) and not f["location"].strip():
            errors.append(f"{where}.location 이 비어 있습니다")
    return errors


def validate_file(path: Path, extra: bool | None = None) -> list[str]:
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return ["UTF-8 BOM 이 있습니다 (BOM 없이 저장해야 함)"]
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [f"JSON 파싱 실패: {exc}"]
    if extra is None:
        extra = Path(path).name == EXTRA_FILE
    return validate_document(data, extra=extra)
