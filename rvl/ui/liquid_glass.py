"""Reusable Apple iOS 26 / macOS Tahoe Liquid Glass rendering primitives & drifting mesh backdrop."""

from __future__ import annotations

import math
from typing import Iterable

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QStyle, QStyleOptionSlider, QWidget

from rvl.ui.icons import draw_line_icon
from rvl.ui.tokens import LiquidThemePalette, resolve_liquid_palette, ui_font


def _lerp_color(c0: QColor, c1: QColor, t: float) -> QColor:
    u = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c0.red() + (c1.red() - c0.red()) * u)),
        int(round(c0.green() + (c1.green() - c0.green()) * u)),
        int(round(c0.blue() + (c1.blue() - c0.blue()) * u)),
        int(round(c0.alpha() + (c1.alpha() - c0.alpha()) * u)),
    )


def is_white_like(c: QColor) -> bool:
    """RVL Blue's music buttons are white: they are painted as white glass, not as a coloured gradient."""
    return c.isValid() and c.lightnessF() > 0.72 and c.saturation() < 40


class LiquidMeshBackdrop(QWidget):
    """GPU-friendly multi-blob drifting blurred color aura with 800 ms color crossfade."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self._cur_colors: list[QColor] = [QColor(hx) for hx in self._palette.blobs]
        self._start_colors: list[QColor] = [QColor(c) for c in self._cur_colors]
        self._tgt_colors: list[QColor] = [QColor(c) for c in self._cur_colors]
        self._fade_t: float = 1.0
        self._drift_phase: float = 0.0
        self._reduce_motion: bool = self._palette.reduce_motion
        self._cached_blur_pm = QPixmap()
        self._scaled_pm = QPixmap()
        self._scaled_key: tuple | None = None
        self._playing: bool = False
        self._mesh_img = QImage(192, 108, QImage.Format.Format_ARGB32_Premultiplied)
        self._last_render_key: tuple[int, str, bool] | None = None
        self._phase_tick: int = 0

        self._fade_anim = QPropertyAnimation(self, b"fadeProgress", self)
        self._fade_anim.setDuration(800)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        # The glow moves a few pixels a second, so a few steps a second look the same as 30 and cost far less.
        self._drift_timer = QTimer(self)
        self._drift_timer.setInterval(160)
        self._drift_timer.timeout.connect(self._tick_drift)

    def _get_fade(self) -> float:
        return self._fade_t

    def _set_fade(self, v: float) -> None:
        self._fade_t = float(v)
        self._cur_colors = [
            _lerp_color(s, t, self._fade_t)
            for s, t in zip(self._start_colors, self._tgt_colors)
        ]
        self._last_render_key = None
        self.update()

    fadeProgress = Property(float, _get_fade, _set_fade)

    def apply_palette(self, pal: LiquidThemePalette, *, animate: bool = True) -> None:
        self._palette = pal
        self._reduce_motion = pal.reduce_motion
        new_targets = [QColor(hx) for hx in pal.blobs]
        self._start_colors = [QColor(c) for c in self._cur_colors]
        self._tgt_colors = new_targets
        if animate and not self._reduce_motion and self.isVisible():
            self._fade_anim.stop()
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()
        else:
            self._fade_anim.stop()
            self._cur_colors = [QColor(c) for c in new_targets]
            self._fade_t = 1.0
            self._last_render_key = None
            self.update()
        self._sync_drift_timer()

    def set_playing(self, playing: bool) -> None:
        """Hold the glow still while the music is paused, so an idle player costs nothing."""
        if playing != self._playing:
            self._playing = playing
            self._sync_drift_timer()

    def _sync_drift_timer(self) -> None:
        if self._playing and not self._reduce_motion and self.isVisible():
            if not self._drift_timer.isActive():
                self._drift_timer.start()
        else:
            self._drift_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_drift_timer()

    def hideEvent(self, event) -> None:
        self._drift_timer.stop()
        super().hideEvent(event)

    def _tick_drift(self) -> None:
        win = self.window()
        if win is not None and (win.isMinimized() or not win.isActiveWindow()):
            return
        self._drift_phase = (self._drift_phase + 0.056) % (math.tau * 12.0)
        self._phase_tick += 1
        self._last_render_key = None
        self.update()

    def _render_mesh_pixmap(self) -> QPixmap:
        cache_key = (self._phase_tick, self._palette.preset_id, self._palette.is_light)
        if self._last_render_key == cache_key and not self._cached_blur_pm.isNull():
            return self._cached_blur_pm
        # Render low-res offscreen 192x108 gradient canvas -> upscaled with SmoothPixmapTransform yields crisp ~90px blur glow at minimal CPU cost
        bw, bh = 192, 108
        img = self._mesh_img
        img.fill(QColor(self._palette.canvas_base))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        t = 0.0 if self._reduce_motion else self._drift_phase
        # Normalized blob centers & radii with organic 14-24s loop frequencies
        specs = (
            (0.18 + 0.07 * math.sin(t * 0.42), 0.24 + 0.08 * math.cos(t * 0.35), 0.62, 0.78 if not self._palette.is_light else 0.52),
            (0.76 + 0.08 * math.cos(t * 0.31), 0.28 + 0.09 * math.sin(t * 0.48), 0.58, 0.70 if not self._palette.is_light else 0.48),
            (0.46 + 0.09 * math.sin(t * 0.26 + 1.2), 0.78 + 0.07 * math.cos(t * 0.38), 0.60, 0.64 if not self._palette.is_light else 0.46),
            (0.84 + 0.06 * math.cos(t * 0.37 + 2.4), 0.74 + 0.08 * math.sin(t * 0.29), 0.52, 0.56 if not self._palette.is_light else 0.42),
        )
        for idx, (cxn, cyn, radn, alpha_mul) in enumerate(specs):
            col = QColor(self._cur_colors[idx % len(self._cur_colors)])
            if self._palette.preset_id == "auto" and not self._palette.is_light:
                # Damp excessive neon pinks/magentas into a warm moody atmospheric wash behind dark glass
                h_f, s_f, l_f, _ = col.getHslF()
                if h_f >= 0.0:
                    col = QColor.fromHslF(h_f, min(s_f, 0.50), min(max(l_f, 0.14), 0.36), 1.0)
                alpha_mul *= 0.72
            cx, cy = cxn * bw, cyn * bh
            rad = radn * max(bw, bh)
            rg = QRadialGradient(cx, cy, rad)
            c_core = QColor(col)
            c_core.setAlphaF(alpha_mul)
            c_mid = QColor(col)
            c_mid.setAlphaF(alpha_mul * 0.42)
            c_edge = QColor(col)
            c_edge.setAlphaF(0.0)
            rg.setColorAt(0.0, c_core)
            rg.setColorAt(0.50, c_mid)
            rg.setColorAt(1.0, c_edge)
            p.fillRect(0, 0, bw, bh, rg)

        p.end()
        self._cached_blur_pm = QPixmap.fromImage(img)
        self._last_render_key = cache_key
        return self._cached_blur_pm

    def paintEvent(self, _event: QPaintEvent) -> None:
        w, h = self.width(), self.height()
        if w <= 1 or h <= 1:
            return
        key = (w, h, self._phase_tick, self._fade_t, self._palette.preset_id, self._palette.is_light)
        if self._last_render_key is None or key != self._scaled_key:
            pm = self._render_mesh_pixmap()
            # Half size is plenty for a blur and quarters the scaling work.
            self._scaled_pm = pm.scaled(
                max(2, w // 2), max(2, h // 2), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            # Rich contrast glaze in dark modes so neon album art stays moody & typography always hits >= 4.5:1
            if not self._palette.is_light:
                g = QPainter(self._scaled_pm)
                g.fillRect(self._scaled_pm.rect(), QColor(8, 10, 16, 112 if self._palette.preset_id == "auto" else 76))
                g.end()
            self._scaled_key = key
        p = QPainter(self)
        r = _event.rect()
        sx, sy = self._scaled_pm.width() / w, self._scaled_pm.height() / h
        p.drawPixmap(QRectF(r), self._scaled_pm, QRectF(r.x() * sx, r.y() * sy, r.width() * sx, r.height() * sy))
        p.end()


class GlassPanel(QFrame):
    """Reusable Liquid Glass surface container supporting 'regular', 'clear', and 'dim' material tiers."""

    def __init__(
        self,
        *,
        material: str = "regular",
        radius: int = 30,
        hover_lift: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._material = material  # "regular" | "clear" | "dim"
        self._radius = int(radius)
        self._hover_lift = bool(hover_lift)
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self._hover_frac: float = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._hover_anim = QPropertyAnimation(self, b"hoverFrac", self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_hover_frac(self) -> float:
        return self._hover_frac

    def _set_hover_frac(self, val: float) -> None:
        self._hover_frac = max(0.0, min(1.0, float(val)))
        self.update()

    hoverFrac = Property(float, _get_hover_frac, _set_hover_frac)

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self._palette = pal
        self.update()

    def set_radius(self, radius: int) -> None:
        self._radius = int(radius)
        self.update()

    def enterEvent(self, event) -> None:
        if self._hover_lift:
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_frac)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_lift:
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_frac)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        super().leaveEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        r = float(min(self._radius, min(rect.width(), rect.height()) * 0.49))
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)

        pal = self._palette
        if pal.reduce_transparency:
            fill = QColor(pal.solid_panel_bg)
            p.fillPath(path, fill)
        elif self._material == "dim":
            p.fillPath(path, QColor(pal.glass_dim_bg))
        elif self._material == "clear":
            c_top = QColor(255, 255, 255, 136 if pal.is_light else 14)
            c_bot = QColor(255, 255, 255, 102 if pal.is_light else 6)
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)
            p.fillPath(path, grad)
        else:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if pal.is_light:
                grad.setColorAt(0.0, QColor(255, 255, 255, 160))
                grad.setColorAt(0.45, QColor(255, 255, 255, 124))
                grad.setColorAt(1.0, QColor(255, 255, 255, 142))
            else:
                grad.setColorAt(0.0, QColor(255, 255, 255, 16))
                grad.setColorAt(0.45, QColor(255, 255, 255, 5))
                grad.setColorAt(1.0, QColor(255, 255, 255, 9))
            p.fillPath(path, grad)

        if self._hover_frac > 0.01:
            lift = QColor(255, 255, 255, int(round(16 * self._hover_frac)))
            p.fillPath(path, lift)

        # Rim border
        border_col = QColor(17, 24, 39, 28) if pal.is_light else QColor(255, 255, 255, 24)
        p.setPen(QPen(border_col, 1.0))
        p.drawPath(path)

        p.end()


class WindowButtons(QWidget):
    """Minimise, full screen and close. In a normal window the title bar has the first and last already."""

    minimize_requested = Signal()
    fullscreen_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.btn_min = GlassPillButton("", icon_name="minimize", circle=True, icon_size=15)
        self.btn_full = GlassPillButton("", icon_name="fullscreen", circle=True, icon_size=15)
        self.btn_close = GlassPillButton("", icon_name="close", circle=True, icon_size=15)
        self.btn_min.setToolTip("Minimise")
        self.btn_close.setToolTip("Close RVL")
        for b, sig in (
            (self.btn_min, self.minimize_requested),
            (self.btn_full, self.fullscreen_requested),
            (self.btn_close, self.close_requested),
        ):
            b.setFixedSize(36, 36)
            b.clicked.connect(sig.emit)
            lay.addWidget(b)
        self.set_fullscreen(False)

    def set_fullscreen(self, on: bool) -> None:
        self.btn_min.setVisible(on)
        self.btn_close.setVisible(on)
        self.btn_full.set_icon_name("exit_fullscreen" if on else "fullscreen")
        self.btn_full.setToolTip("Back to a window (Esc)" if on else "Full screen (F)")

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        for b in (self.btn_min, self.btn_full, self.btn_close):
            b.set_palette_tokens(pal)


class GlassPillButton(QPushButton):
    """Pill-shaped frosted icon/label button with smooth hover lift, press squeeze & crisp line icon."""

    def __init__(
        self,
        text: str = "",
        *,
        icon_name: str = "",
        primary: bool = False,
        circle: bool = False,
        flat: bool = False,
        icon_size: int = 16,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._flat = bool(flat)  # no background or rim until hovered, pressed or on
        self._icon_name = icon_name
        self._primary = bool(primary)
        self._circle = bool(circle)
        self._icon_size = int(icon_size)
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self._hover_frac: float = 0.0
        self._pressed: bool = False
        self._active_tint: bool = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._hover_anim = QPropertyAnimation(self, b"hoverFrac", self)
        self._hover_anim.setDuration(170)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_hover_frac(self) -> float:
        return self._hover_frac

    def _set_hover_frac(self, val: float) -> None:
        self._hover_frac = max(0.0, min(1.0, float(val)))
        self.update()

    hoverFrac = Property(float, _get_hover_frac, _set_hover_frac)

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        txt = self.text()
        if self._circle and not txt:
            d = max(32, self._icon_size + 16)
            return QSize(d, d)
        tw = fm.horizontalAdvance(txt) if txt else 0
        if self._icon_name and txt:
            w = 14 + self._icon_size + 8 + tw + 16
        elif txt:
            w = 14 + tw + 14
        else:
            w = max(34, self._icon_size + 18)
        return QSize(max(w, 34), max(28, fm.height() + 12))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def set_icon_name(self, name: str) -> None:
        self._icon_name = name
        self.update()

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self._palette = pal
        self.update()

    def set_active_tint(self, active: bool) -> None:
        self._active_tint = bool(active)
        self.update()

    def enterEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_frac)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_frac)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        pal = self._palette
        if not self.isEnabled():
            p.setOpacity(0.35)
        w, h = float(self.width()), float(self.height())
        if self._pressed:
            p.translate(w * 0.5, h * 0.5)
            p.scale(0.96, 0.96)
            p.translate(-w * 0.5, -h * 0.5)

        lift_y = -1.0 * self._hover_frac if not self._pressed else 0.0
        rect = QRectF(1.0, 1.5 + lift_y, w - 2.0, h - 3.0)
        rad = rect.height() * 0.5
        path = QPainterPath()
        path.addRoundedRect(rect, rad, rad)

        if self._primary:
            c1 = QColor(pal.accent)
            is_bright_white = is_white_like(c1) and not pal.is_light
            glow_c = QColor(pal.accent)
            glow_c.setAlpha(48 if is_bright_white else 95)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow_c)
            p.drawRoundedRect(rect.adjusted(-2.5, -1.5, 2.5, 3.0), rad + 2.5, rad + 2.5)

            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if is_bright_white:
                grad.setColorAt(0.0, QColor("#FFFFFF"))
                grad.setColorAt(1.0, QColor("#E2E8F0"))
            else:
                grad.setColorAt(0.0, c1)
                grad.setColorAt(1.0, QColor(pal.accent_secondary))
            p.fillPath(path, grad)

            spec = QRadialGradient(rect.x() + rect.width() * 0.30, rect.y() + rect.height() * 0.22, rect.width() * 0.58)
            spec.setColorAt(0.0, QColor(255, 255, 255, 118))
            spec.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillPath(path, spec)

            p.setPen(QPen(QColor(255, 255, 255, 145 if is_bright_white else 115), 1.0))
            p.drawPath(path)
            fg = pal.accent_ink
        else:
            is_on = self.isChecked() or self._active_tint
            if pal.is_light:
                bg = QColor(pal.accent) if is_on else QColor(255, 255, 255, int(round(165 + 32 * self._hover_frac)))
                if is_on:
                    bg.setAlpha(38)
                fg = pal.accent if is_on else "#111827"
                bdr = QColor(pal.accent if is_on else "#111827")
                bdr.setAlpha(95 if is_on else 32)
            else:
                if is_on:
                    bg = QColor(255, 255, 255, int(round(48 + 16 * self._hover_frac)))
                else:
                    bg = QColor(255, 255, 255, int(round(20 + 18 * self._hover_frac)))
                fg = pal.text_primary
                bdr = QColor(255, 255, 255, 72 if is_on else 42)
            if self._flat:
                if not pal.is_light:
                    bg.setAlpha(int(round((40 if is_on else 0) + 22 * self._hover_frac)))
                p.fillPath(path, bg)
            else:
                p.fillPath(path, bg)
                p.setPen(QPen(bdr, 1.0))
                p.drawPath(path)

        txt = self.text()
        if self._icon_name and not txt:
            sz = float(self._icon_size)
            ir = QRectF(rect.center().x() - sz * 0.5, rect.center().y() - sz * 0.5, sz, sz)
            draw_line_icon(p, self._icon_name, ir, fg, stroke=1.9)
        elif self._icon_name and txt:
            sz = float(self._icon_size)
            ir = QRectF(rect.x() + 12.0, rect.center().y() - sz * 0.5, sz, sz)
            draw_line_icon(p, self._icon_name, ir, fg, stroke=1.8)
            p.setFont(self.font())
            p.setPen(QColor(fg))
            tr = QRectF(ir.right() + 7.0, rect.top(), rect.width() - ir.width() - 24.0, rect.height())
            p.drawText(tr, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
        elif txt:
            p.setFont(self.font())
            p.setPen(QColor(fg))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)

        p.end()


class ElidedLabel(QLabel):
    """Label that ends with "…" instead of being cut off or pushing its neighbours; text() stays complete."""

    def __init__(self, text: str = "", *, max_lines: int = 1, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._max_lines = max(1, int(max_lines))

    def set_max_lines(self, n: int) -> None:
        self._max_lines = max(1, int(n))
        self.update()

    def setText(self, text: str) -> None:
        if text != self.text():
            super().setText(text)
            self.setToolTip(text)

    def lines_for_width(self, width: int) -> list[str]:
        fm, text = self.fontMetrics(), self.text()
        if self._max_lines == 1 or fm.horizontalAdvance(text) <= width:
            return [fm.elidedText(text, Qt.TextElideMode.ElideRight, width)]
        lines: list[str] = []
        words = text.split()
        while words and len(lines) < self._max_lines - 1:
            line = words.pop(0)
            while words and fm.horizontalAdvance(f"{line} {words[0]}") <= width:
                line += " " + words.pop(0)
            lines.append(fm.elidedText(line, Qt.TextElideMode.ElideRight, width))
        if words:
            lines.append(fm.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, width))
        return lines

    def height_for(self, width: int) -> int:
        return self.fontMetrics().lineSpacing() * max(1, len(self.lines_for_width(width))) + 2

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().lineSpacing())

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 2, self.fontMetrics().lineSpacing() + 2)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        lines = self.lines_for_width(self.width())
        lh = self.fontMetrics().lineSpacing()
        y = (self.height() - lh * len(lines)) / 2.0
        for ln in lines:
            p.drawText(QRectF(0, y, self.width(), lh), int(self.alignment().value) & 0x0F | 0x80, ln)
            y += lh
        p.end()


class GlassSegmentedControl(QWidget):
    """Floating segmented pill control (Lyrics | Up Next | EQ) with smooth sliding glass pill indicator."""

    current_changed = Signal(int)

    def __init__(self, labels: Iterable[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels = list(labels)
        self._current_idx: int = 0
        self._hover_idx: int = -1
        self._indicator_pos: float = 0.0
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self.setFixedHeight(36)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"indicatorPos", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_ind(self) -> float:
        return self._indicator_pos

    def _set_ind(self, val: float) -> None:
        self._indicator_pos = float(val)
        self.update()

    indicatorPos = Property(float, _get_ind, _set_ind)

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self._palette = pal
        self.update()

    def current_index(self) -> int:
        return self._current_idx

    def set_current_index(self, idx: int, *, animate: bool = True, emit_signal: bool = False) -> None:
        n = max(1, len(self._labels))
        idx = max(0, min(n - 1, int(idx)))
        changed = idx != self._current_idx
        self._current_idx = idx
        self._anim.stop()
        if animate and not self._palette.reduce_motion and self.isVisible():
            self._anim.setStartValue(self._indicator_pos)
            self._anim.setEndValue(float(idx))
            self._anim.start()
        else:
            self._indicator_pos = float(idx)
            self.update()
        if emit_signal and changed:
            self.current_changed.emit(idx)

    def _index_at(self, x: float) -> int:
        n = max(1, len(self._labels))
        seg_w = self.width() / float(n)
        return max(0, min(n - 1, int(x / max(1.0, seg_w))))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hi = self._index_at(event.position().x())
        if hi != self._hover_idx:
            self._hover_idx = hi
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._index_at(event.position().x())
            self.set_current_index(idx, animate=True, emit_signal=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        n = max(1, len(self._labels))
        w, h = float(self.width()), float(self.height())
        pal = self._palette

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        outer = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        p.setBrush(QColor(255, 255, 255, 165 if pal.is_light else 18))
        p.setPen(QPen(QColor(17, 24, 39, 26) if pal.is_light else QColor(255, 255, 255, 36), 1.0))
        p.drawRoundedRect(outer, h * 0.5, h * 0.5)

        pad = 3.0
        seg_w = (w - pad * 2.0) / float(n)
        ind_rect = QRectF(pad + self._indicator_pos * seg_w, pad, seg_w, h - pad * 2.0)
        p.setBrush(QColor(255, 255, 255, 235 if pal.is_light else 48))
        p.setPen(QPen(QColor(17, 24, 39, 22) if pal.is_light else QColor(255, 255, 255, 76), 1.0))
        p.drawRoundedRect(ind_rect, (h - pad * 2.0) * 0.5, (h - pad * 2.0) * 0.5)

        f = ui_font(12, QFont.Weight.DemiBold)
        p.setFont(f)
        for i, lbl in enumerate(self._labels):
            sr = QRectF(pad + i * seg_w, 0.0, seg_w, h)
            is_act = i == self._current_idx
            is_hov = i == self._hover_idx
            if pal.is_light:
                tc = QColor("#111827") if is_act else QColor(55, 65, 81, 210 if is_hov else 175)
            else:
                tc = QColor(255, 255, 255, 255 if is_act else (225 if is_hov else 175))
            p.setPen(tc)
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, lbl)

        p.end()


class GlassVolumeSlider(QSlider):
    """Sleek pill-thumbed glass slider matching Now Playing volume & Glass Kit spec."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(0, 125)
        self.setValue(100)
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self._palette = pal
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self._palette
        w, h = float(self.width()), float(self.height())
        cy = h * 0.5
        margin = 9.0
        track_w = max(8.0, w - margin * 2.0)
        ratio = (self.value() - self.minimum()) / float(max(1, self.maximum() - self.minimum()))
        ratio = max(0.0, min(1.0, ratio))

        # Track groove
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(17, 24, 39, 36) if pal.is_light else QColor(255, 255, 255, 58))
        p.drawRoundedRect(QRectF(margin, cy - 2.2, track_w, 4.4), 2.2, 2.2)

        # Small mark at 100 %, where the boost range starts
        if self.minimum() < 100 < self.maximum():
            mx = margin + track_w * (100 - self.minimum()) / float(self.maximum() - self.minimum())
            p.setBrush(QColor(255, 255, 255, 110))
            p.drawRoundedRect(QRectF(mx - 1.0, cy - 5.0, 2.0, 10.0), 1.0, 1.0)

        # Active track fill
        fill_w = max(4.0, track_w * ratio)
        p.setBrush(QColor(pal.slider_fill))
        p.drawRoundedRect(QRectF(margin, cy - 2.2, fill_w, 4.4), 2.2, 2.2)

        # Pill-shaped glossy glass thumb
        tx = margin + track_w * ratio
        thumb_w, thumb_h = 18.0, 12.0
        t_rect = QRectF(tx - thumb_w * 0.5, cy - thumb_h * 0.5, thumb_w, thumb_h)
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor(17, 24, 39, 38) if pal.is_light else QColor(255, 255, 255, 160), 1.0))
        p.drawRoundedRect(t_rect, thumb_h * 0.5, thumb_h * 0.5)
        p.end()
