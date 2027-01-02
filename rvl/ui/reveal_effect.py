"""Windows Reveal border highlight, iOS specular sheen, and owned DWM translucent overlay base."""

from __future__ import annotations

import re

from PySide6.QtCore import Property, QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QMenuBar, QWidget

from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, set_hwnd_owned_not_topmost
from rvl.ui.icons import parse_ui_color
from rvl.ui.tokens import VideoStyleTokens, resolve_video_style_tokens


def paint_glass_surface(
    p: QPainter,
    rect: QRectF,
    *,
    radius: float,
    top_color: QColor,
    bot_color: QColor,
    border_color: QColor,
    highlight_color: QColor | None = None,
    cursor_pos: QPointF | None = None,
    reveal_radius: float = 160.0,
    reveal_alpha: int = 76,
    specular_radius: float = 360.0,
    specular_alpha: int = 30,
    draw_specular: bool = False,
) -> None:
    """Paint a crisp frosted glass surface with top rim, optional Windows Reveal border, and iOS specular."""
    r = max(0.0, min(radius, min(rect.width(), rect.height()) * 0.49))
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, top_color)
    grad.setColorAt(1.0, bot_color)
    p.fillPath(path, grad)

    if draw_specular and cursor_pos is not None and specular_alpha > 0:
        p.save()
        p.setClipPath(path)
        sg = QRadialGradient(cursor_pos, max(60.0, specular_radius))
        sg.setColorAt(0.0, QColor(255, 255, 255, specular_alpha))
        sg.setColorAt(0.55, QColor(255, 255, 255, specular_alpha // 3))
        sg.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, sg)
        p.restore()

    # Base 1px translucent rim
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(border_color, 1.0))
    p.drawPath(path)

    # Soft feathered 1px top specular highlight along the flat top edge only (no sharp corner arc stubs)
    if highlight_color is not None and highlight_color.alpha() > 0:
        x_l = rect.left() + max(2.0, r)
        x_r = rect.right() - max(2.0, r)
        if x_r > x_l + 4.0:
            y_hi = rect.top() + 1.0
            hg = QLinearGradient(x_l, y_hi, x_r, y_hi)
            edge_c = QColor(highlight_color)
            edge_c.setAlpha(0)
            hg.setColorAt(0.0, edge_c)
            hg.setColorAt(0.18, highlight_color)
            hg.setColorAt(0.82, highlight_color)
            hg.setColorAt(1.0, edge_c)
            p.setPen(QPen(hg, 1.0))
            p.drawLine(QPointF(x_l, y_hi), QPointF(x_r, y_hi))

    # Windows 'Reveal' cursor-tracked radial border illumination (only when moving)
    if cursor_pos is not None and reveal_alpha > 0:
        rg = QRadialGradient(cursor_pos, max(80.0, reveal_radius))
        rg.setColorAt(0.0, QColor(255, 255, 255, reveal_alpha))
        rg.setColorAt(0.5, QColor(255, 255, 255, reveal_alpha // 4))
        rg.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(QPen(rg, 1.25))
        p.drawPath(path)


class OwnedGlassCard(QFrame):
    """QFrame subclass painting Acrylic (Part A) or Liquid Glass (Part B) + Reveal/specular light."""

    def __init__(self, *, material: str = "bar", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._material = material  # "bar" | "menu" | "dialog"
        self._tokens: VideoStyleTokens = resolve_video_style_tokens("windows")
        self._cursor: QPointF | None = None
        self._pending_cursor: QPointF | None = None
        self._glow_intensity: float = 0.0
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        # Coalesce mouse-move repaints to native monitor refresh rate (120Hz->8ms, 180Hz->6ms, 240Hz->4ms)
        self._raf_timer = QTimer(self)
        self._raf_timer.setSingleShot(True)
        self._raf_timer.setInterval(16)
        self._raf_timer.timeout.connect(self._flush_cursor_repaint)

        # Smooth fade in/out for Windows Reveal border & iOS specular sheen
        self._glow_anim = QPropertyAnimation(self, b"glowIntensity", self)
        self._glow_anim.finished.connect(self._on_glow_anim_finished)

    def _get_glow_intensity(self) -> float:
        return self._glow_intensity

    def _set_glow_intensity(self, val: float) -> None:
        clamped = max(0.0, min(1.0, float(val)))
        if abs(clamped - self._glow_intensity) > 0.004:
            self._glow_intensity = clamped
            self.update()

    glowIntensity = Property(float, _get_glow_intensity, _set_glow_intensity)

    def _on_glow_anim_finished(self) -> None:
        if self._glow_intensity <= 0.01 and self._pending_cursor is None:
            self._cursor = None
            self.update()

    def _animate_glow(self, target: float, duration_ms: int) -> None:
        if not self._tokens.effective_motion:
            self._glow_anim.stop()
            self._glow_intensity = target
            if target <= 0.0:
                self._cursor = None
            self.update()
            return
        if self._glow_anim.state() == QPropertyAnimation.State.Running and abs(float(self._glow_anim.endValue()) - target) < 0.01:
            return
        self._glow_anim.stop()
        self._glow_anim.setDuration(duration_ms)
        self._glow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glow_anim.setStartValue(self._glow_intensity)
        self._glow_anim.setEndValue(target)
        self._glow_anim.start()

    def set_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._tokens = tokens
        if not tokens.effective_motion:
            self._glow_anim.stop()
            self._glow_intensity = 0.0
            self._cursor = None
            self._pending_cursor = None
        self.update()

    def set_cursor_local(self, pos: QPointF | None) -> None:
        if not self._tokens.effective_motion:
            if self._cursor is not None:
                self._cursor = None
                self._glow_intensity = 0.0
                self.update()
            return
        self._pending_cursor = pos
        if pos is None:
            self._animate_glow(0.0, 220)
            return
        if not self._raf_timer.isActive():
            from rvl.ui.tokens import hz_frame_interval_ms, query_widget_refresh_hz

            self._raf_timer.setInterval(hz_frame_interval_ms(query_widget_refresh_hz(self)))
            self._raf_timer.start()
        if self._glow_intensity < 0.99:
            self._animate_glow(1.0, 140)

    def _flush_cursor_repaint(self) -> None:
        if self._pending_cursor is not None and self._pending_cursor != self._cursor:
            self._cursor = self._pending_cursor
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.set_cursor_local(event.position())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.set_cursor_local(None)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        tok = self._tokens
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)

        if self._material == "menu":
            top_c = parse_ui_color(tok.menu_bg)
            bot_c = parse_ui_color(tok.menu_bg_bot)
            bdr_c = parse_ui_color(tok.menu_border)
            hi_c = parse_ui_color("rgba(255, 255, 255, 42)" if tok.app_style == "windows" else "rgba(255, 255, 255, 88)")
            rad = float(tok.menu_radius)
        elif self._material == "dialog":
            from rvl.ui.frost import paint_frosted_window

            paint_frosted_window(p, self, tok, float(tok.dialog_radius))
            top_c = bot_c = bdr_c = QColor(0, 0, 0, 0)  # the frosted body is done; only the moving light is still to come
            hi_c = parse_ui_color("rgba(255, 255, 255, 46)" if tok.app_style == "windows" else "rgba(255, 255, 255, 96)")
            rad = float(tok.dialog_radius)
        else:
            top_c = parse_ui_color(tok.bar_bg)
            bot_c = parse_ui_color(tok.bar_bg_bot)
            bdr_c = parse_ui_color(tok.bar_border)
            hi_c = parse_ui_color(tok.bar_highlight)
            rad = float(tok.bar_radius)

        eff_glow = self._glow_intensity if tok.effective_motion else 0.0
        paint_glass_surface(
            p,
            rect,
            radius=rad,
            top_color=top_c,
            bot_color=bot_c,
            border_color=bdr_c,
            highlight_color=hi_c if tok.effective_transparency else None,
            cursor_pos=self._cursor if eff_glow > 0.01 else None,
            reveal_radius=165.0,
            reveal_alpha=int(round((76 if tok.app_style == "windows" else 48) * eff_glow)),
            specular_radius=380.0,
            specular_alpha=int(round(30 * eff_glow)),
            draw_specular=(tok.app_style == "ios" and eff_glow > 0.01),
        )
        p.end()


_WHITE_RGBA_RE = re.compile(r"rgba\(\s*255\s*,\s*255\s*,\s*255\s*,\s*(\d+)\s*\)", re.IGNORECASE)
_SS_ORIG_PROP = "_rvl_ss_dark"
_SS_LIGHT_PROP = "_rvl_ss_light"
KEEP_STYLESHEET_PROP = "rvl_keep_ss"


def _lightify_stylesheet(ss: str) -> str:
    """Translate a dark-glass stylesheet (white ink) into its light-glass twin (near-black ink)."""
    out = _WHITE_RGBA_RE.sub(lambda m: f"rgba(15, 17, 21, {min(255, int(m.group(1)))})", ss)
    # Swap solid white <-> near-black via a placeholder so inverted pairs (white chip, dark text) stay inverted.
    out = re.sub(r"#111827\b", "\x00INK_ON_INK\x00", out, flags=re.IGNORECASE)
    out = re.sub(r"#FFFFFF\b", "#0F1115", out, flags=re.IGNORECASE)
    out = re.sub(r"rgb\(\s*255\s*,\s*255\s*,\s*255\s*\)", "#0F1115", out, flags=re.IGNORECASE)
    return out.replace("\x00INK_ON_INK\x00", "#FFFFFF")


def retint_glass_stylesheets(root: QWidget, is_light: bool) -> None:
    """Re-ink every descendant stylesheet of a glass overlay for light or dark mode (idempotent).

    The original (dark-glass) sheet is remembered per widget; if code later replaces a sheet,
    the new one becomes the original. Widgets with property ``rvl_keep_ss`` are left alone.
    """
    widgets = [root, *root.findChildren(QWidget)]
    for w in widgets:
        if w.property(KEEP_STYLESHEET_PROP):
            continue
        cur = w.styleSheet()
        if not cur:
            continue
        orig = w.property(_SS_ORIG_PROP)
        lit = w.property(_SS_LIGHT_PROP)
        if not isinstance(orig, str) or (cur != orig and cur != lit):
            orig = cur
            lit = _lightify_stylesheet(cur)
            w.setProperty(_SS_ORIG_PROP, orig)
            w.setProperty(_SS_LIGHT_PROP, lit)
        want = lit if is_light else orig
        if cur != want:
            w.setStyleSheet(want)


def prepare_translucent_menu(widget: QWidget) -> None:
    """Enable per-pixel alpha transparency on a QMenu or QComboBox popup BEFORE it creates its HWND."""
    try:
        if not widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        widget.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        widget.setAutoFillBackground(False)
        if not widget.isVisible():
            flags = widget.windowFlags()
            # Qt6 on Windows only assigns WS_EX_LAYERED to Popup menus when FramelessWindowHint is also set.
            want = flags | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
            if flags != want:
                widget.setWindowFlags(want)
    except Exception:
        pass


def apply_owned_overlay_chrome(
    widget: QWidget,
    owner: QWidget | None,
    *,
    tokens: VideoStyleTokens,
    mode: str | None = None,
    corner: str = "round",
    allow_topmost: bool = False,
) -> bool:
    """Apply owned non-topmost DWM Acrylic blur & rounded corners to a top-level overlay window."""
    if not widget.isWindow():
        return False
    hwnd = int(widget.winId())
    owner_hwnd = int(owner.winId()) if owner is not None else 0
    if not allow_topmost and owner_hwnd:
        set_hwnd_owned_not_topmost(hwnd, owner_hwnd)
    eff_mode = mode if mode is not None else tokens.dwm_bar_mode
    tint = 0x38FBF6F4 if tokens.is_light else 0x1F16161C
    return apply_overlay_dwm_backdrop(
        hwnd,
        dark=not tokens.is_light,
        mode=eff_mode,
        corner=corner,
        tint_abgr=tint,
        enabled=tokens.effective_transparency,
        extend_frame=False,
    )


class GlassMenuBarHost(QWidget):
    """MainWindow-owned translucent Acrylic top menu bar floating over live video / backdrops."""

    def __init__(self, owner: QWidget | None) -> None:
        super().__init__(
            owner,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._owner_window = owner
        self._tokens: VideoStyleTokens = resolve_video_style_tokens("windows")
        self._allow_topmost = False
        self._dwm_key: tuple[bool, str, bool, bool] | None = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.menu_bar = QMenuBar(self)
        self.menu_bar.setObjectName("GlassMenuBar")
        self.menu_bar.setNativeMenuBar(False)
        lay.addWidget(self.menu_bar, 1)

    def preferred_height(self) -> int:
        return max(28, int(self.menu_bar.sizeHint().height()))

    def position_over_area(self, top_left_x: int, top_left_y: int, width: int) -> int:
        h = self.preferred_height()
        w = max(120, int(width))
        target = QRect(int(top_left_x), int(top_left_y), w, h)
        if self.geometry() != target:
            self.setGeometry(target)
        return h

    def apply_video_tokens(
        self,
        tokens: VideoStyleTokens,
        *,
        owner: QWidget | None = None,
        allow_topmost: bool | None = None,
    ) -> None:
        self._tokens = tokens
        if owner is not None:
            self._owner_window = owner
        if allow_topmost is not None:
            self._allow_topmost = bool(allow_topmost)
        if self.isVisible():
            self._sync_dwm()
        self.update()

    def _sync_dwm(self) -> None:
        key = (
            not self._tokens.is_light,
            self._tokens.dwm_bar_mode,
            self._tokens.effective_transparency,
            self._allow_topmost,
        )
        if key == self._dwm_key:
            return
        self._dwm_key = key
        apply_owned_overlay_chrome(
            self,
            self._owner_window,
            tokens=self._tokens,
            mode=self._tokens.dwm_bar_mode,
            corner="none",
            allow_topmost=self._allow_topmost,
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_dwm()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not forward_key_to_owner(self._owner_window, event):
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        bg = parse_ui_color(self._tokens.menubar_bg)
        p.fillRect(self.rect(), bg)
        bdr = parse_ui_color(self._tokens.menubar_border)
        if bdr.alpha() > 0:
            p.fillRect(0, max(0, self.height() - 1), self.width(), 1, bdr)
        p.end()


def forward_key_to_owner(owner: QWidget | None, event: QKeyEvent) -> bool:
    """Forward unhandled shortcut key events from a non-activating overlay to MainWindow."""
    if owner is None:
        return False
    try:
        copy = QKeyEvent(
            event.type(),
            event.key(),
            event.modifiers(),
            event.nativeScanCode(),
            event.nativeVirtualKey(),
            event.nativeModifiers(),
            event.text(),
            event.isAutoRepeat(),
            event.count(),
        )
        QApplication.sendEvent(owner, copy)
        return True
    except Exception:
        return False
