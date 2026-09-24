"""탐지 결과 내보내기: CSV(엑셀 호환) / XLSX / JSON / HTML 보고서."""

from __future__ import annotations

import csv
import html
import json
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import APP_TITLE, __version__
from .core.categories import category_label
from .core.models import SOURCE_LABELS, TargetResult

COLUMNS = ["번호", "판정", "점수", "유형", "대상", "최종 URL", "제목", "주요 근거", "근거 내용", "탐지기별 점수",
           "sLLM 확률", "처리시간(초)", "비고"]


def _detector_scores(r: TargetResult) -> str:
    parts = []
    for det_id, res in r.detector_results.items():
        if res.skipped:
            parts.append(f"{det_id}=건너뜀")
        elif res.error:
            parts.append(f"{det_id}=오류")
        elif res.score > 0:
            parts.append(f"{det_id}={res.score:.2f}")
    return ", ".join(parts)


def result_row(i: int, r: TargetResult) -> list[Any]:
    top = r.top_findings(3)
    return [
        i,
        r.verdict_label,
        round(r.score, 4),
        category_label(r.category) if r.is_illegal else "",
        r.target.display,
        r.url,
        r.title,
        " / ".join(f.message for f in top),
        " / ".join(f.evidence for f in top if f.evidence)[:1000],
        _detector_scores(r),
        "" if r.llm_probability is None else round(r.llm_probability, 4),
        round(r.elapsed_ms / 1000.0, 3),
        r.error or "; ".join(r.notes[:3]),
    ]


def export_csv(results: Sequence[TargetResult], path: Path) -> Path:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        for i, r in enumerate(results, 1):
            w.writerow(result_row(i, r))
    return path


