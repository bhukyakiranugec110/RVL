"""Immersive Full-Window Lyrics Focus screen matching Apple Music / Liquid Glass mockup."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.audio_metadata import ParsedLyrics
from rvl.ui.icons import draw_line_icon
from rvl.ui.liquid_glass import GlassPanel, GlassPillButton, WindowButtons
from rvl.ui.lyrics_widget import SyncedLyricsWidget
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.tokens import LiquidThemePalette, resolve_liquid_palette, ui_font
from rvl.ui.transport_keys import TIP_BACK, TIP_FORWARD, TIP_NEXT, TIP_PREV, name_key, wire_back_and_forward
from rvl.ui.vinyl_cover import HeroCoverWidget


class _FocusProgressBar(QWidget):
    """Thin glowing horizontal seek bar inside the Lyrics Focus mini-transport capsule."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(18)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._dur = 0.0
        self._pos = 0.0
        self._drag = False
        self._accent = QColor("#FFFFFF")
        self._light = False

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self._light = pal.is_light
        self._accent = QColor(pal.slider_fill)
        self.update()

    def set_progress(self, pos: float, dur: float) -> None:
        self._dur = max(0.0, float(dur))
        if not self._drag:
            self._pos = max(0.0, float(pos))
            self.update()

    def _ratio(self, x: float) -> float:
        return max(0.0, min(1.0, x / max(1.0, float(self.width()))))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dur > 0:
            self._drag = True
            self._pos = self._ratio(event.position().x()) * self._dur
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag and self._dur > 0:
            self._pos = self._ratio(event.position().x()) * self._dur
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag and event.button() == Qt.MouseButton.LeftButton:
            self._drag = False
            if self._dur > 0:
                self.seek_requested.emit(self._ratio(event.position().x()) * self._dur)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        w, h = float(self.width()), float(self.height())
        cy = h * 0.5
        r = max(0.0, min(1.0, (self._pos / self._dur) if self._dur > 0 else 0.0))

        p.setBrush(QColor(17, 24, 39, 36) if self._light else QColor(255, 255, 255, 58))
        p.drawRoundedRect(QRectF(0.0, cy - 2.2, w, 4.4), 2.2, 2.2)

        fw = max(4.0, w * r)
        p.setBrush(self._accent)
        p.drawRoundedRect(QRectF(0.0, cy - 2.2, fw, 4.4), 2.2, 2.2)
        p.end()


