"""Native HWND child video surface for embedding libmpv swapchain."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QMouseEvent,
    QPaintEvent,
    QPainter,
    QPixmap,
    QRadialGradient,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from rvl.engine.dll_loader import get_resource_path
from rvl.ui.liquid_glass import GlassPillButton
from rvl.ui.material import window_material
from rvl.ui.tokens import RVL_BLUE, color_palette, home_hint_color, resolve_liquid_palette, ui_font


class IdleLogoView(QWidget):
    """Centered RVL branded idle surface shown when no video/audio is active (so Taskbar preview shows RVL logo)."""

    double_clicked = Signal()
    files_dropped = Signal(list)
    context_menu_requested = Signal(object)
    mouse_moved = Signal()
    mouse_left = Signal()
    open_file_requested = Signal()
    open_folder_requested = Signal()
    now_playing_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self._logo = self._load_logo_pixmap()
        self.btn_open_file = GlassPillButton("Open File", icon_name="play", icon_size=15, parent=self)
        self.btn_open_folder = GlassPillButton("Open Folder", icon_name="folder", icon_size=15, parent=self)
        self.btn_now_playing = GlassPillButton("Back to Now Playing", icon_name="songs", icon_size=15, parent=self)
        self.btn_now_playing.hide()
        for btn, sig in (
            (self.btn_open_file, self.open_file_requested),
            (self.btn_open_folder, self.open_folder_requested),
            (self.btn_now_playing, self.now_playing_requested),
        ):
            btn.setFont(ui_font(12, QFont.Weight.DemiBold))
            btn.setFixedHeight(36)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(sig.emit)
        pal = resolve_liquid_palette()
        self._glow_accent, self._glow_secondary = (QColor(c) for c in pal.home_glow)
        self._base_hex = pal.canvas_base
        self._light_mode = False

    def apply_palette_colors(self, *, base_hex: str, accent: str, secondary: str, is_light: bool) -> None:
        self._base_hex = base_hex
        self._glow_accent = QColor(accent)
        self._glow_secondary = QColor(secondary)
        self._light_mode = bool(is_light)
        self.update()

    def set_now_playing(self, title: str) -> None:
        """A song is playing behind this screen (empty: nothing is)."""
        self.btn_now_playing.setVisible(bool(title))
        self.btn_now_playing.setToolTip(title)
        self._place_buttons()

    def _logo_rect(self) -> tuple[float, float]:
        """Size and top of the logo; it sits a little higher to leave room for the buttons."""
        w, h = float(self.width()), float(self.height())
        dim = int(max(72.0, min(192.0, min(w, h) * 0.26)))
        return dim, max(28.0, (h - dim) * 0.5 - 24.0 - min(44.0, h * 0.09))

    def _place_buttons(self) -> None:
        dim, top = self._logo_rect()
        btns = [b for b in (self.btn_now_playing, self.btn_open_file, self.btn_open_folder) if not b.isHidden()]
        x = (self.width() - sum(b.sizeHint().width() for b in btns) - 10 * (len(btns) - 1)) // 2
        for b in btns:
            b.setGeometry(x, int(top + dim + 78), b.sizeHint().width(), 36)
            x += b.width() + 10

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_buttons()

    @staticmethod
    def _load_logo_pixmap() -> QPixmap:
        p = get_resource_path("assets", "icons", "rvl_256.png")
        if p.is_file():
            pm = QPixmap(str(p))
            if not pm.isNull():
                return pm
        return QPixmap()

    def has_logo(self) -> bool:
        return not self._logo.isNull()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = float(self.width()), float(self.height())
        glass = window_material().paint(painter, self)
        if not glass:
            painter.fillRect(self.rect(), QColor(self._base_hex))
        # Softer glow over Mica/Acrylic so the material stays visible; a palette's own glow may show a little more.
        aura = (0.45 if color_palette().id == RVL_BLUE else 0.8) if glass else 1.0

        # Subtle Liquid Glass drifting ambient aura behind centered RVL badge
        g1 = QRadialGradient(w * 0.36, h * 0.38, max(w, h) * 0.48)
        c1 = QColor(self._glow_accent)
        c1.setAlpha(int((46 if self._light_mode else 58) * aura))
        c1e = QColor(self._glow_accent)
        c1e.setAlpha(0)
        g1.setColorAt(0.0, c1)
        g1.setColorAt(1.0, c1e)
        painter.fillRect(self.rect(), g1)

        g2 = QRadialGradient(w * 0.68, h * 0.64, max(w, h) * 0.46)
        c2 = QColor(self._glow_secondary)
        c2.setAlpha(int((42 if self._light_mode else 52) * aura))
        c2e = QColor(self._glow_secondary)
        c2e.setAlpha(0)
        g2.setColorAt(0.0, c2)
        g2.setColorAt(1.0, c2e)
        painter.fillRect(self.rect(), g2)

        logo_dim, cy = self._logo_rect()
        cx = (w - logo_dim) * 0.5
        if not self._logo.isNull():
            scaled = self._logo.scaled(
                logo_dim,
                logo_dim,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(int(round(cx)), int(round(cy)), scaled)

        painter.setPen(QColor("#111827" if self._light_mode else "#FFFFFF"))
        painter.setFont(ui_font(18, QFont.Weight.ExtraBold, tight_tracking=True))
        painter.drawText(QRectF(0.0, cy + logo_dim + 12.0, w, 28.0), Qt.AlignmentFlag.AlignCenter, "RVL")
        painter.setPen(QColor("#4B5563" if self._light_mode else home_hint_color()))
        painter.setFont(ui_font(11, QFont.Weight.Normal))
        painter.drawText(
            QRectF(0.0, cy + logo_dim + 42.0, w, 22.0),
            Qt.AlignmentFlag.AlignCenter,
            "Drop a video, audio file, folder, or disc to play",
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(event.globalPosition().toPoint())
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.mouse_moved.emit()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.mouse_left.emit()
        super().leaveEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()


class VideoSurface(QWidget):
    """Native child window widget owned by libmpv (D3D11/Vulkan swapchain)."""

    clicked = Signal()
    double_clicked = Signal()
    wheel_scrolled = Signal(int)
    ctrl_wheel_scrolled = Signal(int, int, int)  # delta, x, y
    sub_drag_delta = Signal(float)
    sub_drag_ended = Signal()
    mouse_moved = Signal()
    mouse_left = Signal()
    resize_settled = Signal(object)
    files_dropped = Signal(list)
    context_menu_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Critical for libmpv wid embedding + real HDR swapchain
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("background-color: #000000;")

        # Distinguish single-click pause from double-click fullscreen & caption-only subtitle drag
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(210)
        self._click_timer.timeout.connect(self.clicked.emit)
        self._left_down_y: float | None = None
        self._left_last_y: float | None = None
        self._sub_dragging: bool = False
        self._sub_hover_cursor: bool = False
        self._touch_mode: bool = False
        self._sub_hit_test: Callable[[int, int], bool] | None = None

        from rvl.ui.tokens import query_widget_refresh_hz

        # Coalesce rapid resize bursts during fullscreen transitions / window drags (snappier on 120-240 Hz)
        self._pending_size: QSize | None = None
        self._resize_coalesce_timer = QTimer(self)
        self._resize_coalesce_timer.setSingleShot(True)
        self._resize_coalesce_timer.setInterval(12 if query_widget_refresh_hz(self) >= 110.0 else 25)
        self._resize_coalesce_timer.timeout.connect(self._emit_resize_settled)

    def set_touch_mode(self, enabled: bool) -> None:
        self._touch_mode = bool(enabled)
        if self._touch_mode:
            self._left_down_y = None
            self._left_last_y = None
            self._sub_dragging = False

    def set_subtitle_hit_test(self, fn: Callable[[int, int], bool] | None) -> None:
        self._sub_hit_test = fn

    def _is_caption_hit(self, x: int, y: int) -> bool:
        if self._sub_hit_test is None:
            return False
        try:
            return bool(self._sub_hit_test(int(x), int(y)))
        except Exception:
            return False

    def _emit_resize_settled(self) -> None:
        if self._pending_size is not None:
            self.resize_settled.emit(QSize(self._pending_size))

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._pending_size = QSize(event.size())
        self._resize_coalesce_timer.start()
        super().resizeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if not self._touch_mode and self._is_caption_hit(int(round(pos.x())), int(round(pos.y()))):
                y = float(pos.y())
                self._left_down_y = y
                self._left_last_y = y
            else:
                self._left_down_y = None
                self._left_last_y = None
            self._sub_dragging = False
            self._click_timer.start()
        elif event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(event.globalPosition().toPoint())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            was_dragging = self._sub_dragging and not self._touch_mode
            self._left_down_y = None
            self._left_last_y = None
            self._sub_dragging = False
            if was_dragging:
                self.sub_drag_ended.emit()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._left_down_y = None
            self._left_last_y = None
            self._sub_dragging = False
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta != 0:
            pos = event.position()
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.ctrl_wheel_scrolled.emit(int(delta), int(round(pos.x())), int(round(pos.y())))
            else:
                self.wheel_scrolled.emit(int(delta))
            event.accept()
            return
        super().wheelEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.mouse_moved.emit()
        pos = event.position()
        px, py = int(round(pos.x())), int(round(pos.y()))
        if not self._touch_mode and not (event.buttons() & Qt.MouseButton.LeftButton):
            on_cap = self._is_caption_hit(px, py)
            if on_cap and not self._sub_hover_cursor:
                self._sub_hover_cursor = True
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif not on_cap and self._sub_hover_cursor:
                self._sub_hover_cursor = False
                self.unsetCursor()
        if (
            not self._touch_mode
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and self._left_last_y is not None
        ):
            y = float(pos.y())
            if not self._sub_dragging and self._left_down_y is not None and abs(y - self._left_down_y) >= 3.0:
                self._sub_dragging = True
                self._click_timer.stop()
            if self._sub_dragging:
                dy = y - self._left_last_y
                if abs(dy) >= 0.5:
                    self.sub_drag_delta.emit(dy / float(max(120, self.height())))
            self._left_last_y = y
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._sub_hover_cursor:
            self._sub_hover_cursor = False
            self.unsetCursor()
        self.mouse_left.emit()
        super().leaveEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