def export_json(results: Sequence[TargetResult], path: Path, summary: dict[str, Any] | None = None) -> Path:
    data = {
        "tool": APP_TITLE,
        "version": __version__,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summary or summarize(results),
        "results": [r.to_dict() for r in results],
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path


def summarize(results: Iterable[TargetResult]) -> dict[str, Any]:
    results = list(results)
    cats: dict[str, int] = {}
    for r in results:
        if r.is_illegal and not r.error:
            cats[category_label(r.category)] = cats.get(category_label(r.category), 0) + 1
    times = [r.elapsed_ms / 1000 for r in results if not r.error]
    return {
        "total": len(results),
        "illegal": sum(1 for r in results if r.is_illegal and not r.error),
        "normal": sum(1 for r in results if not r.is_illegal and not r.error),
        "errors": sum(1 for r in results if r.error),
        "by_category": cats,
        "avg_sec": round(sum(times) / len(times), 3) if times else 0.0,
        "max_sec": round(max(times), 3) if times else 0.0,
    }


def export_xlsx(results: Sequence[TargetResult], path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "탐지 결과"
    ws.append(COLUMNS)
    head_fill = PatternFill("solid", fgColor="1F3A5F")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
    red = PatternFill("solid", fgColor="FDE2E1")
    gray = PatternFill("solid", fgColor="EEEEEE")
    for i, r in enumerate(results, 1):
        ws.append(result_row(i, r))
        fill = red if (r.is_illegal and not r.error) else (gray if r.error else None)
        if fill:
            for c in ws[ws.max_row]:
                c.fill = fill
    widths = [6, 9, 8, 16, 45, 45, 30, 60, 60, 40, 9, 10, 30]
    for idx, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    ws2 = wb.create_sheet("근거 상세")
    ws2.append(["번호", "대상", "탐지기", "유형", "점수", "설명", "근거", "출처", "위치", "기법"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    for i, r in enumerate(results, 1):
        for f in r.findings:
            ws2.append([i, r.target.display, f.detector, category_label(f.category), round(f.score, 3), f.message,
                        f.evidence[:500], SOURCE_LABELS.get(f.source, f.source), f.locator[:200], f.technique])
    for idx, w in enumerate([6, 40, 16, 14, 7, 60, 60, 12, 30, 16], 1):
        ws2.column_dimensions[get_column_letter(idx)].width = w
    ws2.freeze_panes = "A2"

    ws3 = wb.create_sheet("요약")
    s = summarize(results)
    rows = [("도구", f"{APP_TITLE} v{__version__}"), ("생성 시각", time.strftime("%Y-%m-%d %H:%M:%S")),
            ("전체", s["total"]), ("불법광고", s["illegal"]), ("정상", s["normal"]), ("오류", s["errors"]),
            ("평균 처리시간(초)", s["avg_sec"]), ("최대 처리시간(초)", s["max_sec"])]
    for k, v in s["by_category"].items():
        rows.append((f"유형: {k}", v))
    for row in rows:
        ws3.append(list(row))
    ws3.column_dimensions["A"].width = 22
    ws3.column_dimensions["B"].width = 50
    wb.save(path)
    return path


def export_html(results: Sequence[TargetResult], path: Path, title: str = "불법광고 탐지 결과") -> Path:
    s = summarize(results)
    esc = html.escape
    rows = []
    for i, r in enumerate(results, 1):
        cls = "bad" if (r.is_illegal and not r.error) else ("err" if r.error else "ok")
        details = "".join(
            f"<li><b>{esc(f.detector)}</b> ({f.score:.2f}) {esc(f.message)}"
            + (f"<br><code>{esc(f.evidence[:300])}</code>" if f.evidence else "")
            + "</li>"
            for f in r.findings[:15]
        )
        rows.append(
            f"<tr class='{cls}'><td>{i}</td><td>{esc(r.verdict_label)}</td><td>{r.score:.2f}</td>"
            f"<td>{esc(category_label(r.category) if r.is_illegal else '')}</td>"
            f"<td class='t'>{esc(r.target.display)}<br><small>{esc(r.title)}</small></td>"
            f"<td><details><summary>{len(r.findings)}건</summary><ul>{details}</ul></details></td>"
            f"<td>{r.elapsed_ms / 1000:.2f}</td><td>{esc(r.error or '; '.join(r.notes[:2]))}</td></tr>"
        )
    cats = ", ".join(f"{esc(k)} {v}건" for k, v in s["by_category"].items()) or "-"
    doc = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>
body{{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;margin:24px;color:#222}}
h1{{font-size:22px}} .sum span{{display:inline-block;margin-right:18px;padding:6px 12px;background:#f2f4f7;border-radius:6px}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin-top:14px}} th,td{{border:1px solid #d0d5dd;padding:6px;vertical-align:top}}
th{{background:#1f3a5f;color:#fff}} tr.bad{{background:#fde2e1}} tr.err{{background:#eee}} td.t{{word-break:break-all;max-width:420px}}
code{{font-size:12px;color:#7a271a;white-space:pre-wrap}}
</style></head><body>
<h1>{esc(title)}</h1>
<div class="sum"><span>전체 {s['total']}건</span><span>불법광고 {s['illegal']}건</span><span>정상 {s['normal']}건</span>
<span>오류 {s['errors']}건</span><span>평균 {s['avg_sec']}초 / 최대 {s['max_sec']}초</span><span>유형: {cats}</span></div>
<table><thead><tr><th>#</th><th>판정</th><th>점수</th><th>유형</th><th>대상</th><th>근거</th><th>시간(초)</th><th>비고</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<p><small>{esc(APP_TITLE)} v{__version__} · {time.strftime('%Y-%m-%d %H:%M:%S')}</small></p>
</body></html>"""
    Path(path).write_text(doc, encoding="utf-8")
    return path


def export_results(results: Sequence[TargetResult], path: str | Path, fmt: str | None = None) -> Path:
    p = Path(path)
    fmt = (fmt or p.suffix.lstrip(".") or "xlsx").lower()
    p.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        return export_csv(results, p)
    if fmt == "json":
        return export_json(results, p)
    if fmt in ("html", "htm"):
        return export_html(results, p)
    if fmt == "xlsx":
        return export_xlsx(results, p)
    raise ValueError(f"지원하지 않는 형식: {fmt} (csv, xlsx, json, html)")
