"""Seek bars for the music player: the large one under the cover and the thin one in the player bar."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QMouseEvent, QPainter, QPaintEvent, QRadialGradient
from PySide6.QtWidgets import QToolTip, QWidget

from rvl.ui.seek_slider import format_timestamp


class SlimSeekbar(QWidget):
    """Thin seek line for the player bar."""

    seek_requested = Signal(float)
    _PAD = 0.0  # room at both ends, so a round thumb is never cut off

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(16)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._duration: float = 0.0
        self._position: float = 0.0
        self._accent = QColor("#FFFFFF")
        self._light_mode: bool = False
        self._dragging = False
        self._hover_ratio: float | None = None

    def set_accent_color(self, hex_color: str) -> None:
        col = QColor(hex_color)
        if col.isValid():
            self._accent = col
            self.update()

    def set_light_mode(self, is_light: bool) -> None:
        self._light_mode = bool(is_light)
        self.update()

    def set_duration(self, duration: float) -> None:
        d = max(0.0, float(duration))
        if d != self._duration:
            self._duration = d
            self.update()

    def set_position(self, pos: float) -> None:
        if self._dragging:
            return  # the thumb belongs to the finger until it is released
        pos = max(0.0, float(pos))
        per_sec = 2.0 * self.width() / self._duration if self._duration > 0 else 0.0
        moved = int(pos * per_sec) != int(self._position * per_sec)  # half-pixel steps
        self._position = pos
        if moved:
            self.update()

    def _ratio(self) -> float:
        return max(0.0, min(1.0, self._position / self._duration if self._duration > 0 else 0.0))

    def _ratio_for_x(self, x: float) -> float:
        return max(0.0, min(1.0, (x - self._PAD) / max(1.0, self.width() - 2 * self._PAD)))

    def _set_active(self, _on: bool) -> None:
        """Pointer came or went, or a drag began or ended."""
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            self._position = self._ratio_for_x(event.position().x()) * self._duration
            self._set_active(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        r = self._ratio_for_x(event.position().x())
        entered = self._hover_ratio is None
        self._hover_ratio = r
        if self._duration > 0:
            QToolTip.showText(event.globalPosition().toPoint(), format_timestamp(r * self._duration), self)
            if self._dragging:
                self._position = r * self._duration
        if entered:
            self._set_active(True)
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._duration > 0:
                self.seek_requested.emit(self._ratio_for_x(event.position().x()) * self._duration)
            self._set_active(self._hover_ratio is not None)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_ratio = None
        self._set_active(self._dragging)
        super().leaveEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        w, cy = float(self.width()), self.height() * 0.5
        x = w * self._ratio()
        p.setBrush(QColor(255, 255, 255, 52))
        p.drawRoundedRect(QRectF(0, cy - 2, w, 4), 2, 2)
        p.setBrush(self._accent)
        p.drawRoundedRect(QRectF(0, cy - 2, max(4.0, x), 4), 2, 2)
        if self._duration > 0 and (self._hover_ratio is not None or self._dragging):
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QRectF(max(0.0, min(w - 12, x - 6)), cy - 6, 12, 12))
        p.end()


class GlowSeekbar(SlimSeekbar):
    """Rounded iOS-style seek bar: the played part carries the album colour, with a soft light where the song is.

    It swells and shows its thumb while the pointer is on it.
    """

    _PAD = 10.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(30)
        self._swell_v = 0.0
        self._anim = QPropertyAnimation(self, b"swell", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_swell(self) -> float:
        return self._swell_v

    def _set_swell(self, v: float) -> None:
        self._swell_v = float(v)
        self.update()

    swell = Property(float, _get_swell, _set_swell)

    def _set_active(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._swell_v)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        s, left = self._swell_v, self._PAD
        w, cy = self.width() - 2 * left, self.height() * 0.5
        half = 3.0 + 2.0 * s
        x = left + w * self._ratio()
        ink = QColor(17, 24, 39) if self._light_mode else QColor(255, 255, 255)

        def bar(to_x: float, brush) -> None:
            p.setBrush(brush)
            p.drawRoundedRect(QRectF(left, cy - half, max(half * 2, to_x - left), half * 2), half, half)

        ink.setAlpha(42)
        bar(left + w, ink)
        if self._duration <= 0:
            p.end()
            return
        if self._hover_ratio is not None and not self._dragging:
            ink.setAlpha(46)
            bar(left + w * self._hover_ratio, ink)

        fill = QLinearGradient(left, 0.0, max(left + 1.0, x), 0.0)
        end = QColor("#FFFFFF") if not self._light_mode else QColor(self._accent)
        fill.setColorAt(0.0, self._accent)
        fill.setColorAt(0.6, self._accent)
        fill.setColorAt(1.0, end)
        bar(x, fill)

        r = 13.0 + 2.0 * s
        glow = QRadialGradient(x, cy, r)
        c = QColor(self._accent)
        c.setAlpha(150)
        glow.setColorAt(0.0, c)
        c.setAlpha(0)
        glow.setColorAt(1.0, c)
        p.setBrush(glow)
        p.drawEllipse(QRectF(x - r, cy - r, 2 * r, 2 * r))
        knob = half + 1.0 + 2.5 * s
        p.setBrush(end)
        p.drawEllipse(QRectF(x - knob, cy - knob, 2 * knob, 2 * knob))
        p.end()
