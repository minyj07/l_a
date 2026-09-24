"""사이트 점검 결과 보고서 (HTML / 엑셀 / CSV) - 담당자 조치·보고용."""

from __future__ import annotations

import csv
import html
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .model import TECHNIQUE_LABELS, SiteFinding

TECHNIQUE_HELP = {
    "HOMOGLYPH": "키릴·전각 문자 등 닮은 글자를 섞어 필터를 피한 문구입니다. 게시물 수정·삭제 화면에서 해당 문구를 지우세요.",
    "JAMO": "음절을 자모(ㅋㅏㅈㅣㄴㅗ)로 쪼개 필터를 피한 문구입니다. 게시물·댓글에서 해당 문구를 지우세요.",
    "TRANSPARENT": "배경과 같은 색·투명 처리로 눈에 보이지 않게 넣은 문구입니다. HTML 편집 화면(소스 보기)에서 해당 요소를 삭제하세요.",
    "OFFSCREEN": "display:none, 화면 밖 배치, 글자 크기 0 등으로 숨긴 문구입니다. HTML 편집 화면(소스 보기)에서 해당 요소를 삭제하세요.",
    "ETC": "모집요강 4종 외에 추가로 찾은 유형입니다. 근거와 위치를 확인해 조치하세요.",
}
STATUS_LABELS = {"new": "확인 필요", "confirmed": "불법광고 확인", "false_positive": "오탐", "resolved": "조치 완료"}
CHANGE_LABELS = {"new": "이전 점검 대비 신규", "existing": "이전부터 계속", "reappeared": "조치 뒤 재발"}
COLORS = {"HOMOGLYPH": "#7a5af8", "JAMO": "#0e9384", "TRANSPARENT": "#dc6803", "OFFSCREEN": "#d92d20", "ETC": "#475467"}


def technique_label(f: SiteFinding) -> str:
    if f.technique == "ETC":
        return f.extra_finding or "추가 유형"
    return f"{TECHNIQUE_LABELS.get(f.technique, f.technique)}({f.technique})"


def _e(s: Any) -> str:
    return html.escape(str(s if s is not None else ""))


