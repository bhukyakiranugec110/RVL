"""Picture-in-Picture hover mini-controls tool window and corner snapping."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from rvl.ui.icons import line_icon
from rvl.ui.tokens import surface


class PipMiniControls(QWidget):
    """Separate frameless tool window hovering over the native video surface during PiP mode."""

    play_pause_clicked = Signal()
    prev_clicked = Signal()
    next_clicked = Signal()
    mute_clicked = Signal()
    opacity_changed = Signal(float)
    snap_corner_clicked = Signal(str)
    restore_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._card = card = QFrame()
        self.restyle()
        hl = QHBoxLayout(card)
        hl.setContentsMargins(10, 6, 10, 6)
        hl.setSpacing(6)

        self.btn_prev = QPushButton("")
        self.btn_prev.setIcon(line_icon("prev", 15, "#FFFFFF"))
        self.btn_prev.setIconSize(QSize(15, 15))
        self.btn_play = QPushButton("")
        self.btn_play.setIcon(line_icon("play", 15, "#FFFFFF"))
        self.btn_play.setIconSize(QSize(15, 15))
        self.btn_next = QPushButton("")
        self.btn_next.setIcon(line_icon("next", 15, "#FFFFFF"))
        self.btn_next.setIconSize(QSize(15, 15))
        self.btn_mute = QPushButton("")
        self.btn_mute.setIcon(line_icon("volume", 15, "#FFFFFF"))
        self.btn_mute.setIconSize(QSize(15, 15))
        self.sld_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sld_opacity.setRange(30, 100)
        self.sld_opacity.setValue(100)
        self.sld_opacity.setFixedWidth(60)
        self.sld_opacity.setToolTip("PiP Opacity")
        self.btn_snap = QPushButton("")
        self.btn_snap.setIcon(line_icon("pip", 14, "#FFFFFF"))
        self.btn_snap.setIconSize(QSize(14, 14))
        self.btn_snap.setToolTip("Snap to next screen corner")
        self.btn_restore = QPushButton("Restore")

        for b in (self.btn_prev, self.btn_play, self.btn_next, self.btn_mute):
            hl.addWidget(b)
        hl.addWidget(self.sld_opacity)
        hl.addWidget(self.btn_snap)
        hl.addWidget(self.btn_restore)
        root.addWidget(card)

        self._corner_idx = 0
        self.btn_prev.clicked.connect(self.prev_clicked.emit)
        self.btn_play.clicked.connect(self.play_pause_clicked.emit)
        self.btn_next.clicked.connect(self.next_clicked.emit)
        self.btn_mute.clicked.connect(self.mute_clicked.emit)
        self.sld_opacity.valueChanged.connect(lambda v: self.opacity_changed.emit(v / 100.0))
        self.btn_snap.clicked.connect(self._cycle_corner)
        self.btn_restore.clicked.connect(self.restore_clicked.emit)

    def restyle(self) -> None:
        self._card.setStyleSheet(
            f"QFrame {{ background-color: {surface('rgba(10, 4, 20, 212)', over_video=True)}; }}"
            """
            QFrame {
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 18px;
                color: #FFFFFF;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 36);
                border-radius: 12px;
                color: #FFFFFF;
                padding: 4px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 40);
            }
            """
        )

    def _cycle_corner(self) -> None:
        corners = ("bottom_right", "bottom_left", "top_right", "top_left")
        self._corner_idx = (self._corner_idx + 1) % len(corners)
        self.snap_corner_clicked.emit(corners[self._corner_idx])

    def sync_to_pip_window(self, pip_geom: QRect, paused: bool, muted: bool) -> None:
        self.btn_play.setIcon(line_icon("play" if paused else "pause", 15, "#FFFFFF"))
        self.btn_mute.setIcon(line_icon("mute" if muted else "volume", 15, "#FFFFFF"))
        self.adjustSize()
        x = pip_geom.x() + max(0, (pip_geom.width() - self.width()) // 2)
        y = pip_geom.y() + pip_geom.height() - self.height() - 8
        self.move(x, y)
