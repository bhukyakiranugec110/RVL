"""The colour palettes as small glass marbles: for the Defaults window and for menus."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QRadioButton, QWidget

from rvl.ui.tokens import COLOR_PALETTES, ColorPalette, accent_hex, color_palette, palette_by_id, ui_font

ICON_PREFIX = "palette:"  # menu rows named "palette:<id>" are drawn with a marble instead of a line icon


def _spot(p: QPainter, area: QRectF, x: float, y: float, size: float, color: str | QColor, alpha: int) -> None:
    """A soft round patch of colour inside ``area`` (all measures as parts of its width)."""
    d = area.width()
    grad = QRadialGradient(QPointF(area.x() + x * d, area.y() + y * d), size * d)
    for stop, part in ((0.0, 1.0), (0.45, 0.82), (1.0, 0.0)):
        c = QColor(color)
        c.setAlpha(round(alpha * part))
        grad.setColorAt(stop, c)
    p.fillRect(area, grad)


def paint_marble(p: QPainter, center: QPointF, diameter: float, pal: ColorPalette, *, selected: bool = False) -> None:
    """One marble mixed from the palette's own colours; a clear ring with a gap marks the one in use."""
    r = diameter / 2.0
    area = QRectF(center.x() - r, center.y() - r, diameter, diameter)
    ball = QPainterPath()
    ball.addEllipse(area)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.fillPath(ball, QColor(pal.base))
    p.save()
    p.setClipPath(ball)
    _spot(p, area, 0.50, 0.50, 0.70, pal.panel, 255)
    _spot(p, area, 0.26, 0.72, 0.62, pal.accent, 255)
    _spot(p, area, 0.80, 0.34, 0.46, pal.second, 255)
    edge = QRadialGradient(center, r)
    edge.setColorAt(0.62, QColor(0, 0, 0, 0))
    edge.setColorAt(1.0, QColor(0, 0, 0, 120))
    p.fillRect(area, edge)
    _spot(p, area, 0.34, 0.24, 0.26, "#FFFFFF", 190)  # light falling on the glass
    p.restore()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 110), 1.0))
    p.drawEllipse(area.adjusted(0.5, 0.5, -0.5, -0.5))
    if selected:
        gap = max(2.0, diameter * 0.11)
        p.setPen(QPen(QColor("#FFFFFF"), 2.0))
        p.drawEllipse(area.adjusted(-gap - 1, -gap - 1, gap + 1, gap + 1))
    p.restore()


def palette_icon(pal: ColorPalette, size: int = 22) -> QIcon:
    """The marble as a menu icon; ticked menu lines get the ring."""
    icon = QIcon()
    for state, on in ((QIcon.State.Off, False), (QIcon.State.On, True)):
        for scale in (1, 2, 3):
            pm = QPixmap(size * scale, size * scale)
            pm.setDevicePixelRatio(scale)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            paint_marble(p, QPointF(size / 2.0, size / 2.0), size - 8.0, pal, selected=on)
            p.end()
            icon.addPixmap(pm, QIcon.Mode.Normal, state)
            icon.addPixmap(pm, QIcon.Mode.Active, state)
    return icon


class _PaletteDot(QRadioButton):
    """A marble with its name below. A real radio button, so arrow keys, Space and screen readers work."""

    def __init__(self, pal: ColorPalette, parent: QWidget) -> None:
        super().__init__(pal.name, parent)
        self._pal = pal
        self.setAccessibleName(pal.name)
        self.setAccessibleDescription("Color palette")
        self.setToolTip(pal.name)
        self.setFont(ui_font(11, QFont.Weight.Medium))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def sizeHint(self) -> QSize:
        return QSize(66, 62)

    minimumSizeHint = sizeHint

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center = QPointF(self.width() / 2.0, 22.0)
        paint_marble(p, center, 30.0 if self.underMouse() else 28.0, self._pal, selected=self.isChecked())
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(accent_hex()), 1.6, Qt.PenStyle.DotLine))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10.0, 10.0)
        c = QColor(color_palette().text)
        c.setAlpha(255 if self.isChecked() else 205)
        p.setPen(c)
        p.setFont(self.font())
        p.drawText(QRectF(0, 43, self.width(), 18), Qt.AlignmentFlag.AlignCenter, self._pal.name)
        p.end()


class PaletteDots(QWidget):
    """One line with every palette."""

    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.dots: dict[str, _PaletteDot] = {}
        for pal in COLOR_PALETTES:
            dot = _PaletteDot(pal, self)
            dot.toggled.connect(lambda on, pid=pal.id: self._choose(pid) if on else None)
            self.dots[pal.id] = dot
            lay.addWidget(dot)

    def _choose(self, palette_id: str) -> None:
        self.repaint()  # the ring moves at once; the whole look follows in the same click
        self.chosen.emit(palette_id)

    def set_current(self, palette_id: str) -> None:
        dot = self.dots[palette_by_id(palette_id).id]
        if not dot.isChecked():
            for d in self.dots.values():
                d.blockSignals(True)
            dot.setChecked(True)
            for d in self.dots.values():
                d.blockSignals(False)
        self.update()