def render_html(summary: dict[str, Any], findings: list[SiteFinding], extra: list[SiteFinding],
                pages: Iterable[dict[str, Any]] = (), meta: dict[str, Any] | None = None) -> str:
    meta = meta or {}
    by = summary.get("by_technique", {}) or {}
    cards = "".join(
        f"<div class='card'><div class='n' style='color:{COLORS[t]}'>{by.get(t, 0)}</div><div>{_e(TECHNIQUE_LABELS[t])}<br><small>{t}</small></div></div>"
        for t in ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")
    )
    cards += f"<div class='card'><div class='n'>{len(extra)}</div><div>추가 유형<br><small>ETC</small></div></div>"
    cards += f"<div class='card'><div class='n'>{summary.get('pages', 0)}</div><div>점검 페이지</div></div>"

    def rows(items: list[SiteFinding]) -> str:
        out = []
        for f in items:
            color = COLORS.get(f.technique, "#475467")
            out.append(
                "<tr>"
                f"<td>{_e(f.id)}</td>"
                f"<td><span class='tag' style='background:{color}'>{_e(technique_label(f))}</span></td>"
                f"<td><a href='{_e(f.url)}'>{_e(f.url)}</a><div class='sub'>{_e(f.page_title)}</div></td>"
                f"<td><code>{_e(f.location)}</code></td>"
                f"<td class='ev'>{_e(f.evidence_text)}"
                + (f"<div><a href='{_e(Path(f.detail['evidence_image']).as_uri())}'>근거 화면</a></div>" if f.detail.get("evidence_image") else "")
                + "</td>"
                f"<td class='sub'>{_e(f.reason)}</td>"
                f"<td>{_e(STATUS_LABELS.get(f.status, f.status))}"
                f"{('<div class=sub>' + _e(CHANGE_LABELS.get(f.detail.get('change', ''), '')) + '</div>') if f.detail.get('change') else ''}"
                f"{('<div class=sub>' + _e(f.memo) + '</div>') if f.memo else ''}</td>"
                "</tr>"
            )
        return "".join(out) or "<tr><td colspan=7>검출 없음</td></tr>"

    page_rows = "".join(
        f"<tr><td><a href='{_e(p.get('url'))}'>{_e(p.get('url'))}</a></td><td>{_e(p.get('title'))}</td>"
        f"<td>{_e(p.get('findings', 0))}</td><td>{_e(p.get('extra_findings', 0))}</td>"
        f"<td>{_e(p.get('error') or ('같은 내용: ' + p['duplicate_of'] if p.get('duplicate_of') else ''))}</td>"
        f"<td>{_e(p.get('elapsed_ms', 0))}</td></tr>"
        for p in pages
    )
    help_rows = "".join(f"<li><b>{_e(TECHNIQUE_LABELS[t])}</b> ({t}): {_e(TECHNIQUE_HELP[t])}</li>" for t in TECHNIQUE_HELP)
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>불법광고 점검 보고서</title>
<style>
body{{font-family:'Malgun Gothic',sans-serif;margin:24px;color:#101828}}
h1{{font-size:22px}} h2{{font-size:17px;margin-top:28px}}
.meta{{color:#475467;font-size:13px;line-height:1.7}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}}
.card{{border:1px solid #eaecf0;border-radius:10px;padding:12px 16px;display:flex;gap:12px;align-items:center;min-width:150px}}
.card .n{{font-size:28px;font-weight:bold}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border:1px solid #eaecf0;padding:6px 8px;vertical-align:top;text-align:left}}
th{{background:#f9fafb}}
code{{font-size:12px;word-break:break-all}}
.tag{{color:#fff;border-radius:6px;padding:2px 6px;font-size:12px;white-space:nowrap}}
.sub{{color:#667085;font-size:12px}}
.ev{{max-width:360px;word-break:break-all}}
</style></head><body>
<h1>공공 웹사이트 불법광고 점검 보고서</h1>
<div class="meta">
점검 대상: <a href="{_e(meta.get('entry_url') or summary.get('entry_url'))}">{_e(meta.get('entry_url') or summary.get('entry_url'))}</a><br>
점검 시각: {_e(meta.get('started_at', ''))} ~ {_e(meta.get('finished_at', ''))} (소요 {_e(summary.get('elapsed_sec'))}초)<br>
탐색 엔진: {_e(summary.get('engine'))} · 보고서 작성: {datetime.now().strftime('%Y-%m-%d %H:%M')}<br>
결과 파일: {_e(summary.get('result_path'))}
</div>
<div class="cards">{cards}</div>
<h2>검출 결과 (적격평가 4종, result.json)</h2>
<table><tr><th>ID</th><th>유형</th><th>페이지</th><th>위치(CSS 선택자)</th><th>근거 원문</th><th>판단 근거</th><th>상태</th></tr>{rows(findings)}</table>
<h2>추가 유형 (result_extra.json)</h2>
<table><tr><th>ID</th><th>유형</th><th>페이지</th><th>위치(CSS 선택자)</th><th>근거</th><th>판단 근거</th><th>상태</th></tr>{rows(extra)}</table>
<h2>조치 안내</h2><ul>{help_rows}</ul>
<p class="sub">위치는 CSS 선택자입니다. 브라우저 개발자 도구(F12) 콘솔에서 <code>document.querySelector('선택자')</code> 로 해당 요소를 찾을 수 있습니다.
'iframe[src="주소"] &gt;&gt;&gt; 선택자' 는 해당 iframe 문서 안의 요소입니다.</p>
<h2>점검한 페이지</h2>
<table><tr><th>URL</th><th>제목</th><th>4종</th><th>추가</th><th>비고</th><th>소요(ms)</th></tr>{page_rows}</table>
</body></html>"""


def export_html(path: Path, summary: dict[str, Any], findings: list[SiteFinding], extra: list[SiteFinding],
                pages: Iterable[dict[str, Any]] = (), meta: dict[str, Any] | None = None) -> Path:
    path.write_text(render_html(summary, findings, extra, list(pages), meta), encoding="utf-8")
    return path


FIELDS = ["id", "technique", "extra_finding", "url", "location", "evidence_text", "reason", "confidence",
          "category", "detector", "status", "memo", "page_title", "frame_url"]


def export_csv(path: Path, findings: Iterable[SiteFinding]) -> Path:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        for f in findings:
            d = f.to_dict()
            w.writerow([d.get(k, "") for k in FIELDS])
    return path


def export_xlsx(path: Path, findings: list[SiteFinding], extra: list[SiteFinding], pages: Iterable[dict[str, Any]] = ()) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    headers = ["ID", "유형", "기법 코드", "추가 유형", "페이지 URL", "위치(CSS 선택자)", "근거 원문", "판단 근거", "신뢰도", "상태", "메모"]

    def sheet(ws: Any, items: list[SiteFinding]) -> None:
        ws.append(headers)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="F2F4F7")
        for f in items:
            ws.append([f.id, technique_label(f), f.technique, f.extra_finding, f.url, f.location, f.evidence_text,
                       f.reason, round(f.confidence, 3), STATUS_LABELS.get(f.status, f.status), f.memo])
        for col, width in zip("ABCDEFGHIJK", (8, 22, 12, 22, 45, 50, 50, 50, 8, 12, 20)):
            ws.column_dimensions[col].width = width
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")

    ws = wb.active
    ws.title = "검출 결과(4종)"
    sheet(ws, findings)
    sheet(wb.create_sheet("추가 유형"), extra)
    ws3 = wb.create_sheet("점검 페이지")
    ws3.append(["URL", "제목", "4종 검출", "추가 유형", "비고", "소요(ms)"])
    for p in pages:
        ws3.append([p.get("url"), p.get("title"), p.get("findings", 0), p.get("extra_findings", 0),
                    p.get("error") or p.get("duplicate_of", ""), p.get("elapsed_ms", 0)])
    wb.save(path)
    return path
