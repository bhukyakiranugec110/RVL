"""Mica / Acrylic / Frosted Glass window background that works on every Windows 10/11 laptop.

Windows' own backdrop only exists on Windows 11 22H2+, needs a per-pixel-alpha main window (which would
stop libmpv's video child window from showing in frameless PiP), and was hidden behind RVL's solid
background anyway. RVL therefore paints the material itself: the desktop wallpaper, blurred and tinted,
lined up with the window's position on screen. It costs nothing during video (the video covers it).
"""

from __future__ import annotations

import ctypes
import os
import random
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from rvl.ui.tokens import RVL_BLUE, color_palette, contrast, surface

# backdrop -> (blur detail in px across the screen, tint, tint alpha, lift). Higher detail = clearer glass.
# Tints are strong enough to keep white text readable on a pure-white wallpaper. The lift says where the tint lies
# between the window and panel colours of a colour palette (RVL Blue uses the tint as it is).
_MATERIALS: dict[str, tuple[int, str, int, float]] = {
    "mica": (14, "#0D1018", 196, 0.0),
    "acrylic": (40, "#06070B", 166, 0.0),
    "frost": (20, "#232936", 176, 0.5),
    "panel": (16, "#262D3B", 168, 1.0),  # Effects, Preferences and the other big glass windows away from the video
}
SOLID_BG: dict[str, str] = {"mica": "#0D1018", "acrylic": "#06070B", "frost": "#1B202B", "none": "#141620"}


def solid_bg(backdrop: str) -> str:
    """Window colour where the material cannot be painted (style sheets, title bar, solid panels)."""
    return surface(SOLID_BG[backdrop], 0.5 if backdrop == "frost" else 0.0)


