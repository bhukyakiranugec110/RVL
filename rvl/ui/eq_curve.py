"""Small picture of the equalizer that is really in use."""

from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from rvl.ui.tokens import ui_font

_N = 72  # points drawn, evenly spaced from 20 Hz to 20 kHz on a log scale
_TICKS = ((60, "60"), (250, "250"), (1000, "1k"), (4000, "4k"), (16000, "16k"))


def sample_curve(points: list[tuple[float, float]]) -> list[float]:
    """Smooth gain (dB) through the band settings, read at _N evenly spaced (log) frequencies."""
    pts = sorted((math.log10(max(1.0, f)), float(g)) for f, g in points)
    if not pts:
        return [0.0] * _N
    out: list[float] = []
    lo, span, j = math.log10(20.0), 3.0, 0
    for i in range(_N):
        x = lo + span * i / (_N - 1)
        if x <= pts[0][0]:
            out.append(pts[0][1])
            continue
        if x >= pts[-1][0]:
            out.append(pts[-1][1])
            continue
        while pts[j + 1][0] < x:
            j += 1
        (x0, y0), (x1, y1) = pts[j], pts[j + 1]
        t = (x - x0) / max(1e-9, x1 - x0)
        out.append(y0 + (y1 - y0) * t * t * (3.0 - 2.0 * t))  # never overshoots a band's own setting
    return out


class EqCurveView(QWidget):
    """Filled line of boost and cut per frequency. Glides to the new shape when the sound changes."""

    def __init__(self, *, height_px: int, labels: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(int(height_px))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not labels)
        self._labels = bool(labels)
        self._on = False
        self._points: list[tuple[float, float]] = []
        self._shown = [0.0] * _N
        self._from = list(self._shown)
        self._target = list(self._shown)
        self._tint = QColor("#FFFFFF")
        self._motion = True
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(320)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._step)

    def set_look(self, tint: str, motion: bool) -> None:
        self._tint, self._motion = QColor(tint), bool(motion)
        self.update()

    def set_curve(self, points: list[tuple[float, float]], on: bool) -> None:
        """Band settings as (Hz, dB); *on* is False when the equalizer is not touching the sound."""
        points = list(points) if on else []
        if points == self._points and on == self._on:
            return
        self._points, self._on = points, bool(on)
        self._from, self._target = list(self._shown), sample_curve(points)
        self._anim.stop()
        if self._motion and self.isVisible():
            self._anim.start()
        else:
            self._step(1.0)

    def curve(self) -> list[float]:
        """The shape being shown, or being glided to."""
        return list(self._target)

    def _step(self, t: float) -> None:
        self._shown = [a + (b - a) * float(t) for a, b in zip(self._from, self._target)]
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(2.0, 4.0, -2.0, -18.0 if self._labels else -4.0)
        mid = r.center().y()
        scale = (r.height() * 0.5 - 2.0) / max(5.0, max(abs(v) for v in self._shown))

        p.setPen(QPen(QColor(255, 255, 255, 46), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(r.left(), mid), QPointF(r.right(), mid))
        if self._labels:
            p.setFont(ui_font(9))
            for hz, name in _TICKS:
                x = r.left() + r.width() * math.log10(hz / 20.0) / 3.0
                p.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
                p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                p.setPen(QColor(255, 255, 255, 130))
                p.drawText(QRectF(x - 20.0, r.bottom() + 3.0, 40.0, 14.0), Qt.AlignmentFlag.AlignCenter, name)

        line = QPainterPath()
        for i, db in enumerate(self._shown):
            pt = QPointF(r.left() + r.width() * i / (_N - 1), mid - db * scale)
            line.moveTo(pt) if i == 0 else line.lineTo(pt)
        if self._on:
            area = QPainterPath(line)
            area.lineTo(r.right(), mid)
            area.lineTo(r.left(), mid)
            area.closeSubpath()
            g = QLinearGradient(0.0, r.top(), 0.0, r.bottom())
            edge, none = QColor(self._tint), QColor(self._tint)
            edge.setAlpha(120)
            none.setAlpha(8)
            g.setColorAt(0.0, edge)
            g.setColorAt(0.5, none)
            g.setColorAt(1.0, edge)
            p.fillPath(area, g)
        if self._on:
            glow = QColor(self._tint)
            glow.setAlpha(60)
            p.setPen(QPen(glow, 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(line)
        p.setPen(QPen(self._tint if self._on else QColor(255, 255, 255, 110), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(line)
        p.end()
