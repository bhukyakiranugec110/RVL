"""Touch-mode gesture recognizer (tap, double-tap, horizontal seek, vertical volume/brightness, pinch-zoom)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QTouchEvent
from PySide6.QtWidgets import QGestureEvent, QPinchGesture, QWidget


class TouchGestureController(QObject):
    """Handles touch swipes/taps/pinches on touch-enabled widgets and touch overlay."""

    tap_pause = Signal()
    double_tap_fullscreen = Signal()
    horizontal_seek = Signal(float)
    vertical_volume = Signal(int)
    vertical_brightness = Signal(int)
    pinch_zoom = Signal(float)

    def __init__(self, target: QWidget, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.target = target
        self.enabled = False
        self._start_pos: QPointF | None = None
        self._last_pos: QPointF | None = None
        self._moved = False
        self._tap_timer = QTimer(self)
        self._tap_timer.setSingleShot(True)
        self._tap_timer.setInterval(240)
        self._tap_timer.timeout.connect(self.tap_pause.emit)

        target.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        target.grabGesture(Qt.GestureType.PinchGesture)
        target.installEventFilter(self)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not self.enabled or watched is not self.target:
            return False
        etype = event.type()
        if etype == QEvent.Type.Gesture and isinstance(event, QGestureEvent):
            pinch = event.gesture(Qt.GestureType.PinchGesture)
            if isinstance(pinch, QPinchGesture):
                sf = pinch.scaleFactor()
                if abs(sf - 1.0) > 0.02:
                    self.pinch_zoom.emit(float(sf))
                event.accept(pinch)
                return True
        elif etype == QEvent.Type.TouchBegin and isinstance(event, QTouchEvent):
            pts = event.points()
            if len(pts) == 1:
                self._start_pos = pts[0].position()
                self._last_pos = self._start_pos
                self._moved = False
            return True
        elif etype == QEvent.Type.TouchUpdate and isinstance(event, QTouchEvent):
            pts = event.points()
            if len(pts) == 1 and self._last_pos is not None:
                cur = pts[0].position()
                dx = cur.x() - self._last_pos.x()
                dy = cur.y() - self._last_pos.y()
                if abs(dx) > 12 or abs(dy) > 12:
                    self._moved = True
                    if abs(dx) > abs(dy):
                        self.horizontal_seek.emit(dx * 0.25)
                    else:
                        w = max(1, self.target.width())
                        step = int(-dy * 0.35)
                        if cur.x() < w * 0.5:
                            self.vertical_brightness.emit(step)
                        else:
                            self.vertical_volume.emit(step)
                    self._last_pos = cur
            return True
        elif etype == QEvent.Type.TouchEnd:
            if not self._moved:
                if self._tap_timer.isActive():
                    self._tap_timer.stop()
                    self.double_tap_fullscreen.emit()
                else:
                    self._tap_timer.start()
            self._start_pos = None
            self._last_pos = None
            return True
        return False
