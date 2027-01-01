"""Keep RVL's windows fully on screen: small laptops, display scaling, and unplugged monitors."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractSpinBox, QFrame, QScrollArea, QSlider, QTabWidget, QWidget

_TITLE_BAR_PX = 32  # room kept above the client area for the native title bar


def visible_window_rect(pos: QPoint | None, size: QSize, screens: list[QRect]) -> QRect | None:
    """Client-area rect that is fully visible on one of ``screens`` (available areas, primary first).

    A saved position is kept when a grabbable part of the title bar is still on a screen; otherwise
    (monitor unplugged, resolution changed) the window is centred on the primary screen.
    """
    if not screens:
        return None
    target: QRect | None = None
    if pos is not None:
        title = QRect(pos.x(), pos.y() - _TITLE_BAR_PX, size.width(), _TITLE_BAR_PX)
        parts = [(s.intersected(title), s) for s in screens]
        part, scr = max(parts, key=lambda it: it[0].width() * it[0].height())
        if part.width() >= 120 and part.height() >= _TITLE_BAR_PX // 2:
            target = scr
    keep_pos = target is not None
    area = (target or screens[0]).adjusted(0, _TITLE_BAR_PX, 0, 0)
    w, h = min(size.width(), area.width()), min(size.height(), area.height())
    if keep_pos:
        x, y = pos.x(), pos.y()
    else:
        x, y = area.x() + (area.width() - w) // 2, area.y() + (area.height() - h) // 2
    x = max(area.x(), min(x, area.x() + area.width() - w))
    y = max(area.y(), min(y, area.y() + area.height() - h))
    return QRect(x, y, w, h)


def fit_to_screen(win: QWidget, preferred: QSize | None = None) -> None:
    """Shrink and move ``win`` so all of it (and its OK / Close buttons) is on its screen.

    ``preferred`` is the size to open at where the screen has room for it.
    """
    if win.isMaximized() or win.isFullScreen():
        return
    scr = win.screen() or QGuiApplication.primaryScreen()
    if scr is None:
        return
    area = scr.availableGeometry()
    frame, inner = win.frameGeometry(), win.geometry()
    extra_w, extra_h = frame.width() - inner.width(), frame.height() - inner.height()
    want = preferred or win.size()
    w, h = min(want.width(), area.width() - extra_w), min(want.height(), area.height() - extra_h)
    if (w, h) != (win.width(), win.height()):
        center = frame.center()
        win.resize(w, h)
        frame = win.frameGeometry()
        if preferred is not None:
            frame.moveCenter(center)
    x = max(area.x(), min(frame.x(), area.x() + area.width() - frame.width()))
    y = max(area.y(), min(frame.y(), area.y() + area.height() - frame.height()))
    if QPoint(x, y) != win.frameGeometry().topLeft():
        win.move(x, y)


class _ScrollGuard(QObject):
    """While a page is scrollable, the wheel scrolls it instead of changing the slider under the mouse."""

    def __init__(self, area: QScrollArea) -> None:
        super().__init__(area)
        self._area = area

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel and self._area.verticalScrollBar().maximum() > 0:
            event.ignore()
            return True
        return False


def make_tabs_scrollable(tabs: QTabWidget) -> None:
    """Put every page that cannot scroll yet into a scroll area, so the window may be shorter than the page."""
    current = tabs.currentIndex()
    for i in range(tabs.count()):
        page = tabs.widget(i)
        if isinstance(page, QScrollArea):
            continue
        text, icon, tip = tabs.tabText(i), tabs.tabIcon(i), tabs.tabToolTip(i)
        tabs.removeTab(i)
        area = QScrollArea()
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setObjectName("FitScroll")
        page.setObjectName(page.objectName() or "FitPage")
        area.setStyleSheet("QScrollArea#FitScroll, QWidget#FitPage { background: transparent; border: none; }")
        area.viewport().setAutoFillBackground(False)
        area.setWidget(page)
        page.setAutoFillBackground(False)
        guard = _ScrollGuard(area)
        for w in (*page.findChildren(QSlider), *page.findChildren(QAbstractSpinBox)):
            w.installEventFilter(guard)
        tabs.insertTab(i, area, icon, text)
        tabs.setTabToolTip(i, tip)
        page.show()
    tabs.setCurrentIndex(current)
