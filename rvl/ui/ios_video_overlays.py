"""Part B: iOS Liquid Glass full-bleed video overlays, chapter seekbar, floating menus, toasts & HUD."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAccessible,
    QAccessibleEvent,
    QColor,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.frame_preview import FramePreviewCache
from rvl.engine.win32_shell import (
    apply_overlay_dwm_backdrop,
    apply_rounded_rects_region,
    apply_rounded_window_region,
)
from rvl.ui.fullscreen_controller import AnimatedPlayPauseButton
from rvl.ui.icons import draw_line_icon, line_icon, parse_ui_color
from rvl.ui.reveal_effect import (
    KEEP_STYLESHEET_PROP,
    OwnedGlassCard,
    apply_owned_overlay_chrome,
    forward_key_to_owner,
    paint_glass_surface,
    retint_glass_stylesheets,
)
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.palette_dots import ICON_PREFIX, paint_marble
from rvl.ui.tokens import (
    VideoStyleTokens,
    accent_hex,
    accent_ink,
    clean_video_title,
    glass_ink,
    palette_by_id,
    resolve_video_style_tokens,
    ui_font,
)
from rvl.ui.transport_keys import TIP_BACK, TIP_FORWARD, TIP_NEXT, TIP_PREV, name_key, wire_back_and_forward

# Light/dark state of the iOS glass overlays (all overlays of the app share one appearance).
_GLASS_LIGHT: list[bool] = [False]


def _ink(alpha: int = 255) -> QColor:
    """Foreground ink for painting on the glass: near-black on light glass, white on dark glass."""
    return glass_ink(_GLASS_LIGHT[0], alpha)


def _ink_css(alpha: int = 255) -> str:
    c = _ink(alpha)
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


def _accent_css(alpha: int) -> str:
    c = QColor(accent_hex("ios"))
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


class _OwnedGlassWindow(QWidget):
    """Base frameless, non-activating, MainWindow-owned overlay using DWM Acrylic/round corners."""

    user_interacted = Signal()
    mouse_left = Signal()

    def __init__(
        self,
        owner: QWidget | None,
        *,
        material: str = "bar",
        corner: str = "round",
        transparent_for_mouse: bool = False,
        apply_dwm: bool = True,
    ) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if transparent_for_mouse:
            flags |= Qt.WindowType.WindowTransparentForInput
        super().__init__(owner, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self._owner_window = owner
        self._material = material
        self._corner = corner
        self._apply_dwm = apply_dwm
        self._tokens: VideoStyleTokens = resolve_video_style_tokens("ios")
        self._allow_topmost = False
        self._dwm_key: tuple[bool, str, bool, bool] | None = None
        self._fading_out = False
        self._base_pos: QPoint | None = None

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.finished.connect(self._on_fade_done)
        self._slide_anim = QPropertyAnimation(self, b"pos", self)
        self._anim_grp = QParallelAnimationGroup(self)
        self._anim_grp.addAnimation(self._fade_anim)
        self._anim_grp.addAnimation(self._slide_anim)

    def is_fading_out(self) -> bool:
        return self._fading_out

    def reset_dwm_key(self) -> None:
        self._dwm_key = None

    def _window_clip_radius(self) -> float:
        if not self._apply_dwm or self.width() <= 0 or self.height() <= 0:
            return 0.0
        tok = self._tokens
        if self._material == "menu":
            rad = float(tok.menu_radius)
        elif self._material == "dialog":
            rad = float(tok.dialog_radius)
        else:
            rad = float(tok.bar_radius)
        if rad <= 9.0 and tok.dwm_bar_mode != "clear":
            return 0.0  # Keep Win11 native anti-aliased 8px DWMWCP_ROUND corners only outside clear mode
        return min(rad, min(float(self.width()), float(self.height())) * 0.49)

    def _sync_window_region(self) -> None:
        if not self._apply_dwm or not self.isVisible():
            return
        apply_rounded_window_region(
            int(self.winId()),
            self.width(),
            self.height(),
            self._window_clip_radius(),
            self.devicePixelRatioF(),
        )

    def apply_video_tokens(self, tokens: VideoStyleTokens, *, allow_topmost: bool | None = None) -> None:
        changed = tokens != getattr(self, "_inked_tokens", None)
        self._tokens = tokens
        _GLASS_LIGHT[0] = bool(tokens.is_light)
        if allow_topmost is not None:
            self._allow_topmost = bool(allow_topmost)
        if changed:
            # Only re-ink when the look actually changed (fullscreen toggles re-send identical tokens).
            self._inked_tokens = tokens
            retint_glass_stylesheets(self, tokens.is_light)
            for child in self.findChildren(QWidget):
                child.update()
        for card in self.findChildren(OwnedGlassCard):
            card.set_video_tokens(tokens)
        for btn in self.findChildren(_IosIconBtn):
            btn.set_motion_enabled(tokens.effective_motion)
        for btn in self.findChildren(_IosPlayCircleBtn):
            btn.set_motion_enabled(tokens.effective_motion)
        if self.isVisible() and self._apply_dwm:
            self._sync_dwm()
            self._sync_window_region()
        self.update()

    def _sync_dwm(self) -> None:
        if not self._apply_dwm:
            return
        key = (
            not self._tokens.is_light,
            self._tokens.dwm_bar_mode,
            self._tokens.effective_transparency,
            self._allow_topmost,
        )
        if key == self._dwm_key:
            return
        self._dwm_key = key
        eff_corner = "none" if self._tokens.dwm_bar_mode in ("clear", "none") else self._corner
        apply_owned_overlay_chrome(
            self,
            self._owner_window,
            tokens=self._tokens,
            mode=self._tokens.dwm_bar_mode,
            corner=eff_corner,
            allow_topmost=self._allow_topmost,
        )

    def showEvent(self, event) -> None:
        # Rows/chips added after apply_video_tokens (menus are built lazily) get re-inked here.
        retint_glass_stylesheets(self, self._tokens.is_light)
        super().showEvent(event)
        self._sync_dwm()
        self._sync_window_region()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_window_region()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not forward_key_to_owner(self._owner_window, event):
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.user_interacted.emit()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.mouse_left.emit()
        super().leaveEvent(event)

    def _on_fade_done(self) -> None:
        if self._fading_out:
            self._fading_out = False
            self.hide()

    def fade_in_slide(self, target_rect: QRect, *, slide_dy: int = 0, duration_ms: int = 200) -> None:
        self._base_pos = target_rect.topLeft()
        if self.isVisible() and not self._fading_out and self.windowOpacity() >= 0.98:
            if self.geometry() != target_rect:
                self.setGeometry(target_rect)
            return
        was_hidden = not self.isVisible()
        self._fading_out = False
        self._anim_grp.stop()
        if not self._tokens.effective_motion:
            self.setGeometry(target_rect)
            self.setWindowOpacity(1.0)
            if was_hidden:
                self.show()
            return
        start_pos = QPoint(target_rect.x(), target_rect.y() + slide_dy) if was_hidden else self.pos()
        start_op = 0.0 if was_hidden else float(self.windowOpacity())
        if was_hidden:
            self.resize(target_rect.size())
            self.move(start_pos)
            self.setWindowOpacity(0.0)
            self.show()
        elif self.size() != target_rect.size():
            self.resize(target_rect.size())
        self._fade_anim.setDuration(max(1, duration_ms))
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.setStartValue(start_op)
        self._fade_anim.setEndValue(1.0)
        self._slide_anim.setDuration(max(1, duration_ms))
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide_anim.setStartValue(start_pos)
        self._slide_anim.setEndValue(target_rect.topLeft())
        self._anim_grp.start()

    def fade_out_slide(self, *, slide_dy: int = 8, duration_ms: int = 200) -> None:
        if not self.isVisible() or self._fading_out:
            return
        self._fading_out = True
        self._anim_grp.stop()
        if not self._tokens.effective_motion:
            self._fading_out = False
            self.hide()
            return
        base = self._base_pos if self._base_pos is not None else self.pos()
        self._fade_anim.setDuration(duration_ms)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._fade_anim.setStartValue(float(self.windowOpacity()))
        self._fade_anim.setEndValue(0.0)
        self._slide_anim.setDuration(duration_ms)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._slide_anim.setStartValue(self.pos())
        self._slide_anim.setEndValue(QPoint(base.x(), base.y() + slide_dy))
        self._anim_grp.start()

    def hide_immediately(self) -> None:
        self._fading_out = False
        self._anim_grp.stop()
        if self.windowOpacity() != 1.0:
            self.setWindowOpacity(1.0)
        if self.isVisible():
            self.hide()


class _IosIconBtn(QPushButton):
    """Crisp circular/pill Liquid Glass icon button with hover brighten & press feedback."""

    def __init__(
        self,
        icon_name: str = "",
        text: str = "",
        *,
        size: tuple[int, int] = (34, 34),
        icon_size: int = 16,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._hovered = False
        self._pressed = False
        self._hover_prog = 0.0
        self._press_scale = 1.0
        self._motion_enabled = True
        self._accent = QColor(accent_hex("ios"))
        self.setFixedSize(*size) if text == "" else self.setFixedHeight(size[1])
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(ui_font(12, QFont.Weight.DemiBold))
        self._hover_anim = QPropertyAnimation(self, b"hoverProgress", self)
        self._press_anim = QPropertyAnimation(self, b"pressScale", self)

    def sizeHint(self) -> QSize:
        txt = self.text()
        if txt and not self._icon_name:
            fm = QFontMetrics(self.font())
            return QSize(max(36, fm.horizontalAdvance(txt) + 20), max(28, self.height()))
        if txt and self._icon_name:
            fm = QFontMetrics(self.font())
            return QSize(max(44, self._icon_size + fm.horizontalAdvance(txt) + 28), max(28, self.height()))
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _get_hover_prog(self) -> float:
        return self._hover_prog

    def _set_hover_prog(self, val: float) -> None:
        v = max(0.0, min(1.0, float(val)))
        if abs(v - self._hover_prog) > 0.005:
            self._hover_prog = v
            self.update()

    hoverProgress = Property(float, _get_hover_prog, _set_hover_prog)

    def _get_press_scale(self) -> float:
        return self._press_scale

    def _set_press_scale(self, val: float) -> None:
        v = max(0.90, min(1.05, float(val)))
        if abs(v - self._press_scale) > 0.002:
            self._press_scale = v
            self.update()

    pressScale = Property(float, _get_press_scale, _set_press_scale)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)

    def _anim_hover(self, target: float, dur: int) -> None:
        if not self._motion_enabled:
            self._hover_anim.stop()
            self._hover_prog = target
            self.update()
            return
        self._hover_anim.stop()
        self._hover_anim.setDuration(dur)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.setStartValue(self._hover_prog)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _anim_press(self, target: float, dur: int) -> None:
        if not self._motion_enabled:
            self._press_anim.stop()
            self._press_scale = target
            self.update()
            return
        self._press_anim.stop()
        self._press_anim.setDuration(dur)
        self._press_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._press_anim.setStartValue(self._press_scale)
        self._press_anim.setEndValue(target)
        self._press_anim.start()

    def set_icon_name(self, name: str) -> None:
        if name != self._icon_name:
            self._icon_name = name
            self.update()

    def set_accent(self, hex_col: str) -> None:
        c = QColor(hex_col)
        if c.isValid():
            self._accent = c
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._anim_hover(1.0, 120)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self._anim_hover(0.0, 160)
        self._anim_press(1.0, 120)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._pressed = True
        self._anim_press(0.93, 90)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._pressed = False
        self._anim_press(1.0, 140)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        if abs(self._press_scale - 1.0) > 0.002:
            p.translate(w * 0.5, h * 0.5)
            p.scale(self._press_scale, self._press_scale)
            p.translate(-w * 0.5, -h * 0.5)
        r = QRectF(0.8, 0.8, w - 1.6, h - 1.6)
        rad = r.height() * 0.5
        if self.isChecked():
            bg = QColor(self._accent)
            bg.setAlpha(int(round(95 + 22 * self._hover_prog)))
            p.setBrush(bg)
            p.setPen(QPen(QColor(255, 255, 255, int(round(110 + 30 * self._hover_prog))), 1.0))
            p.drawRoundedRect(r, rad, rad)
        elif self._hover_prog > 0.01:
            p.setBrush(_ink(int(round((26 if _GLASS_LIGHT[0] else 38) * self._hover_prog))))
            p.setPen(QPen(_ink(int(round((40 if _GLASS_LIGHT[0] else 64) * self._hover_prog))), 1.0))
            p.drawRoundedRect(r, rad, rad)

        # Checked (accent-filled) buttons keep white ink in both appearances.
        fg = QColor("#FFFFFF") if self.isChecked() else _ink(255)
        fg_css = fg.name(QColor.NameFormat.HexArgb)
        txt = self.text()
        if self._icon_name and not txt:
            sz = float(self._icon_size)
            ir = QRectF(r.center().x() - sz * 0.5, r.center().y() - sz * 0.5, sz, sz)
            draw_line_icon(p, self._icon_name, ir, fg_css, stroke=1.85)
        elif txt and not self._icon_name:
            p.setFont(self.font())
            p.setPen(fg)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)
        else:
            sz = float(self._icon_size)
            ir = QRectF(r.left() + 10.0, r.center().y() - sz * 0.5, sz, sz)
            draw_line_icon(p, self._icon_name, ir, fg_css, stroke=1.8)
            p.setFont(self.font())
            p.setPen(fg)
            p.drawText(QRectF(ir.right() + 5.0, r.top(), r.width() - ir.width() - 18.0, r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
        p.end()


class _IosPlayCircleBtn(AnimatedPlayPauseButton):
    """56px crisp white circular Play/Pause button matching Part B Liquid Glass spec."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(56, 56)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pressed = False
        self._hovered = False
        self._hover_prog = 0.0
        self._press_scale = 1.0
        self._motion_enabled = True
        self._hover_anim = QPropertyAnimation(self, b"hoverProgress", self)
        self._press_anim = QPropertyAnimation(self, b"pressScale", self)

    def sizeHint(self) -> QSize:
        txt = self.text()
        if txt and not self._icon_name:
            fm = QFontMetrics(self.font())
            return QSize(max(36, fm.horizontalAdvance(txt) + 20), max(28, self.height()))
        if txt and self._icon_name:
            fm = QFontMetrics(self.font())
            return QSize(max(44, self._icon_size + fm.horizontalAdvance(txt) + 28), max(28, self.height()))
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _get_hover_prog(self) -> float:
        return self._hover_prog

    def _set_hover_prog(self, val: float) -> None:
        v = max(0.0, min(1.0, float(val)))
        if abs(v - self._hover_prog) > 0.005:
            self._hover_prog = v
            self.update()

    hoverProgress = Property(float, _get_hover_prog, _set_hover_prog)

    def _get_press_scale(self) -> float:
        return self._press_scale

    def _set_press_scale(self, val: float) -> None:
        v = max(0.90, min(1.08, float(val)))
        if abs(v - self._press_scale) > 0.002:
            self._press_scale = v
            self.update()

    pressScale = Property(float, _get_press_scale, _set_press_scale)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)

    def _anim_val(self, anim: QPropertyAnimation, cur: float, target: float, dur: int) -> None:
        if not self._motion_enabled:
            anim.stop()
            if anim is self._hover_anim:
                self._hover_prog = target
            else:
                self._press_scale = target
            self.update()
            return
        anim.stop()
        anim.setDuration(dur)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(cur)
        anim.setEndValue(target)
        anim.start()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._anim_val(self._hover_anim, self._hover_prog, 1.0, 140)
        self._anim_val(self._press_anim, self._press_scale, 1.04, 150)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self._anim_val(self._hover_anim, self._hover_prog, 0.0, 180)
        self._anim_val(self._press_anim, self._press_scale, 1.0, 150)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._pressed = True
        self._anim_val(self._press_anim, self._press_scale, 0.93, 90)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._pressed = False
        self._anim_val(self._press_anim, self._press_scale, 1.04 if self._hovered else 1.0, 140)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if abs(self._press_scale - 1.0) > 0.002:
            p.translate(w * 0.5, h * 0.5)
            p.scale(self._press_scale, self._press_scale)
            p.translate(-w * 0.5, -h * 0.5)
        rect = QRectF(3.0, 3.0, w - 6.0, h - 6.0)
        p.setPen(Qt.PenStyle.NoPen)
        light = _GLASS_LIGHT[0]
        p.setBrush(_ink(int(round((30 if light else 42) + (30 if light else 42) * self._hover_prog))))
        p.drawEllipse(rect.adjusted(-2.5, -2.0, 2.5, 2.5))
        p.setBrush(QColor("#0F1115") if light else QColor("#FFFFFF"))
        p.drawEllipse(rect)
        self._paint_morph_glyph(p, scale_factor=1.18, glyph_color=QColor("#FFFFFF") if light else QColor("#111827"))
        p.end()


