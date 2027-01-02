"""Floating Liquid Glass Mini Player capsule matching Glass Kit specification."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from rvl.engine.dll_loader import get_resource_path
from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.ui.icons import draw_line_icon, parse_ui_color
from rvl.ui.liquid_glass import ElidedLabel, GlassPillButton
from rvl.ui.tokens import LiquidThemePalette, os_prefers_transparency, resolve_liquid_palette, surface, ui_font


class _MiniCirclePlayBtn(QPushButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setFixedSize(40, 40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._paused = True
        self._light = False
        self._morph = 0.0  # 0.0 = Play, 1.0 = Pause
        self._scale = 1.0
        self._motion = True
        self._morph_anim = QPropertyAnimation(self, b"morphProgress", self)
        self._scale_anim = QPropertyAnimation(self, b"btnScale", self)

    def _get_morph(self) -> float:
        return self._morph

    def _set_morph(self, v: float) -> None:
        self._morph = max(0.0, min(1.0, float(v)))
        self.update()

    morphProgress = Property(float, _get_morph, _set_morph)

    def _get_scale(self) -> float:
        return self._scale

    def _set_scale(self, v: float) -> None:
        self._scale = max(0.90, min(1.08, float(v)))
        self.update()

    btnScale = Property(float, _get_scale, _set_scale)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion = bool(enabled)

    def set_paused(self, paused: bool) -> None:
        pb = bool(paused)
        target = 0.0 if pb else 1.0
        changed = pb != self._paused
        self._paused = pb
        if not changed and abs(self._morph - target) < 0.01:
            return
        self._morph_anim.stop()
        if self._motion and self.isVisible():
            self._morph_anim.setDuration(180)
            self._morph_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._morph_anim.setStartValue(self._morph)
            self._morph_anim.setEndValue(target)
            self._morph_anim.start()
        else:
            self._morph = target
            self.update()

    def _anim_scale(self, target: float, dur: int) -> None:
        self._scale_anim.stop()
        if not self._motion:
            self._scale = target
            self.update()
            return
        self._scale_anim.setDuration(dur)
        self._scale_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(target)
        self._scale_anim.start()

    def enterEvent(self, event) -> None:
        self._anim_scale(1.05, 130)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._anim_scale(1.0, 150)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._anim_scale(0.93, 90)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._anim_scale(1.05 if self.underMouse() else 1.0, 130)
        super().mouseReleaseEvent(event)

    def set_light(self, light: bool) -> None:
        self._light = bool(light)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() * 0.5, self.height() * 0.5
        if abs(self._scale - 1.0) > 0.002:
            p.translate(cx, cy)
            p.scale(self._scale, self._scale)
            p.translate(-cx, -cy)
        r = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#111827") if self._light else QColor("#FFFFFF"))
        p.drawEllipse(r)
        base_col = QColor("#FFFFFF") if self._light else QColor("#0F0A1A")
        t = self._morph
        p.save()
        p.translate(cx, cy)
        pulse = 1.0 + 0.14 * (1.0 - abs(2.0 * t - 1.0))
        p.scale(pulse, pulse)
        if t < 0.99:
            cp = QColor(base_col)
            cp.setAlpha(int(round((1.0 - t) * 255)))
            p.setBrush(cp)
            s = 1.0 - t * 0.18
            shift_x = -t * 1.4
            p.drawPolygon(QPolygonF([
                QPointF((-4.2 + shift_x) * s, -6.0 * s),
                QPointF((6.2 + shift_x) * s, 0.0),
                QPointF((-4.2 + shift_x) * s, 6.0 * s),
            ]))
        if t > 0.01:
            cp = QColor(base_col)
            cp.setAlpha(int(round(t * 255)))
            p.setBrush(cp)
            bh = 11.4 * (0.65 + 0.35 * t)
            bw = 3.2
            gap = 2.6 + (1.0 - t) * 2.0
            p.drawRoundedRect(QRectF(-(gap * 0.5 + bw), -bh * 0.5, bw, bh), 1.1, 1.1)
            p.drawRoundedRect(QRectF(gap * 0.5, -bh * 0.5, bw, bh), 1.1, 1.1)
        p.restore()
        p.end()


class _RoundedMiniArt(QLabel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(52, 52)
        self._pm = QPixmap()

    def set_art(self, pm: QPixmap) -> None:
        self._pm = pm
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, 12.0, 12.0)
        p.setClipPath(path)
        if not self._pm.isNull():
            sc = self._pm.scaled(52, 52, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(int((52 - sc.width()) * 0.5), int((52 - sc.height()) * 0.5), sc)
        else:
            p.fillRect(r, QColor(255, 255, 255, 26))
        p.end()


class MusicMiniCard(QWidget):
    """Floating Liquid-Glass Mini Player capsule (52px cover, title/subtitle, white Pause, Next & always-on-top)."""

    play_pause_requested = Signal()
    prev_requested = Signal()
    next_requested = Signal()
    expand_requested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(470, 76)
        self._drag_origin: QPoint | None = None
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self._ontop: bool = True
        self._progress: float = 0.0
        self._last_lyric_raw: str = ""
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._cover_pm = QPixmap()
        logo = get_resource_path("assets", "icons", "rvl_256.png")
        if logo.is_file():
            self._cover_pm = QPixmap(str(logo))

        self._build_ui()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 14, 10)
        root.setSpacing(12)

        self.art_lbl = _RoundedMiniArt(self)
        self.art_lbl.set_art(self._cover_pm)
        root.addWidget(self.art_lbl)

        txt = QVBoxLayout()
        txt.setSpacing(2)
        self.title_lbl = ElidedLabel("No Track Playing")
        self.title_lbl.setFont(ui_font(13, 700, tight_tracking=True))
        self.artist_lbl = ElidedLabel("Mini player · always on top")
        self.artist_lbl.setFont(ui_font(11, 500))
        txt.addStretch(1)
        txt.addWidget(self.title_lbl)
        txt.addWidget(self.artist_lbl)
        txt.addStretch(1)
        root.addLayout(txt, 1)

        self.btn_prev = GlassPillButton("", icon_name="prev", flat=True, icon_size=15)
        self.btn_prev.setFixedSize(32, 32)
        self.btn_prev.setToolTip("Previous")
        self.btn_prev.clicked.connect(self.prev_requested.emit)

        self.btn_play = _MiniCirclePlayBtn(self)
        self.btn_play.setToolTip("Play / Pause")
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = GlassPillButton("", icon_name="next", flat=True, icon_size=15)
        self.btn_next.setFixedSize(32, 32)
        self.btn_next.setToolTip("Next")
        self.btn_next.clicked.connect(self.next_requested.emit)

        self.btn_pin = GlassPillButton("", icon_name="pin_filled", flat=True, icon_size=13)
        self.btn_pin.setFixedSize(26, 26)
        self.btn_pin.setToolTip("Toggle Always on Top")
        self.btn_pin.clicked.connect(self._toggle_pin)

        self.btn_expand = GlassPillButton("", icon_name="expand", flat=True, icon_size=13)
        self.btn_expand.setFixedSize(26, 26)
        self.btn_expand.setToolTip("Expand Full Window")
        self.btn_expand.clicked.connect(self.expand_requested.emit)

        self.btn_close = GlassPillButton("", icon_name="close", flat=True, icon_size=12)
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setToolTip("Hide Mini Player (Ctrl+Shift+M)")
        self.btn_close.clicked.connect(self._close_clicked)

        root.setSpacing(6)
        root.insertSpacing(1, 6)
        for w in (self.btn_prev, self.btn_play, self.btn_next, self.btn_pin, self.btn_expand, self.btn_close):
            root.addWidget(w)

        self.apply_palette(self._palette)

    def _toggle_pin(self) -> None:
        self.set_always_on_top(not self._ontop)

    def _close_clicked(self) -> None:
        self.hide()
        self.closed.emit()

    def apply_palette(self, pal: LiquidThemePalette) -> None:
        self._palette = pal
        self.btn_play.set_light(pal.is_light)
        self.btn_play.set_motion_enabled(not pal.reduce_motion)
        for b in (self.btn_prev, self.btn_next, self.btn_pin, self.btn_expand, self.btn_close):
            b.set_palette_tokens(pal)
        self.title_lbl.setStyleSheet(f"color: {pal.text_primary}; background: transparent;")
        self.artist_lbl.setStyleSheet(f"color: {pal.text_muted}; background: transparent;")
        self.update()

    def set_always_on_top(self, enabled: bool) -> None:
        self._ontop = bool(enabled)
        self.btn_pin.set_icon_name("pin_filled" if self._ontop else "pin")
        if not self.isVisible():
            return
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if self._ontop:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self.windowFlags() != flags:
            self.setWindowFlags(flags)
            self.show()

    def showEvent(self, event) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if self._ontop:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self.windowFlags() != flags:
            self.setWindowFlags(flags)
        super().showEvent(event)
        eff_trans = (not self._palette.reduce_transparency) and os_prefers_transparency()
        apply_overlay_dwm_backdrop(
            int(self.winId()),
            dark=not self._palette.is_light,
            mode="acrylic",
            corner="round",
            tint_abgr=0x48FBF6F4 if self._palette.is_light else 0x2616101E,
            enabled=eff_trans,
            extend_frame=False,
        )
        apply_rounded_window_region(int(self.winId()), self.width(), self.height(), 22.0, self.devicePixelRatioF())
        if not self._palette.reduce_motion:
            self._fade_anim.stop()
            self.setWindowOpacity(0.0)
            self._fade_anim.setDuration(150)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()
        else:
            self.setWindowOpacity(1.0)

    def set_track_info(
        self,
        *,
        title: str,
        artist: str,
        cover_pm: QPixmap | None = None,
        accent_hex: str = "#FF3D9A",
    ) -> None:
        self.title_lbl.setText(title or "No Track Playing")
        self._artist_line = artist or "RVL Music"
        self._last_lyric_raw = ""
        self.artist_lbl.setText(self._artist_line)
        pm = cover_pm if (cover_pm is not None and not cover_pm.isNull()) else self._cover_pm
        self.art_lbl.set_art(pm)
        self.update()

    def set_lyric_line(self, text: str) -> None:
        clean = text.strip() if text else ""
        if clean and clean != self._last_lyric_raw:
            self._last_lyric_raw = clean
            self.artist_lbl.setText(clean)

    def set_paused(self, paused: bool) -> None:
        self.btn_play.set_paused(paused)

    def set_progress(self, pos: float, dur: float) -> None:
        new_p = max(0.0, min(1.0, (pos / dur) if dur > 0 else 0.0))
        if abs(new_p - self._progress) * max(1, self.width()) >= 0.5:
            self._progress = new_p
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_origin = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 22.0, 22.0)

        pal = self._palette
        if pal.reduce_transparency:
            p.fillPath(path, QColor(pal.solid_panel_bg))
        elif pal.is_light:
            p.fillPath(path, QColor(255, 255, 255, 168))
        else:
            p.fillPath(path, parse_ui_color(surface("rgba(14, 10, 26, 132)")))

        # Subtle bottom accent progress hairline inside glass capsule
        if self._progress > 0.01:
            p.save()
            p.setClipPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal.accent))
            p.drawRect(QRectF(rect.x(), rect.bottom() - 2.5, rect.width() * self._progress, 2.5))
            p.restore()

        p.setPen(QPen(QColor(17, 24, 39, 36) if pal.is_light else QColor(255, 255, 255, 48), 1.0))
        p.drawPath(path)
        p.end()
