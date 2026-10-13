"""사이트 점검 화면의 무대 장치 (디자인 시안의 배경·캡슐·움직임).

- Backdrop: 동심원 + 천천히 도는 빛줄기 + 가운데 밝은 기운. 첫 화면에서는 또렷하고, 결과 화면에서는 위로 밀리며 흐려짐
- Capsule: 주소 입력 캡슐. 첫 화면에서는 가운데 알약 모양, 점검을 시작하면 위로 올라가 넓은 판으로 변함
- Hero: 첫 화면의 큰 문구
- Spinner: 탐지 중 도는 고리 / 완료·중지·오류 표시
- 전환 도우미: 디자인의 cubic-bezier(.2,.8,.2,1) 곡선, 아래에서 올라오며 나타나기 / 내려가며 사라지기, 값 보간
"""

from __future__ import annotations

import math
from typing import Any, Callable

from PySide6.QtCore import (
    Property,
    QAbstractAnimation,
    QEasingCurve,
    QElapsedTimer,
    QParallelAnimationGroup,
    QPauseAnimation,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSequentialAnimationGroup,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QVBoxLayout, QWidget

from .theme import C

ACCENT = (74, 134, 232)  # #4A86E8


def ease() -> QEasingCurve:
    """CSS cubic-bezier(.2,.8,.2,1): 빠르게 나갔다가 부드럽게 멈춤."""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.2, 0.8), QPointF(0.2, 1.0), QPointF(1.0, 1.0))
    return c


def ease_plain() -> QEasingCurve:
    """CSS ease."""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.25, 0.1), QPointF(0.25, 1.0), QPointF(1.0, 1.0))
    return c