class _SeekHoverBubble(_OwnedGlassWindow):
    """Floating glass preview bubble above ChapterSeekBar showing thumbnail, time & chapter name."""

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, material="menu", corner="round", transparent_for_mouse=True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.card = OwnedGlassCard(material="menu", parent=self)
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(7, 7, 7, 7)
        cl.setSpacing(4)

        self.thumb_lbl = QLabel()
        self.thumb_lbl.setFixedSize(160, 90)
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setStyleSheet("background: rgba(0, 0, 0, 90); border-radius: 10px;")
        self.thumb_lbl.hide()

        self.time_lbl = QLabel("00:00")
        self.time_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_lbl.setFont(ui_font(12, QFont.Weight.Bold, tabular=True))
        self.time_lbl.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")

        self.chapter_lbl = QLabel("")
        self.chapter_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chapter_lbl.setFont(ui_font(10, QFont.Weight.Medium))
        self.chapter_lbl.setStyleSheet("color: rgba(255, 255, 255, 185); background: transparent; border: none;")
        self.chapter_lbl.hide()

        cl.addWidget(self.thumb_lbl)
        cl.addWidget(self.time_lbl)
        cl.addWidget(self.chapter_lbl)
        lay.addWidget(self.card)

    def show_preview(self, anchor_global: QPoint, secs: float, chapter: str, thumb: QPixmap | None) -> None:
        self.time_lbl.setText(format_timestamp(secs))
        if chapter:
            self.chapter_lbl.setText(chapter[:34])
            self.chapter_lbl.show()
        else:
            self.chapter_lbl.hide()
        if thumb is not None and not thumb.isNull():
            rounded = QPixmap(160, 90)
            rounded.fill(Qt.GlobalColor.transparent)
            pt = QPainter(rounded)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(QRectF(0.0, 0.0, 160.0, 90.0), 10.0, 10.0)
            pt.setClipPath(path)
            pt.drawPixmap(0, 0, thumb.scaled(160, 90, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
            pt.end()
            self.thumb_lbl.setPixmap(rounded)
            self.thumb_lbl.show()
        else:
            self.thumb_lbl.hide()
        self.adjustSize()
        x = anchor_global.x() - self.width() // 2
        y = anchor_global.y() - self.height() - 10
        scr = QApplication.screenAt(anchor_global) or QApplication.primaryScreen()
        if scr:
            b = scr.availableGeometry()
            x = max(b.x() + 8, min(x, b.right() - self.width() - 8))
            y = max(b.y() + 8, y)
        self.move(x, y)
        if not self.isVisible():
            self._fading_out = False
            self._anim_grp.stop()
            if self._tokens.effective_motion:
                self.setWindowOpacity(0.0)
                self.show()
                self._fade_anim.setDuration(110)
                self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                self._fade_anim.setStartValue(0.0)
                self._fade_anim.setEndValue(1.0)
                self._fade_anim.start()
            else:
                self.setWindowOpacity(1.0)
                self.show()


class ChapterSeekBar(QWidget):
    """8px tall chapter-segmented seekbar with 3px gaps, buffered fill, glowing accent & 22px thumb."""

    seek_requested = Signal(float)
    user_interacted = Signal()

    def __init__(self, owner: QWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._owner = owner
        self._duration = 0.0
        self._pos = 0.0
        self._buffered = 0.0
        self._chapters: list[dict[str, Any]] = []
        self._dragging = False
        self._hover_ratio: float | None = None
        self._media_path = ""
        self._sprite_pm: QPixmap | None = None
        self._sprite_cols = 0
        self._sprite_rows = 0
        self._sprite_interval = 0.0
        self._accent = QColor(accent_hex("ios"))
        self._preview_cache = FramePreviewCache(self, debounce_ms=100)
        self._preview_cache.frame_ready.connect(self._on_frame_ready)
        self._bubble = _SeekHoverBubble(owner)
        self._last_hover_global: QPoint | None = None
        self._last_hover_sec: float = 0.0
        self._thumb_scale = 1.0
        self._motion_enabled = True
        self._thumb_anim = QPropertyAnimation(self, b"thumbScale", self)

    def _get_thumb_scale(self) -> float:
        return self._thumb_scale

    def _set_thumb_scale(self, val: float) -> None:
        v = max(0.85, min(1.3, float(val)))
        if abs(v - self._thumb_scale) > 0.005:
            self._thumb_scale = v
            self.update()

    thumbScale = Property(float, _get_thumb_scale, _set_thumb_scale)

    def _anim_thumb(self, target: float) -> None:
        if not self._motion_enabled:
            self._thumb_anim.stop()
            self._thumb_scale = target
            self.update()
            return
        self._thumb_anim.stop()
        self._thumb_anim.setDuration(120)
        self._thumb_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._thumb_anim.setStartValue(self._thumb_scale)
        self._thumb_anim.setEndValue(target)
        self._thumb_anim.start()

    def set_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._accent = QColor(tokens.accent)
        self._motion_enabled = tokens.effective_motion
        self._bubble.apply_video_tokens(tokens)
        self.update()

    def shutdown(self) -> None:
        self._bubble.hide_immediately()
        self._preview_cache.shutdown()

    def hide_preview(self) -> None:
        self._hover_ratio = None
        self._last_hover_global = None
        self._preview_cache.cancel_pending()
        self._bubble.hide_immediately()

    def set_media_path(self, path: str) -> None:
        self._media_path = path or ""
        self._preview_cache.set_media_path(self._media_path)

    def set_duration(self, dur: float) -> None:
        self._duration = max(0.0, float(dur))
        self.update()

    def set_position(self, pos: float) -> None:
        if not self._dragging:
            new_p = max(0.0, float(pos))
            if self._duration > 0.0:
                px_delta = abs(new_p - self._pos) / self._duration * max(1, self.width() - 22)
                if px_delta < 0.25 and abs(new_p - self._pos) < 0.25:
                    return
            self._pos = new_p
            self.update()

    def set_buffered(self, buf_ratio: float) -> None:
        self._buffered = max(0.0, min(1.0, float(buf_ratio)))
        self.update()

    def set_chapters(self, chapters: list[dict[str, Any]]) -> None:
        self._chapters = [c for c in (chapters or []) if isinstance(c, dict) and isinstance(c.get("time"), (int, float))]
        self.update()

    def set_sprite_sheet(self, path: str, cols: int, rows: int, interval: float) -> None:
        self._sprite_pm = None
        if path and cols > 0 and rows > 0 and interval > 0:
            pm = QPixmap(path)
            if not pm.isNull():
                self._sprite_pm = pm
                self._sprite_cols = cols
                self._sprite_rows = rows
                self._sprite_interval = interval

    def _chapter_name_at(self, secs: float) -> str:
        cur = ""
        for ch in sorted(self._chapters, key=lambda c: float(c.get("time", 0.0))):
            if secs >= float(ch.get("time", 0.0)):
                cur = str(ch.get("title") or "")
        return cur

    def _sprite_thumb_at(self, secs: float) -> QPixmap | None:
        if self._sprite_pm is None or self._sprite_interval <= 0:
            return None
        idx = int(secs / self._sprite_interval)
        max_idx = self._sprite_cols * self._sprite_rows - 1
        if max_idx < 0:
            return None
        idx = max(0, min(max_idx, idx))
        tw = self._sprite_pm.width() // self._sprite_cols
        th = self._sprite_pm.height() // self._sprite_rows
        if tw <= 0 or th <= 0:
            return None
        return self._sprite_pm.copy((idx % self._sprite_cols) * tw, (idx // self._sprite_cols) * th, tw, th)

    def _ratio_at(self, x: float) -> float:
        pad = 11.0
        span = max(1.0, float(self.width()) - pad * 2.0)
        return max(0.0, min(1.0, (x - pad) / span))

    def _on_frame_ready(self, path: str, bucket_sec: float, pm_obj: object) -> None:
        if (
            self._hover_ratio is None
            or self._last_hover_global is None
            or path != self._media_path
            or FramePreviewCache.bucket_for_time(self._last_hover_sec) != FramePreviewCache.bucket_for_time(bucket_sec)
        ):
            return
        pm = pm_obj if isinstance(pm_obj, QPixmap) else None
        if pm is not None:
            self._bubble.show_preview(
                self._last_hover_global,
                self._last_hover_sec,
                self._chapter_name_at(self._last_hover_sec),
                pm,
            )

    def _update_hover(self, x: float) -> None:
        if self._duration <= 0.0:
            self._bubble.hide()
            return
        r = self._ratio_at(x)
        self._hover_ratio = r
        secs = r * self._duration
        self._last_hover_sec = secs
        gp = self.mapToGlobal(QPoint(int(round(x)), 0))
        self._last_hover_global = gp
        thumb = self._sprite_thumb_at(secs)
        if thumb is None:
            thumb = self._preview_cache.request_frame(self._media_path, secs)
        self._bubble.show_preview(gp, secs, self._chapter_name_at(secs), thumb)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0.0:
            self._dragging = True
            self._pos = self._ratio_at(event.position().x()) * self._duration
            self.user_interacted.emit()
            self._update_hover(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.user_interacted.emit()
        if self._dragging and self._duration > 0.0:
            self._pos = self._ratio_at(event.position().x()) * self._duration
        self._update_hover(event.position().x())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            if self._duration > 0.0:
                self.seek_requested.emit(self._ratio_at(event.position().x()) * self._duration)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event: QEvent) -> None:
        self._anim_thumb(1.14)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover_ratio = None
        self._last_hover_global = None
        self._preview_cache.cancel_pending()
        self._bubble.hide_immediately()
        if not self._dragging:
            self._anim_thumb(1.0)
        self.update()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._preview_cache.cancel_pending()
        self._bubble.hide_immediately()
        super().hideEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)

        pad = 11.0
        track_w = max(8.0, float(self.width()) - pad * 2.0)
        cy = float(self.height()) * 0.5
        bar_h = 8.0
        top = cy - bar_h * 0.5
        ratio = max(0.0, min(1.0, (self._pos / self._duration) if self._duration > 0 else 0.0))
        played_x = pad + track_w * ratio
        buf_x = pad + track_w * max(ratio, self._buffered)

        # Build chapter segments with 3px gaps
        cuts: list[float] = [0.0]
        if self._duration > 0.0 and self._chapters:
            for ch in sorted(self._chapters, key=lambda c: float(c.get("time", 0.0))):
                ct = float(ch.get("time", 0.0))
                if 0.02 * self._duration < ct < 0.98 * self._duration:
                    cuts.append(ct / self._duration)
        cuts.append(1.0)
        gap = 3.0

        for i in range(len(cuts) - 1):
            x0 = pad + cuts[i] * track_w + (gap * 0.5 if i > 0 else 0.0)
            x1 = pad + cuts[i + 1] * track_w - (gap * 0.5 if i < len(cuts) - 2 else 0.0)
            if x1 <= x0 + 1.0:
                continue
            seg_r = QRectF(x0, top, x1 - x0, bar_h)
            seg_path = QPainterPath()
            seg_path.addRoundedRect(seg_r, bar_h * 0.5, bar_h * 0.5)
            p.fillPath(seg_path, _ink(40 if _GLASS_LIGHT[0] else 48))

            # Buffered slice (28% white)
            if buf_x > x0 and self._buffered > 0.0:
                bx1 = min(x1, buf_x)
                p.save()
                p.setClipPath(seg_path)
                p.fillRect(QRectF(x0, top, bx1 - x0, bar_h), _ink(62 if _GLASS_LIGHT[0] else 72))
                p.restore()

            # Played slice (accent blue with smooth rounded glow — no rectangular box around left cap)
            if played_x > x0:
                px1 = min(x1, played_x)
                glow = QColor(self._accent)
                glow.setAlpha(58)
                gr = QRectF(x0 - 1.0, top - 2.0, (px1 - x0) + 2.0, bar_h + 4.0)
                p.setBrush(glow)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(gr, gr.height() * 0.5, gr.height() * 0.5)
                p.save()
                p.setClipPath(seg_path)
                p.fillRect(QRectF(x0, top, px1 - x0, bar_h), self._accent)
                p.restore()

        # 22px white thumb with translucent halo (expands smoothly on hover/drag)
        halo_r = 14.0 * self._thumb_scale
        core_r = 11.0 * (0.94 + 0.06 * self._thumb_scale)
        halo_a = int(round(52 + 28 * max(0.0, self._thumb_scale - 1.0) * 6.0))
        p.setBrush(_ink(halo_a // 2) if _GLASS_LIGHT[0] else QColor(255, 255, 255, halo_a))
        p.drawEllipse(QPointF(played_x, cy), halo_r, halo_r)
        if _GLASS_LIGHT[0]:
            p.setPen(QPen(QColor(15, 17, 21, 60), 1.0))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(played_x, cy), core_r, core_r)
        p.end()


class IosScrimOverlay(_OwnedGlassWindow):
    """Subtle top (55% black) and bottom (70% black) gradient scrim shown behind floating controls."""

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, corner="none", transparent_for_mouse=True, apply_dwm=False)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        w, h = float(self.width()), float(self.height())
        if _GLASS_LIGHT[0]:
            top_g = QLinearGradient(0.0, 0.0, 0.0, min(140.0, h * 0.25))
            top_g.setColorAt(0.0, QColor(255, 255, 255, 64))
            top_g.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(0.0, 0.0, w, min(140.0, h * 0.25)), top_g)
            bot_h = min(220.0, h * 0.34)
            bot_g = QLinearGradient(0.0, h - bot_h, 0.0, h)
            bot_g.setColorAt(0.0, QColor(255, 255, 255, 0))
            bot_g.setColorAt(1.0, QColor(255, 255, 255, 72))
            p.fillRect(QRectF(0.0, h - bot_h, w, bot_h), bot_g)
            p.end()
            return
        top_g = QLinearGradient(0.0, 0.0, 0.0, min(140.0, h * 0.25))
        top_g.setColorAt(0.0, QColor(0, 0, 0, 96))  # lighter translucent scrim
        top_g.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0.0, 0.0, w, min(140.0, h * 0.25)), top_g)

        bot_h = min(220.0, h * 0.34)
        bot_g = QLinearGradient(0.0, h - bot_h, 0.0, h)
        bot_g.setColorAt(0.0, QColor(0, 0, 0, 0))
        bot_g.setColorAt(1.0, QColor(0, 0, 0, 128))
        p.fillRect(QRectF(0.0, h - bot_h, w, bot_h), bot_g)
        p.end()


class IosTopBar(_OwnedGlassWindow):
    """Floating top glass capsules: [Thumb + Clean Title]  [Output Device | Effects]."""

    output_device_clicked = Signal()
    effects_clicked = Signal()

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, material="bar", corner="round", apply_dwm=False)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        # Title capsule: miniature thumb + clean title + subtitle
        self.title_cap = OwnedGlassCard(material="bar", parent=self)
        self.title_cap.setFixedHeight(44)
        self.title_cap.setMaximumWidth(340)
        tl = QHBoxLayout(self.title_cap)
        tl.setContentsMargins(8, 5, 16, 5)
        tl.setSpacing(10)
        self.thumb_lbl = QLabel()
        self.thumb_lbl.setFixedSize(28, 28)
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setStyleSheet("background: rgba(255,255,255,28); border-radius: 7px;")
        self.thumb_lbl.hide()
        tt = QVBoxLayout()
        tt.setSpacing(0)
        self.lbl_title = QLabel("Untitled Video")
        self.lbl_title.setFont(ui_font(13, QFont.Weight.Bold))
        self.lbl_title.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")
        self.lbl_sub = QLabel("")
        self.lbl_sub.setFont(ui_font(10, QFont.Weight.Medium))
        self.lbl_sub.setStyleSheet("color: rgba(255,255,255,180); background: transparent; border: none;")
        tt.addWidget(self.lbl_title)
        tt.addWidget(self.lbl_sub)
        tl.addWidget(self.thumb_lbl)
        tl.addLayout(tt)

        # Right capsule: Audio Output Device switcher (NO Cast!) and QE (Quick Effects)
        self.right_cap = OwnedGlassCard(material="bar", parent=self)
        self.right_cap.setFixedHeight(44)
        rl = QHBoxLayout(self.right_cap)
        rl.setContentsMargins(6, 4, 6, 4)
        rl.setSpacing(4)
        self.btn_output = _IosIconBtn("headphones", size=(34, 34), icon_size=16, parent=self.right_cap)
        self.btn_output.setToolTip("Audio Output Device")
        self.btn_effects = _IosIconBtn("", "QE", size=(40, 34), parent=self.right_cap)
        self.btn_effects.setMinimumWidth(40)
        self.btn_effects.setFont(ui_font(12, QFont.Weight.Bold))
        self.btn_effects.setToolTip("Quick Effects (Ctrl+E)")
        rl.addWidget(self.btn_output)
        rl.addWidget(self.btn_effects)

        root.addWidget(self.title_cap)
        root.addStretch(1)
        root.addWidget(self.right_cap)

        self._last_raw_title: str = ""
        self._last_sub: str = ""
        self._thumb_pm: QPixmap | None = None

        self.btn_output.clicked.connect(self.output_device_clicked.emit)
        self.btn_effects.clicked.connect(self.effects_clicked.emit)

    def set_track_info(
        self,
        raw_title: str,
        subtitle: str = "",
        thumb_pm: QPixmap | None = None,
        *,
        clear_thumb: bool = False,
    ) -> None:
        clean = clean_video_title(raw_title)
        if clean != self._last_raw_title:
            self._last_raw_title = clean
            el = QFontMetrics(self.lbl_title.font()).elidedText(clean, Qt.TextElideMode.ElideRight, 320)
            self.lbl_title.setText(el)
        if subtitle or clear_thumb:
            if subtitle != self._last_sub:
                self._last_sub = subtitle
                self.lbl_sub.setText(subtitle)
                self.lbl_sub.setVisible(bool(subtitle))
        if clear_thumb:
            self._thumb_pm = None
            self.thumb_lbl.setPixmap(QPixmap())
            self.thumb_lbl.hide()
        elif thumb_pm is not None and not thumb_pm.isNull():
            self._thumb_pm = thumb_pm
            rounded = QPixmap(28, 28)
            rounded.fill(Qt.GlobalColor.transparent)
            pt = QPainter(rounded)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(QRectF(0.0, 0.0, 28.0, 28.0), 7.0, 7.0)
            pt.setClipPath(path)
            pt.drawPixmap(0, 0, thumb_pm.scaled(28, 28, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
            pt.end()
            self.thumb_lbl.setPixmap(rounded)
            self.thumb_lbl.show()
        if self.isVisible():
            QTimer.singleShot(0, self._sync_window_region)

    def set_output_device_tooltip(self, device_name: str, is_speaker: bool = False) -> None:
        self.btn_output.set_icon_name("speaker" if is_speaker else "headphones")
        self.btn_output.setToolTip(f"Audio Output: {device_name or 'System Default'}")

    def _sync_dwm(self) -> None:
        # Force DWMWCP_DONOTROUND + no border + no backdrop on the transparent multi-capsule container HWND.
        if not self.isWindow():
            return
        apply_overlay_dwm_backdrop(
            int(self.winId()),
            dark=True,
            mode="none",
            corner="none",
            enabled=False,
            extend_frame=False,
        )

    def _sync_window_region(self) -> None:
        if not self.isVisible() or self.width() <= 0 or self.height() <= 0:
            return
        rects: list[tuple[int, int, int, int, float]] = []
        bar_r = float(self._tokens.bar_radius)
        for cap in (self.title_cap, self.right_cap):
            if cap.isVisible() and cap.width() > 0 and cap.height() > 0:
                g = cap.geometry()
                rad = min(bar_r, min(float(g.width()), float(g.height())) * 0.49)
                rects.append((g.x(), g.y(), g.width(), g.height(), rad))
        apply_rounded_rects_region(int(self.winId()), rects, self.devicePixelRatioF())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_dwm()
        self._sync_window_region()
        QTimer.singleShot(0, self._sync_window_region)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_window_region()

    def position_over_area(self, area: QRect) -> QRect:
        w = max(320, area.width() - 40)
        r = QRect(area.x() + 20, area.y() + 20, w, 46)
        self.setGeometry(r)
        if self.isVisible():
            QTimer.singleShot(0, self._sync_window_region)
        return r


class IosBottomDock(_OwnedGlassWindow):
    """Centered Liquid Glass dock (radius 30, max-width 1080px, 24px from bottom)."""

    play_pause_clicked = Signal()
    prev_clicked = Signal()
    next_clicked = Signal()
    chapter_clicked = Signal(int)  # -1 back, 1 forward
    wind_started = Signal(int)
    wind_ended = Signal()
    seek_requested = Signal(float)
    volume_changed = Signal(int)
    mute_clicked = Signal()
    speed_clicked = Signal()
    subtitles_clicked = Signal()
    effects_clicked = Signal()
    status_badge_clicked = Signal()
    pip_clicked = Signal()
    fullscreen_clicked = Signal()

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, material="bar", corner="round")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.card = OwnedGlassCard(material="bar", parent=self)
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(20, 14, 20, 14)
        cl.setSpacing(6)

        self.seek_bar = ChapterSeekBar(owner=owner, parent=self.card)
        self.seek_bar.seek_requested.connect(self.seek_requested.emit)
        self.seek_bar.user_interacted.connect(self.user_interacted.emit)
        cl.addWidget(self.seek_bar)

        t_row = QHBoxLayout()
        self.lbl_elapsed = QLabel("00:00")
        self.lbl_elapsed.setFont(ui_font(11, QFont.Weight.DemiBold, tabular=True))
        self.lbl_elapsed.setStyleSheet("color: rgba(255,255,255,205); background: transparent; border: none;")
        self.lbl_rem = QLabel("-00:00")
        self.lbl_rem.setFont(ui_font(11, QFont.Weight.DemiBold, tabular=True))
        self.lbl_rem.setStyleSheet("color: rgba(255,255,255,205); background: transparent; border: none;")
        t_row.addWidget(self.lbl_elapsed)
        t_row.addStretch(1)
        t_row.addWidget(self.lbl_rem)
        cl.addLayout(t_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.btn_prev = _IosIconBtn("prev", size=(34, 34), icon_size=16, parent=self.card)
        self.btn_back = _IosIconBtn("rewind", size=(34, 34), icon_size=18, parent=self.card)
        self.btn_play = _IosPlayCircleBtn(self.card)
        self.btn_forward = _IosIconBtn("forward", size=(34, 34), icon_size=18, parent=self.card)
        self.btn_next = _IosIconBtn("next", size=(34, 34), icon_size=16, parent=self.card)
        for b, tip in ((self.btn_prev, TIP_PREV), (self.btn_back, TIP_BACK), (self.btn_forward, TIP_FORWARD), (self.btn_next, TIP_NEXT)):
            name_key(b, tip)

        self.btn_chip_res = QPushButton("4K")
        self.btn_chip_hdr = QPushButton("SDR")
        self.btn_chip_aud = QPushButton("AAC Stereo · 44.1 kHz")
        self.btn_chip_aud.setMaximumWidth(230)
        for ch in (self.btn_chip_res, self.btn_chip_hdr, self.btn_chip_aud):
            ch.setFixedHeight(24)
            ch.setFont(ui_font(11, QFont.Weight.DemiBold, tabular=True))
            ch.setCursor(Qt.CursorShape.PointingHandCursor)
            ch.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,22); border: 1px solid rgba(255,255,255,38); "
                "border-radius: 12px; color: #FFFFFF; padding: 0 9px; }"
                "QPushButton:hover { background: rgba(255,255,255,42); }"
            )
            ch.clicked.connect(self.status_badge_clicked.emit)

        self.btn_speed = _IosIconBtn("", "1.0×", size=(48, 32), parent=self.card)
        self.btn_speed.setToolTip("Playback Speed")
        self.btn_subs = _IosIconBtn("subtitles", size=(34, 34), icon_size=16, parent=self.card)
        self.btn_subs.setToolTip("Cycle Subtitles (S)")
        self.btn_eq = _IosIconBtn("sliders", size=(34, 34), icon_size=16, parent=self.card)
        self.btn_eq.setToolTip("Audio EQ & Effects (Ctrl+E)")
        self.btn_mute = _IosIconBtn("volume", size=(32, 32), icon_size=16, parent=self.card)
        self.btn_mute.setToolTip("Mute (M)")
        self.vol_slider = QSlider(Qt.Orientation.Horizontal, self.card)
        self.vol_slider.setRange(0, 200)
        self.vol_slider.setValue(100)
        self.vol_slider.setFixedWidth(84)
        self.vol_slider.setStyleSheet(
            "QSlider::groove:horizontal { background: rgba(255,255,255,68); height: 4px; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #FFFFFF; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #FFFFFF; border: none; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }"
        )
        self.btn_pip = _IosIconBtn("pip", size=(34, 34), icon_size=16, parent=self.card)
        self.btn_pip.setToolTip("Picture-in-Picture")
        self.btn_fs = _IosIconBtn("fullscreen", size=(34, 34), icon_size=16, parent=self.card)
        self.btn_fs.setToolTip("Fullscreen (F)")

        ctrl_row.addWidget(self.btn_play)
        ctrl_row.addWidget(self.btn_prev)
        ctrl_row.addWidget(self.btn_back)
        ctrl_row.addWidget(self.btn_forward)
        ctrl_row.addWidget(self.btn_next)
        ctrl_row.addSpacing(8)
        ctrl_row.addWidget(self.btn_chip_res)
        ctrl_row.addWidget(self.btn_chip_hdr)
        ctrl_row.addWidget(self.btn_chip_aud)
        ctrl_row.addStretch(1)
        ctrl_row.addWidget(self.btn_speed)
        ctrl_row.addWidget(self.btn_subs)
        ctrl_row.addWidget(self.btn_eq)
        ctrl_row.addWidget(self.btn_mute)
        ctrl_row.addWidget(self.vol_slider)
        ctrl_row.addWidget(self.btn_pip)
        ctrl_row.addWidget(self.btn_fs)
        cl.addLayout(ctrl_row)

        root.addWidget(self.card)

        self.btn_prev.clicked.connect(self.prev_clicked.emit)
        self.hold_keys = wire_back_and_forward(self, self.btn_back, self.btn_forward, self.chapter_clicked)
        self.btn_play.clicked.connect(self.play_pause_clicked.emit)
        self.btn_next.clicked.connect(self.next_clicked.emit)
        self.btn_speed.clicked.connect(self.speed_clicked.emit)
        self.btn_subs.clicked.connect(self.subtitles_clicked.emit)
        self.btn_eq.clicked.connect(self.effects_clicked.emit)
        self.btn_mute.clicked.connect(self.mute_clicked.emit)
        self.vol_slider.valueChanged.connect(self.volume_changed.emit)
        self.btn_pip.clicked.connect(self.pip_clicked.emit)
        self.btn_fs.clicked.connect(self.fullscreen_clicked.emit)

    def apply_video_tokens(self, tokens: VideoStyleTokens, *, allow_topmost: bool | None = None) -> None:
        super().apply_video_tokens(tokens, allow_topmost=allow_topmost)
        self.seek_bar.set_video_tokens(tokens)

    def is_pointer_busy(self) -> bool:
        return bool(self.underMouse() or self.seek_bar._dragging or self.vol_slider.isSliderDown())

    def fade_out_slide(self, *, slide_dy: int = 8, duration_ms: int = 200) -> None:
        self.seek_bar.hide_preview()
        super().fade_out_slide(slide_dy=slide_dy, duration_ms=duration_ms)

    def hide_immediately(self) -> None:
        self.seek_bar.hide_preview()
        super().hide_immediately()

    def set_paused_state(self, paused: bool) -> None:
        self.btn_play.set_paused(bool(paused), animate=self.isVisible())

    def sync_state(self, *, pos: float, dur: float, paused: bool, volume: float, muted: bool, speed: float = 1.0, fullscreen: bool = False) -> None:
        self.seek_bar.set_duration(dur)
        self.seek_bar.set_position(pos)
        rem = max(0.0, dur - pos)
        el_txt = format_timestamp(pos)
        if self.lbl_elapsed.text() != el_txt:
            self.lbl_elapsed.setText(el_txt)
        rm_txt = f"-{format_timestamp(rem)}" if dur > 0 else "00:00"
        if self.lbl_rem.text() != rm_txt:
            self.lbl_rem.setText(rm_txt)
        self.btn_play.set_paused(paused, animate=self.isVisible())
        self.btn_mute.set_icon_name("mute" if muted or volume <= 0 else "volume")
        if not self.vol_slider.isSliderDown():
            vol_i = int(round(volume))
            if self.vol_slider.value() != vol_i:
                self.vol_slider.blockSignals(True)
                self.vol_slider.setValue(vol_i)
                self.vol_slider.blockSignals(False)
        sp_txt = f"{speed:g}×"
        if self.btn_speed.text() != sp_txt:
            self.btn_speed.setText(sp_txt)
        self.btn_fs.set_icon_name("exit_fullscreen" if fullscreen else "fullscreen")

    def set_format_chips_from_badge(self, badge_txt: str) -> None:
        parts = [x.strip() for x in (badge_txt or "").split("|")]
        res = (parts[0] if len(parts) > 0 and parts[0] else "SDR").upper()
        hdr = parts[1] if len(parts) > 1 and parts[1] else "SDR"
        aud = parts[2] if len(parts) > 2 else ""
        sr = parts[3] if len(parts) > 3 else ""
        self.btn_chip_res.setText(res if res != "NO MEDIA" else "-")
        self.btn_chip_hdr.setText(hdr)
        aud_joined = " · ".join(x for x in (aud, sr) if x and x != "-")
        self.btn_chip_aud.setText(aud_joined or "-")
        self.btn_chip_aud.setVisible(bool(aud_joined))

    def position_over_area(self, area: QRect) -> QRect:
        w = min(1080, max(540, area.width() - 48))
        h = 128
        x = area.x() + (area.width() - w) // 2
        y = area.y() + area.height() - h - 24
        r = QRect(x, y, w, h)
        self.setGeometry(r)
        return r