def _wallpaper_source() -> tuple[str, float]:
    """Current wallpaper (path, mtime); ("", 0) when the desktop is a plain colour."""
    if sys.platform != "win32":
        return ("", 0.0)
    cands: list[str] = []
    try:
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.user32.SystemParametersInfoW(0x0073, 1024, buf, 0):  # SPI_GETDESKWALLPAPER
            cands.append(buf.value)
    except Exception:
        pass
    if cands and cands[0]:
        # Windows keeps its own copy of the picture even when the original was moved or deleted.
        cands.append(str(Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Themes/TranscodedWallpaper"))
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return (c, os.path.getmtime(c))
        except OSError:
            continue
    return ("", 0.0)


def _desktop_color() -> QColor:
    try:
        bgr = int(ctypes.windll.user32.GetSysColor(1))  # COLOR_BACKGROUND, 0x00BBGGRR
        return QColor(bgr & 0xFF, (bgr >> 8) & 0xFF, (bgr >> 16) & 0xFF)
    except Exception:
        return QColor("#1E293B")


def _load_small(path: str) -> QImage:
    if path:
        rd = QImageReader(path)
        rd.setDecideFormatFromContent(True)
        rd.setAutoTransform(True)
        sz = rd.size()
        if sz.isValid() and sz.width() > 480:
            rd.setScaledSize(QSize(480, max(1, round(480 * sz.height() / sz.width()))))
        img = rd.read()
        if not img.isNull():
            return img.convertToFormat(QImage.Format.Format_RGB32)
    img = QImage(16, 9, QImage.Format.Format_RGB32)
    img.fill(_desktop_color())
    return img


def _readable_alpha(img: QImage, tint: QColor, alpha: int) -> int:
    """A stronger tint where a bright wallpaper would leave a palette's highlight or small text hard to see."""
    small = img.scaled(16, 9, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    bright = max((small.pixelColor(x, y) for x in range(16) for y in range(9)), key=lambda c: contrast(c.name(), "#000000"))
    pal = color_palette()
    need = [(c, min(want, 0.93 * contrast(c, tint.name()))) for c, want in ((pal.accent, 3.9), (pal.small, 5.4))]
    while alpha < 250:
        t = alpha / 255.0
        mixed = QColor(*(round(a * t + b * (1 - t)) for a, b in zip(tint.getRgb()[:3], bright.getRgb()[:3])))
        if all(contrast(c, mixed.name()) >= want for c, want in need):
            break
        alpha += 4
    return alpha


def render_material(wallpaper: QImage, width: int, height: int, backdrop: str) -> QImage:
    """Blur and tint ``wallpaper`` (cropped to fill ``width`` x ``height``) at a quarter of that size."""
    detail, tint, alpha, lift = _MATERIALS[backdrop]
    smooth, expand = Qt.TransformationMode.SmoothTransformation, Qt.AspectRatioMode.KeepAspectRatioByExpanding
    out_w, out_h = max(16, width // 4), max(9, height // 4)
    fill = wallpaper.scaled(out_w, out_h, expand, smooth)
    fill = fill.copy((fill.width() - out_w) // 2, (fill.height() - out_h) // 2, out_w, out_h)
    w, h = detail, max(4, round(detail * out_h / out_w))
    img = fill.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
    while w < out_w:  # repeated 2x steps give a soft blur without the blocky look of one big stretch
        w, h = min(out_w, w * 2), min(out_h, h * 2)
        if w == out_w:
            h = out_h
        img = img.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
    img = img.convertToFormat(QImage.Format.Format_RGB32)
    p = QPainter(img)
    col = QColor(surface(tint, lift))
    col.setAlpha(alpha if color_palette().id == RVL_BLUE else _readable_alpha(img, col, alpha))
    p.fillRect(img.rect(), col)
    p.end()
    return img


def _make_grain(size: int = 128) -> QPixmap:
    """Fine white speckle that gives frosted glass its texture."""
    alpha = bytes(b % 13 for b in random.Random(7).randbytes(size * size))
    data = b"".join(bytes((a, a, a, a)) for a in alpha)  # premultiplied white
    return QPixmap.fromImage(QImage(data, size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied).copy())


class WindowMaterial:
    """Shared material state: which backdrop is on, and one blurred picture per screen size."""

    def __init__(self) -> None:
        self.backdrop = "none"
        self._source: tuple[str, float] | None = None
        self._small: QImage | None = None
        self._cache: dict[tuple[int, int, str], tuple[QPixmap, QImage]] = {}
        self._cached_palette = ""
        self._grain: QPixmap | None = None

    @property
    def active(self) -> bool:
        return self.backdrop in _MATERIALS

    def grain(self) -> QPixmap:
        if self._grain is None:
            self._grain = _make_grain()
        return self._grain

    def configure(self, backdrop: str, see_through: bool) -> bool:
        """Select mica / acrylic / frost / none; ``see_through`` False forces solid. Returns True if it changed."""
        want = backdrop if (see_through and backdrop in _MATERIALS) else "none"
        changed = want != self.backdrop
        self.backdrop = want
        return changed

    def refresh_wallpaper(self) -> bool:
        """Re-read the wallpaper if the user changed it. Returns True if the picture must be repainted."""
        src = _wallpaper_source()
        if src == self._source:
            return False
        self._source, self._small = src, None
        self._cache.clear()
        return True

    def _picture(self, width: int, height: int, material: str = "") -> tuple[QPixmap, QImage]:
        material = material or self.backdrop
        if self._cached_palette != color_palette().id:
            self._cached_palette = color_palette().id
            self._cache.clear()
        key = (width, height, material)
        pic = self._cache.get(key)
        if pic is None:
            if self._source is None:
                self._source = _wallpaper_source()
            if self._small is None:
                self._small = _load_small(self._source[0])
            img = render_material(self._small, width, height, material)
            pic = self._cache[key] = (QPixmap.fromImage(img), img)
        return pic

    def paint(self, p: QPainter, widget: QWidget, material: str = "") -> bool:
        """Fill ``widget`` with the part of the material that lies behind it. False if solid is wanted."""
        material = material or self.backdrop
        if material not in _MATERIALS:
            return False
        scr = widget.screen() or QGuiApplication.primaryScreen()
        if scr is None:
            return False
        g = scr.geometry()
        pm = self._picture(g.width(), g.height(), material)[0]
        o = widget.mapToGlobal(widget.rect().topLeft())
        kx, ky = pm.width() / g.width(), pm.height() / g.height()
        # Keep the sampled area on the screen so a half off-screen window never shows an unpainted edge.
        sw, sh = min(pm.width(), widget.width() * kx), min(pm.height(), widget.height() * ky)
        sx = max(0.0, min(pm.width() - sw, (o.x() - g.x()) * kx))
        sy = max(0.0, min(pm.height() - sh, (o.y() - g.y()) * ky))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawPixmap(QRectF(widget.rect()), pm, QRectF(sx, sy, sw, sh))
        if material == "frost":
            p.drawTiledPixmap(widget.rect(), self.grain())
        return True

    def caption_color(self, widget: QWidget, fallback: str) -> QColor:
        """Title-bar colour that continues the material at the window's top edge."""
        scr = widget.screen() or QGuiApplication.primaryScreen()
        if not self.active or scr is None:
            return QColor(fallback)
        g = scr.geometry()
        img = self._picture(g.width(), g.height())[1]
        o = widget.mapToGlobal(widget.rect().topLeft())
        y = max(0, min(img.height() - 1, int((o.y() - g.y()) * img.height() / g.height())))
        cols = [
            img.pixelColor(
                max(0, min(img.width() - 1, int((o.x() - g.x() + widget.width() * f) * img.width() / g.width()))), y
            )
            for f in (0.1, 0.3, 0.5, 0.7, 0.9)
        ]
        return QColor(*(sum(c) // len(cols) for c in zip(*((c.red(), c.green(), c.blue()) for c in cols))))


_material = WindowMaterial()


def window_material() -> WindowMaterial:
    return _material


class MaterialRoot(QWidget):
    """Central widget: paints the window material, or the solid theme colour when there is none."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MainRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.solid = QColor(solid_bg("none"))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not _material.paint(p, self):
            p.fillRect(self.rect(), self.solid)
        p.end()
