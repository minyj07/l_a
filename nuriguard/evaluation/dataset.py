"""검증(평가)용 정답 데이터셋.

지원 형식
---------
1) ``labels.csv`` 가 있는 폴더 (권장)::

       path,label,category,note
       pages/post_001.html,1,gambling,숨김 링크 삽입
       pages/notice_002.html,0,,정상 공지
       https://example.go.kr/board/view?id=3,1,loan,실제 URL

   - ``path`` 열 이름은 path/url/target/file/파일/주소 중 하나
   - ``label``: 1/0, 불법/정상, ad/normal, true/false, yes/no, positive/negative
   - ``category``: gambling, adult, loan, drug, medicine, fraud, other (선택)

2) 폴더 구조로 정답 표시::

       dataset/
         positive/ (또는 ad, 불법, 1)   ← 하위 폴더 이름이 유형이면 유형으로 사용 (positive/gambling/...)
         negative/ (또는 normal, 정상, 0)

3) 텍스트 JSONL 파일: 한 줄에 ``{"text": "...", "label": 1, "category": "gambling"}``
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from ..core.categories import CATEGORY_IDS
from ..core.models import Target, TargetKind
from ..loaders import HTML_EXT, IMAGE_EXT, MHTML_EXT, TEXT_EXT, looks_like_url
from ..loaders.fetch import decode_bytes

POS_WORDS = {"1", "true", "yes", "y", "불법", "불법광고", "광고", "ad", "ads", "spam", "positive", "pos", "illegal", "o"}
NEG_WORDS = {"0", "false", "no", "n", "정상", "normal", "ham", "negative", "neg", "legal", "benign", "x"}
POS_DIRS = {"positive", "pos", "ad", "ads", "spam", "illegal", "불법", "불법광고", "1"}
NEG_DIRS = {"negative", "neg", "normal", "ham", "legal", "benign", "정상", "0"}
PATH_COLS = ("path", "url", "target", "file", "파일", "주소", "대상", "경로")
LABEL_COLS = ("label", "정답", "판정", "y", "class")
CAT_COLS = ("category", "유형", "type", "cat")
NOTE_COLS = ("note", "비고", "설명", "memo", "description")


def parse_label(value: object) -> int | None:
    if isinstance(value, bool):
        return int(value)
    v = ("" if value is None else str(value)).strip().lower()
    if v in POS_WORDS:
        return 1
    if v in NEG_WORDS:
        return 0
    try:
        return 1 if float(v) >= 0.5 else 0
    except ValueError:
        return None


@dataclass
class Dataset:
    name: str
    root: Path
    items: list[Target] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def n_pos(self) -> int:
        return sum(1 for t in self.items if t.label == 1)

    @property
    def n_neg(self) -> int:
        return sum(1 for t in self.items if t.label == 0)

    def summary(self) -> str:
        return f"{self.name}: 전체 {len(self.items)}건 (불법 {self.n_pos} / 정상 {self.n_neg})"


def _kind_for(path: Path) -> TargetKind | None:
    ext = path.suffix.lower()
    if ext in HTML_EXT or ext in MHTML_EXT:
        return TargetKind.HTML_FILE
    if ext in IMAGE_EXT:
        return TargetKind.IMAGE_FILE
    if ext in TEXT_EXT:
        return TargetKind.TEXT_FILE
    return None


def _pick(header: list[str], names: Iterable[str]) -> int | None:
    low = [h.strip().lower().lstrip("﻿") for h in header]
    for n in names:
        if n in low:
            return low.index(n)
    return None


def load_dataset(path: str | Path) -> Dataset:
    p = Path(path)
    if p.is_file() and p.suffix.lower() in (".jsonl", ".json"):
        return _load_jsonl(p)
    if p.is_file() and p.suffix.lower() == ".csv":
        return _load_csv(p, p.parent)
    if not p.is_dir():
        raise FileNotFoundError(f"데이터셋을 찾을 수 없습니다: {p}")
    for name in ("labels.csv", "label.csv", "정답.csv", "dataset.csv"):
        if (p / name).exists():
            return _load_csv(p / name, p)
    return _load_folders(p)


def _load_csv(csv_path: Path, root: Path) -> Dataset:
    text, _ = decode_bytes(csv_path.read_bytes())
    rows = list(csv.reader(io.StringIO(text)))
    ds = Dataset(name=root.name, root=root)
    if not rows:
        ds.warnings.append("labels.csv 가 비어 있습니다.")
        return ds
    header = rows[0]
    ci_path = _pick(header, PATH_COLS)
    ci_label = _pick(header, LABEL_COLS)
    if ci_path is None or ci_label is None:
        raise ValueError("labels.csv 에 path(또는 url) 열과 label 열이 필요합니다.")
    ci_cat = _pick(header, CAT_COLS)
    ci_note = _pick(header, NOTE_COLS)
    for n, row in enumerate(rows[1:], start=2):
        if len(row) <= max(ci_path, ci_label) or not row[ci_path].strip():
            continue
        loc = row[ci_path].strip()
        label = parse_label(row[ci_label])
        if label is None:
            ds.warnings.append(f"{n}행: 정답 값을 해석할 수 없습니다 ({row[ci_label]!r})")
            continue
        cat = row[ci_cat].strip().lower() if ci_cat is not None and len(row) > ci_cat else ""
        note = row[ci_note].strip() if ci_note is not None and len(row) > ci_note else ""
        if looks_like_url(loc) and not (root / loc).exists():
            target = Target(TargetKind.URL, loc if "://" in loc else "http://" + loc)
        else:
            fp = (root / loc) if not Path(loc).is_absolute() else Path(loc)
            kind = _kind_for(fp)
            if not fp.exists() or kind is None:
                ds.warnings.append(f"{n}행: 파일이 없거나 지원하지 않는 형식입니다 ({loc})")
                continue
            target = Target(kind, str(fp))
        target.label = label
        target.category = cat or None
        target.meta = {"note": note, "row": n, "id": loc}
        ds.items.append(target)
    return ds


def _load_folders(root: Path) -> Dataset:
    ds = Dataset(name=root.name, root=root)
    for sub in sorted(root.iterdir()):
        if not sub.is_dir():
            continue
        key = sub.name.lower()
        label = 1 if key in POS_DIRS else 0 if key in NEG_DIRS else None
        if label is None:
            continue
        for f in sorted(sub.rglob("*")):
            if not f.is_file():
                continue
            kind = _kind_for(f)
            if kind is None:
                continue
            rel = f.relative_to(sub)
            cat = rel.parts[0].lower() if len(rel.parts) > 1 and rel.parts[0].lower() in CATEGORY_IDS else None
            t = Target(kind, str(f), label=label, category=cat if label else None)
            t.meta = {"id": str(f.relative_to(root)), "note": ""}
            ds.items.append(t)
    if not ds.items:
        ds.warnings.append("labels.csv 또는 positive/negative 폴더를 찾지 못했습니다.")
    return ds


def _load_jsonl(path: Path) -> Dataset:
    ds = Dataset(name=path.stem, root=path.parent)
    text, _ = decode_bytes(path.read_bytes())
    lines = text.splitlines()
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
            lines = [json.dumps(x, ensure_ascii=False) for x in (data if isinstance(data, list) else data.get("items", []))]
        except ValueError:
            pass
    for n, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            ds.warnings.append(f"{n}행: JSON 형식 오류")
            continue
        label = parse_label(obj.get("label", ""))
        if label is None or not str(obj.get("text", "")).strip():
            continue
        t = Target(TargetKind.RAW_TEXT, f"{path.name}#{n}", raw_text=str(obj["text"]), label=label,
                   category=(obj.get("category") or None) if label else None)
        t.meta = {"id": f"{path.name}#{n}", "note": str(obj.get("note", obj.get("kind", "")))}
        ds.items.append(t)
    return ds