class IosMenuCapsule(_OwnedGlassWindow):
    """Floating segmented glass capsule replacing permanent QMenuBar in iOS Liquid Glass mode."""

    category_clicked = Signal(str, object)  # name, anchor QWidget

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, material="bar", corner="round")
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.card = OwnedGlassCard(material="bar", parent=self)
        self.card.setFixedHeight(44)
        lay = QHBoxLayout(self.card)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(2)
        self._buttons: dict[str, _IosIconBtn] = {}
        for name in ("Media", "Playback", "Audio", "Video", "Subtitle", "Tools", "View", "Defaults", "Personalise", "Help"):
            btn = _IosIconBtn("", name, size=(50, 32), parent=self.card)
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setFont(ui_font(12, QFont.Weight.DemiBold))
            btn.clicked.connect(lambda _c=False, n=name, b=btn: self.category_clicked.emit(n, b))
            lay.addWidget(btn)
            self._buttons[name] = btn
        root.addWidget(self.card)

    def set_active_name(self, name: str) -> None:
        for k, b in self._buttons.items():
            b.blockSignals(True)
            b.setChecked(k == name)
            b.blockSignals(False)

    # Width reserved on each side of the top row for the title capsule (left) and the
    # output/effects/more capsule (right) of IosTopBar.
    _TOP_ROW_SIDE_RESERVE = 440

    def _sync_window_region(self) -> None:
        if not self._apply_dwm or not self.isVisible() or self.card.width() <= 0 or self.card.height() <= 0:
            return
        g = self.card.geometry()
        rad = min(float(self._tokens.bar_radius), min(float(g.width()), float(g.height())) * 0.49)
        apply_rounded_rects_region(
            int(self.winId()),
            [(g.x(), g.y(), g.width(), g.height(), rad)],
            self.devicePixelRatioF(),
        )

    def position_over_area(
        self,
        area: QRect,
        *,
        left_reserved: int | None = None,
        right_reserved: int | None = None,
    ) -> QRect:
        self.adjustSize()
        natural_w = max(460, self.card.sizeHint().width())
        w = min(max(460, area.width() - 40), natural_w)
        # Match IosTopBar's exact y (area.y() + 20) and height (46, inner card 44) so all 3 capsules sit level.
        y = area.y() + 20
        x = area.x() + (area.width() - w) // 2
        if left_reserved is not None and right_reserved is not None:
            left_edge = area.x() + 20 + max(0, int(left_reserved)) + 12
            right_edge = area.right() - 20 - max(0, int(right_reserved)) - 12
            avail_mid = right_edge - left_edge
            if w <= avail_mid:
                # Prefer true window center if it fits between the two side capsules; otherwise center inside the gap.
                if x < left_edge or x + w > right_edge:
                    x = left_edge + (avail_mid - w) // 2
            else:
                y = area.y() + 72
        elif area.width() - w < 2 * self._TOP_ROW_SIDE_RESERVE:
            y = area.y() + 72
        r = QRect(x, y, w, 46)
        self.setGeometry(r)
        if self.isVisible():
            QTimer.singleShot(0, self._sync_window_region)
        return r


