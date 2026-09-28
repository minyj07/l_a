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
# 이름표 연한 배경 (프로그램 화면과 같은 색)
SOFT = {"HOMOGLYPH": "#f1eeff", "JAMO": "#e6f7f4", "TRANSPARENT": "#fff4e5", "OFFSCREEN": "#feeeec", "ETC": "#eef1f5"}
STATUS_STYLE = {"new": ("#3182f6", "#e8f3ff"), "confirmed": ("#e5484d", "#ffedee"), "false_positive": ("#8b95a1", "#f2f4f7"),
                "resolved": ("#0e9f6e", "#e3f8ef")}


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
        f"<div class='card stat'><div class='n' style='color:{COLORS[t]}'>{by.get(t, 0)}</div>"
        f"<div class='lbl'>{_e(TECHNIQUE_LABELS[t])}</div><div class='code'>{t}</div></div>"
        for t in ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")
    )
    cards += (f"<div class='card stat'><div class='n' style='color:{COLORS['ETC']}'>{len(extra)}</div>"
              "<div class='lbl'>추가 유형</div><div class='code'>ETC</div></div>")
    cards += (f"<div class='card stat'><div class='n' style='color:#3182f6'>{summary.get('pages', 0)}</div>"
              "<div class='lbl'>점검 페이지</div><div class='code'>방문한 페이지</div></div>")

    def rows(items: list[SiteFinding]) -> str:
        out = []
        for f in items:
            color = COLORS.get(f.technique, "#475467")
            soft = SOFT.get(f.technique, "#eef1f5")
            sfg, sbg = STATUS_STYLE.get(f.status, STATUS_STYLE["new"])
            out.append(
                "<tr>"
                f"<td class='sub'>{_e(f.id)}</td>"
                f"<td><span class='tag' style='color:{color};background:{soft}'>"
                f"{_e(TECHNIQUE_LABELS.get(f.technique, '') if f.technique != 'ETC' else (f.extra_finding or '추가 유형'))}</span>"
                f"<div class='sub'>{_e(f.technique)}</div></td>"
                f"<td><a href='{_e(f.url)}'>{_e(f.url)}</a><div class='sub'>{_e(f.page_title)}</div></td>"
                f"<td><code>{_e(f.location)}</code></td>"
                f"<td class='ev'>{_e(f.evidence_text)}"
                + (f"<div><a href='{_e(Path(f.detail['evidence_image']).as_uri())}'>근거 화면</a></div>" if f.detail.get("evidence_image") else "")
                + "</td>"
                f"<td class='sub'>{_e(f.reason)}</td>"
                f"<td><span class='tag' style='color:{sfg};background:{sbg}'>{_e(STATUS_LABELS.get(f.status, f.status))}</span>"
                f"{('<div class=sub>' + _e(CHANGE_LABELS.get(f.detail.get('change', ''), '')) + '</div>') if f.detail.get('change') else ''}"
                f"{('<div class=sub>' + _e(f.memo) + '</div>') if f.memo else ''}</td>"
                "</tr>"
            )
        return "".join(out) or "<tr><td colspan=7 class='empty'>검출 없음</td></tr>"

    page_rows = "".join(
        f"<tr><td><a href='{_e(p.get('url'))}'>{_e(p.get('url'))}</a></td><td>{_e(p.get('title'))}</td>"
        f"<td>{_e(p.get('findings', 0))}</td><td>{_e(p.get('extra_findings', 0))}</td>"
        f"<td>{_e(p.get('error') or ('같은 내용: ' + p['duplicate_of'] if p.get('duplicate_of') else ''))}</td>"
        f"<td>{_e(p.get('elapsed_ms', 0))}</td></tr>"
        for p in pages
    )
    help_rows = "".join(
        f"<li><span class='tag' style='color:{COLORS[t]};background:{SOFT[t]}'>{_e(TECHNIQUE_LABELS.get(t, '추가 유형'))} · {t}</span>"
        f" {_e(TECHNIQUE_HELP[t])}</li>" for t in TECHNIQUE_HELP)
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>불법광고 점검 보고서</title>
<style>
* {{ box-sizing: border-box; }}
body {{ font-family: 'Pretendard', 'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif; margin: 0;
       background: #f4f6f9; color: #191f28; font-size: 14px; line-height: 1.55; }}
.wrap {{ max-width: 1240px; margin: 0 auto; padding: 32px 24px 48px; }}
header {{ display: flex; align-items: center; gap: 14px; margin-bottom: 18px; }}
.logo {{ width: 44px; height: 44px; border-radius: 12px; background: #3182f6; color: #fff; display: flex;
        align-items: center; justify-content: center; font-weight: 700; font-size: 20px; }}
h1 {{ font-size: 24px; margin: 0; }}
h2 {{ font-size: 17px; margin: 30px 0 12px; }}
.card {{ background: #fff; border: 1px solid #e5e8eb; border-radius: 14px; padding: 16px 18px; }}
.meta {{ color: #4e5968; font-size: 13px; line-height: 1.9; }}
.meta b {{ color: #8b95a1; font-weight: 600; display: inline-block; min-width: 76px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 16px 0 6px; }}
.stat .n {{ font-size: 28px; font-weight: 700; line-height: 1.2; }}
.stat .lbl {{ font-weight: 600; color: #4e5968; margin-top: 4px; }}
.stat .code {{ font-size: 11px; color: #8b95a1; }}
.table {{ padding: 0; overflow: hidden; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th {{ background: #f8fafc; color: #8b95a1; font-size: 12px; font-weight: 600; text-align: left; padding: 10px 12px;
     border-bottom: 1px solid #e5e8eb; }}
td {{ padding: 10px 12px; vertical-align: top; border-bottom: 1px solid #eef1f4; }}
tr:last-child td {{ border-bottom: none; }}
a {{ color: #3182f6; text-decoration: none; }}
code {{ font-family: Consolas, 'Cascadia Mono', monospace; font-size: 12px; word-break: break-all; background: #f8fafc;
       border: 1px solid #eef1f4; border-radius: 6px; padding: 2px 6px; }}
.tag {{ display: inline-block; border-radius: 999px; padding: 2px 10px; font-size: 12px; font-weight: 600; white-space: nowrap; }}
table.findings .tag {{ white-space: normal; }}
.sub {{ color: #8b95a1; font-size: 12px; }}
table.findings {{ table-layout: fixed; }}
table.findings td {{ overflow-wrap: anywhere; }}
.ev {{ word-break: keep-all; overflow-wrap: anywhere; }}
.empty {{ color: #8b95a1; text-align: center; padding: 24px; }}
ul.help {{ list-style: none; padding: 0; margin: 0; }}
ul.help li {{ padding: 8px 0; border-bottom: 1px solid #eef1f4; color: #4e5968; }}
ul.help li:last-child {{ border-bottom: none; }}
.note {{ color: #8b95a1; font-size: 12px; margin-top: 10px; }}
@media print {{
  body {{ background: #fff; }}
  .wrap {{ padding: 0; max-width: none; }}
  .card {{ break-inside: avoid; }}
  tr {{ break-inside: avoid; }}
}}
</style></head><body><div class="wrap">
<header><div class="logo">N</div><div><h1>공공 웹사이트 불법광고 점검 보고서</h1>
<div class="sub">NuriGuard · 보고서 작성 {datetime.now().strftime('%Y-%m-%d %H:%M')}</div></div></header>
<div class="card meta">
<b>점검 대상</b> <a href="{_e(meta.get('entry_url') or summary.get('entry_url'))}">{_e(meta.get('entry_url') or summary.get('entry_url'))}</a><br>
<b>점검 시각</b> {_e(meta.get('started_at', ''))} ~ {_e(meta.get('finished_at', ''))} (소요 {_e(summary.get('elapsed_sec'))}초)<br>
<b>탐색 엔진</b> {_e(summary.get('engine'))}<br>
<b>결과 파일</b> {_e(summary.get('result_path'))}
</div>
<div class="cards">{cards}</div>
<h2>검출 결과 (적격평가 4종 · result.json)</h2>
<div class="card table"><table class="findings"><colgroup><col style='width:58px'><col style='width:150px'><col style='width:16%'><col style='width:19%'><col style='width:18%'><col><col style='width:116px'></colgroup><tr><th>ID</th><th>유형</th><th>페이지</th><th>위치 (CSS 선택자)</th><th>근거 원문</th><th>판단 근거</th><th>상태</th></tr>{rows(findings)}</table></div>
<h2>추가 유형 (result_extra.json)</h2>
<div class="card table"><table class="findings"><colgroup><col style='width:58px'><col style='width:150px'><col style='width:16%'><col style='width:19%'><col style='width:18%'><col><col style='width:116px'></colgroup><tr><th>ID</th><th>유형</th><th>페이지</th><th>위치 (CSS 선택자)</th><th>근거</th><th>판단 근거</th><th>상태</th></tr>{rows(extra)}</table></div>
<h2>조치 안내</h2>
<div class="card"><ul class="help">{help_rows}</ul>
<p class="note">위치는 CSS 선택자입니다. 브라우저 개발자 도구(F12) 콘솔에서 <code>document.querySelector('선택자')</code> 로 해당 요소를 찾을 수 있습니다.
<code>iframe[src="주소"] &gt;&gt;&gt; 선택자</code> 는 해당 iframe 문서 안의 요소입니다.</p></div>
<h2>점검한 페이지</h2>
<div class="card table"><table><tr><th>URL</th><th>제목</th><th>4종</th><th>추가</th><th>비고</th><th>소요(ms)</th></tr>{page_rows}</table></div>
</div></body></html>"""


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
