"""빌드/설치용 모델 다운로드.

    python packaging/download_models.py --ocr                  # 한국어 OCR 모델 (약 20MB)
    python packaging/download_models.py --ocr --llm            # + 기본 sLLM (Qwen2.5-1.5B-Instruct Q4_K_M, 약 1.1GB)
    python packaging/download_models.py --llm --llm-size small # 저사양 PC 용 0.5B 모델 (약 0.4GB)
    python packaging/download_models.py --llm-url <GGUF URL>   # 직접 만든(파인튜닝) 모델 등

모델은 저장소의 ``models/`` 폴더에 저장되고, 빌드 시 설치본의 ``models/`` 로 복사됩니다.
(인터넷이 막힌 PC 에서는 다른 PC 에서 받은 파일을 같은 위치에 복사하면 됩니다.)
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"

RAPIDOCR = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx"
OCR_FILES = {
    # 글자 영역 검출 (언어 무관) - PP-OCRv5 mobile
    "ocr/det.onnx": (f"{RAPIDOCR}/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx",
                     "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae"),
    # 한국어 글자 인식 - PP-OCRv5 korean mobile (문자 사전은 모델 안에 포함)
    "ocr/rec_korean.onnx": (f"{RAPIDOCR}/PP-OCRv5/rec/korean_PP-OCRv5_rec_mobile.onnx",
                            "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b"),
}

LLM_PRESETS = {
    # Apache-2.0 라이선스 소형 모델 (한국어 가능). 파인튜닝한 자체 모델로 교체 권장.
    "default": ("https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
                "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
    "small": ("https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
              "qwen2.5-0.5b-instruct-q4_k_m.gguf"),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, expected_sha: str | None = None, retries: int = 4) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and (expected_sha is None or sha256(dest) == expected_sha):
        print(f"[있음] {dest.relative_to(ROOT)}")
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            print(f"[다운로드] {url}\n        → {dest.relative_to(ROOT)} (시도 {attempt}/{retries})")
            req = urllib.request.Request(url, headers={"User-Agent": "nuriguard-build/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                done, last = 0, time.time()
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if time.time() - last > 5:
                        pct = f"{done * 100 / total:.0f}%" if total else f"{done >> 20}MB"
                        print(f"        {pct}", flush=True)
                        last = time.time()
            if expected_sha and sha256(tmp) != expected_sha:
                raise ValueError("SHA256 불일치 (파일 손상 또는 모델 버전 변경)")
            shutil.move(str(tmp), str(dest))
            print(f"        완료 ({dest.stat().st_size / 1024 / 1024:.1f}MB)")
            return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            print(f"        실패: {exc}", file=sys.stderr)
            time.sleep(2 ** attempt)
    if tmp.exists():
        tmp.unlink()
    raise SystemExit(f"다운로드 실패: {url} ({last_err})")


def main() -> int:
    ap = argparse.ArgumentParser(description="NuriGuard 모델 다운로드")
    ap.add_argument("--ocr", action="store_true", help="한국어 OCR 모델")
    ap.add_argument("--llm", action="store_true", help="기본 sLLM(GGUF)")
    ap.add_argument("--llm-size", choices=sorted(LLM_PRESETS), default="default")
    ap.add_argument("--llm-url", help="GGUF 모델 URL (지정 시 --llm 포함)")
    ap.add_argument("--llm-name", help="저장할 파일 이름 (기본: URL 의 파일명)")
    ap.add_argument("--llm-sha256", help="(선택) GGUF 파일 SHA256")
    args = ap.parse_args()
    if not (args.ocr or args.llm or args.llm_url):
        ap.print_help()
        return 1
    if args.ocr:
        # 사내망 등에서 미러를 쓸 때: NURIGUARD_OCR_MIRROR=https://내부서버/ocr (파일명 det.onnx, rec_korean.onnx)
        mirror = os.environ.get("NURIGUARD_OCR_MIRROR", "").rstrip("/")
        for rel, (url, sha) in OCR_FILES.items():
            src = f"{mirror}/{Path(rel).name}" if mirror else url
            download(src, MODELS / rel, sha)
    if args.llm or args.llm_url:
        url, name = LLM_PRESETS[args.llm_size]
        if args.llm_url:
            url = args.llm_url
            name = args.llm_name or url.rsplit("/", 1)[-1].split("?", 1)[0]
        llm_dir = MODELS / "llm"
        # 다른 GGUF 가 남아 있으면 첫 번째 파일이 선택되므로 정리
        for old in llm_dir.glob("*.gguf") if llm_dir.exists() else []:
            if old.name != name:
                print(f"[정리] 기존 모델 제거: {old.name}")
                old.unlink()
        download(url, llm_dir / name, args.llm_sha256)
    readme = MODELS / "README.md"
    if not readme.exists():
        readme.write_text("모델 폴더 - packaging/download_models.py 참고\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
