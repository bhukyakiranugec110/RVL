"""Frosted Glass over live video, and the frosted body of RVL's big windows (Effects, Preferences, Defaults).

Windows paints black when it is asked to blur a video surface, so RVL blurs the picture itself: this finds the
glass panels lying over the video and hands their outlines to ``rvl_frost.glsl``, which runs on the GPU.
"""

from __future__ import annotations

import ctypes
import weakref
from ctypes import wintypes
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from rvl.engine.win32_shell import glass_panel_rects, window_corner_radius
from rvl.ui.material import window_material
from rvl.ui.tokens import VideoStyleTokens, glass_alpha, surface

if TYPE_CHECKING:
    from rvl.ui.main_window import MainWindow

FROST_EVENTS = frozenset(
    {QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange}
)


_FROSTED = "rvlFrosted"  # marks a window that is frosted glass with every backdrop, not only "Frosted Glass"
_TINT = "#262D3C"
_TINT_ALPHA = 190  # how solid the big windows are over a video: text stays easy to read, the picture only glows through
_players: "weakref.WeakSet[FrostGlass]" = weakref.WeakSet()
_marked: "weakref.WeakSet[QWidget]" = weakref.WeakSet()


def _tint(alpha: int = 255, *, dim: float = 1.0, over_video: bool = False) -> QColor:
    c = QColor(surface(_TINT, over_video=over_video))
    return QColor(round(c.red() * dim), round(c.green() * dim), round(c.blue() * dim), alpha)


def mark_frosted(window: QWidget) -> None:
    window.setProperty(_FROSTED, True)
    _marked.add(window)


def _open_frosted_windows() -> list[QWidget]:
    # Never ask Qt for its list of windows here: this also runs while one of them is being destroyed.
    return [w for w in list(_marked) if isValid(w) and w.isVisible() and not w.isMinimized()]


def _video_behind(widget: QWidget) -> QRect:
    """The part of ``widget`` (its own coordinates) lying over a picture that RVL blurs; empty if there is none."""
    me = QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
    for fg in list(_players):
        if not (isValid(fg) and isValid(fg._win)) or fg._win._is_closing:
            continue  # another RVL window that was closed: asking it anything would fail in the middle of painting
        part = fg.video_rect().intersected(me)
        if part.width() * part.height() >= 0.5 * me.width() * me.height():
            return part.translated(-me.topLeft())
    return QRect()


def paint_frosted_window(p: QPainter, widget: QWidget, tokens: VideoStyleTokens, radius: float) -> None:
    """Body of a big frosted window: the blurred video or wallpaper, a strong milky tint, fine grain and a lit rim."""
    live = _video_behind(widget.window())
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    if not tokens.effective_transparency:
        p.fillPath(path, QColor(surface("#161820")))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        p.drawPath(path)
        return
    p.save()
    p.setClipPath(path)
    if widget.window() is not widget and not live.isEmpty():
        live.translate(-widget.mapTo(widget.window(), QPoint(0, 0)))
    if live.isEmpty():
        mat = window_material()
        mat.paint(p, widget, "panel")
        extra = max(0, glass_alpha(120) - 120)
        if extra:
            p.fillRect(rect, _tint(extra))
    else:
        tint = _tint(max(150, glass_alpha(_TINT_ALPHA)), over_video=True)  # clear enough to glow, never hard to read
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(widget.rect(), _tint(dim=0.86, over_video=True))
        p.fillRect(live, tint)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    sheen.setColorAt(0.0, QColor(255, 255, 255, 20))
    sheen.setColorAt(0.28, QColor(255, 255, 255, 6))
    sheen.setColorAt(1.0, QColor(0, 0, 0, 26))
    p.fillRect(rect, sheen)
    p.drawTiledPixmap(widget.rect(), window_material().grain())
    p.restore()
    rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
    rim.setColorAt(0.0, QColor(255, 255, 255, 64))
    rim.setColorAt(0.45, QColor(255, 255, 255, 22))
    rim.setColorAt(1.0, QColor(255, 255, 255, 34))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(rim, 1.0))
    p.drawPath(path)


def _client_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


class FrostGlass(QObject):
    """Keeps the blurred areas lined up with the glass panels above the video."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._win = window
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(8)
        self._soon.timeout.connect(self.sync)
        # The video settles on its new size a moment after the window does.
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(160)
        self._settle.timeout.connect(self.sync)
        self._was_video: bool | None = None
        _players.add(self)

    def _over_video(self) -> bool:
        w = self._win
        return bool(
            not w._is_closing
            and w._current_video_tokens().effective_transparency
            and w.media_stack.currentWidget() is w.video_surface
        )

    def video_rect(self) -> QRect:
        """Screen area (logical px) of the picture that frosted windows may show through; empty without a video."""
        w = self._win
        if not w.isVisible() or w.isMinimized() or not self._over_video() or w.config.video.profile == "bit_perfect":
            return QRect()  # Bit-Perfect runs no effects at all, so nothing would blur the picture
        s = w.video_surface
        return QRect(s.mapToGlobal(QPoint(0, 0)), s.size())

    def active(self) -> bool:
        return self._over_video() and (
            self._win.config.interface.win11_backdrop == "frost" or bool(_open_frosted_windows())
        )

    def schedule(self) -> None:
        if self._win.config.interface.win11_backdrop != "frost" and not self._win.mpv.frost_on and not _open_frosted_windows():
            return
        if not self._soon.isActive():
            self._soon.start()
        self._settle.start()

    def sync(self) -> None:
        w = self._win
        if w._is_closing:
            return
        on = self.active()
        w.mpv.set_frost(on, self._panels() if on else [])
        video = self._over_video()
        if video != self._was_video:
            self._was_video = video
            for win in _open_frosted_windows():
                win.update()

    def _panels(self) -> list[tuple[float, float, float, float, float]]:
        surface = self._win.video_surface
        vx, vy, vw, vh = _client_rect(int(surface.winId()))
        od = self._win.mpv.get_prop("osd-dimensions", None) or {}
        vx, vy = vx + int(od.get("ml") or 0), vy + int(od.get("mt") or 0)  # picture origin inside the black bars
        out: list[tuple[float, float, float, float, float]] = []
        every = self._win.config.interface.win11_backdrop == "frost"
        for tw in QApplication.topLevelWidgets():
            if tw is self._win or not tw.isVisible() or tw.isMinimized() or not tw.internalWinId():
                continue
            hwnd = int(tw.internalWinId())
            x, y, pw, ph = _client_rect(hwnd)
            if tw.property(_FROSTED):
                rects = [(0, 0, pw, ph, window_corner_radius(hwnd))]
            elif every:
                rects = glass_panel_rects(hwnd, pw, ph)
            else:
                continue
            for rx, ry, rw, rh, rad in rects:
                px, py = x + rx - vx, y + ry - vy
                if px < vw and py < vh and px + rw > 0 and py + rh > 0:
                    out.append((px, py, rw, rh, rad))
        return out[:8]