# ---------------------------------------------------------------------- 배경
class Backdrop(QWidget):
    """동심원·빛줄기·밝은 기운이 있는 바탕. shift 0 = 첫 화면, 1 = 결과 화면(위로 38% 이동, 55% 밝기).

    빛줄기는 부채꼴 한 장(각도 방향 그라데이션 + 바깥쪽은 바탕색 안개)을 미리 그려 두고 매 프레임 꼭짓점을 중심에 맞춰
    회전시켜 그립니다 (프레임당 1ms 안팎 → 60fps). 각도는 시계 시간으로 계산해 프레임이 늦어도 속도가 일정하고,
    다시 그리는 영역은 부채꼴의 둘레 상자로 제한해 위에 놓인 표·카드가 통째로 다시 그려지지 않게 합니다.
    """

    RING_GAP = 80
    RADIUS = 550            # 빛줄기 반지름 (시안의 1100px 원)
    SPAN = 50.0             # 빛줄기 각도 폭
    PEAK_ALPHA = 50         # 가장 밝은 곳의 투명도 (255 기준)
    SWEEP_PERIOD_MS = 9000  # 한 바퀴
    FRAME_MS = 16           # 첫 화면 ≈60fps
    FRAME_MS_RESULTS = 33   # 결과 화면(흐리게 보임) ≈30fps
    FRAME_MS_BUSY = 50      # 점검 중 ≈20fps (CPU 를 점검에 양보)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._shift = 0.0
        self._angle = 0.0
        self._busy = False
        self._rings: QPixmap | None = None
        self._glow: QPixmap | None = None
        self._sector: QPixmap | None = None
        self._sector_apex = QPointF(0, 0)
        self._clock = QElapsedTimer()
        self._clock.start()
        self._last_dirty = QRect()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._tick)

    def _get_shift(self) -> float:
        return self._shift

    def _set_shift(self, v: float) -> None:
        self._shift = float(v)
        self.update()

    shift = Property(float, _get_shift, _set_shift)

    def showEvent(self, e: Any) -> None:  # noqa: N802
        super().showEvent(e)
        self._timer.start()

    def hideEvent(self, e: Any) -> None:  # noqa: N802
        super().hideEvent(e)
        self._timer.stop()

    def resizeEvent(self, e: Any) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._rings = None
        self._glow = None

    def set_busy(self, busy: bool) -> None:
        """점검 중에는 그리기 횟수를 줄여 CPU 를 아낌 (점검 시간 점수에 영향이 없도록)."""
        self._busy = busy
        self._apply_rate()

    def _apply_rate(self) -> None:
        ms = self.FRAME_MS_BUSY if self._busy else (self.FRAME_MS_RESULTS if self._shift > 0.5 else self.FRAME_MS)
        if self._timer.interval() != ms:
            self._timer.setInterval(ms)

    def _tick(self) -> None:
        self._angle = (self._clock.elapsed() % self.SWEEP_PERIOD_MS) * 360.0 / self.SWEEP_PERIOD_MS
        self._apply_rate()
        if not self.isVisible():  # 다른 화면을 보고 있을 때는 그리지 않음
            return
        dirty = self._sector_rect()
        region = dirty.united(self._last_dirty) if self._last_dirty.isValid() else dirty
        self._last_dirty = dirty
        self.update(region)

    # ----- 기하
    def _center(self) -> QPointF:
        w, h = self.width(), self.height()
        return QPointF(w / 2, h / 2 - 0.38 * h * self._shift)

    def _sector_path(self, c: QPointF, angle: float) -> QPainterPath:
        r = self.RADIUS
        path = QPainterPath()
        path.moveTo(c)
        path.arcTo(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), -angle, self.SPAN)
        path.closeSubpath()
        return path

    def _sector_rect(self) -> QRect:
        rect = self._sector_path(self._center(), self._angle).boundingRect().toAlignedRect().adjusted(-2, -2, 2, 2)
        return rect.intersected(self.rect())

    # ----- 고정 층 (크기가 바뀔 때만 다시 그림)
    def _canvas(self, w: float, h: float) -> QPixmap:
        dpr = self.devicePixelRatioF()
        pm = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        return pm

    def _build_rings(self) -> None:
        # repeating-radial-gradient: 80px 마다 1px 고리, 가운데 15% 까지 또렷하고 62% 에서 사라짐
        w, h = self.width(), self.height()
        pm = self._canvas(w, h)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(Qt.NoBrush)
        cx, cy = w / 2, h / 2
        far = max(1.0, math.hypot(cx, cy))
        r = self.RING_GAP - 0.5
        while r < far:
            t = r / far
            mask = 1.0 if t < 0.15 else max(0.0, 1.0 - (t - 0.15) / 0.47)
            a = int(255 * 0.16 * mask)
            if a > 0:
                p.setPen(QPen(QColor(*ACCENT, a), 1.0))
                p.drawEllipse(QPointF(cx, cy), r, r)
            r += self.RING_GAP
        p.end()
        self._rings = pm

    def _build_glow(self) -> None:
        w, h = self.width(), self.height()
        pm = self._canvas(w, h)
        p = QPainter(pm)
        far = max(1.0, math.hypot(w / 2, h / 2))
        g = QRadialGradient(QPointF(w / 2, h / 2), far * 0.35)
        g.setColorAt(0.0, QColor(255, 255, 255, 115))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(0, 0, w, h, QBrush(g))
        p.end()
        self._glow = pm

    # ----- 그리기
    def _build_sector(self) -> None:
        """부채꼴 한 장: 꼭짓점이 왼쪽 아래(1, H+2), 끊기는 모서리는 오른쪽(0도), 50도에 걸쳐 위로 퍼지며 사라짐."""
        r = self.RADIUS
        hh = int(r * math.sin(math.radians(self.SPAN))) + 4
        pm = self._canvas(r + 2, hh)
        apex = QPointF(1, hh - 2)
        path = QPainterPath()
        path.moveTo(apex)
        path.arcTo(QRectF(apex.x() - r, apex.y() - r, 2 * r, 2 * r), 0, self.SPAN)
        path.closeSubpath()
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.setPen(Qt.NoPen)
        g = QConicalGradient(apex, 0)
        g.setColorAt(0.0, QColor(*ACCENT, self.PEAK_ALPHA))
        g.setColorAt(self.SPAN / 360.0, QColor(*ACCENT, 0))
        g.setColorAt(1.0, QColor(*ACCENT, 0))
        q.fillPath(path, QBrush(g))
        bg = QColor(C.BG)  # 가운데 30% 까지 또렷하고 70% 에서 바탕색에 묻힘 (시안의 radial mask)
        fog = QRadialGradient(apex, math.hypot(r, r))
        for pos, a in ((0.0, 0), (0.3, 0), (0.7, 255), (1.0, 255)):
            fog.setColorAt(pos, QColor(bg.red(), bg.green(), bg.blue(), a))
        q.fillPath(path, QBrush(fog))
        q.end()
        self._sector = pm
        self._sector_apex = apex

    def _draw_sweep(self, p: QPainter, c: QPointF, dim: float) -> None:
        if self._sector is None:
            self._build_sector()
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(dim)
        p.translate(c)
        p.rotate(self._angle)
        p.drawPixmap(QPointF(-self._sector_apex.x(), -self._sector_apex.y()), self._sector)
        p.restore()

    def paintEvent(self, e: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(e.rect(), QColor(C.BG))
        if self._rings is None:
            self._build_rings()
        if self._glow is None:
            self._build_glow()
        h = self.height()
        dim = 1.0 - 0.45 * self._shift
        dy = -0.38 * h * self._shift
        self._draw_sweep(p, self._center(), dim)
        p.setOpacity(dim)
        p.translate(0, dy)
        p.drawPixmap(0, 0, self._rings)
        p.drawPixmap(0, 0, self._glow)


# ---------------------------------------------------------------------- 캡슐
class Capsule(QWidget):
    """주소 입력 캡슐: 반투명 흰 몸체 + 부드러운 그림자. 모서리 반지름(radius)과 위치·크기를 애니메이션으로 바꿈.

    위젯 테두리 안쪽 SHADOW 만큼이 그림자 여백이고, 그 안이 몸체(body)입니다.
    """

    SHADOW = 36

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._radius = 38.0

    def _get_radius(self) -> float:
        return self._radius

    def _set_radius(self, v: float) -> None:
        self._radius = float(v)
        self.update()

    radius = Property(float, _get_radius, _set_radius)

    @classmethod
    def outer(cls, body: QRect) -> QRect:
        s = cls.SHADOW
        return body.adjusted(-s, -s, s, s)

    def body_rect(self) -> QRectF:
        s = self.SHADOW
        return QRectF(s, s, self.width() - 2 * s, self.height() - 2 * s)

    def body_geometry(self) -> QRect:
        s = self.SHADOW
        return self.geometry().adjusted(s, s, -s, -s)

    def set_body_geometry(self, body: QRect) -> None:
        self.setGeometry(self.outer(body))

    def paintEvent(self, e: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = self.body_rect()
        rad = self._radius
        # 그림자 (0 10px 36px rgba(40,70,120,0.10)): 바깥으로 갈수록 옅어지는 둥근 사각형을 겹쳐 그림
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(40, 70, 120, 2))
        for i in range(12, 0, -1):
            sp = i * 3.0
            p.drawRoundedRect(body.adjusted(-sp, -sp + 10, sp, sp + 10), rad + sp, rad + sp)
        # 몸체
        p.setPen(QPen(QColor(255, 255, 255, 230), 1.0))
        p.setBrush(QColor(246, 247, 250, 230))
        p.drawRoundedRect(body, rad, rad)


# ---------------------------------------------------------------------- 첫 화면 문구
class Hero(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.title = QLabel("<span style='font-weight:800'>NuriGuard</span><span style='font-weight:600'>가</span>")
        self.title.setObjectName("heroTitle")
        self.title.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.sub = QLabel("불법 광고 사이트를 탐지합니다")
        self.sub.setObjectName("heroSub")
        self.sub.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        lay.addWidget(self.title)
        lay.addWidget(self.sub)


# ---------------------------------------------------------------------- 회전 표시
class Spinner(QWidget):
    """14px 도는 고리(탐지 중) / 완료(초록 체크)·중지(회색 체크)·오류(빨간 느낌표)."""

    COLORS = {"done": C.SUCCESS, "stopped": C.TEXT_4, "error": C.DANGER_TEXT}

    def __init__(self, parent: QWidget | None = None, size: int = 14) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._mode = "spin"
        self._angle = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        if mode == "spin" and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def showEvent(self, e: Any) -> None:  # noqa: N802
        super().showEvent(e)
        if self._mode == "spin":
            self._timer.start()

    def hideEvent(self, e: Any) -> None:  # noqa: N802
        super().hideEvent(e)
        self._timer.stop()

    def _tick(self) -> None:
        self._angle = (self._angle + 18.0) % 360.0  # 0.8초에 한 바퀴
        self.update()

    def paintEvent(self, e: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        if self._mode == "spin":
            r = QRectF(1.5, 1.5, w - 3, w - 3)
            p.setPen(QPen(QColor("#C9D8F4"), 2.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r)
            p.setPen(QPen(QColor(C.PRIMARY), 2.0, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, int(-self._angle * 16), 90 * 16)
            return
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.COLORS.get(self._mode, C.TEXT_4)))
        p.drawEllipse(QRectF(0, 0, w, w))
        k = w / 24.0
        if self._mode == "error":
            p.setPen(QPen(QColor("#FFFFFF"), 2.2 * k * 1.3, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(12 * k, 6 * k), QPointF(12 * k, 13 * k))
            p.drawPoint(QPointF(12 * k, 17.5 * k))
        else:
            p.setPen(QPen(QColor("#FFFFFF"), 2.6 * k * 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(6 * k, 12.5 * k), QPointF(10.5 * k, 17 * k), QPointF(18.5 * k, 8 * k)])


# ---------------------------------------------------------------------- 전환 도우미
def delayed(anim: QAbstractAnimation, delay_ms: int, parent: Any = None) -> QAbstractAnimation:
    if delay_ms <= 0:
        return anim
    seq = QSequentialAnimationGroup(parent)
    seq.addAnimation(QPauseAnimation(delay_ms))
    seq.addAnimation(anim)
    return seq


def prop_anim(target: Any, prop: bytes, end: Any, ms: int, curve: QEasingCurve | None = None, start: Any = None) -> QPropertyAnimation:
    a = QPropertyAnimation(target, prop)
    a.setDuration(ms)
    if start is not None:
        a.setStartValue(start)
    a.setEndValue(end)
    a.setEasingCurve(curve or ease())
    return a


def tween(start: float, end: float, ms: int, on_value: Callable[[float], None], curve: QEasingCurve | None = None,
          parent: Any = None) -> QVariantAnimation:
    """숫자를 보간하며 on_value 를 부름 (고정 너비 등 Q_PROPERTY 가 아닌 값용)."""
    a = QVariantAnimation(parent)
    a.setStartValue(float(start))
    a.setEndValue(float(end))
    a.setDuration(ms)
    a.setEasingCurve(curve or ease())
    a.valueChanged.connect(lambda v: on_value(float(v)))
    return a


def fade_anim(widget: QWidget, show: bool, ms: int) -> QPropertyAnimation:
    """투명도 효과를 붙이고 나타남/사라짐 애니메이션을 만듦 (끝나면 effect 를 떼야 함: finish_fade)."""
    eff = QGraphicsOpacityEffect(widget)
    eff.setOpacity(0.0 if show else 1.0)
    widget.setGraphicsEffect(eff)
    a = QPropertyAnimation(eff, b"opacity")
    a.setDuration(ms)
    a.setStartValue(0.0 if show else 1.0)
    a.setEndValue(1.0 if show else 0.0)
    a.setEasingCurve(ease_plain())
    return a


def finish_fade(widget: QWidget, show: bool) -> None:
    widget.setGraphicsEffect(None)
    widget.setVisible(show)


class Motion:
    """한 화면 전환에 속한 애니메이션 묶음. stop() 하면 모두 끝 상태로 맞추고 효과를 떼어 냄."""

    def __init__(self) -> None:
        self.group = QParallelAnimationGroup()
        self._finishers: list[Callable[[], None]] = []
        self._done = False
        self.group.finished.connect(self.finish)

    def add(self, anim: QAbstractAnimation, delay_ms: int = 0, finisher: Callable[[], None] | None = None) -> None:
        self.group.addAnimation(delayed(anim, delay_ms, self.group))
        if finisher is not None:
            self._finishers.append(finisher)

    def slide_fade(self, widget: QWidget, end_pos: QPoint, dy: int, show: bool, move_ms: int, move_delay: int,
                   fade_ms: int, fade_delay: int) -> None:
        """아래(dy)에서 올라오며 나타남(show) / 내려가며 사라짐."""
        start_pos = end_pos + QPoint(0, dy) if show else end_pos
        final_pos = end_pos if show else end_pos + QPoint(0, dy)
        widget.move(start_pos)
        widget.setVisible(True)
        fd = fade_anim(widget, show, fade_ms)
        mv = prop_anim(widget, b"pos", final_pos, move_ms, ease(), start=start_pos)
        self.add(mv, move_delay)
        self.add(fd, fade_delay, finisher=lambda: (finish_fade(widget, show), widget.move(end_pos)))

    def on_finish(self, fn: Callable[[], None]) -> None:
        """전환이 끝났을 때(또는 멈췄을 때) 부를 함수."""
        self._finishers.append(fn)

    def start(self) -> None:
        self.group.start()

    def finish(self) -> None:
        if self._done:
            return
        self._done = True
        for f in self._finishers:
            try:
                f()
            except RuntimeError:  # 이미 지워진 위젯
                pass
        self._finishers = []

    def stop(self) -> None:
        if self.group.state() != QAbstractAnimation.Stopped:
            self.group.stop()
        self.finish()

    @property
    def running(self) -> bool:
        return self.group.state() == QAbstractAnimation.Running
