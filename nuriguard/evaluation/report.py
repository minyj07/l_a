"""검증 결과 HTML 보고서."""

from __future__ import annotations

import html
from typing import Any

from ..core.categories import category_label


def _pct(v: Any) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v) * 100:.1f}%"
    except (TypeError, ValueError):
        return str(v)


def render_eval_html(report: Any, comparison: dict[str, Any] | None = None) -> str:
    esc = html.escape
    o = report.overall
    rows = []
    for d in report.detectors:
        s = d.standalone or {}
        delta = "-" if d.delta_f1 is None else (f"+{d.delta_f1:.3f}" if d.delta_f1 >= 0 else f"{d.delta_f1:.3f}")
        auc_cell = "-" if s.get("auc") is None else f"{s['auc']:.3f}"
        rows.append(
            "<tr>"
            f"<td>{esc(d.id)}</td><td>{esc(d.name)}</td><td>{esc(d.kind)}</td>"
            f"<td>{'O' if d.available else 'X'}</td><td>{d.weight:.2f}</td>"
            f"<td>{_pct(s.get('precision'))}</td><td>{_pct(s.get('recall'))}</td><td>{_pct(s.get('f1'))}</td>"
            f"<td>{auc_cell}</td>"
            f"<td>{d.mean_pos:.2f} / {d.mean_neg:.2f}</td><td><b>{delta}</b></td><td>{d.avg_ms:.1f}</td>"
            f"<td>{esc(d.reason)}</td></tr>"
        )
    wrong = [it for it in report.items if it.outcome in ("FP", "FN", "ERROR")]
    wrong_rows = "".join(
        f"<tr class='{it.outcome.lower()}'><td>{esc(it.outcome)}</td><td class='t'>{esc(it.id)}</td>"
        f"<td>{it.label}</td><td>{it.score:.3f}</td><td>{esc(category_label(it.category))}</td>"
        f"<td>{esc(' / '.join(it.top_findings))}</td><td>{esc(it.error or it.note)}</td></tr>"
        for it in wrong
    )
    cats = "".join(
        f"<tr><td>{esc(v['label'])}</td><td>{v['total']}</td><td>{v['detected']}</td><td>{_pct(v['recall'])}</td>"
        f"<td>{v['category_correct']}</td></tr>"
        for v in report.category_recall.values()
    )
    stages = "".join(
        f"<tr><td>{esc(k)}</td><td>{v['mean']:.3f}</td><td>{v['p95']:.3f}</td><td>{v['max']:.3f}</td></tr>"
        for k, v in report.stage_timing.items()
    )
    tuned = ""
    if report.tuned:
        t = report.tuned
        cv = t.get("cross_validation")
        ws = ", ".join(f"{esc(k)}={v:.2f}" for k, v in t["weights"].items())
        tuned = (
            "<h2>가중치 자동 보정 제안</h2>"
            f"<p>편향 {t['bias']:.3f} · 가중치 {ws}</p>"
            f"<p>같은 데이터 기준 F1 {_pct(t['fit']['f1'])}"
            + (f" · 5-겹 교차검증 F1 {_pct(cv['f1'])} (정밀도 {_pct(cv['precision'])}, 재현율 {_pct(cv['recall'])})" if cv else "")
            + f" · 제안 임계값 {t['suggested_threshold']}</p>"
        )
    comp = ""
    if comparison:
        dl = comparison["deltas"]
        comp = (
            f"<h2>기준선 비교 ({esc(comparison.get('baseline', ''))})</h2><p>"
            + " · ".join(f"{esc(k)} {'+' if v >= 0 else ''}{v}" for k, v in dl.items())
            + f"</p><p>새로 맞힘 {len(comparison['fixed'])}건 · 새로 틀림 {len(comparison['broken'])}건</p>"
        )
    warn = "".join(f"<li>{esc(w)}</li>" for w in report.warnings)
    auc = "-" if o.get("auc") is None else f"{o['auc']:.3f}"
    return f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>검증 보고서 - {esc(report.dataset)}</title>
<style>
body{{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;margin:24px;color:#222}}
h1{{font-size:22px}} h2{{font-size:17px;margin-top:26px}}
.kpi span{{display:inline-block;margin:0 10px 8px 0;padding:8px 14px;background:#f2f4f7;border-radius:8px}}
.kpi b{{font-size:18px}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{border:1px solid #d0d5dd;padding:5px;vertical-align:top}}
th{{background:#1f3a5f;color:#fff}} tr.fp{{background:#fff4e5}} tr.fn{{background:#fde2e1}} tr.error{{background:#eee}}
td.t{{word-break:break-all;max-width:380px}}
</style></head><body>
<h1>검증 보고서 · {esc(report.dataset)}</h1>
<p>{esc(report.created_at)} · v{esc(report.version)} · 데이터 {report.n}건 (불법 {report.n_pos} / 정상 {report.n_neg}) · 임계값 {report.threshold}</p>
<div class="kpi">
<span>F1 <b>{_pct(o.get('f1'))}</b></span><span>정밀도 <b>{_pct(o.get('precision'))}</b></span>
<span>재현율 <b>{_pct(o.get('recall'))}</b></span><span>정확도 <b>{_pct(o.get('accuracy'))}</b></span>
<span>오탐률 <b>{_pct(o.get('fpr'))}</b></span><span>AUC <b>{auc}</b></span>
<span>TP {o.get('tp')} · FP {o.get('fp')} · TN {o.get('tn')} · FN {o.get('fn')}</span>
<span>최적 임계값 {report.best_threshold} (F1 {_pct(report.best_f1)})</span>
<span>처리시간 평균 {report.timing.get('mean', 0):.2f}초 · p95 {report.timing.get('p95', 0):.2f}초 · 최대 {report.timing.get('max', 0):.2f}초</span>
</div>
{comp}
<h2>탐지기별 성능과 기여도</h2>
<p>기여도(ΔF1) = 전체 F1 − 해당 탐지기를 뺀 F1. 양수이면 성능 향상에 기여, 음수이면 오히려 방해.</p>
<table><thead><tr><th>ID</th><th>이름</th><th>종류</th><th>사용</th><th>가중치</th><th>단독 정밀도</th><th>단독 재현율</th><th>단독 F1</th>
<th>AUC</th><th>평균점수(불법/정상)</th><th>기여도 ΔF1</th><th>평균 ms</th><th>비고</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<h2>유형별 탐지율</h2>
<table><thead><tr><th>유형</th><th>정답 수</th><th>탐지</th><th>재현율</th><th>유형 일치</th></tr></thead><tbody>{cats}</tbody></table>
<h2>단계별 처리시간(초)</h2>
<table><thead><tr><th>단계</th><th>평균</th><th>p95</th><th>최대</th></tr></thead><tbody>{stages}</tbody></table>
{tuned}
<h2>오탐(FP)·미탐(FN)·오류 목록 ({len(wrong)}건)</h2>
<table><thead><tr><th>결과</th><th>항목</th><th>정답</th><th>점수</th><th>정답 유형</th><th>주요 근거</th><th>비고</th></tr></thead>
<tbody>{wrong_rows}</tbody></table>
{('<h2>경고</h2><ul>' + warn + '</ul>') if warn else ''}
</body></html>"""
