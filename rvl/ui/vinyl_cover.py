"""Liquid Glass Album Artwork widget with colored ambient glow, glossy top sheen, pause scale & Vinyl mode."""

from __future__ import annotations

from io import BytesIO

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
from PySide6.QtWidgets import QWidget


def _build_blurred_glow_pixmap(pm: QPixmap, target_dim: int) -> QPixmap:
    """Create a 1-time cached Pillow blurred halo pixmap from cover art (~42px glow)."""
    if pm.isNull() or target_dim <= 8:
        return QPixmap()
    try:
        from PIL import Image, ImageFilter

        qimg = pm.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        raw = bytes(qimg.constBits())
        im = Image.frombytes("RGBA", (qimg.width(), qimg.height()), raw, "raw", "RGBA")
        # Pad transparent margin so Gaussian glow spreads softly outside artwork bounds
        pad = 24
        canvas = Image.new("RGBA", (96 + pad * 2, 96 + pad * 2), (0, 0, 0, 0))
        canvas.paste(im.crop((0, 0, min(96, im.width), min(96, im.height))), (pad, pad))
        blurred = canvas.filter(ImageFilter.GaussianBlur(radius=16))
        out = blurred.resize((target_dim, target_dim), Image.Resampling.BILINEAR)
        out_bytes = out.tobytes("raw", "RGBA")
        res = QImage(out_bytes, target_dim, target_dim, target_dim * 4, QImage.Format.Format_RGBA8888).copy()
        return QPixmap.fromImage(res)
    except Exception:
        return QPixmap()


