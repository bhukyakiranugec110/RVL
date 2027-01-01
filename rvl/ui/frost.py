"""Frosted Glass over live video.

Windows paints black when it is asked to blur a video surface, so RVL blurs the picture itself: this finds the
glass panels lying over the video and hands their outlines to ``rvl_frost.glsl``, which runs on the GPU.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication

from rvl.engine.win32_shell import glass_panel_rects

if TYPE_CHECKING:
    from rvl.ui.main_window import MainWindow

FROST_EVENTS = frozenset(
    {QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange}
)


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

    def active(self) -> bool:
        w = self._win
        return bool(
            w.config.interface.win11_backdrop == "frost"
            and w._current_video_tokens().effective_transparency
            and w.media_stack.currentWidget() is w.video_surface
        )

    def schedule(self) -> None:
        if self._win.config.interface.win11_backdrop != "frost":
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

    def _panels(self) -> list[tuple[float, float, float, float, float]]:
        surface = self._win.video_surface
        vx, vy, vw, vh = _client_rect(int(surface.winId()))
        od = self._win.mpv.get_prop("osd-dimensions", None) or {}
        vx, vy = vx + int(od.get("ml") or 0), vy + int(od.get("mt") or 0)  # picture origin inside the black bars
        out: list[tuple[float, float, float, float, float]] = []
        for tw in QApplication.topLevelWidgets():
            if tw is self._win or not tw.isVisible() or tw.isMinimized() or not tw.internalWinId():
                continue
            hwnd = int(tw.internalWinId())
            x, y, pw, ph = _client_rect(hwnd)
            for rx, ry, rw, rh, rad in glass_panel_rects(hwnd, pw, ph):
                px, py = x + rx - vx, y + ry - vy
                if px < vw and py < vh and px + rw > 0 and py + rh > 0:
                    out.append((px, py, rw, rh, rad))
        return out[:8]
