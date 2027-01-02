"""Drop-down lists and hint labels as frosted glass, whatever the window backdrop is.

Windows can only blur behind a window where nothing but the desktop lies there, and never over a video. So RVL takes
what its own windows show under the pop-up, blurs that and paints it into the pop-up. Where only the video is behind,
the pop-up stays see-through there and the GPU blurs the picture (see frost.py).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from rvl.ui.frost import mark_frosted
from rvl.ui.material import window_material
from rvl.ui.reveal_effect import prepare_translucent_menu
from rvl.ui.tokens import surface

if TYPE_CHECKING:
    from rvl.ui.main_window import MainWindow

LIST, HINT = "QComboBoxPrivateContainer", "QTipLabel"
_BLUR = 15  # pixels that melt into one
_TINT, _TINT_ALPHA = "#1E2430", 186  # dark enough for white text above a white page
_CLEAR_QSS = {
    LIST: "QComboBoxPrivateContainer { background: transparent; border: none; }"
    "QAbstractItemView { background: transparent; border: none; padding: 5px; outline: 0; }",
    HINT: "QTipLabel { background: transparent; border: none; color: #FFFFFF; padding: 6px 10px; }",
}


def quiet_popup_effects() -> None:
    """Windows' roll and fade effects photograph the pop-up first, which would show it without its glass."""
    for fx in (Qt.UIEffect.UI_AnimateCombo, Qt.UIEffect.UI_AnimateTooltip, Qt.UIEffect.UI_FadeTooltip):
        QApplication.setEffectEnabled(fx, False)


class FrostedPopups(QObject):
    """Dresses every drop-down list and hint label of the app."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._win = window
        self._glass: dict[int, tuple[QRect, QImage]] = {}
        quiet_popup_effects()

    def dress(self, popup: QWidget, kind: str) -> None:
        """Called while Qt prepares the pop-up, before Windows creates it: later it could not become see-through."""
        if not popup.property("rvlGlassPopup"):
            popup.setProperty("rvlGlassPopup", True)
            prepare_translucent_menu(popup)
            popup.setStyleSheet(_CLEAR_QSS[kind])
            popup.installEventFilter(self)
            mark_frosted(popup)

    def eventFilter(self, popup: QObject, event: QEvent) -> bool:
        et = event.type()
        if et in (QEvent.Type.Show, QEvent.Type.Move, QEvent.Type.Resize):
            self._glass.pop(id(popup), None)
            self._win.frost.schedule()
        elif et == QEvent.Type.Hide:
            self._glass.pop(id(popup), None)
            self._win.frost.schedule()
        elif et == QEvent.Type.Paint and isinstance(popup, QWidget) and not self._win._is_closing:
            self._paint(popup)
        return False

    def _owner(self, popup: QWidget) -> QWidget | None:
        box = popup.parentWidget()
        if popup.metaObject().className() == HINT or box is None:
            box = QApplication.widgetAt(QCursor.pos())
        return box.window() if box is not None else None

    def _what_is_behind(self, popup: QWidget) -> QImage:
        """RVL's own windows under the pop-up, blurred. See-through where only the video is there."""
        me = QRect(popup.mapToGlobal(QPoint(0, 0)), popup.size())
        known = self._glass.get(id(popup))
        if known is not None and known[0] == me:
            return known[1]
        img = QImage(me.size(), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        window_material().paint(p, popup, "panel")
        main = self._win
        owner = self._owner(popup)
        skip = Qt.WindowType.Popup, Qt.WindowType.ToolTip
        others = [
            w for w in QApplication.topLevelWidgets()
            if isValid(w) and w is not main and w is not owner and w.isVisible() and not w.isMinimized() and w.windowType() not in skip
        ]
        for w in (main, *others, owner):
            if w is None or w is popup or not w.isVisible() or (w is owner and w is main):
                continue
            part = QRect(w.mapToGlobal(QPoint(0, 0)), w.size()).intersected(me)
            if part.isEmpty():
                continue
            p.drawPixmap(part.topLeft() - me.topLeft(), w.grab(part.translated(-w.mapToGlobal(QPoint(0, 0)))))
            if w is main:
                video = main.frost.video_rect().intersected(me)
                if not video.isEmpty():
                    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
                    p.fillRect(video.translated(-me.topLeft()), Qt.GlobalColor.transparent)
                    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.end()
        smooth = Qt.TransformationMode.SmoothTransformation
        small = QSize(max(2, me.width() // _BLUR), max(2, me.height() // _BLUR))
        img = img.scaled(small, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        img = img.scaled(me.size(), Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        self._glass = {id(popup): (me, img)}
        return img

    def _paint(self, popup: QWidget) -> None:
        tok = self._win._current_video_tokens()
        hint = popup.metaObject().className() == HINT
        radius = 8.0 if hint else max(10.0, min(16.0, float(tok.menu_radius)))
        rect = QRectF(popup.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p = QPainter(popup)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tint = QColor(surface(_TINT))
        p.save()
        p.setClipPath(path)
        if tok.effective_transparency:
            p.drawImage(0, 0, self._what_is_behind(popup))
            tint.setAlpha(_TINT_ALPHA)
        p.fillRect(popup.rect(), tint)
        sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 22))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 6))
        sheen.setColorAt(1.0, QColor(0, 0, 0, 20))
        p.fillRect(popup.rect(), sheen)
        if tok.effective_transparency:
            p.drawTiledPixmap(popup.rect(), window_material().grain())
        p.restore()
        rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim.setColorAt(0.0, QColor(255, 255, 255, 74))
        rim.setColorAt(1.0, QColor(255, 255, 255, 34))
        p.setPen(QPen(rim, 1.0))
        p.drawPath(path)
        p.end()