class HeroCoverWidget(QWidget):
    """Toggleable Album Art ('art' with colored glow + top gloss) or Rotating Vinyl turntable ('vinyl')."""

    style_toggled = Signal(str)  # "art" | "vinyl"

    def __init__(self, size_px: int = 180, *, margin_glow: int = 20, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._art_size = int(size_px)
        self._margin_glow = int(margin_glow)
        total = self._art_size + self._margin_glow * 2
        self.setFixedSize(total, total)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click cover artwork to switch between Album Art & Spinning Vinyl mode")

        self._pixmap = QPixmap()
        self._glow_pm = QPixmap()
        self._style_mode: str = "art"
        self._paused: bool = True
        self._reduce_motion: bool = False
        self._angle_deg: float = 0.0
        self._scale_val: float = 0.96
        self._accent = QColor("#FF3D9A")
        self._accent2 = QColor("#8B2CF5")

        from rvl.ui.tokens import hz_frame_interval_ms, query_widget_refresh_hz

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(hz_frame_interval_ms(query_widget_refresh_hz(self), max_hz=180.0, fallback_ms=16))
        self._spin_timer.timeout.connect(self._tick_spin)

        self._scale_anim = QPropertyAnimation(self, b"coverScale", self)
        self._scale_anim.setDuration(220)
        self._scale_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_scale(self) -> float:
        return self._scale_val

    def _set_scale(self, val: float) -> None:
        self._scale_val = float(val)
        self.update()

    coverScale = Property(float, _get_scale, _set_scale)

    def sizeHint(self) -> QSize:
        total = self._art_size + self._margin_glow * 2
        return QSize(total, total)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, 120)

    def set_display_size(self, art_px: int) -> None:
        clean = max(96, min(440, int(art_px)))
        if clean != self._art_size:
            self._art_size = clean
            total = self._art_size + self._margin_glow * 2
            self.setFixedSize(total, total)
            self._glow_pm = _build_blurred_glow_pixmap(self._pixmap, total) if not self._pixmap.isNull() else QPixmap()
            self.update()

    def set_cover_pixmap(self, pm: QPixmap) -> None:
        self._pixmap = pm if pm and not pm.isNull() else QPixmap()
        self._glow_pm = _build_blurred_glow_pixmap(self._pixmap, self.width()) if not self._pixmap.isNull() else QPixmap()
        self.update()

    def set_accent_color(self, hex_color: str, secondary_hex: str = "#8B2CF5") -> None:
        col = QColor(hex_color)
        if col.isValid():
            self._accent = col
        c2 = QColor(secondary_hex)
        if c2.isValid():
            self._accent2 = c2
        self.update()

    def set_reduce_motion(self, reduce_motion: bool) -> None:
        self._reduce_motion = bool(reduce_motion)
        self._sync_timer()

    def set_style_mode(self, mode: str) -> None:
        clean = "vinyl" if mode == "vinyl" else "art"
        if clean != self._style_mode:
            self._style_mode = clean
            self._sync_timer()
            self.update()

    def set_paused(self, paused: bool) -> None:
        paused_b = bool(paused)
        changed = paused_b != self._paused
        self._paused = paused_b
        self._sync_timer()
        target_s = 0.96 if paused_b else 1.0
        if changed and not self._reduce_motion and self.isVisible():
            self._scale_anim.stop()
            self._scale_anim.setStartValue(self._scale_val)
            self._scale_anim.setEndValue(target_s)
            self._scale_anim.start()
        elif self._scale_val != target_s and self._scale_anim.state() != QPropertyAnimation.State.Running:
            self._scale_val = target_s
            self.update()

    def _sync_timer(self) -> None:
        if self._style_mode == "vinyl" and not self._paused and not self._reduce_motion and self.isVisible():
            if not self._spin_timer.isActive():
                self._spin_timer.start()
        else:
            self._spin_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._spin_timer.stop()
        super().hideEvent(event)

    def _tick_spin(self) -> None:
        self._angle_deg = (self._angle_deg + 1.0) % 360.0
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            nxt = "vinyl" if self._style_mode == "art" else "art"
            self.set_style_mode(nxt)
            self.style_toggled.emit(nxt)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = float(self.width()), float(self.height())
        p.translate(w * 0.5, h * 0.5)
        p.scale(self._scale_val, self._scale_val)
        p.translate(-w * 0.5, -h * 0.5)

        if self._style_mode == "vinyl":
            self._paint_vinyl(p, w, h)
        else:
            self._paint_rounded_art(p, w, h)
        p.end()

    def _scaled_cover(self, w: int, h: int) -> QPixmap:
        key = (self._pixmap.cacheKey(), w, h)
        if getattr(self, "_scaled_key", None) != key:
            self._scaled_key = key
            self._scaled_pm = self._pixmap.scaled(
                w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
            )
        return self._scaled_pm

    def _paint_rounded_art(self, p: QPainter, w: float, h: float) -> None:
        m = float(self._margin_glow)
        rect = QRectF(m, m - 4.0, w - 2.0 * m, h - 2.0 * m)

        # Colored ambient blurred glow underneath artwork (copy blur ~42px opacity .75)
        if not self._glow_pm.isNull():
            p.save()
            p.setOpacity(0.75)
            p.drawPixmap(QRectF(0.0, 12.0, w, h), self._glow_pm, QRectF(self._glow_pm.rect()))
            p.restore()
        else:
            glow_r = max(rect.width(), rect.height()) * 0.65
            rg = QRadialGradient(rect.center().x(), rect.center().y() + 14.0, glow_r)
            c0 = QColor(self._accent)
            c0.setAlpha(155)
            c1 = QColor(self._accent2)
            c1.setAlpha(0)
            rg.setColorAt(0.0, c0)
            rg.setColorAt(1.0, c1)
            p.fillRect(self.rect(), rg)

        rad = min(28.0, rect.width() * 0.11)
        path = QPainterPath()
        path.addRoundedRect(rect, rad, rad)

        p.save()
        p.setClipPath(path)
        if not self._pixmap.isNull():
            scaled = self._scaled_cover(int(rect.width()), int(rect.height()))
            sx = rect.x() + (rect.width() - scaled.width()) * 0.5
            sy = rect.y() + (rect.height() - scaled.height()) * 0.5
            p.drawPixmap(QPointF(sx, sy), scaled)
        else:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, self._accent)
            grad.setColorAt(1.0, self._accent2)
            p.fillRect(rect, grad)

        # Subtle glossy top reflection matching Liquid Glass mockup
        sheen = QRadialGradient(rect.x() + rect.width() * 0.34, rect.y() + rect.height() * 0.18, rect.width() * 0.72)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 62))
        sheen.setColorAt(0.55, QColor(255, 255, 255, 16))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(rect, sheen)
        p.restore()

        # Soft specular rim
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 64), 1.1))
        p.drawRoundedRect(rect, rad, rad)

    def _paint_vinyl(self, p: QPainter, w: float, h: float) -> None:
        m = float(self._margin_glow)
        cx, cy = w * 0.5, h * 0.5
        deck = QRectF(m, m, w - 2.0 * m, h - 2.0 * m)
        p.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
        p.setBrush(QColor(18, 14, 30, 175))
        p.drawRoundedRect(deck, 28.0, 28.0)

        disc_r = min(deck.width(), deck.height()) * 0.43
        p.save()
        p.translate(cx, cy)
        p.rotate(self._angle_deg)

        vinyl_grad = QRadialGradient(0.0, 0.0, disc_r)
        vinyl_grad.setColorAt(0.35, QColor("#0B0812"))
        vinyl_grad.setColorAt(0.75, QColor("#161124"))
        vinyl_grad.setColorAt(1.0, QColor("#07040F"))
        p.setBrush(QBrush(vinyl_grad))
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.2))
        p.drawEllipse(QPointF(0.0, 0.0), disc_r, disc_r)

        p.setBrush(Qt.BrushStyle.NoBrush)
        for rr in (0.90, 0.78, 0.66, 0.54):
            p.setPen(QPen(QColor(255, 255, 255, 22), 0.9))
            p.drawEllipse(QPointF(0.0, 0.0), disc_r * rr, disc_r * rr)

        art_r = disc_r * 0.46
        art_clip = QPainterPath()
        art_clip.addEllipse(QPointF(0.0, 0.0), art_r, art_r)
        p.setClipPath(art_clip)
        if not self._pixmap.isNull():
            sz = int(art_r * 2.0)
            scaled = self._pixmap.scaled(sz, sz, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(QPointF(-scaled.width() * 0.5, -scaled.height() * 0.5), scaled)
        else:
            p.setBrush(self._accent)
            p.drawEllipse(QPointF(0.0, 0.0), art_r, art_r)
        p.restore()

        p.setBrush(QColor("#F8FAFC"))
        p.setPen(QPen(QColor("#0F172A"), 1.5))
        p.drawEllipse(QPointF(cx, cy), 6.0, 6.0)

        pivot = QPointF(deck.right() - 22.0, deck.top() + 22.0)
        head = QPointF(cx + disc_r * 0.46, cy + disc_r * 0.16) if not self._paused else QPointF(deck.right() - 22.0, cy + disc_r * 0.44)
        p.setPen(QPen(QColor("#E2E8F0"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(pivot, head)
        p.setBrush(self._accent if not self._paused else QColor("#64748B"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(pivot, 5.5, 5.5)