class _KeycapRow(QPushButton):
    """38px Liquid Glass dropdown row with line icon, label, and keycap shortcut badge."""

    def __init__(self, icon_name: str, label: str, shortcut: str = "", has_submenu: bool = False, checked: bool = False, enabled: bool = True, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._ico = icon_name
        self._label = label
        self._shortcut = shortcut
        self._has_sub = has_submenu
        self._checked = checked
        self._hovered = False
        self._hover_prog = 0.0
        self._motion_enabled = True
        self.setAccessibleName(label)
        if checked:
            self.setAccessibleDescription("selected")
        self.setEnabled(bool(enabled))
        self.setFixedHeight(36)
        self.setMinimumWidth(250)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        self._hover_anim = QPropertyAnimation(self, b"hoverProgress", self)

    def _get_hover_prog(self) -> float:
        return self._hover_prog

    def _set_hover_prog(self, val: float) -> None:
        v = max(0.0, min(1.0, float(val)))
        if abs(v - self._hover_prog) > 0.005:
            self._hover_prog = v
            self.update()

    hoverProgress = Property(float, _get_hover_prog, _set_hover_prog)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)

    @property
    def has_submenu(self) -> bool:
        return self._has_sub

    def set_pointed(self, on: bool) -> None:
        """Highlight from the arrow keys, the same as under the mouse."""
        self._hover_anim.stop()
        self._set_hover_prog(1.0 if on else 0.0)

    def enterEvent(self, event) -> None:
        self._hovered = True
        if self._motion_enabled:
            self._hover_anim.stop()
            self._hover_anim.setDuration(110)
            self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._hover_anim.setStartValue(self._hover_prog)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        else:
            self._hover_prog = 1.0
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        if self._motion_enabled:
            self._hover_anim.stop()
            self._hover_anim.setDuration(150)
            self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._hover_anim.setStartValue(self._hover_prog)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        else:
            self._hover_prog = 0.0
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        r = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        if self._hover_prog > 0.01:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_ink(int(round((22 if _GLASS_LIGHT[0] else 30) * self._hover_prog))))
            p.drawRoundedRect(r.adjusted(1.0, 1.0, -1.0, -1.0), 10.0, 10.0)
        ico_name = self._ico or ""
        if ico_name.startswith(ICON_PREFIX):
            marble = palette_by_id(ico_name.removeprefix(ICON_PREFIX))
            paint_marble(p, QPointF(20.0, r.center().y()), 18.0, marble, selected=self._checked)
        elif self._checked or ico_name:
            ico_name = "check" if self._checked else ico_name
            draw_line_icon(
                p,
                ico_name,
                QRectF(12.0, r.center().y() - 8.0, 16.0, 16.0),
                ("#0A84FF" if _GLASS_LIGHT[0] else accent_hex("ios")) if self._checked else _ink_css(215),
                stroke=1.8,
            )
        left_x = 38.0 if ico_name else 14.0
        p.setFont(ui_font(12, QFont.Weight.Medium))
        p.setPen(_ink(255))
        right_pad = 28.0 if self._has_sub else 12.0
        if self._shortcut:
            sf = ui_font(10, QFont.Weight.Bold)
            kw = float(QFontMetrics(sf).horizontalAdvance(self._shortcut) + 14)
            kr = QRectF(r.right() - right_pad - kw, r.center().y() - 10.0, kw, 20.0)
            p.setBrush(_ink(18 if _GLASS_LIGHT[0] else 24))
            p.setPen(QPen(_ink(36 if _GLASS_LIGHT[0] else 42), 1.0))
            p.drawRoundedRect(kr, 6.0, 6.0)
            p.setFont(sf)
            p.setPen(_ink(210))
            p.drawText(kr, Qt.AlignmentFlag.AlignCenter, self._shortcut)
            right_pad += kw + 10.0
        if self._has_sub:
            draw_line_icon(p, "chevron_right", QRectF(r.right() - 22.0, r.center().y() - 7.0, 14.0, 14.0), _ink_css(170), stroke=1.8)
        lbl_font = ui_font(12, QFont.Weight.Medium)
        p.setFont(lbl_font)
        p.setPen(_ink(255 if self.isEnabled() else 110))
        avail_w = max(20.0, r.width() - left_x - right_pad)
        disp_lbl = QFontMetrics(lbl_font).elidedText(self._label, Qt.TextElideMode.ElideRight, int(avail_w))
        p.drawText(QRectF(left_x, r.top(), avail_w, r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, disp_lbl)
        p.end()


class IosGlassMenuPopup(_OwnedGlassWindow):
    """Part B glass-dim dropdown menu (radius 22, 8px pad, 4x2 Speed grid, side-by-side Mark In/Out)."""

    about_to_close = Signal()

    def __init__(self, owner: QWidget | None, *, title: str = "") -> None:
        super().__init__(owner, material="menu", corner="round")
        # Use non-grabbing Tool flags on both root and submenus so nested submenu clicks
        # on Windows never get swallowed by a parent Popup pointer grab before release.
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.reset_dwm_key()
        self._sub_popup: IosGlassMenuPopup | None = None
        self._parent_popup: IosGlassMenuPopup | None = None
        self._outside_filter_installed = False
        self._key_row: _KeycapRow | None = None  # row reached with the arrow keys
        self._closing_chain = False
        self._dismissed_by_action = False
        self._dismissed_by_switch = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.card = OwnedGlassCard(material="menu", parent=self)
        self._lay = QVBoxLayout(self.card)
        self._lay.setContentsMargins(8, 8, 8, 8)
        self._lay.setSpacing(2)
        if title:
            hl = QLabel(title.upper())
            hl.setFont(ui_font(10, QFont.Weight.Bold))
            hl.setStyleSheet("color: rgba(255,255,255,140); padding: 4px 10px 2px 10px; background: transparent; border: none;")
            self._lay.addWidget(hl)
        root.addWidget(self.card)

    def _root_popup(self) -> "IosGlassMenuPopup":
        cur: IosGlassMenuPopup = self
        while cur._parent_popup is not None:
            cur = cur._parent_popup
        return cur

    def _contains_global_in_chain(self, gpos: QPoint) -> bool:
        cur: IosGlassMenuPopup | None = self
        while cur is not None:
            if cur.isVisible() and cur.frameGeometry().contains(gpos):
                return True
            cur = cur._sub_popup
        return False

    def _close_chain(self) -> None:
        root_pop = self._root_popup()
        if root_pop._closing_chain:
            return
        root_pop._closing_chain = True
        root_pop._remove_outside_filter()
        root_pop.close()

    def _install_outside_filter(self) -> None:
        if self._parent_popup is not None or self._outside_filter_installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._outside_filter_installed = True

    def _remove_outside_filter(self) -> None:
        if not self._outside_filter_installed:
            return
        self._outside_filter_installed = False
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._install_outside_filter()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if self._parent_popup is None and self.isVisible() and not self._closing_chain:
            et = event.type()
            if et == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
                gpos = event.globalPosition().toPoint()
                if not self._contains_global_in_chain(gpos):
                    self._close_chain()
            elif et == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if event.key() == Qt.Key.Key_Escape:
                    self._close_chain()
                    event.accept()
                    return True
                if event.key() in self._NAV_KEYS and self._deepest()._navigate(event.key()):
                    event.accept()
                    return True
            elif et == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent):
                if event.key() in self._NAV_KEYS and not event.modifiers():
                    event.accept()  # arrows move in the open menu instead of seeking in the video
                    return True
            elif et == QEvent.Type.ApplicationDeactivate:
                self._close_chain()
        return super().eventFilter(watched, event)

    # ---- keyboard: these menus never take the focus from the player, so the keys are read here ----

    _NAV_KEYS = (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter)

    def _deepest(self) -> "IosGlassMenuPopup":
        cur: IosGlassMenuPopup = self
        while cur._sub_popup is not None and cur._sub_popup.isVisible():
            cur = cur._sub_popup
        return cur

    def _navigate(self, key: int) -> bool:
        rows = [r for r in self.findChildren(_KeycapRow) if r.isEnabled() and r.isVisible()]
        if not rows:
            return False
        at = rows.index(self._key_row) if self._key_row in rows else -1
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = 1 if key == Qt.Key.Key_Down else -1
            self._point_at(rows[(at + step) % len(rows)] if at >= 0 else rows[0 if step > 0 else -1])
        elif key == Qt.Key.Key_Left:
            if self._parent_popup is None:
                return at >= 0
            parent = self._parent_popup
            parent._sub_popup = None
            self.close()
            self.deleteLater()
        elif at >= 0 and (key != Qt.Key.Key_Right or rows[at].has_submenu):
            row = rows[at]
            row.click()
            if row.has_submenu and self._sub_popup is not None:
                self._sub_popup._navigate(Qt.Key.Key_Down)
        else:
            return at >= 0
        return True

    def _point_at(self, row: "_KeycapRow") -> None:
        if self._key_row is not None:
            self._key_row.set_pointed(False)
        self._key_row = row
        row.set_pointed(True)
        QAccessible.updateAccessibility(QAccessibleEvent(row, QAccessible.Event.Focus))

    def apply_video_tokens(self, tokens: VideoStyleTokens, *, allow_topmost: bool | None = None) -> None:
        super().apply_video_tokens(tokens, allow_topmost=allow_topmost)
        for row in self.findChildren(_KeycapRow):
            row.set_motion_enabled(tokens.effective_motion)

    def clamp_to_screen(self, desired_global: QPoint) -> QPoint:
        self.adjustSize()
        pw, ph = self.sizeHint().width(), self.sizeHint().height()
        scr = QApplication.screenAt(desired_global) or QApplication.primaryScreen()
        if scr is None:
            return desired_global
        b = scr.availableGeometry()
        x = max(b.x() + 8, min(desired_global.x(), b.right() - pw - 8))
        y = max(b.y() + 8, min(desired_global.y(), b.bottom() - ph - 8))
        return QPoint(x, y)

    def show_animated(self, desired_global: QPoint) -> None:
        pos = self.clamp_to_screen(desired_global)
        self.move(pos)
        if self._tokens.effective_motion:
            self.fade_in_slide(QRect(pos, self.sizeHint()), slide_dy=-4, duration_ms=135)
        else:
            self.setWindowOpacity(1.0)
            self.show()

    def add_header(self, text: str) -> None:
        hl = QLabel(text.upper())
        hl.setFont(ui_font(10, QFont.Weight.Bold))
        hl.setStyleSheet("color: rgba(255,255,255,135); padding: 6px 10px 2px 10px; background: transparent; border: none;")
        self._lay.addWidget(hl)

    def add_separator(self) -> None:
        sep = QFrame(self.card)
        sep.setFixedHeight(1)
        sep.setStyleSheet("background-color: rgba(255,255,255,26); margin: 4px 8px; border: none;")
        self._lay.addWidget(sep)

    def add_item(self, icon_name: str, label: str, shortcut: str = "", callback: Callable[[], Any] | None = None, *, checked: bool = False, enabled: bool = True, submenu_builder: Callable[[], "IosGlassMenuPopup"] | None = None) -> None:
        row = _KeycapRow(icon_name, label, shortcut, has_submenu=(submenu_builder is not None), checked=checked, enabled=enabled, parent=self.card)
        if not enabled:
            self._lay.addWidget(row)
            return
        if submenu_builder is not None:
            def _open_sub() -> None:
                if self._sub_popup is not None:
                    old_sub = self._sub_popup
                    self._sub_popup = None
                    old_sub.close()
                    old_sub.deleteLater()
                sub = submenu_builder()
                sub._parent_popup = self
                # Use non-grabbing Tool flags so opening a submenu never dismisses the parent on Windows
                sub.setWindowFlags(
                    Qt.WindowType.Tool
                    | Qt.WindowType.FramelessWindowHint
                    | Qt.WindowType.WindowDoesNotAcceptFocus
                    | Qt.WindowType.NoDropShadowWindowHint
                )
                sub.reset_dwm_key()
                sub.apply_video_tokens(self._tokens)
                self._sub_popup = sub
                gp = row.mapToGlobal(QPoint(row.width() + 6, -4))
                sub.adjustSize()
                scr = QApplication.screenAt(gp) or QApplication.primaryScreen()
                if scr is not None:
                    b = scr.availableGeometry()
                    if gp.x() + sub.sizeHint().width() > b.right() - 8:
                        gp.setX(max(b.x() + 8, row.mapToGlobal(QPoint(-sub.sizeHint().width() - 6, -4)).x()))
                    gp.setY(max(b.y() + 8, min(gp.y(), b.bottom() - sub.sizeHint().height() - 8)))
                sub.show_animated(gp)
                sub.raise_()
            row.clicked.connect(_open_sub)
        elif callback is not None:
            def _fire() -> None:
                self._root_popup()._dismissed_by_action = True
                self._close_chain()
                QTimer.singleShot(0, callback)
            row.clicked.connect(_fire)
        self._lay.addWidget(row)

    def add_trim_pair(self, on_in: Callable[[], Any], on_out: Callable[[], Any]) -> None:
        row = QHBoxLayout()
        row.setSpacing(6)
        b_in = QPushButton("Mark in  I")
        b_out = QPushButton("Mark out  O")
        for b, fn in ((b_in, on_in), (b_out, on_out)):
            b.setFixedHeight(34)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,20); border: 1px solid rgba(255,255,255,34); "
                "border-radius: 10px; color: #FFFFFF; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { background: rgba(255,255,255,40); }"
            )
            b.clicked.connect(lambda _c=False, f=fn: (setattr(self._root_popup(), "_dismissed_by_action", True), self._close_chain(), QTimer.singleShot(0, f)))
        row.addWidget(b_in, 1)
        row.addWidget(b_out, 1)
        self._lay.addLayout(row)

    def add_speed_grid(self, current_speed: float, keep_pitch: bool, on_speed: Callable[[float], Any], on_keep_pitch: Callable[[bool], Any]) -> None:
        big = QLabel(f"{current_speed:.2f}×")
        big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        big.setFont(ui_font(22, QFont.Weight.ExtraBold, tabular=True))
        big.setStyleSheet("color: #FFFFFF; padding: 4px 0; background: transparent; border: none;")
        self._lay.addWidget(big)

        grid = QGridLayout()
        grid.setSpacing(6)
        speeds = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)
        for i, spd in enumerate(speeds):
            sel = abs(current_speed - spd) < 0.01
            b = QPushButton(f"{spd:g}×")
            b.setFixedSize(62, 32)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if sel:
                b.setStyleSheet("QPushButton { background: #FFFFFF; color: #111827; border: none; border-radius: 10px; font-weight: 700; }")
            else:
                b.setStyleSheet("QPushButton { background: rgba(255,255,255,22); color: #FFFFFF; border: 1px solid rgba(255,255,255,34); border-radius: 10px; font-weight: 600; } QPushButton:hover { background: rgba(255,255,255,44); }")
            b.clicked.connect(lambda _c=False, s=spd: (setattr(self._root_popup(), "_dismissed_by_action", True), self._close_chain(), QTimer.singleShot(0, lambda _s=s: on_speed(_s))))
            grid.addWidget(b, i // 4, i % 4)
        self._lay.addLayout(grid)

        kp = QPushButton("Keep pitch: ON" if keep_pitch else "Keep pitch: OFF")
        kp.setCheckable(True)
        kp.setChecked(keep_pitch)
        kp.setFixedHeight(32)
        kp.setCursor(Qt.CursorShape.PointingHandCursor)
        kp.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,18); color: #FFFFFF; border: 1px solid rgba(255,255,255,34); border-radius: 10px; font-size: 11px; font-weight: 600; }"
            f"QPushButton:checked {{ background: {_accent_css(110)}; border-color: {accent_hex('ios')}; }}"
        )
        kp.clicked.connect(
            lambda c: (kp.setText("Keep pitch: ON" if c else "Keep pitch: OFF"), on_keep_pitch(bool(c)))
        )
        self._lay.addWidget(kp)

    def hideEvent(self, event) -> None:
        self._remove_outside_filter()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._remove_outside_filter()
        if self._sub_popup is not None:
            sub = self._sub_popup
            self._sub_popup = None
            sub.close()
            sub.deleteLater()
        self.about_to_close.emit()
        super().closeEvent(event)