class _WhiteCirclePlayBtn(QPushButton):
    """Crisp circular Play/Pause button matching Lyrics Focus & Mini Player screenshots."""

    def __init__(self, size_px: int = 38, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setFixedSize(size_px, size_px)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._paused = True
        self._light = False

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self.update()

    def set_light_mode(self, light: bool) -> None:
        self._light = bool(light)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        bg = QColor("#111827") if self._light else QColor("#FFFFFF")
        fg = "#FFFFFF" if self._light else "#0F0A1A"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawEllipse(r)
        pad = self.width() * 0.27
        ir = r.adjusted(pad, pad, -pad, -pad)
        draw_line_icon(p, "play" if self._paused else "pause", ir, fg, stroke=1.9)
        p.end()


class ImmersiveLyricsFocusView(QWidget):
    """Full-window Apple-Music style Lyrics Focus screen with left cover + giant duet lyrics + mini transport."""

    play_pause_requested = Signal()
    prev_requested = Signal()
    next_requested = Signal()
    chapter_requested = Signal(int)  # -1 back, 1 forward
    wind_started = Signal(int)
    wind_ended = Signal()
    seek_requested = Signal(float)
    exit_requested = Signal()
    sync_offset_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(40, 28, 40, 24)
        root.setSpacing(18)

        body = QHBoxLayout()
        body.setSpacing(40)

        # Left artwork + clean metadata + chips
        left = QWidget()
        left.setMaximumWidth(370)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(10)
        ll.addStretch(1)

        self.hero_cover = HeroCoverWidget(size_px=276, margin_glow=22, parent=self)
        ll.addWidget(self.hero_cover, 0, Qt.AlignmentFlag.AlignLeft)

        self.title_lbl = QLabel("No Track Playing")
        self.title_lbl.setFont(ui_font(24, 800, tight_tracking=True))
        self.title_lbl.setWordWrap(True)

        self.artist_lbl = QLabel("")
        self.artist_lbl.setFont(ui_font(15, 500))
        self.artist_lbl.setWordWrap(True)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.chip_synced = GlassPillButton("Synced lyrics")
        self.chip_synced.setFixedHeight(28)
        self.chip_synced.setEnabled(False)
        self.chip_duet = GlassPillButton("Duet view")
        self.chip_duet.setFixedHeight(28)
        self.chip_duet.setVisible(False)
        self.chip_duet.setEnabled(False)
        chips.addWidget(self.chip_synced)
        chips.addWidget(self.chip_duet)
        chips.addStretch(1)

        ll.addWidget(self.title_lbl)
        ll.addWidget(self.artist_lbl)
        ll.addLayout(chips)
        ll.addStretch(1)
        body.addWidget(left, 0)

        # Right giant kinetic duet lyrics
        self.lyrics_widget = SyncedLyricsWidget(immersive=True, parent=self)
        self.lyrics_widget.seek_requested.connect(self.seek_requested.emit)
        self.lyrics_widget.sync_offset_changed.connect(self.sync_offset_changed.emit)
        body.addWidget(self.lyrics_widget, 1)

        root.addLayout(body, 1)

        # Bottom-center floating glass-clear mini transport capsule
        cap_row = QHBoxLayout()
        cap_row.addStretch(1)
        self.transport_capsule = GlassPanel(material="clear", radius=32)
        self.transport_capsule.setFixedHeight(58)
        self.transport_capsule.setMinimumWidth(600)
        self.transport_capsule.setMaximumWidth(720)
        tl = QHBoxLayout(self.transport_capsule)
        tl.setContentsMargins(16, 8, 16, 8)
        tl.setSpacing(12)

        self.btn_prev = GlassPillButton("", icon_name="prev", icon_size=16)
        self.btn_prev.setFixedSize(34, 34)
        self.btn_prev.clicked.connect(self.prev_requested.emit)
        self.btn_back = GlassPillButton("", icon_name="rewind", icon_size=17)
        self.btn_forward = GlassPillButton("", icon_name="forward", icon_size=17)
        for b in (self.btn_back, self.btn_forward):
            b.setFixedSize(34, 34)
        self.hold_keys = wire_back_and_forward(self, self.btn_back, self.btn_forward, self.chapter_requested)

        self.btn_play = _WhiteCirclePlayBtn(40, self)
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = GlassPillButton("", icon_name="next", icon_size=16)
        self.btn_next.setFixedSize(34, 34)
        self.btn_next.clicked.connect(self.next_requested.emit)
        for b, tip in ((self.btn_prev, TIP_PREV), (self.btn_back, TIP_BACK), (self.btn_forward, TIP_FORWARD), (self.btn_next, TIP_NEXT)):
            name_key(b, tip)

        self.lbl_pos = QLabel("0:00")
        self.lbl_pos.setFont(ui_font(12, 600, tabular=True))
        self.progress = _FocusProgressBar(self)
        self.progress.seek_requested.connect(self.seek_requested.emit)
        self.lbl_rem = QLabel("-0:00")
        self.lbl_rem.setFont(ui_font(12, 600, tabular=True))

        self.btn_exit = GlassPillButton("", icon_name="close", icon_size=15)
        self.btn_exit.setFixedSize(34, 34)
        self.btn_exit.setToolTip("Close full-screen lyrics (Esc)")
        self.btn_exit.clicked.connect(self.exit_requested.emit)

        for b in (self.btn_play, self.btn_prev, self.btn_back, self.btn_forward, self.btn_next):
            tl.addWidget(b)
        tl.addSpacing(4)
        tl.addWidget(self.lbl_pos)
        tl.addWidget(self.progress, 1)
        tl.addWidget(self.lbl_rem)
        tl.addWidget(self.btn_exit)

        cap_row.addWidget(self.transport_capsule)
        cap_row.addStretch(1)
        root.addLayout(cap_row)

        self.window_buttons = WindowButtons(self)

        self.apply_palette(self._palette)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        wb = self.window_buttons
        wb.setGeometry(self.width() - 128, 12, 116, 36)
        wb.raise_()

    def apply_palette(self, pal: LiquidThemePalette) -> None:
        self._palette = pal
        self.transport_capsule.set_palette_tokens(pal)
        self.progress.set_palette_tokens(pal)
        self.btn_prev.set_palette_tokens(pal)
        self.btn_back.set_palette_tokens(pal)
        self.btn_forward.set_palette_tokens(pal)
        self.btn_next.set_palette_tokens(pal)
        self.btn_exit.set_palette_tokens(pal)
        self.window_buttons.set_palette_tokens(pal)
        self.chip_synced.set_palette_tokens(pal)
        self.chip_duet.set_palette_tokens(pal)
        self.btn_play.set_light_mode(pal.is_light)
        self.hero_cover.set_accent_color(pal.accent, pal.accent_secondary)
        self.hero_cover.set_reduce_motion(pal.reduce_motion)
        self.lyrics_widget.set_light_mode(pal.is_light)
        self.lyrics_widget.set_reduce_motion(pal.reduce_motion)

        self.title_lbl.setStyleSheet(f"color: {pal.text_primary}; background: transparent;")
        self.artist_lbl.setStyleSheet(f"color: {pal.text_secondary}; background: transparent;")
        self.lbl_pos.setStyleSheet(f"color: {pal.text_secondary}; background: transparent;")
        self.lbl_rem.setStyleSheet(f"color: {pal.text_secondary}; background: transparent;")

    def set_track_content(
        self,
        *,
        title: str,
        artist: str,
        cover_pm: QPixmap,
        lyrics: ParsedLyrics,
        duration: float,
    ) -> None:
        self.title_lbl.setText(title or "No Track Playing")
        self.artist_lbl.setText(artist or "")
        self.hero_cover.set_cover_pixmap(cover_pm)
        self.lyrics_widget.set_artists_hint(artist)
        self.lyrics_widget.set_lyrics(lyrics, duration=duration)
        self.chip_synced.setText("Synced lyrics" if lyrics.is_synced else ("Plain lyrics" if lyrics.lines else "No lyrics"))
        has_duet = any(ln.voice == "v2" for ln in lyrics.lines)
        self.chip_duet.setVisible(has_duet)

    def set_playback_state(self, *, paused: bool, pos: float, dur: float) -> None:
        self.btn_play.set_paused(paused)
        self.hero_cover.set_paused(paused)
        self.lyrics_widget.update_position(pos, dur)
        self.progress.set_progress(pos, dur)
        self.lbl_pos.setText(format_timestamp(pos))
        if dur > 0:
            self.lbl_rem.setText(f"-{format_timestamp(max(0.0, dur - pos))}")
        else:
            self.lbl_rem.setText("0:00")
