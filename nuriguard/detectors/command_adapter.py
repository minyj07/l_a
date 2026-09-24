"""외부 실행 파일 플러그인 어댑터 (plugin.yaml, type: command).

다른 언어(C#, Java, Rust, 별도 Python 환경 등)로 만든 탐지 알고리즘을 연결합니다.

plugin.yaml 예시::

    id: my_external
    name: 외부 탐지 프로그램
    version: 0.1.0
    author: 홍길동
    description: 표준입력으로 JSON 을 받아 점수를 돌려주는 프로그램
    type: command
    kind: text            # text: 텍스트만 전달 / page: 링크·이미지 등 페이지 정보까지 전달
    command: ["detector.exe", "--json"]   # 상대 경로는 plugin.yaml 폴더 기준
    timeout_sec: 10
    category: gambling    # 결과에 category 가 없을 때 기본값
    weight: 0.8
    enabled: true

입력(stdin, UTF-8 JSON)::

    {"text": "...", "url": "...", "title": "...",
     "segments": [{"text": "...", "source": "hidden", ...}],   # kind=page 일 때
     "links": [...], "images": [...]}

출력(stdout, UTF-8 JSON)::

    {"score": 0.87, "category": "gambling", "message": "근거 설명", "evidence": "..."}
    또는 {"score": 0.87, "findings": [{"message": "...", "score": 0.8, "evidence": "..."}]}
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, ClassVar

import yaml

from ..core.detector import Detector, Phase, PluginKind, coerce_result
from ..core.models import DetectorResult, PageContent


class CommandDetector(Detector):
    """plugin.yaml 로부터 동적으로 만들어지는 외부 프로그램 탐지기의 기반 클래스."""

    manifest_dir: ClassVar[str] = ""
    command: ClassVar[list[str]] = []
    timeout_sec: ClassVar[float] = 10.0
    input_kind: ClassVar[str] = "text"
    default_category: ClassVar[str] = "other"
    env_extra: ClassVar[dict[str, str]] = {}

    @staticmethod
    def _python() -> str:
        """{python} 자리표시자: 개발 환경은 현재 인터프리터, 설치본(.exe)은 PATH 의 python."""
        if not getattr(sys, "frozen", False):
            return sys.executable
        import shutil

        for name in ("python", "python3", "py"):
            found = shutil.which(name)
            if found:
                return found
        raise OSError("이 플러그인은 Python 이 필요합니다. Python 을 설치하거나 command 에 실행 파일(.exe)을 지정하세요.")

    def _resolve_command(self) -> list[str]:
        cmd = []
        base = Path(self.manifest_dir)
        for i, part in enumerate(self.command):
            part = str(part)
            if part == "{python}":
                part = self._python()
            elif i == 0 or part.endswith((".py", ".exe", ".bat", ".cmd", ".jar", ".js")):
                cand = base / part
                if cand.exists():
                    part = str(cand)
            cmd.append(part)
        return cmd

    def _payload(self, page: PageContent) -> dict[str, Any]:
        data: dict[str, Any] = {"url": page.url, "title": page.title, "text": page.text()[:200000]}
        if self.input_kind == "page":
            data["segments"] = [s.to_dict() for s in page.segments]
            data["links"] = [l.to_dict() for l in page.links[:2000]]
            data["images"] = [i.to_dict() for i in page.images[:500]]
            data["scripts"] = [s.to_dict() for s in page.scripts[:200]]
        return data

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        timeout = min(float(self.timeout_sec), max(0.5, ctx.remaining()))
        env = dict(os.environ)
        env.update({k: str(v) for k, v in self.env_extra.items()})
        env["PYTHONIOENCODING"] = "utf-8"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                self._resolve_command(),
                input=json.dumps(self._payload(page), ensure_ascii=False).encode("utf-8"),
                capture_output=True,
                timeout=timeout,
                cwd=self.manifest_dir or None,
                env=env,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            return DetectorResult(detector=self.id, skipped=True, skip_reason=f"외부 프로그램 시간 초과({timeout:.0f}초)")
        except OSError as exc:
            return DetectorResult(detector=self.id, error=f"외부 프로그램 실행 실패: {exc}")
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace")[-500:]
            return DetectorResult(detector=self.id, error=f"외부 프로그램 오류(코드 {proc.returncode}): {err}")
        out = proc.stdout.decode("utf-8", "replace").strip()
        try:
            data = json.loads(out.splitlines()[-1] if out else "{}")
        except (ValueError, IndexError):
            return DetectorResult(detector=self.id, error=f"외부 프로그램 출력이 JSON 이 아닙니다: {out[:200]}")
        return coerce_result(self.id, data, default_category=self.default_category)


def build_command_plugin(manifest: Path) -> type[CommandDetector]:
    spec = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    if (spec.get("type") or "command") != "command":
        raise ValueError(f"지원하지 않는 plugin.yaml type: {spec.get('type')}")
    if not spec.get("id") or not spec.get("command"):
        raise ValueError("plugin.yaml 에 id 와 command 가 필요합니다.")
    command = spec["command"]
    if isinstance(command, str):
        command = command.split()
    kind = str(spec.get("kind", "text"))
    attrs = {
        "id": str(spec["id"]),
        "name": str(spec.get("name") or spec["id"]),
        "version": str(spec.get("version", "0.1.0")),
        "author": str(spec.get("author", "")),
        "description": str(spec.get("description", "")),
        "kind": PluginKind.TEXT if kind == "text" else PluginKind.PAGE,
        "phase": Phase(spec.get("phase", "final")),
        "default_enabled": bool(spec.get("enabled", True)),
        "default_weight": float(spec.get("weight", 0.8)),
        "cost": str(spec.get("cost", "medium")),
        "manifest_dir": str(manifest.parent),
        "command": list(command),
        "timeout_sec": float(spec.get("timeout_sec", 10)),
        "input_kind": "page" if kind == "page" else "text",
        "default_category": str(spec.get("category", "other")),
        "env_extra": dict(spec.get("env") or {}),
        "default_options": dict(spec.get("options") or {}),
    }
    cls = type(f"CommandDetector_{attrs['id']}", (CommandDetector,), attrs)
    cls.__module__ = "nuriguard_plugins.command"
    return cls
