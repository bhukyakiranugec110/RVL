"""Apple-Music inspired Kinetic Duet Lyrics renderer with time-synced progress glow, distance blur & edge mask."""

from __future__ import annotations

import bisect
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
import re
import time

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.audio_metadata import LyricLine, ParsedLyrics


def _split_featured_artists(artists_str: str) -> list[str]:
    if not artists_str:
        return []
    parts = [p.strip() for p in re.split(r"[,;&]|feat\.?|ft\.?", artists_str, flags=re.IGNORECASE) if p.strip()]
    return parts


def _blur_qimage(src: QImage, radius_px: float) -> QImage:
    """Fast one-time offscreen optical blur via Pillow on cached lyric bitmap (never runs per-frame)."""
    if radius_px <= 0.15 or src.isNull():
        return src
    try:
        from PIL import Image, ImageFilter

        img_rgba = src.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = img_rgba.width(), img_rgba.height()
        if w <= 1 or h <= 1:
            return src
        raw = bytes(img_rgba.constBits())
        pil = Image.frombytes("RGBA", (w, h), raw, "raw", "RGBA")
        pil_blur = pil.filter(ImageFilter.GaussianBlur(radius=float(radius_px)))
        out_bytes = pil_blur.tobytes("raw", "RGBA")
        return QImage(out_bytes, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    except Exception:
        return src


class LyricsCanvas(QWidget):
    """Smooth spring-scrolled kinetic duet lyric renderer supporting Drawer & Lyrics Focus scales."""

    line_clicked = Signal(float)

    def __init__(self, *, immersive: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._immersive = bool(immersive)
        self._lyrics = ParsedLyrics()
        self._line_times: list[float] = []
        self._line_rects: list[tuple[int, QRectF, LyricLine]] = []
        self._cached_layout: list[tuple[float, float, LyricLine, bool, str]] = []
        self._total_h: float = 0.0
        self._active_idx: int = -1
        self._hover_idx: int = -1
        self._current_pos: float = 0.0
        self._duration: float = 0.0
        self._sync_offset: float = 0.0
        self._accent = QColor("#FF3D9A")
        self._light_mode: bool = False
        self._reduce_motion: bool = False
        self._artists_hint: list[str] = []
        self._scroll_y: float = 0.0
        self._target_y: float = 0.0
        self._manual_scroll_until: float = 0.0
        self._has_duet_v2: bool = False
        self._last_karaoke_paint_ts: float = 0.0
        self._layer_buf: QImage | None = None
        self._layer_buf_key: tuple[int, int, float] = (0, 0, 0.0)
        self._mask_grad: QLinearGradient | None = None
        self._mask_grad_h: int = 0
        self._blur_cache: OrderedDict[tuple[int, int, int, bool, int], QPixmap] = OrderedDict()

        # Cached fonts & metrics (avoid constructing 4+ QFonts on every paintEvent)
        self._f_active = self._build_font_active()
        self._f_inactive = self._build_font_inactive()
        self._f_sub = self._build_font_sub()
        self._f_singer = self._build_font_singer()
        self._f_empty = QFont()
        self._f_empty.setFamilies(["Inter", "Segoe UI Variable", "Segoe UI"])
        self._f_empty.setPixelSize(16 if self._immersive else 13)
        self._fm_act = QFontMetrics(self._f_active)
        self._fm_norm = QFontMetrics(self._f_inactive)
        self._fm_sub = QFontMetrics(self._f_sub)
        self._fm_sgr = QFontMetrics(self._f_singer)

        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(3500)
        self._resume_timer.timeout.connect(self._resume_auto_scroll)

        self._anim = QPropertyAnimation(self, b"scrollOffsetY", self)
        self._anim.setDuration(450)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _build_font_active(self) -> QFont:
        f = QFont()
        f.setFamilies(["Inter", "SF Pro Display", "Segoe UI Variable Display", "Segoe UI"])
        f.setPixelSize(52 if self._immersive else 24)
        f.setWeight(QFont.Weight.ExtraBold)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97.5)
        return f

    def _build_font_inactive(self) -> QFont:
        f = QFont()
        f.setFamilies(["Inter", "SF Pro Display", "Segoe UI Variable Text", "Segoe UI"])
        f.setPixelSize(36 if self._immersive else 18)
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 98.5)
        return f

    def _build_font_sub(self) -> QFont:
        f = QFont()
        f.setFamilies(["Inter", "SF Pro Text", "Segoe UI"])
        f.setPixelSize(16 if self._immersive else 12)
        f.setItalic(True)
        return f

    def _build_font_singer(self) -> QFont:
        f = QFont()
        f.setFamilies(["Inter", "SF Pro Text", "Segoe UI"])
        f.setPixelSize(12 if self._immersive else 10)
        f.setWeight(QFont.Weight.Bold)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108.0)
        return f

    def _font_active(self) -> QFont:
        return self._f_active

    def _font_inactive(self) -> QFont:
        return self._f_inactive

    def _font_sub(self) -> QFont:
        return self._f_sub

    def _font_singer(self) -> QFont:
        return self._f_singer

    def _get_scroll_y(self) -> float:
        return self._scroll_y

    def _set_scroll_y(self, val: float) -> None:
        self._scroll_y = float(val)
        self.update()

    scrollOffsetY = Property(float, _get_scroll_y, _set_scroll_y)

    def set_accent_color(self, hex_color: str) -> None:
        col = QColor(hex_color)
        if col.isValid():
            self._accent = col
            self.update()

    def set_light_mode(self, is_light: bool) -> None:
        if bool(is_light) != self._light_mode:
            self._light_mode = bool(is_light)
            self._blur_cache.clear()
            self.update()

    def set_reduce_motion(self, reduce_motion: bool) -> None:
        self._reduce_motion = bool(reduce_motion)
        self._anim.setDuration(0 if self._reduce_motion else 450)

    def set_artists_hint(self, artists_str: str) -> None:
        self._artists_hint = _split_featured_artists(artists_str)
        self._blur_cache.clear()
        self._rebuild_layout()
        self.update()

    def set_lyrics(self, lyrics: ParsedLyrics, duration: float = 0.0) -> None:
        self._lyrics = lyrics or ParsedLyrics()
        self._duration = max(0.0, float(duration))
        self._line_times = [ln.time_sec for ln in self._lyrics.lines]
        self._has_duet_v2 = any(x.voice == "v2" for x in self._lyrics.lines)
        self._active_idx = 0 if (self._lyrics.lines and not self._lyrics.is_synced) else -1
        self._hover_idx = -1
        self._manual_scroll_until = 0.0
        self._scroll_y = 0.0
        self._target_y = 0.0
        self._anim.stop()
        self._blur_cache.clear()
        self._rebuild_layout()
        if self._lyrics.is_synced and self._current_pos > 0:
            self.update_position(self._current_pos, self._duration)
        self.update()

    def set_sync_offset(self, offset_sec: float) -> None:
        self._sync_offset = float(offset_sec)
        self.update_position(self._current_pos, self._duration)

    def update_position(self, pos_sec: float, duration_sec: float = 0.0) -> None:
        self._current_pos = max(0.0, float(pos_sec))
        if duration_sec > 0:
            self._duration = float(duration_sec)
        if not self._lyrics.is_synced or not self._line_times:
            return
        eff_pos = self._current_pos + self._sync_offset
        idx = bisect.bisect_right(self._line_times, eff_pos) - 1
        if idx < 0:
            idx = -1
        if idx != self._active_idx:
            self._active_idx = idx
            if self._manual_scroll_until <= 0.0:
                self._center_on_active(animate=not self._reduce_motion)
            else:
                self.update()
        else:
            # Only repaint between line transitions when the active line has karaoke word timings (capped ~30 Hz)
            if 0 <= idx < len(self._lyrics.lines) and self._lyrics.lines[idx].words:
                now = time.monotonic()
                if (now - self._last_karaoke_paint_ts) >= 0.033:
                    self._last_karaoke_paint_ts = now
                    self.update()

    def _singer_for_line(self, idx: int, ln: LyricLine, prev_voice: str) -> tuple[bool, str]:
        v = ln.voice or "v1"
        if not self._has_duet_v2:
            return False, ""
        changed = idx > 0 and v != prev_voice
        if ln.singer_label:
            return (idx == 0 or changed), ln.singer_label.upper()
        if changed and v == "v2" and len(self._artists_hint) >= 2:
            return True, self._artists_hint[-1].upper()
        if changed and v == "v1" and len(self._artists_hint) >= 2:
            return True, self._artists_hint[0].upper()
        return False, ""

    def _compute_line_heights(self, width: int) -> list[tuple[float, float, LyricLine, bool, str]]:
        pad_x = 28 if self._immersive else 18
        usable_w = max(180, width - pad_x * 2)
        max_col_w = int(usable_w * (0.86 if self._has_duet_v2 else 1.0))
        fm_act = self._fm_act
        fm_norm = self._fm_norm
        fm_sub = self._fm_sub
        fm_sgr = self._fm_sgr

        entries: list[tuple[float, float, LyricLine, bool, str]] = []
        y = 0.0
        prev_voice = ""
        for idx, ln in enumerate(self._lyrics.lines):
            show_singer, singer_txt = self._singer_for_line(idx, ln, prev_voice)
            prev_voice = ln.voice or "v1"
            is_act = self._lyrics.is_synced and idx == self._active_idx
            fm = fm_act if is_act else fm_norm
            txt = ln.text or "♪"
            br = fm.boundingRect(0, 0, max_col_w, 600, Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, txt)
            h = float(br.height()) + (14.0 if self._immersive else 8.0)
            if show_singer and singer_txt:
                h += float(fm_sgr.height()) + 4.0
            if ln.sub_text:
                sbr = fm_sub.boundingRect(0, 0, max_col_w, 240, Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, ln.sub_text)
                h += float(sbr.height()) + 4.0
            entries.append((y, h, ln, show_singer, singer_txt))
            y += h + (22.0 if self._immersive else 14.0)
        return entries

    def _rebuild_layout(self) -> None:
        self._cached_layout = self._compute_line_heights(max(240, self.width()))
        self._total_h = (self._cached_layout[-1][0] + self._cached_layout[-1][1] + 40.0) if self._cached_layout else 0.0

    def _center_on_active(self, animate: bool = True) -> None:
        self._rebuild_layout()
        if not self._cached_layout or self._active_idx < 0 or self._active_idx >= len(self._cached_layout):
            return
        line_y, line_h, *_ = self._cached_layout[self._active_idx]
        target_center = self.height() * 0.40
        max_scroll = max(0.0, self._total_h - self.height() * 0.58)
        new_target = max(0.0, min(max_scroll, line_y + line_h * 0.5 - target_center))
        if abs(new_target - self._scroll_y) < 1.0:
            self._scroll_y = new_target
            self.update()
            return
        self._target_y = new_target
        self._anim.stop()
        if animate and not self._reduce_motion and self.isVisible():
            self._anim.setStartValue(self._scroll_y)
            self._anim.setEndValue(new_target)
            self._anim.start()
        else:
            self._scroll_y = new_target
            self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._center_on_active(animate=False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._blur_cache.clear()
        if self.isVisible():
            self._center_on_active(animate=False)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._lyrics.lines:
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        self._anim.stop()
        max_scroll = max(0.0, self._total_h - self.height() * 0.55)
        self._scroll_y = max(0.0, min(max_scroll, self._scroll_y - delta * 0.45))
        if self._lyrics.is_synced:
            self._manual_scroll_until = 1.0
            self._resume_timer.start()
        self.update()
        event.accept()

    def _resume_auto_scroll(self) -> None:
        self._manual_scroll_until = 0.0
        self._center_on_active(animate=not self._reduce_motion)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        y_pt = event.position().y()
        hovered = -1
        for idx, rect, _ln in self._line_rects:
            if rect.top() <= y_pt <= rect.bottom():
                hovered = idx
                break
        if hovered != self._hover_idx:
            self._hover_idx = hovered
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._lyrics.is_synced:
            y_pt = event.position().y()
            for _idx, rect, ln in self._line_rects:
                if rect.top() <= y_pt <= rect.bottom():
                    self._manual_scroll_until = 0.0
                    self.line_clicked.emit(max(0.0, ln.time_sec - self._sync_offset))
                    event.accept()
                    return
        super().mousePressEvent(event)

    def _active_line_progress(self, idx: int) -> float:
        """Compute smooth [0..1] playback progress across the active line or karaoke word spans."""
        if not self._lyrics.is_synced or not (0 <= idx < len(self._lyrics.lines)):
            return 1.0
        ln = self._lyrics.lines[idx]
        eff_pos = self._current_pos + self._sync_offset
        next_t = self._lyrics.lines[idx + 1].time_sec if idx + 1 < len(self._lyrics.lines) else (self._duration or (ln.time_sec + 5.0))
        end_t = max(ln.time_sec + 0.6, min(next_t, ln.time_sec + 9.0))
        if ln.words:
            total_chars = sum(len(w[1]) for w in ln.words)
            if total_chars > 0:
                reached = 0.0
                for wi, (wt, wtxt) in enumerate(ln.words):
                    wnext = ln.words[wi + 1][0] if wi + 1 < len(ln.words) else end_t
                    if eff_pos >= wnext:
                        reached += len(wtxt)
                    elif eff_pos > wt:
                        frac = (eff_pos - wt) / max(0.08, wnext - wt)
                        reached += len(wtxt) * min(1.0, max(0.0, frac))
                return max(0.06, min(1.0, reached / total_chars))
        return max(0.08, min(1.0, (eff_pos - ln.time_sec) / max(0.4, end_t - ln.time_sec)))

    def _inactive_blurred_pixmap(
        self,
        idx: int,
        text: str,
        width_px: int,
        height_px: int,
        align_flag: Qt.AlignmentFlag,
        blur_bucket: int,
    ) -> QPixmap:
        key = (idx, width_px, height_px, self._light_mode, blur_bucket)
        cached = self._blur_cache.get(key)
        if cached is not None:
            self._blur_cache.move_to_end(key)
            return cached

        img = QImage(max(4, width_px + 12), max(4, height_px + 12), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        ip = QPainter(img)
        ip.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ip.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        ip.setFont(self._font_inactive())
        fg = QColor("#111827") if self._light_mode else QColor("#FFFFFF")
        ip.setPen(fg)
        ip.drawText(
            QRectF(6.0, 6.0, float(width_px), float(height_px)),
            align_flag | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            text,
        )
        ip.end()

        rad = 0.0 if blur_bucket == 0 else (0.55 if blur_bucket == 1 else 1.15)
        blurred = _blur_qimage(img, rad) if rad > 0.1 else img
        pm = QPixmap.fromImage(blurred)
        self._blur_cache[key] = pm
        while len(self._blur_cache) > 160:
            self._blur_cache.popitem(last=False)
        return pm

    def paintEvent(self, _event: QPaintEvent) -> None:
        w = self.width()
        h = self.height()
        if w <= 2 or h <= 2:
            return

        dpr = max(1.0, float(self.devicePixelRatioF()))
        buf_key = (max(1, int(round(w * dpr))), max(1, int(round(h * dpr))), dpr)
        if self._layer_buf is None or self._layer_buf_key != buf_key:
            self._layer_buf = QImage(buf_key[0], buf_key[1], QImage.Format.Format_ARGB32_Premultiplied)
            self._layer_buf.setDevicePixelRatio(dpr)
            self._layer_buf_key = buf_key
        layer = self._layer_buf
        layer.fill(Qt.GlobalColor.transparent)
        p = QPainter(layer)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        self._line_rects = []
        base_fg = QColor(17, 24, 39) if self._light_mode else QColor(255, 255, 255)
        if not self._lyrics.lines:
            c_empty = QColor(base_fg)
            c_empty.setAlpha(155)
            p.setPen(c_empty)
            p.setFont(self._f_empty)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No embedded or .lrc lyrics found for this track")
            p.end()
            wp = QPainter(self)
            wp.drawImage(0, 0, layer)
            wp.end()
            return

        if not self._cached_layout:
            self._rebuild_layout()

        pad_x = 28 if self._immersive else 18
        usable_w = max(180, w - pad_x * 2)
        col_w = usable_w * 0.86 if self._has_duet_v2 else usable_w
        active_font = self._f_active
        inactive_font = self._f_inactive
        sub_font = self._f_sub
        singer_font = self._f_singer
        fm_act = self._fm_act
        fm_norm = self._fm_norm
        fm_sgr = self._fm_sgr

        base_offset_y = (h * 0.14 if not self._lyrics.is_synced else 24.0) - self._scroll_y
        for idx, (ly, lh, ln, show_singer, singer_txt) in enumerate(self._cached_layout):
            draw_y = base_offset_y + ly
            if draw_y + lh < -28 or draw_y > h + 28:
                continue

            is_v2 = ln.voice == "v2"
            align_h = Qt.AlignmentFlag.AlignRight if is_v2 else Qt.AlignmentFlag.AlignLeft
            col_x = float(pad_x + (usable_w - col_w) if is_v2 else pad_x)
            hit_rect = QRectF(float(pad_x), draw_y, float(usable_w), lh)
            self._line_rects.append((idx, hit_rect, ln))

            cur_y = draw_y
            if show_singer and singer_txt:
                s_col = QColor(base_fg)
                s_col.setAlpha(170)
                p.setFont(singer_font)
                p.setPen(s_col)
                p.drawText(
                    QRectF(col_x, cur_y, col_w, float(fm_sgr.height()) + 4.0),
                    align_h | Qt.AlignmentFlag.AlignTop,
                    singer_txt,
                )
                cur_y += float(fm_sgr.height()) + 4.0

            is_active = self._lyrics.is_synced and idx == self._active_idx
            is_hover = self._lyrics.is_synced and idx == self._hover_idx
            dist = abs(idx - self._active_idx) if (self._lyrics.is_synced and self._active_idx >= 0) else 0
            txt = ln.text or "♪"
            text_rect = QRectF(col_x, cur_y, col_w, max(24.0, lh - (cur_y - draw_y)))

            if is_hover and not is_active:
                p.setPen(Qt.PenStyle.NoPen)
                hov = QColor(base_fg)
                hov.setAlpha(14)
                p.setBrush(hov)
                p.drawRoundedRect(hit_rect.adjusted(-6, -2, 6, 4), 12.0, 12.0)

            if is_active:
                p.setFont(active_font)
                # Subtle crisp glow without blurring glyphs
                glow_col = QColor(self._accent if self._light_mode else base_fg)
                glow_col.setAlpha(28 if self._light_mode else 26)
                p.setPen(glow_col)
                p.drawText(text_rect.translated(0.0, 1.0), align_h | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, txt)

                if ln.words:
                    prog = self._active_line_progress(idx)
                    unlit = QColor(base_fg)
                    unlit.setAlpha(196)
                    p.setPen(unlit)
                    p.drawText(text_rect, align_h | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, txt)

                    br = fm_act.boundingRect(0, 0, int(col_w), 600, align_h | Qt.TextFlag.TextWordWrap, txt)
                    clip_x = col_x + (col_w - float(br.width())) * (1.0 - prog) if is_v2 else col_x
                    clip_w = max(8.0, float(col_w) * prog)
                    p.save()
                    p.setClipRect(QRectF(clip_x, text_rect.top() - 4.0, clip_w, text_rect.height() + 8.0))
                    lit = QColor(base_fg)
                    lit.setAlpha(255)
                    p.setPen(lit)
                    p.drawText(text_rect, align_h | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, txt)
                    p.restore()
                else:
                    lit = QColor(base_fg)
                    lit.setAlpha(255)
                    p.setPen(lit)
                    p.drawText(text_rect, align_h | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, txt)
            else:
                if not self._lyrics.is_synced:
                    alpha = 216
                elif is_hover:
                    alpha = 235
                elif dist == 1:
                    alpha = 190
                elif dist == 2:
                    alpha = 148
                else:
                    alpha = 108
                col_inact = QColor(base_fg)
                col_inact.setAlpha(alpha)
                p.setFont(inactive_font)
                p.setPen(col_inact)
                p.drawText(text_rect, align_h | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, txt)

            if ln.sub_text:
                p.setFont(sub_font)
                scol = QColor(base_fg)
                scol.setAlpha(210 if is_active else 145)
                p.setPen(scol)
                br_t = (fm_act if is_active else fm_norm).boundingRect(0, 0, int(col_w), 600, align_h | Qt.TextFlag.TextWordWrap, txt)
                sub_rect = QRectF(col_x, cur_y + float(br_t.height()) + 4.0, col_w, 60.0)
                p.drawText(sub_rect, align_h | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, ln.sub_text)

        # Smooth vertical edge fade mask (cached per height)
        if self._mask_grad is None or self._mask_grad_h != h:
            mg = QLinearGradient(0.0, 0.0, 0.0, float(h))
            mg.setColorAt(0.00, QColor(0, 0, 0, 0))
            mg.setColorAt(0.08, QColor(0, 0, 0, 255))
            mg.setColorAt(0.88, QColor(0, 0, 0, 255))
            mg.setColorAt(1.00, QColor(0, 0, 0, 0))
            self._mask_grad = mg
            self._mask_grad_h = h
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.fillRect(0, 0, w, h, self._mask_grad)
        p.end()

        wp = QPainter(self)
        wp.drawImage(0, 0, layer)
        wp.end()


class SyncedLyricsWidget(QWidget):
    """Glass Lyrics Drawer header + kinetic duet time-synced canvas."""

    seek_requested = Signal(float)
    sync_offset_changed = Signal(float)

    def __init__(self, *, immersive: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lyrics = ParsedLyrics()
        self._offset = 0.0
        self._light_mode = False

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 2)
        root.setSpacing(6)

        self.hdr_widget = QWidget()
        hdr = QHBoxLayout(self.hdr_widget)
        hdr.setContentsMargins(8, 2, 8, 2)
        hdr.setSpacing(6)
        self.lbl_status = QLabel("Synced · none")
        self.btn_sync_minus = QPushButton("-0.5s")
        self.btn_sync_plus = QPushButton("+0.5s")
        self.btn_load_lrc = QPushButton(".lrc")
        self.btn_load_lrc.setToolTip("Load external .lrc / .elrc lyrics file")
        self.btn_copy = QPushButton("Copy")
        for b in (self.btn_sync_minus, self.btn_sync_plus, self.btn_load_lrc, self.btn_copy):
            b.setFixedHeight(24)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        hdr.addWidget(self.lbl_status)
        hdr.addStretch(1)
        hdr.addWidget(self.btn_sync_minus)
        hdr.addWidget(self.btn_sync_plus)
        hdr.addWidget(self.btn_load_lrc)
        hdr.addWidget(self.btn_copy)
        self.hdr_widget.setVisible(not immersive)
        root.addWidget(self.hdr_widget)

        self.canvas = LyricsCanvas(immersive=immersive, parent=self)
        self.canvas.line_clicked.connect(self.seek_requested.emit)
        root.addWidget(self.canvas, 1)

        self.btn_sync_minus.clicked.connect(lambda: self._nudge_offset(-0.5))
        self.btn_sync_plus.clicked.connect(lambda: self._nudge_offset(0.5))
        self.btn_load_lrc.clicked.connect(self._browse_lrc)
        self.btn_copy.clicked.connect(self._copy_lyrics)
        self._apply_header_styles()

    def _apply_header_styles(self) -> None:
        if self._light_mode:
            fg = "rgba(17, 24, 39, 175)"
            pill = (
                "QPushButton { background-color: rgba(17,24,39,18); border: 1px solid rgba(17,24,39,34); "
                "border-radius: 12px; color: #111827; font-size: 10px; font-weight: 600; padding: 1px 9px; }"
                "QPushButton:hover { background-color: rgba(17,24,39,34); }"
            )
        else:
            fg = "rgba(255, 255, 255, 168)"
            pill = (
                "QPushButton { background-color: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,34); "
                "border-radius: 12px; color: #F8FAFC; font-size: 10px; font-weight: 600; padding: 1px 9px; }"
                "QPushButton:hover { background-color: rgba(255,255,255,38); }"
            )
        self.lbl_status.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {fg}; background: transparent;")
        for b in (self.btn_sync_minus, self.btn_sync_plus, self.btn_load_lrc, self.btn_copy):
            b.setStyleSheet(pill)

    def set_light_mode(self, is_light: bool) -> None:
        self._light_mode = bool(is_light)
        self.canvas.set_light_mode(is_light)
        self._apply_header_styles()

    def set_reduce_motion(self, reduce_motion: bool) -> None:
        self.canvas.set_reduce_motion(reduce_motion)

    def set_accent_color(self, hex_color: str) -> None:
        self.canvas.set_accent_color(hex_color)

    def set_artists_hint(self, artists_str: str) -> None:
        self.canvas.set_artists_hint(artists_str)

    def set_sync_offset(self, offset_sec: float) -> None:
        self._offset = max(-10.0, min(10.0, float(offset_sec)))
        self.canvas.set_sync_offset(self._offset)
        self._update_status_label()

    def _nudge_offset(self, delta: float) -> None:
        self.set_sync_offset(self._offset + delta)
        self.sync_offset_changed.emit(self._offset)

    def set_lyrics(self, lyrics: ParsedLyrics, duration: float = 0.0) -> None:
        self._lyrics = lyrics or ParsedLyrics()
        self.canvas.set_lyrics(self._lyrics, duration=duration)
        self._update_status_label()

    def update_position(self, pos_sec: float, duration_sec: float = 0.0) -> None:
        self.canvas.update_position(pos_sec, duration_sec)

    def active_line_text(self) -> str:
        idx = self.canvas._active_idx
        if 0 <= idx < len(self._lyrics.lines):
            return self._lyrics.lines[idx].text
        return ""

    def _update_status_label(self) -> None:
        src = self._lyrics.source or "local"
        if self._lyrics.is_synced:
            off = f" ({self._offset:+.1f}s)" if abs(self._offset) >= 0.05 else ""
            self.lbl_status.setText(f"Synced · {src}{off}")
            self.btn_sync_minus.setVisible(True)
            self.btn_sync_plus.setVisible(True)
        elif self._lyrics.lines:
            self.lbl_status.setText(f"Plain · {src}")
            self.btn_sync_minus.setVisible(False)
            self.btn_sync_plus.setVisible(False)
        else:
            self.lbl_status.setText("No Lyrics")
            self.btn_sync_minus.setVisible(False)
            self.btn_sync_plus.setVisible(False)

    def _copy_lyrics(self) -> None:
        if self._lyrics.plain_text:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(self._lyrics.plain_text)

    def _browse_lrc(self) -> None:
        from rvl.engine.audio_metadata import parse_lyrics

        path, _ = QFileDialog.getOpenFileName(self, "Load Lyrics File (.lrc / .txt)", "", "Lyrics (*.lrc *.elrc *.txt)")
        if path:
            try:
                txt = Path(path).read_text(encoding="utf-8", errors="replace")
                self.set_lyrics(parse_lyrics(txt, source="file"))
            except OSError:
                pass
