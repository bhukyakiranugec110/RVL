"""Keeps the picture as big as the window it is in."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Callable

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QWidget

_SWP_QUIET = 0x0002 | 0x0004 | 0x0010 | 0x0200 | 0x4000  # no move, no z-order, no activate, owner z-order, async


def _sizes(surface: QWidget) -> tuple[int, int, int]:
    """(mpv's own window, width, height) for the space the picture has, in physical pixels."""
    hwnd = int(surface.internalWinId() or 0)
    if sys.platform != "win32" or not hwnd:
        return 0, 0, 0
    user32 = ctypes.windll.user32
    user32.FindWindowExW.restype = wintypes.HWND
    r = wintypes.RECT()
    user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return int(user32.FindWindowExW(wintypes.HWND(hwnd), None, "mpv", None) or 0), r.right, r.bottom


class VideoFit(QObject):
    """mpv can miss a resize when it reads the screen's colour profile in the same moment (icc-profile-auto), and then
    keeps drawing at the old size: the picture sits too high in full screen. After every resize this compares the size
    mpv draws with the size of its window, and repeats the resize if they differ."""

    WAITS_MS = (60, 120, 250, 500, 1000)

    def __init__(self, surface: QWidget, drawn_size: Callable[[], tuple[int, int]], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._surface = surface
        self._drawn_size = drawn_size
        self._step = 0
        self.repairs = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._check)

    def watch(self) -> None:
        self._step = 0
        self._timer.start(self.WAITS_MS[0])

    def stop(self) -> None:
        self._timer.stop()

    def _check(self) -> None:
        child, w, h = _sizes(self._surface)
        drawn = self._drawn_size()
        if child and w > 1 and h > 1 and min(drawn) > 0 and drawn != (w, h):
            self.repairs += 1
            self._resize(child, w, h - 1)
            QTimer.singleShot(30, self, self._restore)
        self._step += 1
        if self._step < len(self.WAITS_MS):
            self._timer.start(self.WAITS_MS[self._step])

    def _restore(self) -> None:
        child, w, h = _sizes(self._surface)
        if child:
            self._resize(child, w, h)

    @staticmethod
    def _resize(child: int, w: int, h: int) -> None:
        ctypes.windll.user32.SetWindowPos(wintypes.HWND(child), None, 0, 0, w, h, _SWP_QUIET)
