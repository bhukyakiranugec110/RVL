"""Unified rounded line-icon renderer (1.8px stroke, Lucide / SF Symbols geometry, zero emojis)."""

from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
import math
import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF


_RGBA_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)", re.IGNORECASE)
_SUN_RAYS: tuple[tuple[QPointF, QPointF], ...] = tuple(
    (
        QPointF(12.0 + 6.4 * math.cos(math.radians(a)), 12.0 + 6.4 * math.sin(math.radians(a))),
        QPointF(12.0 + 9.2 * math.cos(math.radians(a)), 12.0 + 9.2 * math.sin(math.radians(a))),
    )
    for a in range(0, 360, 45)
)


@lru_cache(maxsize=256)
def _parse_ui_color_cached(raw: str, fallback: str) -> tuple[int, int, int, int]:
    m = _RGBA_RE.match(raw)
    if m:
        r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        a_raw = float(m.group(4)) if m.group(4) is not None else 255.0
        a = int(round(a_raw * 255.0)) if a_raw <= 1.0 else int(round(a_raw))
        return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), max(0, min(255, a)))
    c = QColor(raw)
    if not c.isValid():
        c = QColor(fallback)
    return (c.red(), c.green(), c.blue(), c.alpha())


def parse_ui_color(color: str, fallback: str = "#FFFFFF") -> QColor:
    """Parse hex (#RRGGBB / #AARRGGBB) OR CSS rgba(r,g,b,a) safely into QColor (cached)."""
    r, g, b, a = _parse_ui_color_cached((color or "").strip(), fallback)
    return QColor(r, g, b, a)


_ICON_CACHE: OrderedDict[tuple[str, int, str, float], QIcon] = OrderedDict()


