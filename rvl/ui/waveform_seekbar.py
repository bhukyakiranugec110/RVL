"""Liquid Glass glowing RMS waveform seekbar and 10/16-band gradient mini EQ visualizer."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QToolTip, QWidget

from rvl.ui.seek_slider import format_timestamp


class WaveformSeekbar(QWidget):
    """Interactive audio waveform seekbar with glowing accent playhead and capsule bars."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(48)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._duration: float = 0.0
        self._position: float = 0.0
        self._peaks: list[float] = []
        self._accent = QColor("#FFFFFF")
        self._accent2 = QColor("#94A3B8")
        self._light_mode: bool = False
        self._dragging = False
        self._hover_ratio: float | None = None

    def set_accent_color(self, hex_color: str, secondary_hex: str = "#8B2CF5") -> None:
        col = QColor(hex_color)
        if col.isValid():
            self._accent = col
        c2 = QColor(secondary_hex)
        if c2.isValid():
            self._accent2 = c2
        self.update()

    def set_light_mode(self, is_light: bool) -> None:
        self._light_mode = bool(is_light)
        self.update()

    def set_peaks(self, peaks: list[float]) -> None:
        self._peaks = [max(0.08, min(1.0, float(v))) for v in peaks] if peaks else []
        self.update()

    def set_duration(self, duration: float) -> None:
        self._duration = max(0.0, float(duration))
        self.update()

    def set_position(self, pos: float) -> None:
        self._position = max(0.0, float(pos))
        if not self._dragging:
            self.update()

    def _ratio_for_x(self, x: float) -> float:
        w = max(1.0, float(self.width()))
        return max(0.0, min(1.0, x / w))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            r = self._ratio_for_x(event.position().x())
            self._position = r * self._duration
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        r = self._ratio_for_x(event.position().x())
        self._hover_ratio = r
        if self._duration > 0:
            QToolTip.showText(event.globalPosition().toPoint(), format_timestamp(r * self._duration), self)
            if self._dragging:
                self._position = r * self._duration
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._duration > 0:
                r = self._ratio_for_x(event.position().x())
                self.seek_requested.emit(r * self._duration)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_ratio = None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)

        w, h = float(self.width()), float(self.height())
        progress = max(0.0, min(1.0, (self._position / self._duration) if self._duration > 0 else 0.0))

        bars = self._peaks if self._peaks else [
            0.22 + 0.52 * abs(((i * 7) % 13) / 12.0 - 0.35) for i in range(68)
        ]
        n = len(bars)
        step = w / max(1, n)
        bar_w = max(2.2, min(4.4, step * 0.56))
        mid_y = h * 0.5

        played_x = progress * w
        playhead_idx = min(n - 1, max(0, int(progress * n))) if self._duration > 0 else -1

        unplayed_col = QColor(17, 24, 39, 52) if self._light_mode else QColor(255, 255, 255, 72)

        for i, amp in enumerate(bars):
            cx = (i + 0.5) * step
            bh = max(4.0, amp * (h - 10.0))
            rect = QRectF(cx - bar_w * 0.5, mid_y - bh * 0.5, bar_w, bh)
            if i == playhead_idx:
                # Playhead bar bright white/glowing halo
                glow = QColor(self._accent)
                glow.setAlpha(120)
                p.setBrush(glow)
                p.drawRoundedRect(rect.adjusted(-2.5, -2.5, 2.5, 2.5), (bar_w + 5.0) * 0.5, (bar_w + 5.0) * 0.5)
                p.setBrush(QColor("#FFFFFF") if not self._light_mode else self._accent)
            elif cx <= played_x:
                p.setBrush(self._accent)
            elif self._hover_ratio is not None and cx <= self._hover_ratio * w:
                hc = QColor(self._accent)
                hc.setAlpha(140)
                p.setBrush(hc)
            else:
                p.setBrush(unplayed_col)
            p.drawRoundedRect(rect, bar_w * 0.48, bar_w * 0.48)

        p.end()


class MiniSpectrumBar(QWidget):
    """Lightweight gradient visualizer bar widget (used cleanly inside sidebar AUDIO DSP card)."""

    def __init__(self, *, bar_count: int = 10, height_px: int = 28, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar_count = max(8, int(bar_count))
        self.setFixedHeight(int(height_px))
        self._bands_seq: list[list[float]] = []
        self._current_levels: list[float] = [0.22 + 0.35 * ((i % 4) / 3.0) for i in range(self._bar_count)]
        self._accent = QColor("#E2E8F0")
        self._accent2 = QColor("#38BDF8")
        self._duration: float = 0.0

    def set_accent_color(self, hex_color: str, secondary_hex: str = "#8B2CF5") -> None:
        col = QColor(hex_color)
        if col.isValid():
            self._accent = col
        c2 = QColor(secondary_hex)
        if c2.isValid():
            self._accent2 = c2
        self.update()

    def set_spectrum_sequence(self, seq: list[list[float]], duration: float) -> None:
        self._bands_seq = seq or []
        self._duration = max(0.0, float(duration))
        self.update()

    def update_position(self, pos: float, paused: bool) -> None:
        if paused or not self._bands_seq or self._duration <= 0.0:
            self._current_levels = [max(0.16, v * 0.84) for v in self._current_levels]
            self.update()
            return
        ratio = max(0.0, min(0.999, float(pos) / self._duration))
        idx = int(ratio * len(self._bands_seq))
        raw = self._bands_seq[min(idx, len(self._bands_seq) - 1)]
        if raw:
            for i in range(self._bar_count):
                src_i = min(len(raw) - 1, int(i * len(raw) / self._bar_count))
                tgt = float(raw[src_i])
                self._current_levels[i] = round(self._current_levels[i] * 0.45 + tgt * 0.55, 3)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)

        n = len(self._current_levels)
        w, h = float(self.width()), float(self.height())
        gap = 4.0
        bw = max(3.5, (w - gap * (n + 1)) / max(1, n))

        grad = QLinearGradient(0.0, h, 0.0, 0.0)
        grad.setColorAt(0.0, self._accent2)
        grad.setColorAt(1.0, self._accent)
        p.setBrush(grad)

        for i, val in enumerate(self._current_levels):
            bh = max(4.0, val * (h - 2.0))
            x = gap + i * (bw + gap)
            y = h - bh
            p.drawRoundedRect(QRectF(x, y, bw, bh), bw * 0.45, bw * 0.45)

        p.end()
