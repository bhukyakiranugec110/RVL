"""Interactive seek bar with hover sprite preview, In/Out trim markers, and chapter ticks."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPaintEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSlider, QStyle, QStyleOptionSlider, QToolTip, QVBoxLayout, QWidget

from rvl.ui.tokens import accent_hex, surface


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class _SpritePreviewPopup(QWidget):
    """Frameless floating thumbnail preview shown while hovering over SeekSlider."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint,
        )
        self.restyle()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)
        self.img_lbl = QLabel()
        self.img_lbl.setFixedSize(160, 90)
        self.img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_lbl = QLabel("00:00")
        self.time_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_lbl.setStyleSheet("font-size: 11px; font-weight: 600; border: none;")
        layout.addWidget(self.img_lbl)
        layout.addWidget(self.time_lbl)

    def restyle(self) -> None:
        back = surface("#0F172A", over_video=True)
        self.setStyleSheet(f"background-color: {back}; border: 1px solid {accent_hex()}; border-radius: 6px; color: #F8FAFC;")


class SeekSlider(QSlider):
    """Precision media seek slider with chapter ticks, In/Out trim marks, and sprite hover preview."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(0, 1000)
        self.setMouseTracking(True)
        self.setFixedHeight(22)
        self._duration: float = 0.0
        self._chapters: list[float] = []
        self._trim_in: float | None = None
        self._trim_out: float | None = None
        self._dragging = False
        self._sprite_pixmap: QPixmap | None = None
        self._sprite_cols = 0
        self._sprite_rows = 0
        self._sprite_interval = 0.0
        self._popup: _SpritePreviewPopup | None = None
        self._apply_slider_style("rgba(255, 255, 255, 56)", accent_hex(), "#FFFFFF")

    def _apply_slider_style(self, track: str, fill: str, thumb: str) -> None:
        self.setStyleSheet(
            f"""
            QSlider::groove:horizontal {{
                height: 6px;
                background: {track};
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {fill};
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: {thumb};
                border: 1px solid rgba(255, 255, 255, 220);
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }}
            QSlider::handle:horizontal:hover {{
                background: #FFFFFF;
                border-color: {fill};
            }}
            """
        )

    def apply_video_tokens(self, tokens) -> None:
        """Apply Windows Acrylic or iOS Liquid Glass track/fill colours without altering size or geometry."""
        self._apply_slider_style(tokens.slider_track, tokens.slider_fill, "#FFFFFF")
        if self._popup is not None:
            self._popup.restyle()

    def set_duration(self, duration: float) -> None:
        self._duration = max(0.0, float(duration))

    def set_position(self, pos: float) -> None:
        if self._dragging or self._duration <= 0.0:
            return
        ratio = max(0.0, min(1.0, pos / self._duration))
        self.blockSignals(True)
        self.setValue(int(round(ratio * 1000)))
        self.blockSignals(False)

    def set_chapters(self, chapters: list[dict]) -> None:
        self._chapters = [
            float(ch["time"])
            for ch in chapters
            if isinstance(ch, dict) and isinstance(ch.get("time"), (int, float))
        ]
        self.update()

    def set_trim_marks(self, mark_in: float | None, mark_out: float | None) -> None:
        self._trim_in = mark_in
        self._trim_out = mark_out
        self.update()

    def set_sprite_sheet(self, sprite_path: str, cols: int, rows: int, interval: float) -> None:
        if sprite_path and Path(sprite_path).is_file() and cols > 0 and rows > 0 and interval > 0:
            pm = QPixmap(sprite_path)
            if not pm.isNull():
                self._sprite_pixmap = pm
                self._sprite_cols = cols
                self._sprite_rows = rows
                self._sprite_interval = interval
                return
        self._sprite_pixmap = None
        self._sprite_cols = 0
        self._sprite_rows = 0
        self._sprite_interval = 0.0

    def _x_to_seconds(self, x: float) -> float:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self
        )
        w = max(1, groove.width())
        ratio = max(0.0, min(1.0, (x - groove.left()) / w))
        return ratio * self._duration

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            self.sliderPressed.emit()
            secs = self._x_to_seconds(event.position().x())
            self.setValue(int(round((secs / self._duration) * 1000)))
            self.seek_requested.emit(secs)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._duration > 0:
            secs = self._x_to_seconds(event.position().x())
            if self._sprite_pixmap is not None:
                if self._popup is None:
                    self._popup = _SpritePreviewPopup(self)
                total_tiles = self._sprite_cols * self._sprite_rows
                idx = min(total_tiles - 1, max(0, int(secs / max(0.05, self._sprite_interval))))
                col = idx % self._sprite_cols
                row = idx // self._sprite_cols
                tile_w = self._sprite_pixmap.width() // self._sprite_cols
                tile_h = self._sprite_pixmap.height() // self._sprite_rows
                crop = self._sprite_pixmap.copy(col * tile_w, row * tile_h, tile_w, tile_h)
                self._popup.img_lbl.setPixmap(
                    crop.scaled(160, 90, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
                self._popup.time_lbl.setText(format_timestamp(secs))
                self._popup.adjustSize()
                gpos = event.globalPosition().toPoint()
                self._popup.move(gpos.x() - self._popup.width() // 2, self.mapToGlobal(self.rect().topLeft()).y() - self._popup.height() - 6)
                self._popup.show()
            else:
                QToolTip.showText(event.globalPosition().toPoint(), format_timestamp(secs), self)
            if self._dragging:
                self.setValue(int(round((secs / self._duration) * 1000)))
                self.seek_requested.emit(secs)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._popup is not None:
            self._popup.hide()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._duration > 0:
                secs = self._x_to_seconds(event.position().x())
                self.seek_requested.emit(secs)
            self.sliderReleased.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._duration <= 0:
            return
        painter = QPainter(self)
        w = max(1, self.width() - 12)

        # Draw trim selection range highlight
        if self._trim_in is not None or self._trim_out is not None:
            x_in = int(6 + (max(0.0, self._trim_in or 0.0) / self._duration) * w)
            x_out = int(6 + (min(self._duration, self._trim_out if self._trim_out is not None else self._duration) / self._duration) * w)
            if x_out > x_in:
                painter.fillRect(x_in, 8, x_out - x_in, 6, QColor(34, 197, 94, 150))
            pen_trim = QPen(QColor("#22C55E"))
            pen_trim.setWidth(2)
            painter.setPen(pen_trim)
            if self._trim_in is not None:
                painter.drawLine(x_in, 2, x_in, self.height() - 2)
            if self._trim_out is not None:
                painter.drawLine(x_out, 2, x_out, self.height() - 2)

        if self._chapters:
            pen = QPen(QColor("#FDE68A"))
            pen.setWidth(2)
            painter.setPen(pen)
            for ch_time in self._chapters:
                if 0.0 < ch_time < self._duration:
                    x = int(6 + (ch_time / self._duration) * w)
                    painter.drawLine(x, 4, x, self.height() - 4)
        painter.end()