def draw_line_icon(
    p: QPainter,
    name: str,
    rect: QRectF,
    color: str = "#FFFFFF",
    *,
    stroke: float = 1.8,
) -> None:
    """Paint crisp rounded line icon centered inside *rect* using 24x24 normalized grid."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    side = min(rect.width(), rect.height())
    ox = rect.x() + (rect.width() - side) * 0.5
    oy = rect.y() + (rect.height() - side) * 0.5
    p.translate(ox, oy)
    scale = side / 24.0
    p.scale(scale, scale)

    c = parse_ui_color(color)
    pen = QPen(c, stroke)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name in ("now_playing", "play_circle"):
        p.drawEllipse(QPointF(12, 12), 9.0, 9.0)
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(10.0, 8.2), QPointF(16.2, 12.0), QPointF(10.0, 15.8)]))
    elif name == "home":
        p.drawPolyline(QPolygonF([QPointF(3.8, 11.6), QPointF(12.0, 4.4), QPointF(20.2, 11.6)]))
        p.drawPolyline(QPolygonF([QPointF(6.2, 10.0), QPointF(6.2, 19.4), QPointF(17.8, 19.4), QPointF(17.8, 10.0)]))
    elif name == "minimize":
        p.drawLine(QPointF(5.5, 12.0), QPointF(18.5, 12.0))
    elif name == "songs":
        p.drawEllipse(QPointF(6.5, 17.5), 2.5, 2.5)
        p.drawEllipse(QPointF(17.5, 15.5), 2.5, 2.5)
        p.drawLine(QPointF(9.0, 17.5), QPointF(9.0, 5.5))
        p.drawLine(QPointF(20.0, 15.5), QPointF(20.0, 4.0))
        p.drawLine(QPointF(9.0, 5.5), QPointF(20.0, 4.0))
        p.drawLine(QPointF(9.0, 9.5), QPointF(20.0, 8.0))
    elif name == "albums":
        p.drawEllipse(QPointF(12, 12), 9.0, 9.0)
        p.drawEllipse(QPointF(12, 12), 2.8, 2.8)
    elif name == "artists":
        p.drawEllipse(QPointF(12, 7.8), 3.6, 3.6)
        path = QPainterPath()
        path.moveTo(5.0, 20.0)
        path.cubicTo(5.0, 15.5, 8.2, 14.0, 12.0, 14.0)
        path.cubicTo(15.8, 14.0, 19.0, 15.5, 19.0, 20.0)
        p.drawPath(path)
    elif name in ("heart", "heart_filled"):
        path = QPainterPath()
        path.moveTo(12.0, 19.6)
        path.cubicTo(6.2, 15.6, 3.2, 12.2, 3.2, 8.4)
        path.cubicTo(3.2, 5.6, 5.4, 3.6, 8.1, 3.6)
        path.cubicTo(9.8, 3.6, 11.2, 4.5, 12.0, 5.8)
        path.cubicTo(12.8, 4.5, 14.2, 3.6, 15.9, 3.6)
        path.cubicTo(18.6, 3.6, 20.8, 5.6, 20.8, 8.4)
        path.cubicTo(20.8, 12.2, 17.8, 15.6, 12.0, 19.6)
        if name == "heart_filled":
            p.setBrush(c)
        p.drawPath(path)
    elif name == "lyrics":
        p.drawLine(QPointF(4.5, 7.0), QPointF(19.5, 7.0))
        p.drawLine(QPointF(4.5, 12.0), QPointF(16.5, 12.0))
        p.drawLine(QPointF(4.5, 17.0), QPointF(12.5, 17.0))
    elif name == "sliders":
        for x, ky in ((6.0, 9.0), (12.0, 14.5), (18.0, 8.0)):
            p.drawLine(QPointF(x, 4.0), QPointF(x, 20.0))
            p.setBrush(c)
            p.drawEllipse(QPointF(x, ky), 2.1, 2.1)
            p.setBrush(Qt.BrushStyle.NoBrush)
    elif name == "video":
        p.drawRoundedRect(QRectF(3.2, 5.2, 17.6, 13.6), 3.2, 3.2)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(10.0, 9.0), QPointF(15.5, 12.0), QPointF(10.0, 15.0)]))
    elif name == "search":
        p.drawEllipse(QPointF(10.8, 10.8), 6.2, 6.2)
        p.drawLine(QPointF(15.4, 15.4), QPointF(20.2, 20.2))
    elif name == "headphones":
        arc = QPainterPath()
        arc.moveTo(4.0, 14.5)
        arc.lineTo(4.0, 11.5)
        arc.cubicTo(4.0, 6.8, 7.6, 4.0, 12.0, 4.0)
        arc.cubicTo(16.4, 4.0, 20.0, 6.8, 20.0, 11.5)
        arc.lineTo(20.0, 14.5)
        p.drawPath(arc)
        p.drawRoundedRect(QRectF(3.2, 13.0, 3.8, 6.5), 1.6, 1.6)
        p.drawRoundedRect(QRectF(17.0, 13.0, 3.8, 6.5), 1.6, 1.6)
    elif name == "speaker":
        p.drawPolygon(QPolygonF([QPointF(4.0, 9.5), QPointF(8.0, 9.5), QPointF(13.0, 5.2), QPointF(13.0, 18.8), QPointF(8.0, 14.5), QPointF(4.0, 14.5)]))
        p.drawArc(QRectF(13.5, 8.2, 4.5, 7.6), -55 * 16, 110 * 16)
    elif name == "moon":
        path = QPainterPath()
        path.moveTo(18.5, 14.8)
        path.cubicTo(14.5, 15.6, 10.2, 12.8, 10.2, 8.4)
        path.cubicTo(10.2, 6.6, 10.9, 5.0, 12.0, 3.8)
        path.cubicTo(7.4, 4.4, 4.2, 8.2, 4.2, 12.6)
        path.cubicTo(4.2, 17.5, 8.2, 20.8, 13.2, 20.6)
        path.cubicTo(16.6, 20.5, 19.3, 18.1, 20.2, 15.0)
        p.drawPath(path)
    elif name == "mini_player":
        p.drawRoundedRect(QRectF(3.0, 4.5, 18.0, 15.0), 3.0, 3.0)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(11.5, 11.5, 6.8, 5.0), 1.4, 1.4)
    elif name == "shuffle":
        p.drawLine(QPointF(4.0, 7.0), QPointF(9.0, 7.0))
        p.drawLine(QPointF(9.0, 7.0), QPointF(15.0, 17.0))
        p.drawLine(QPointF(15.0, 17.0), QPointF(20.0, 17.0))
        p.drawLine(QPointF(4.0, 17.0), QPointF(9.0, 17.0))
        p.drawLine(QPointF(9.0, 17.0), QPointF(15.0, 7.0))
        p.drawLine(QPointF(15.0, 7.0), QPointF(20.0, 7.0))
        p.drawPolyline(QPolygonF([QPointF(17.5, 4.8), QPointF(20.0, 7.0), QPointF(17.5, 9.2)]))
        p.drawPolyline(QPolygonF([QPointF(17.5, 14.8), QPointF(20.0, 17.0), QPointF(17.5, 19.2)]))
    elif name == "prev":
        p.setBrush(c)
        p.drawRoundedRect(QRectF(4.2, 6.2, 2.1, 11.6), 0.9, 0.9)
        p.drawPolygon(QPolygonF([QPointF(18.8, 6.0), QPointF(9.2, 12.0), QPointF(18.8, 18.0)]))
    elif name in ("rewind", "forward"):
        p.setBrush(c)
        for x in (2.6, 11.6) if name == "rewind" else (3.4, 12.4):
            tip, back = (x, x + 9.0) if name == "rewind" else (x + 9.0, x)
            p.drawPolygon(QPolygonF([QPointF(back, 6.0), QPointF(tip, 12.0), QPointF(back, 18.0)]))
    elif name == "next":
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(5.2, 6.0), QPointF(14.8, 12.0), QPointF(5.2, 18.0)]))
        p.drawRoundedRect(QRectF(17.7, 6.2, 2.1, 11.6), 0.9, 0.9)
    elif name == "play":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(7.2, 5.2), QPointF(18.6, 12.0), QPointF(7.2, 18.8)]))
    elif name == "pause":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(6.8, 5.5, 3.6, 13.0), 1.4, 1.4)
        p.drawRoundedRect(QRectF(13.6, 5.5, 3.6, 13.0), 1.4, 1.4)
    elif name in ("repeat", "repeat_one"):
        p.drawPolyline(QPolygonF([QPointF(16.5, 4.2), QPointF(19.5, 7.0), QPointF(16.5, 9.8)]))
        p.drawPath(QPainterPath(QPointF(4.5, 11.5)))
        top_p = QPainterPath()
        top_p.moveTo(4.5, 11.5)
        top_p.lineTo(4.5, 9.2)
        top_p.cubicTo(4.5, 7.5, 5.8, 7.0, 7.5, 7.0)
        top_p.lineTo(19.0, 7.0)
        p.drawPath(top_p)
        bot_p = QPainterPath()
        bot_p.moveTo(19.5, 12.5)
        bot_p.lineTo(19.5, 14.8)
        bot_p.cubicTo(19.5, 16.5, 18.2, 17.0, 16.5, 17.0)
        bot_p.lineTo(5.0, 17.0)
        p.drawPath(bot_p)
        p.drawPolyline(QPolygonF([QPointF(7.5, 14.2), QPointF(4.5, 17.0), QPointF(7.5, 19.8)]))
        if name == "repeat_one":
            p.drawLine(QPointF(12.2, 9.8), QPointF(12.2, 14.2))
            p.drawLine(QPointF(10.8, 10.7), QPointF(12.2, 9.8))
    elif name == "volume":
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(3.5, 9.4), QPointF(7.4, 9.4), QPointF(12.2, 5.2), QPointF(12.2, 18.8), QPointF(7.4, 14.6), QPointF(3.5, 14.6)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(12.5, 8.2, 4.8, 7.6), -55 * 16, 110 * 16)
        p.drawArc(QRectF(13.2, 5.4, 7.4, 13.2), -55 * 16, 110 * 16)
    elif name == "mute":
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(3.5, 9.4), QPointF(7.4, 9.4), QPointF(12.2, 5.2), QPointF(12.2, 18.8), QPointF(7.4, 14.6), QPointF(3.5, 14.6)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#FB7185"), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(15.2, 8.6), QPointF(20.4, 15.4))
        p.drawLine(QPointF(20.4, 8.6), QPointF(15.2, 15.4))
    elif name in ("expand", "fullscreen"):
        p.drawPolyline(QPolygonF([QPointF(14.5, 4.5), QPointF(19.5, 4.5), QPointF(19.5, 9.5)]))
        p.drawLine(QPointF(19.2, 4.8), QPointF(13.8, 10.2))
        p.drawPolyline(QPolygonF([QPointF(9.5, 19.5), QPointF(4.5, 19.5), QPointF(4.5, 14.5)]))
        p.drawLine(QPointF(4.8, 19.2), QPointF(10.2, 13.8))
    elif name in ("collapse", "exit_fullscreen"):
        p.drawPolyline(QPolygonF([QPointF(14.0, 4.5), QPointF(14.0, 10.0), QPointF(19.5, 10.0)]))
        p.drawLine(QPointF(19.2, 4.8), QPointF(14.2, 9.8))
        p.drawPolyline(QPolygonF([QPointF(4.5, 14.0), QPointF(10.0, 14.0), QPointF(10.0, 19.5)]))
        p.drawLine(QPointF(4.8, 19.2), QPointF(9.8, 14.2))
    elif name == "close":
        p.drawLine(QPointF(6.0, 6.0), QPointF(18.0, 18.0))
        p.drawLine(QPointF(18.0, 6.0), QPointF(6.0, 18.0))
    elif name in ("pin", "pin_filled"):
        p.drawLine(QPointF(12.0, 15.0), QPointF(12.0, 20.5))
        poly = QPolygonF([QPointF(7.5, 5.0), QPointF(16.5, 5.0), QPointF(15.2, 10.5), QPointF(18.0, 14.5), QPointF(6.0, 14.5), QPointF(8.8, 10.5)])
        if name == "pin_filled":
            p.setBrush(c)
        p.drawPolygon(poly)
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.5, 7.0)
        path.cubicTo(3.5, 5.6, 4.5, 5.0, 5.8, 5.0)
        path.lineTo(9.6, 5.0)
        path.lineTo(11.6, 7.2)
        path.lineTo(18.5, 7.2)
        path.cubicTo(19.8, 7.2, 20.5, 8.0, 20.5, 9.2)
        path.lineTo(20.5, 17.5)
        path.cubicTo(20.5, 18.8, 19.6, 19.5, 18.2, 19.5)
        path.lineTo(5.8, 19.5)
        path.cubicTo(4.4, 19.5, 3.5, 18.8, 3.5, 17.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "up":
        p.drawLine(QPointF(12.0, 19.0), QPointF(12.0, 5.5))
        p.drawPolyline(QPolygonF([QPointF(6.5, 10.5), QPointF(12.0, 5.2), QPointF(17.5, 10.5)]))
    elif name == "down":
        p.drawLine(QPointF(12.0, 5.0), QPointF(12.0, 18.5))
        p.drawPolyline(QPolygonF([QPointF(6.5, 13.5), QPointF(12.0, 18.8), QPointF(17.5, 13.5)]))
    elif name == "stop":
        p.setBrush(c)
        p.drawRoundedRect(QRectF(6.2, 6.2, 11.6, 11.6), 2.2, 2.2)
    elif name == "pip":
        p.drawRoundedRect(QRectF(3.2, 4.8, 17.6, 14.4), 2.8, 2.8)
        p.drawRoundedRect(QRectF(12.2, 11.2, 6.2, 5.2), 1.4, 1.4)
    elif name == "menu":
        p.drawLine(QPointF(4.5, 7.0), QPointF(19.5, 7.0))
        p.drawLine(QPointF(4.5, 12.0), QPointF(19.5, 12.0))
        p.drawLine(QPointF(4.5, 17.0), QPointF(19.5, 17.0))
    elif name == "sun":
        p.drawEllipse(QRectF(8.0, 8.0, 8.0, 8.0))
        for p0, p1 in _SUN_RAYS:
            p.drawLine(p0, p1)
    elif name == "more":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        for cx in (6.0, 12.0, 18.0):
            p.drawEllipse(QRectF(cx - 1.6, 10.4, 3.2, 3.2))
    elif name == "back":
        p.drawPolyline(QPolygonF([QPointF(14.5, 5.5), QPointF(8.0, 12.0), QPointF(14.5, 18.5)]))
    elif name == "chevron_right":
        p.drawPolyline(QPolygonF([QPointF(9.5, 6.0), QPointF(15.5, 12.0), QPointF(9.5, 18.0)]))
    elif name == "check":
        p.drawPolyline(QPolygonF([QPointF(5.5, 12.5), QPointF(10.0, 17.0), QPointF(18.5, 7.5)]))
    elif name == "subtitles":
        p.drawRoundedRect(QRectF(3.2, 5.2, 17.6, 13.6), 2.8, 2.8)
        p.drawLine(QPointF(6.5, 11.8), QPointF(12.5, 11.8))
        p.drawLine(QPointF(14.8, 11.8), QPointF(17.5, 11.8))
        p.drawLine(QPointF(6.5, 15.2), QPointF(10.5, 15.2))
        p.drawLine(QPointF(12.8, 15.2), QPointF(17.5, 15.2))
    elif name.startswith("seek_back_"):
        p.drawArc(QRectF(5.0, 5.0, 14.0, 14.0), -110 * 16, -290 * 16)
        p.drawPolyline(QPolygonF([QPointF(7.2, 4.0), QPointF(4.8, 7.8), QPointF(8.8, 8.8)]))
        p.setFont(p.font())
        f = p.font()
        f.setPixelSize(7)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(6.0, 7.5, 12.0, 10.0), Qt.AlignmentFlag.AlignCenter, name.rsplit("_", 1)[1])
    elif name.startswith("seek_fwd_"):
        p.drawArc(QRectF(5.0, 5.0, 14.0, 14.0), -70 * 16, 290 * 16)
        p.drawPolyline(QPolygonF([QPointF(16.8, 4.0), QPointF(19.2, 7.8), QPointF(15.2, 8.8)]))
        f = p.font()
        f.setPixelSize(7)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(6.0, 7.5, 12.0, 10.0), Qt.AlignmentFlag.AlignCenter, name.rsplit("_", 1)[1])
    elif name == "gauge":
        p.drawArc(QRectF(4.0, 6.0, 16.0, 16.0), 0 * 16, 180 * 16)
        p.drawLine(QPointF(12.0, 14.0), QPointF(16.2, 9.6))
        p.setBrush(c)
        p.drawEllipse(QRectF(10.6, 12.6, 2.8, 2.8))
    elif name == "clock":
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawLine(QPointF(12.0, 7.6), QPointF(12.0, 12.2))
        p.drawLine(QPointF(12.0, 12.2), QPointF(15.6, 14.2))
    elif name == "sparkles":
        p.drawLine(QPointF(12.0, 3.8), QPointF(12.0, 20.2))
        p.drawLine(QPointF(3.8, 12.0), QPointF(20.2, 12.0))
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))
    elif name == "info":
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawLine(QPointF(12.0, 10.8), QPointF(12.0, 16.2))
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(11.1, 7.2, 1.8, 1.8))

    p.restore()


def line_icon(name: str, size: int = 18, color: str = "#FFFFFF", stroke: float = 1.8) -> QIcon:
    """Return cached QIcon drawn with crisp vector line art (no OS emojis)."""
    key = (name, int(size), str(color), float(stroke))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        _ICON_CACHE.move_to_end(key)
        return cached
    pm = QPixmap(int(size), int(size))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw_line_icon(p, name, QRectF(0.0, 0.0, float(size), float(size)), color, stroke=stroke)
    p.end()
    ic = QIcon(pm)
    _ICON_CACHE[key] = ic
    while len(_ICON_CACHE) > 256:
        _ICON_CACHE.popitem(last=False)
    return ic