class IosToastOverlay(_OwnedGlassWindow):
    """Top-right glass-dim toast notification (auto-dismiss 5 s) with optional Fix button."""

    action_clicked = Signal()

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, material="menu", corner="round")
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(5000)
        self._hide_timer.timeout.connect(lambda: self.fade_out_slide(slide_dy=-6))

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.card = OwnedGlassCard(material="menu", parent=self)
        lay = QHBoxLayout(self.card)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(10)
        self.lbl = QLabel("")
        self.lbl.setFont(ui_font(12, QFont.Weight.Medium))
        self.lbl.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")
        self.btn_fix = QPushButton("Fix")
        self.btn_fix.setFixedHeight(26)
        self.btn_fix.setCursor(Qt.CursorShape.PointingHandCursor)
        self._style_fix_button()
        self.btn_fix.setProperty(KEEP_STYLESHEET_PROP, True)
        self.btn_fix.clicked.connect(lambda: (self._hide_timer.stop(), self.action_clicked.emit(), self.hide_immediately()))
        lay.addWidget(self.lbl, 1)
        lay.addWidget(self.btn_fix)
        root.addWidget(self.card)

    def apply_video_tokens(self, tokens: VideoStyleTokens, *, allow_topmost: bool | None = None) -> None:
        super().apply_video_tokens(tokens, allow_topmost=allow_topmost)
        self._style_fix_button()

    def _style_fix_button(self) -> None:
        acc = accent_hex("ios")
        self.btn_fix.setStyleSheet(
            f"QPushButton {{ background: {acc}; color: {accent_ink(acc)}; border: none; border-radius: 13px; padding: 0 12px; font-weight: 700; font-size: 11px; }}"
            f"QPushButton:hover {{ background: {QColor(acc).lighter(112).name()}; }}"
        )

    def show_toast(self, text: str, *, anchor_area: QRect, action_label: str = "", auto_ms: int = 5000) -> None:
        self._style_fix_button()
        self.lbl.setText(text)
        self.btn_fix.setText(action_label or "Fix")
        self.btn_fix.setVisible(bool(action_label))
        self.adjustSize()
        w = min(460, max(240, self.sizeHint().width()))
        h = max(44, self.sizeHint().height())
        r = QRect(anchor_area.right() - w - 20, anchor_area.y() + 82, w, h)
        self._hide_timer.setInterval(max(1000, int(auto_ms)))
        self._hide_timer.start()
        self.fade_in_slide(r, slide_dy=-8, duration_ms=190)


