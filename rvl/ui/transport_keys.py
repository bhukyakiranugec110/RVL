"""The four player keys: previous, back, forward, next.

Back and forward do two things: a click jumps to the previous or next chapter, holding them winds at four times the speed.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QTimer, Signal, SignalInstance
from PySide6.QtWidgets import QAbstractButton

if TYPE_CHECKING:
    from rvl.ui.main_window import MainWindow

HOLD_MS = 350
WIND_SPEED = 4.0
TIP_PREV, TIP_NEXT = "Previous (P)", "Next (N)"
TIP_BACK = "Previous chapter. Hold to go back at 4×"
TIP_FORWARD = "Next chapter. Hold to go forward at 4×"


class HoldKey(QObject):
    """Tells a click on a button from holding it down."""

    tapped = Signal()
    hold_started = Signal()
    hold_ended = Signal()

    def __init__(self, button: QAbstractButton) -> None:
        super().__init__(button)
        self._button = button
        self._holding = False
        self._was_held = False
        self._wait = QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(HOLD_MS)
        self._wait.timeout.connect(self._begin)
        button.pressed.connect(self._on_pressed)
        button.released.connect(self._end)
        button.clicked.connect(self._on_clicked)
        button.installEventFilter(self)

    def eventFilter(self, _obj: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Hide, QEvent.Type.EnabledChange, QEvent.Type.UngrabMouse):
            self._end()  # the bar went away while the key was down: no release will come
        return False

    def _on_pressed(self) -> None:
        self._was_held = False
        self._wait.start()

    def _begin(self) -> None:
        if self._button.isDown() and not self._holding:
            self._holding = self._was_held = True
            self.hold_started.emit()

    def _end(self) -> None:
        self._wait.stop()
        if self._holding:
            self._holding = False
            self.hold_ended.emit()

    def _on_clicked(self) -> None:
        held, self._was_held = self._was_held, False
        if not held:
            self.tapped.emit()


def wire_back_and_forward(bar: QObject, back: QAbstractButton, forward: QAbstractButton, chapter: SignalInstance) -> tuple[HoldKey, HoldKey]:
    """A click sends `chapter`, holding sends the bar's wind_started and wind_ended; the number is -1 back, 1 forward."""
    keys = (HoldKey(back), HoldKey(forward))
    for key, way in zip(keys, (-1, 1)):
        key.tapped.connect(lambda w=way: chapter.emit(w))
        key.hold_started.connect(lambda w=way: bar.wind_started.emit(w))
        key.hold_ended.connect(bar.wind_ended.emit)
    return keys


def name_key(button: QAbstractButton, tip: str) -> None:
    button.setToolTip(tip)
    button.setAccessibleName(tip.split(".")[0].split(" (")[0])


class Winder(QObject):
    """Winds the playing file back or forward while a key is held, and jumps between chapters."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._win = window
        self._direction = 0
        self._before: tuple[float, bool] = (1.0, False)  # speed and pause as they were
        self._from = 0.0
        self._since = 0.0
        self._by_speed = False
        self._tick = QTimer(self)
        self._tick.setInterval(90)
        self._tick.timeout.connect(self._step)

    @property
    def winding(self) -> bool:
        return self._direction != 0

    def start(self, direction: int) -> None:
        w = self._win
        if w._idle or w.playlist.current_item() is None:
            return
        self.stop()
        self._direction = 1 if direction > 0 else -1
        self._before = (float(w.mpv.get_prop("speed", 1.0) or 1.0), bool(w._paused))
        self._from, self._since = float(w._position), time.monotonic()
        # Forward simply plays faster. Backward, and where the speed is locked, RVL moves the position itself.
        locked = w.config.audio.bit_perfect or w.config.video.profile == "bit_perfect"
        self._by_speed = self._direction > 0 and not locked
        if self._by_speed:
            w.mpv.set_prop("speed", WIND_SPEED)
            w.mpv.set_prop("pause", False)
        else:
            w.mpv.set_prop("pause", True)
            self._tick.start()
        w.mpv.show_osd("4×  ▶▶" if self._direction > 0 else "◀◀  4×")

    def stop(self) -> None:
        if not self._direction:
            return
        self._direction = 0
        self._tick.stop()
        speed, paused = self._before
        m = self._win.mpv
        if self._by_speed:
            m.set_prop("speed", speed)
        m.set_prop("pause", paused)

    def _step(self) -> None:
        w = self._win
        if w._idle or w._is_closing:
            self._tick.stop()
            self._direction = 0
            return
        if w.mpv.get_prop("seeking", False):
            return  # let the last jump show its picture first
        target = self._from + self._direction * WIND_SPEED * (time.monotonic() - self._since)
        end = float(w._duration or 0.0)
        if end > 0:
            target = min(target, end - 1.0)
        w.mpv.seek_absolute(max(0.0, target))
        if target <= 0.0:
            self._tick.stop()

    def chapter(self, direction: int) -> None:
        """Previous or next chapter; a file without chapters skips by the length set in Defaults."""
        w = self._win
        if w._idle or w.playlist.current_item() is None:
            return
        starts = [float(c.get("time") or 0.0) for c in (w._current_chapters or [])]
        if len(starts) < 2:
            w._skip(direction)
            return
        pos = float(w._position)
        now = max((i for i, t in enumerate(starts) if t <= pos + 0.05), default=0)
        if direction > 0:
            if now + 1 >= len(starts):
                w.mpv.show_osd("This is the last chapter")
                return
            to = now + 1
        else:
            # A moment into a chapter, "previous" means the one before; later it means the start of this one.
            to = now if pos - starts[now] > 3.0 else max(0, now - 1)
        w.mpv.seek_absolute(starts[to])
        title = str(w._current_chapters[to].get("title") or "").strip()
        w.mpv.show_osd(f"Chapter {to + 1} of {len(starts)}" + (f"\n{title}" if title else ""))
