"""공용 위젯: 결과 표 모델, 상세 보기 HTML, 로그 핸들러."""

from __future__ import annotations

import html
import logging
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QBrush, QColor

from ..core.categories import category_label
from ..core.models import SOURCE_LABELS, TargetResult

ILLEGAL_BG = QColor(253, 226, 225)
ERROR_BG = QColor(235, 235, 235)


class ResultTableModel(QAbstractTableModel):
    HEADERS = ["#", "판정", "점수", "유형", "대상", "제목", "주요 근거", "시간(초)"]

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.rows: list[TargetResult] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole) -> Any:  # noqa: N802
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return index.row() + 1
            if col == 1:
                return r.verdict_label
            if col == 2:
                return f"{r.score:.2f}"
            if col == 3:
                return category_label(r.category) if r.is_illegal else ""
            if col == 4:
                return r.target.display
            if col == 5:
                return r.title
            if col == 6:
                if r.error:
                    return r.error
                top = r.top_findings(1)
                return top[0].message if top else ""
            if col == 7:
                return f"{r.elapsed_ms / 1000:.2f}"
        if role == Qt.UserRole:
            # 정렬용 값
            return [index.row() + 1, r.verdict_label, r.score, r.category or "", r.target.display, r.title, "",
                    r.elapsed_ms][col]
        if role == Qt.BackgroundRole:
            if r.error:
                return QBrush(ERROR_BG)
            if r.is_illegal:
                return QBrush(ILLEGAL_BG)
        if role == Qt.ToolTipRole and col in (4, 5, 6):
            return self.data(index, Qt.DisplayRole)
        return None

    def add(self, r: TargetResult) -> None:
        n = len(self.rows)
        self.beginInsertRows(QModelIndex(), n, n)
        self.rows.append(r)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self.rows = []
        self.endResetModel()


class ResultFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.only_illegal = False
        self.setSortRole(Qt.UserRole)

    def set_only_illegal(self, value: bool) -> None:
        self.only_illegal = value
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:  # noqa: N802
        if not self.only_illegal:
            return True
        model = self.sourceModel()
        r = model.rows[source_row]  # type: ignore[attr-defined]
        return bool(r.is_illegal and not r.error)


def result_detail_html(r: TargetResult) -> str:
    esc = html.escape
    color = "#b42318" if (r.is_illegal and not r.error) else ("#667085" if r.error else "#067647")
    parts = [
        f"<h3 style='margin:2px 0;color:{color}'>{esc(r.verdict_label)}"
        + (f" · {esc(category_label(r.category))}" if r.is_illegal else "")
        + f" · 점수 {r.score:.3f}</h3>",
        f"<div><b>대상</b> {esc(r.target.display)}</div>",
    ]
    if r.url and r.url != r.target.display:
        parts.append(f"<div><b>최종 URL</b> {esc(r.url)}</div>")
    if r.title:
        parts.append(f"<div><b>제목</b> {esc(r.title)}</div>")
    if r.error:
        parts.append(f"<div style='color:#b42318'><b>오류</b> {esc(r.error)}</div>")
    if r.prelim_score is not None:
        extra = f" → sLLM 확률 {r.llm_probability:.3f}" if r.llm_probability is not None else ""
        parts.append(f"<div><b>1차 결합 점수</b> {r.prelim_score:.3f}{extra}</div>")
    if r.detector_results:
        rows = []
        for det_id, res in r.detector_results.items():
            if res.skipped:
                state = f"건너뜀 ({esc(res.skip_reason)})"
            elif res.error:
                state = f"<span style='color:#b42318'>오류: {esc(res.error)}</span>"
            else:
                state = f"{res.score:.3f}" + (f" · {esc(category_label(res.category))}" if res.category else "")
            rows.append(f"<tr><td>{esc(det_id)}</td><td>{state}</td><td align='right'>{res.elapsed_ms:.1f}ms</td></tr>")
        parts.append("<h4 style='margin:8px 0 2px'>탐지기별 점수</h4><table cellspacing='0' cellpadding='3' border='1' "
                     "style='border-collapse:collapse;border-color:#d0d5dd'>" + "".join(rows) + "</table>")
    if r.findings:
        items = []
        for f in r.findings[:25]:
            src = SOURCE_LABELS.get(f.source, f.source)
            ev = f"<br><span style='color:#7a271a;font-family:Consolas,monospace'>{esc(f.evidence[:400])}</span>" if f.evidence else ""
            loc = f"<br><small style='color:#667085'>위치: {esc(f.locator[:160])}</small>" if f.locator else ""
            items.append(f"<li><b>[{esc(f.detector)}]</b> {f.score:.2f} {esc(f.message)}"
                         + (f" <small>({esc(src)})</small>" if src else "") + ev + loc + "</li>")
        parts.append("<h4 style='margin:8px 0 2px'>탐지 근거</h4><ul style='margin-top:2px'>" + "".join(items) + "</ul>")
    if r.stage_ms:
        st = " · ".join(f"{esc(k)} {v / 1000:.2f}초" for k, v in r.stage_ms.items())
        parts.append(f"<div><b>단계별 시간</b> {st} (전체 {r.elapsed_ms / 1000:.2f}초)</div>")
    if r.skipped_stages:
        parts.append("<div><b>생략된 단계</b> " + esc(" / ".join(r.skipped_stages)) + "</div>")
    if r.notes:
        parts.append("<div><b>비고</b> " + esc(" / ".join(r.notes[:6])) + "</div>")
    ps = r.page_summary or {}
    if ps:
        info = f"텍스트 구간 {ps.get('segments', 0)} · 링크 {ps.get('links', 0)} · 이미지 {ps.get('images', 0)} · 스크립트 {ps.get('scripts', 0)}"
        ocr = ps.get("ocr")
        if ocr:
            info += f" · OCR {ocr.get('ocr', 0)}건(캐시 {ocr.get('cached', 0)})"
        parts.append(f"<div style='color:#667085'>{esc(info)}</div>")
    return "".join(parts)


class LogBridge(QObject):
    emitted = Signal(str, str)  # level, formatted message


class QtLogHandler(logging.Handler):
    """logging → Qt 시그널 (로그 탭 표시용). 다른 스레드의 로그도 시그널로 안전하게 전달."""

    def __init__(self) -> None:
        super().__init__()
        self.bridge = LogBridge()
        self.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bridge.emitted.emit(record.levelname, self.format(record))
        except Exception:
            pass