class IosHudRipple(_OwnedGlassWindow):
    """Volume scroll glass HUD + the "-10s / +10s" side pill shown while skipping."""

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(owner, material="menu", corner="round", transparent_for_mouse=True)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(900)
        self._hide_timer.timeout.connect(lambda: self.fade_out_slide(slide_dy=4, duration_ms=180))

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.card = OwnedGlassCard(material="menu", parent=self)
        lay = QHBoxLayout(self.card)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(8)
        self.ico = QLabel()
        self.ico.setFixedSize(18, 18)
        self.lbl = QLabel("")
        self.lbl.setFont(ui_font(14, QFont.Weight.Bold, tabular=True))
        self.lbl.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")
        lay.addWidget(self.ico)
        lay.addWidget(self.lbl)
        root.addWidget(self.card)

    def show_hud(self, text: str, icon_name: str, area: QRect, *, align: str = "center") -> None:
        self.ico.setPixmap(line_icon(icon_name, 18, _ink(255).name(QColor.NameFormat.HexArgb)).pixmap(18, 18))
        self.lbl.setText(text)
        self.adjustSize()
        w = max(92, self.sizeHint().width())
        h = max(42, self.sizeHint().height())
        if align == "left":
            x = area.x() + max(32, area.width() // 6 - w // 2)
        elif align == "right":
            x = area.right() - max(32, area.width() // 6) - w // 2
        else:
            x = area.x() + (area.width() - w) // 2
        y = area.y() + (area.height() - h) // 2
        self._hide_timer.start()
        self.fade_in_slide(QRect(x, y, w, h), slide_dy=6, duration_ms=125)
