"""Apple iOS 26 / macOS Tahoe 'Liquid Glass' Music Shell for RVL Music."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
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
    QAbstractItemView,
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.audio_metadata import (
    ParsedLyrics,
    extract_dominant_palette,
    extract_palette_blobs,
    find_folder_cover_art,
)
from rvl.engine.dll_loader import get_resource_path
from rvl.ui.fullscreen_controller import AnimatedPlayPauseButton
from rvl.ui.icons import line_icon
from rvl.ui.liquid_glass import (
    GlassPanel,
    GlassPillButton,
    GlassSegmentedControl,
    GlassVolumeSlider,
    LiquidMeshBackdrop,
)
from rvl.ui.lyrics_focus_view import ImmersiveLyricsFocusView
from rvl.ui.lyrics_widget import SyncedLyricsWidget
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.tokens import (
    RADIUS_CARD,
    RADIUS_PANEL_LG,
    RADIUS_PANEL_MD,
    RADIUS_PANEL_SM,
    RADIUS_PILL,
    SPACE_8,
    SPACE_12,
    SPACE_16,
    SPACE_20,
    SPACE_24,
    LiquidThemePalette,
    resolve_liquid_palette,
    short_codec_name,
    split_song_title_and_subtitle,
    ui_font,
)
from rvl.ui.vinyl_cover import HeroCoverWidget
from rvl.ui.waveform_seekbar import MiniSpectrumBar, WaveformSeekbar


_QUICK_EQ_PRESETS: tuple[tuple[str, str], ...] = (
    ("Clean Bass / Controlled V-Shape", "Music Hi-Fi — Deep tight sub-bass + crisp vocals"),
    ("Reference / Balanced Audiophile", "Reference Studio — Warm, balanced & zero-coloration"),
    ("Vocal & Acoustic Clarity", "Voice / Podcasts / Acoustic — Clear mid presence"),
    ("Warm & Fatigue-Free", "Late-Night Listening — Smooth highs, zero ear fatigue"),
    ("Immersive Detail & Soundstage", "Live / Spatial Air — Open stage & crisp detail"),
    ("RVK", "Cinema 20-Band — Immersive movie & dialogue balance"),
    ("Flat", "Flat 0.0 dB — Bypass EQ shaping"),
)


class _LiquidPlayPauseButton(AnimatedPlayPauseButton):
    """60px glossy primary Play/Pause button (clean white Apple Music circle in auto mode)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(60, 60)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._accent = QColor("#FFFFFF")
        self._accent2 = QColor("#CBD5E1")
        self._pressed = False

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        c1 = QColor(pal.accent)
        c2 = QColor(pal.accent_secondary)
        if c1.isValid():
            self._accent = c1
        if c2.isValid():
            self._accent2 = c2
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if self._pressed:
            p.translate(w * 0.5, h * 0.5)
            p.scale(0.96, 0.96)
            p.translate(-w * 0.5, -h * 0.5)

        is_white_mode = self._accent.lightnessF() > 0.72
        rect = QRectF(3.0, 3.0, w - 6.0, h - 6.0)
        glow = QColor(self._accent)
        glow.setAlpha(46 if is_white_mode else 105)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(rect.adjusted(-2.5, -1.5, 2.5, 3.0))

        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if is_white_mode:
            grad.setColorAt(0.0, QColor("#FFFFFF"))
            grad.setColorAt(1.0, QColor("#E2E8F0"))
        else:
            grad.setColorAt(0.0, self._accent)
            grad.setColorAt(1.0, self._accent2)
        p.setBrush(grad)
        p.drawEllipse(rect)

        spec = QRadialGradient(rect.x() + rect.width() * 0.30, rect.y() + rect.height() * 0.24, rect.width() * 0.58)
        spec.setColorAt(0.0, QColor(255, 255, 255, 130))
        spec.setColorAt(0.6, QColor(255, 255, 255, 22))
        spec.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(spec)
        p.drawEllipse(rect)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 145 if is_white_mode else 128), 1.1))
        p.drawEllipse(rect)
        glyph_c = QColor("#0F172A") if is_white_mode else QColor("#FFFFFF")
        self._paint_morph_glyph(p, scale_factor=1.20, glyph_color=glyph_c)
        p.end()


class _SearchCapsuleButton(GlassPanel):
    """Floating glass search capsule ('Search songs, artists, lyrics' + 'Ctrl K')."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(material="clear", radius=RADIUS_PILL, hover_lift=True, parent=parent)
        self.setFixedHeight(40)
        self.setMinimumWidth(160)
        self.setMaximumWidth(390)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(8)

        self.ico = QLabel()
        self.ico.setFixedSize(16, 16)
        self.lbl = QLabel("Search songs, artists, lyrics")
        self.lbl.setFont(ui_font(12, QFont.Weight.Medium))
        self.kbd = QLabel("Ctrl K")
        self.kbd.setFont(ui_font(10, QFont.Weight.DemiBold))
        self.kbd.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lay.addWidget(self.ico)
        lay.addWidget(self.lbl, 1)
        lay.addWidget(self.kbd)

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        super().set_palette_tokens(pal)
        self.ico.setPixmap(line_icon("search", 15, pal.text_secondary, stroke=1.8).pixmap(15, 15))
        self.lbl.setStyleSheet(f"color: {pal.text_muted}; background: transparent; border: none;")
        if pal.is_light:
            self.kbd.setStyleSheet(
                "color: #374151; background-color: rgba(17, 24, 39, 16); "
                "border: none; border-radius: 8px; padding: 3px 8px;"
            )
        else:
            self.kbd.setStyleSheet(
                "color: rgba(255, 255, 255, 200); background-color: rgba(255, 255, 255, 22); "
                "border: none; border-radius: 8px; padding: 3px 8px;"
            )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class _LogoBadgeWidget(QWidget):
    """32x32 glossy rounded app logo tile showing RVL icon (never pink monogram)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(32, 32)
        self._is_light = False
        self._logo_pm = QPixmap()
        p = get_resource_path("assets", "icons", "rvl_256.png")
        if p.is_file():
            pm = QPixmap(str(p))
            if not pm.isNull():
                self._logo_pm = pm

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self._is_light = pal.is_light
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = QRectF(1.0, 1.0, 30.0, 30.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 9.0, 9.0)

        p.save()
        p.setClipPath(path)
        p.fillPath(path, QColor(12, 14, 22, 220) if not self._is_light else QColor(17, 24, 39, 235))
        if not self._logo_pm.isNull():
            scaled = self._logo_pm.scaled(
                30,
                30,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(1, 1, scaled)
        else:
            p.setFont(ui_font(15, QFont.Weight.ExtraBold))
            p.setPen(QColor("#FFFFFF"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "R")
        p.restore()

        p.setPen(QPen(QColor(255, 255, 255, 92), 1.0))
        p.drawPath(path)
        p.end()


class _ClickableDspCard(GlassPanel):
    """Sidebar bottom 'AUDIO DSP' glass card showing active preset + 10-bar gradient EQ."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(material="clear", radius=RADIUS_CARD, hover_lift=True, parent=parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Open Audio Effects & Equalizer Studio (Ctrl+E)")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class _CarouselTrackCard(GlassPanel):
    """Liquid Glass Up Next queue card (44px rounded artwork + title + artist)."""

    clicked = Signal(int)

    def __init__(
        self,
        queue_idx: int,
        title: str,
        artist: str,
        thumb: QPixmap,
        is_current: bool,
        pal: LiquidThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(material="clear", radius=16, hover_lift=True, parent=parent)
        self._queue_idx = int(queue_idx)
        self._is_current = bool(is_current)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(236, 56)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(7, 6, 10, 6)
        lay.setSpacing(10)

        art_lbl = QLabel()
        art_lbl.setFixedSize(44, 44)
        art_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if not thumb.isNull():
            scaled = thumb.scaled(
                44,
                44,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            rounded = QPixmap(44, 44)
            rounded.fill(Qt.GlobalColor.transparent)
            pt = QPainter(rounded)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(QRectF(0.0, 0.0, 44.0, 44.0), 11.0, 11.0)
            pt.setClipPath(path)
            pt.drawPixmap(0, 0, scaled)
            pt.end()
            art_lbl.setPixmap(rounded)
        else:
            bg_c = "rgba(17, 24, 39, 28)" if pal.is_light else "rgba(255, 255, 255, 26)"
            art_lbl.setStyleSheet(f"background: {bg_c}; border-radius: 11px;")
        lay.addWidget(art_lbl)

        txt = QVBoxLayout()
        txt.setSpacing(1)
        clean_t, clean_a, _ = split_song_title_and_subtitle(title or "Untitled", artist or "")
        tf = ui_font(12, QFont.Weight.Bold)
        af = ui_font(11, QFont.Weight.Normal)
        el_t = QFontMetrics(tf).elidedText(clean_t, Qt.TextElideMode.ElideRight, 158)
        sub_a = "" if clean_a in ("", "Unknown Artist") else clean_a
        el_a = QFontMetrics(af).elidedText(sub_a, Qt.TextElideMode.ElideRight, 158) if sub_a else ""
        self._t_lbl = QLabel(el_t)
        self._t_lbl.setFont(tf)
        self._a_lbl = QLabel(el_a)
        self._a_lbl.setFont(af)
        txt.addWidget(self._t_lbl)
        txt.addWidget(self._a_lbl)
        lay.addLayout(txt, 1)

        self.apply_palette_tokens(pal)

    def apply_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self.set_palette_tokens(pal)
        t_col = pal.accent if (self._is_current and pal.is_light) else pal.text_primary
        self._t_lbl.setStyleSheet(f"color: {t_col}; background: transparent; border: none;")
        self._a_lbl.setStyleSheet(f"color: {pal.text_secondary}; background: transparent; border: none;")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._queue_idx)
            event.accept()
            return
        super().mousePressEvent(event)


class AudioOnlyView(QWidget):
    """Liquid Glass Music Shell matching Now Playing + Immersive Lyrics Focus specs."""

    mouse_moved = Signal()
    mouse_left = Signal()

    play_pause_requested = Signal()
    prev_requested = Signal()
    next_requested = Signal()
    seek_requested = Signal(float)
    volume_changed = Signal(int)
    mute_toggled = Signal()
    shuffle_toggled = Signal(bool)
    repeat_cycled = Signal()
    favorite_toggled = Signal()
    queue_item_activated = Signal(int)
    queue_move_requested = Signal(int, int)
    queue_remove_requested = Signal(list)
    browse_folders_requested = Signal()
    navigate_library_requested = Signal(str)
    open_effects_requested = Signal()
    switch_eq_preset_requested = Signal(str)
    toggle_mini_card_requested = Signal()
    open_command_palette_requested = Signal()
    content_mode_override_requested = Signal(str)
    lyrics_offset_changed = Signal(float)
    cover_style_changed = Signal(str)
    right_tab_changed = Signal(str)
    sidebar_toggled = Signal(bool)
    output_device_requested = Signal()
    sleep_timer_requested = Signal()
    appearance_palette_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._media_path: str = ""
        self._duration: float = 0.0
        self._position: float = 0.0
        self._paused: bool = True
        self._cover_bytes: bytes | None = None
        self._cover_key: str = ""
        self._album_blobs: list[str] | None = None
        self._album_accent: str = ""
        self._appearance_preset: str = "auto"
        self._reduce_transparency: bool = False
        self._reduce_motion: bool = False
        self._liquid_palette: LiquidThemePalette = resolve_liquid_palette("auto")
        self._palette: tuple[str, str, str] = ("#07040F", "#0B0617", self._liquid_palette.accent)
        self._repeat_mode: str = "off"
        self._muted: bool = False
        self._volume: int = 100
        self._favorite: bool = False
        self._device_is_headphones: bool = True
        self._active_nav_key: str = "now_playing"
        self._current_lyrics: ParsedLyrics = ParsedLyrics()
        self._current_clean_title: str = "No Track Playing"
        self._current_artists: str = ""
        self._thumb_cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._sidebar_user_collapsed: bool = True
        self._sidebar_effective_collapsed: bool = True
        self._measured_bit_depth: int = 0
        self._measured_bitrate_bps: int = 0
        self._default_art_pm = QPixmap()
        logo = get_resource_path("assets", "icons", "rvl_256.png")
        if logo.is_file():
            self._default_art_pm = QPixmap(str(logo))

        # Backwards-compatible hidden label / pill aliases for callers
        self.cover_label = QLabel(self)
        self.cover_label.setFixedSize(240, 240)
        self.cover_label.hide()
        self.format_badge = QLabel(self)
        self.format_badge.hide()
        self.content_mode_pill = QPushButton("MUSIC AUDIO", self)
        self.content_mode_pill.hide()

        self._build_ui()
        self._install_mouse_filters()
        self._set_default_art()
        self.apply_appearance(
            preset_id=self._appearance_preset,
            reduce_transparency=self._reduce_transparency,
            reduce_motion=self._reduce_motion,
        )

    def _build_ui(self) -> None:
        self.backdrop = LiquidMeshBackdrop(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.mode_stack = QStackedWidget(self)
        outer.addWidget(self.mode_stack)

        # ── PAGE 0: Desktop Now Playing Dashboard ─────────────────────────
        np_page = QWidget()
        root = QVBoxLayout(np_page)
        self._np_root_layout = root
        root.setContentsMargins(SPACE_20, SPACE_20, SPACE_20, SPACE_20)
        root.setSpacing(SPACE_20)

        upper_row = QHBoxLayout()
        upper_row.setSpacing(SPACE_20)

        # ── 1. Left Glass Sidebar (78px collapsed default, radius 30) ──────
        self.sidebar_frame = GlassPanel(material="regular", radius=RADIUS_PANEL_MD)
        self.sidebar_frame.setObjectName("MusicSidebar")
        self.sidebar_frame.setFixedWidth(78)
        sb = QVBoxLayout(self.sidebar_frame)
        sb.setContentsMargins(12, 14, 12, 14)
        sb.setSpacing(6)
        self._sidebar_lay = sb

        self._brand_row = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._brand_row.setSpacing(8)
        self._brand_row.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.logo_tile = _LogoBadgeWidget(self.sidebar_frame)
        # Keep hidden brand_lbl attribute for compatibility; player shows zero "RVL Music" text
        self.brand_lbl = QLabel("")
        self.brand_lbl.hide()
        self._brand_spacer = QWidget(self.sidebar_frame)
        self._brand_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._brand_spacer.setFixedHeight(1)
        self._brand_spacer.hide()
        self.btn_sidebar_toggle = GlassPillButton("", icon_name="menu", circle=True, icon_size=15)
        self.btn_sidebar_toggle.setFixedSize(28, 28)
        self.btn_sidebar_toggle.setToolTip("Collapse / Expand Sidebar")
        self.btn_sidebar_toggle.clicked.connect(self._toggle_sidebar_manual)
        self._brand_row.addWidget(self.logo_tile, 0, Qt.AlignmentFlag.AlignHCenter)
        self._brand_row.addWidget(self._brand_spacer, 1)
        self._brand_row.addWidget(self.btn_sidebar_toggle, 0, Qt.AlignmentFlag.AlignHCenter)
        sb.addLayout(self._brand_row)
        sb.addSpacing(4)

        self._nav_buttons: list[tuple[str, GlassPillButton, str, str]] = []
        nav_specs = [
            ("now_playing", "Now Playing", "now_playing", lambda: self._set_focus_mode(False)),
            ("songs", "All Songs", "songs", lambda: self.navigate_library_requested.emit("all")),
            ("albums", "Albums", "albums", lambda: self.navigate_library_requested.emit("albums")),
            ("artists", "Artists", "artists", lambda: self.navigate_library_requested.emit("artists")),
            ("favorites", "Favourites", "heart", lambda: self.navigate_library_requested.emit("favorites")),
            ("lyrics_focus", "Lyrics Focus", "lyrics", lambda: self._toggle_focus_mode()),
            ("eq", "Equalizer", "sliders", lambda: self._select_right_tab(2)),
            ("video", "Video", "video", lambda: self.content_mode_override_requested.emit("video")),
        ]
        for nav_key, full_lbl, ico_name, handler in nav_specs:
            btn = GlassPillButton(full_lbl, icon_name=ico_name, icon_size=16)
            btn.setCheckable(True)
            btn.setChecked(nav_key == "now_playing")
            btn.setFixedHeight(33)
            btn.setFont(ui_font(13, QFont.Weight.Medium))
            btn.setToolTip(full_lbl)
            btn.clicked.connect(lambda _c=False, nk=nav_key, fn=handler: self._on_nav_clicked(nk, fn))
            sb.addWidget(btn)
            self._nav_buttons.append((nav_key, btn, full_lbl, ico_name))

        sb.addStretch(1)

        # Bottom Audio DSP card showing active preset + 10-bar gradient mini EQ
        self.dsp_card = _ClickableDspCard(self.sidebar_frame)
        self.dsp_card.clicked.connect(self.open_effects_requested.emit)
        self.btn_effects_rail = self.dsp_card  # Backwards-compatible alias
        dsp_lay = QVBoxLayout(self.dsp_card)
        dsp_lay.setContentsMargins(10, 10, 10, 10)
        dsp_lay.setSpacing(5)
        self.lbl_dsp_hdr = QLabel("AUDIO DSP")
        self.lbl_dsp_hdr.setFont(ui_font(10, QFont.Weight.Bold))
        self.lbl_dsp_preset = QLabel("Clean Bass · V-Shape")
        self.lbl_dsp_preset.setFont(ui_font(12, QFont.Weight.Bold))
        self.lbl_dsp_preset.setWordWrap(True)
        self.spectrum_bar = MiniSpectrumBar(bar_count=10, height_px=34, parent=self.dsp_card)
        self.spectrum_bar.setMinimumHeight(34)
        dsp_lay.addWidget(self.lbl_dsp_hdr)
        dsp_lay.addWidget(self.lbl_dsp_preset)
        dsp_lay.addWidget(self.spectrum_bar)
        sb.addWidget(self.dsp_card)

        self._apply_sidebar_collapse(True)

        upper_row.addWidget(self.sidebar_frame, 0)

        # ── Right workspace area: Floating Top Bar + Main Split ───────────
        work_col = QVBoxLayout()
        work_col.setSpacing(SPACE_20)

        # 2. Floating Top Toolbar (no wrapping panel!)
        top_bar = QHBoxLayout()
        top_bar.setSpacing(SPACE_12)
        self.search_capsule = _SearchCapsuleButton(self)
        self.search_capsule.clicked.connect(self.open_command_palette_requested.emit)
        self.btn_cmd_palette = self.search_capsule  # Alias

        self.device_pill = GlassPillButton("Headphones", icon_name="headphones", icon_size=15)
        self.device_pill.setFixedHeight(38)
        self.device_pill.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.device_pill.setToolTip("Active audio output device / profile — click to configure")
        self.device_pill.clicked.connect(self.output_device_requested.emit)

        self.btn_add_folders = GlassPillButton("Folders", icon_name="folder", icon_size=15)
        self.btn_add_folders.setFixedHeight(38)
        self.btn_add_folders.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.btn_add_folders.setToolTip("Add Music Folders to Library / Queue")
        self.btn_add_folders.clicked.connect(self.browse_folders_requested.emit)

        self.btn_sleep = GlassPillButton("Sleep", icon_name="moon", icon_size=15)
        self.btn_sleep.setFixedHeight(38)
        self.btn_sleep.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.btn_sleep.setToolTip("Set Music Sleep Timer")
        self.btn_sleep.clicked.connect(self.sleep_timer_requested.emit)

        self.btn_mini_card = GlassPillButton("Mini", icon_name="mini_player", icon_size=15)
        self.btn_mini_card.setFixedHeight(38)
        self.btn_mini_card.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.btn_mini_card.setToolTip("Pop out translucent Mini Player (Ctrl+Shift+M)")
        self.btn_mini_card.clicked.connect(self.toggle_mini_card_requested.emit)

        top_bar.addWidget(self.search_capsule, 1)
        top_bar.addStretch(1)
        top_bar.addWidget(self.device_pill)
        top_bar.addWidget(self.btn_add_folders)
        top_bar.addWidget(self.btn_sleep)
        top_bar.addWidget(self.btn_mini_card)
        work_col.addLayout(top_bar)

        # Split row: Center Now Playing Card + Right Segmented Panel
        split_row = QHBoxLayout()
        split_row.setSpacing(SPACE_20)

        # ── 3. Center Now Playing Card (Reference Apple Music Layout) ────
        self.hero_frame = GlassPanel(material="regular", radius=RADIUS_PANEL_LG)
        self.hero_frame.setObjectName("MusicHeroPane")
        hero = QVBoxLayout(self.hero_frame)
        hero.setContentsMargins(SPACE_24, SPACE_16, SPACE_24, SPACE_16)
        hero.setSpacing(8)

        hero.addStretch(1)

        # Hero Cover Artwork (rounded square with soft blurred glow, auto-scaled cleanly so zero text overlap)
        self.hero_cover = HeroCoverWidget(size_px=180, margin_glow=12, parent=self.hero_frame)
        self.hero_cover.style_toggled.connect(self.cover_style_changed.emit)
        hero.addWidget(self.hero_cover, 0, Qt.AlignmentFlag.AlignHCenter)

        # Meta Row (Reference Image #12: Left-aligned Title + Artists ONLY, Favourite toggle on right)
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(4, 2, 4, 0)
        meta_row.setSpacing(12)

        meta_txt = QVBoxLayout()
        meta_txt.setSpacing(2)

        self.title_lbl = QLabel("No Track Playing")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.title_lbl.setWordWrap(True)
        self.title_lbl.setMaximumHeight(54)
        self.title_lbl.setFont(ui_font(20, QFont.Weight.ExtraBold, tight_tracking=True))

        self.artist_lbl = QLabel("")
        self.artist_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.artist_lbl.setWordWrap(True)
        self.artist_lbl.setMaximumHeight(36)
        self.artist_lbl.setFont(ui_font(13, QFont.Weight.Medium))

        # Hidden album_lbl alias (not shown visually on player per user request)
        self.album_lbl = QLabel("")
        self.album_lbl.hide()

        meta_txt.addWidget(self.title_lbl)
        meta_txt.addWidget(self.artist_lbl)

        self.btn_fav = GlassPillButton("", icon_name="heart", circle=True, icon_size=16)
        self.btn_fav.setCheckable(True)
        self.btn_fav.setFixedSize(34, 34)
        self.btn_fav.setToolTip("Toggle Favourite")
        self.btn_fav.clicked.connect(self.favorite_toggled.emit)

        meta_row.addLayout(meta_txt, 1)
        meta_row.addWidget(self.btn_fav, 0, Qt.AlignmentFlag.AlignVCenter)
        hero.addLayout(meta_row)

        # Hidden legacy tier/channel chips kept only for test/caller compatibility
        self.chip_tier = GlassPillButton("Lossless", parent=self.hero_frame)
        self.chip_tier.hide()
        self.chip_channels = GlassPillButton("Stereo", parent=self.hero_frame)
        self.chip_channels.hide()

        # Full-width Waveform Seekbar + Bottom Row [Elapsed | FLAC · BitDepth · kHz | Remaining]
        self.waveform = WaveformSeekbar(self.hero_frame)
        self.waveform.setFixedHeight(46)
        self.waveform.seek_requested.connect(self.seek_requested.emit)
        hero.addWidget(self.waveform)

        time_row = QHBoxLayout()
        time_row.setContentsMargins(2, 0, 2, 0)
        time_row.setSpacing(10)
        self.lbl_pos = QLabel("0:00")
        self.lbl_pos.setFont(ui_font(12, QFont.Weight.Medium, tabular=True))
        self.chip_spec = GlassPillButton("FLAC · 44.1 kHz")
        self.chip_spec.setFixedHeight(22)
        self.chip_spec.setFont(ui_font(11, QFont.Weight.Medium, tabular=True))
        self.chip_spec.clicked.connect(lambda: self._select_right_tab(2))
        self.lbl_dur = QLabel("-0:00")
        self.lbl_dur.setFont(ui_font(12, QFont.Weight.Medium, tabular=True))
        self.lbl_dur.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        time_row.addWidget(self.lbl_pos)
        time_row.addStretch(1)
        time_row.addWidget(self.chip_spec)
        time_row.addStretch(1)
        time_row.addWidget(self.lbl_dur)
        hero.addLayout(time_row)

        hero.addStretch(1)

        # Transport capsule + separate Volume capsule
        bottom_ctl = QHBoxLayout()
        bottom_ctl.setSpacing(14)
        bottom_ctl.addStretch(1)

        self.transport_capsule = GlassPanel(material="clear", radius=RADIUS_PILL)
        self.transport_capsule.setFixedHeight(68)
        tc_lay = QHBoxLayout(self.transport_capsule)
        tc_lay.setContentsMargins(12, 4, 12, 4)
        tc_lay.setSpacing(10)

        self.btn_shuffle = GlassPillButton("", icon_name="shuffle", circle=True, icon_size=16)
        self.btn_shuffle.setCheckable(True)
        self.btn_shuffle.setFixedSize(36, 36)
        self.btn_shuffle.setToolTip("Shuffle")
        self.btn_shuffle.toggled.connect(self.shuffle_toggled.emit)

        self.btn_prev = GlassPillButton("", icon_name="prev", circle=True, icon_size=17)
        self.btn_prev.setFixedSize(40, 40)
        self.btn_prev.setToolTip("Previous Track (P)")
        self.btn_prev.clicked.connect(self.prev_requested.emit)

        self.btn_play = _LiquidPlayPauseButton(self.transport_capsule)
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = GlassPillButton("", icon_name="next", circle=True, icon_size=17)
        self.btn_next.setFixedSize(40, 40)
        self.btn_next.setToolTip("Next Track (N)")
        self.btn_next.clicked.connect(self.next_requested.emit)

        self.btn_repeat = GlassPillButton("", icon_name="repeat", circle=True, icon_size=16)
        self.btn_repeat.setFixedSize(36, 36)
        self.btn_repeat.setToolTip("Cycle Repeat Mode (Off / All / One)")
        self.btn_repeat.clicked.connect(self.repeat_cycled.emit)

        tc_lay.addWidget(self.btn_shuffle)
        tc_lay.addWidget(self.btn_prev)
        tc_lay.addWidget(self.btn_play)
        tc_lay.addWidget(self.btn_next)
        tc_lay.addWidget(self.btn_repeat)

        self.volume_capsule = GlassPanel(material="clear", radius=RADIUS_PILL)
        self.volume_capsule.setFixedHeight(50)
        vc_lay = QHBoxLayout(self.volume_capsule)
        vc_lay.setContentsMargins(12, 6, 14, 6)
        vc_lay.setSpacing(8)

        self.btn_mute = GlassPillButton("", icon_name="volume", circle=True, icon_size=16)
        self.btn_mute.setFixedSize(32, 32)
        self.btn_mute.setToolTip("Mute (M)")
        self.btn_mute.clicked.connect(self.mute_toggled.emit)

        self.vol_slider = GlassVolumeSlider(self.volume_capsule)
        self.vol_slider.setFixedWidth(104)
        self.vol_slider.valueChanged.connect(self._on_vol_slider)

        self.lbl_vol = QLabel("100%")
        self.lbl_vol.setFixedWidth(38)
        self.lbl_vol.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_vol.setFont(ui_font(12, QFont.Weight.DemiBold, tabular=True))

        vc_lay.addWidget(self.btn_mute)
        vc_lay.addWidget(self.vol_slider)
        vc_lay.addWidget(self.lbl_vol)

        bottom_ctl.addWidget(self.transport_capsule)
        bottom_ctl.addWidget(self.volume_capsule, 0, Qt.AlignmentFlag.AlignVCenter)
        bottom_ctl.addStretch(1)
        hero.addLayout(bottom_ctl)

        split_row.addWidget(self.hero_frame, 3)

        # ── 4. Right Panel (360-400px, glass-regular, radius 30) ──────────
        self.right_drawer = GlassPanel(material="regular", radius=RADIUS_PANEL_MD)
        self.right_drawer.setObjectName("MusicRightDrawer")
        self.right_drawer.setMinimumWidth(250)
        self.right_drawer.setMaximumWidth(405)
        rd = QVBoxLayout(self.right_drawer)
        rd.setContentsMargins(SPACE_16, SPACE_16, SPACE_16, SPACE_16)
        rd.setSpacing(10)

        self.seg_ctrl = GlassSegmentedControl(("Lyrics", "Up Next", "EQ"), self.right_drawer)
        self.seg_ctrl.current_changed.connect(lambda i: self._select_right_tab(i, emit_signal=True))
        rd.addWidget(self.seg_ctrl)

        self.right_tabs = QStackedWidget()
        rd.addWidget(self.right_tabs, 1)

        # Page 0: Kinetic Duet Time-Synced Lyrics
        self.lyrics_widget = SyncedLyricsWidget(immersive=False, parent=self.right_drawer)
        self.lyrics_widget.seek_requested.connect(self.seek_requested.emit)
        self.lyrics_widget.sync_offset_changed.connect(self.lyrics_offset_changed.emit)
        self.right_tabs.addWidget(self.lyrics_widget)

        # Page 1: Interactive Up Next Queue (line icons only)
        q_page = QWidget()
        qp_lay = QVBoxLayout(q_page)
        qp_lay.setContentsMargins(0, 4, 0, 0)
        qp_lay.setSpacing(8)
        q_hdr = QHBoxLayout()
        q_hdr.setSpacing(6)
        self.btn_q_add = GlassPillButton("Add Folders", icon_name="folder", icon_size=14)
        self.btn_q_add.setFixedHeight(30)
        self.btn_q_add.setFont(ui_font(11, QFont.Weight.DemiBold))
        self.btn_q_up = GlassPillButton("", icon_name="up", circle=True, icon_size=14)
        self.btn_q_up.setFixedSize(28, 28)
        self.btn_q_down = GlassPillButton("", icon_name="down", circle=True, icon_size=14)
        self.btn_q_down.setFixedSize(28, 28)
        self.btn_q_rem = GlassPillButton("", icon_name="close", circle=True, icon_size=14)
        self.btn_q_rem.setFixedSize(28, 28)

        self.btn_q_add.clicked.connect(self.browse_folders_requested.emit)
        self.btn_q_up.clicked.connect(lambda: self._move_selected_queue(-1))
        self.btn_q_down.clicked.connect(lambda: self._move_selected_queue(1))
        self.btn_q_rem.clicked.connect(self._remove_selected_queue)
        q_hdr.addWidget(self.btn_q_add)
        q_hdr.addStretch(1)
        q_hdr.addWidget(self.btn_q_up)
        q_hdr.addWidget(self.btn_q_down)
        q_hdr.addWidget(self.btn_q_rem)
        qp_lay.addLayout(q_hdr)

        self.queue_list = QListWidget()
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue_list.itemDoubleClicked.connect(self._on_queue_item_dbl_clicked)
        qp_lay.addWidget(self.queue_list, 1)
        self.right_tabs.addWidget(q_page)

        # Page 2: Quick EQ Preset Switcher
        eq_page = QWidget()
        ep_lay = QVBoxLayout(eq_page)
        ep_lay.setContentsMargins(0, 4, 0, 0)
        ep_lay.setSpacing(6)
        self.lbl_eq_info = QLabel("Clean 20-Band Presets (Auto Preamp Guarded)")
        self.lbl_eq_info.setWordWrap(True)
        self.lbl_eq_info.setFont(ui_font(11, QFont.Weight.Medium))
        ep_lay.addWidget(self.lbl_eq_info)

        self._eq_buttons: dict[str, QPushButton] = {}
        for preset_name, subtitle in _QUICK_EQ_PRESETS:
            b = QPushButton(f"{preset_name}\n{subtitle}")
            b.setCheckable(True)
            b.setFont(ui_font(11, QFont.Weight.Medium))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, pn=preset_name: self.switch_eq_preset_requested.emit(pn))
            ep_lay.addWidget(b)
            self._eq_buttons[preset_name] = b
        ep_lay.addStretch(1)

        self.btn_full_eq = GlassPillButton("Audio Effects & EQ Studio", icon_name="sliders", primary=True, icon_size=15)
        self.btn_full_eq.setFixedHeight(36)
        self.btn_full_eq.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.btn_full_eq.clicked.connect(self.open_effects_requested.emit)
        self.btn_eq = self.btn_full_eq
        ep_lay.addWidget(self.btn_full_eq)
        self.right_tabs.addWidget(eq_page)

        split_row.addWidget(self.right_drawer, 2)
        work_col.addLayout(split_row, 1)
        upper_row.addLayout(work_col, 1)
        root.addLayout(upper_row, 1)

        # ── 5. Full-Width Bottom UP NEXT Dock (glass-regular, radius 26) ───
        self.carousel_frame = GlassPanel(material="regular", radius=RADIUS_PANEL_SM)
        self.carousel_frame.setFixedHeight(78)
        c_lay = QHBoxLayout(self.carousel_frame)
        c_lay.setContentsMargins(SPACE_16, 8, SPACE_16, 8)
        c_lay.setSpacing(14)

        self.lbl_up_next = QLabel("UP NEXT")
        self.lbl_up_next.setFont(ui_font(11, QFont.Weight.Bold))
        c_lay.addWidget(self.lbl_up_next)

        self.carousel_scroll = QScrollArea()
        self.carousel_scroll.setWidgetResizable(True)
        self.carousel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.carousel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.carousel_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.carousel_container = QWidget()
        self.carousel_container.setStyleSheet("background: transparent;")
        self.carousel_cards_lay = QHBoxLayout(self.carousel_container)
        self.carousel_cards_lay.setContentsMargins(0, 0, 0, 0)
        self.carousel_cards_lay.setSpacing(10)
        self.carousel_cards_lay.addStretch(1)
        self.carousel_scroll.setWidget(self.carousel_container)
        c_lay.addWidget(self.carousel_scroll, 1)
        root.addWidget(self.carousel_frame, 0)

        self.mode_stack.addWidget(np_page)

        # ── PAGE 1: Immersive Full-Window Lyrics Focus View ───────────────
        self.lyrics_focus_view = ImmersiveLyricsFocusView(self)
        self.lyrics_focus_view.play_pause_requested.connect(self.play_pause_requested.emit)
        self.lyrics_focus_view.prev_requested.connect(self.prev_requested.emit)
        self.lyrics_focus_view.next_requested.connect(self.next_requested.emit)
        self.lyrics_focus_view.seek_requested.connect(self.seek_requested.emit)
        self.lyrics_focus_view.sync_offset_changed.connect(self.lyrics_offset_changed.emit)
        self.lyrics_focus_view.exit_requested.connect(lambda: self._set_focus_mode(False))
        self.mode_stack.addWidget(self.lyrics_focus_view)

        self._select_right_tab(0, emit_signal=False)

    def _install_mouse_filters(self) -> None:
        for w in (
            self.mode_stack,
            self.sidebar_frame,
            self.hero_frame,
            self.right_drawer,
            self.carousel_frame,
            self.hero_cover,
            self.title_lbl,
            self.artist_lbl,
            self.album_lbl,
            self.waveform,
            self.lyrics_widget,
            self.lyrics_focus_view,
        ):
            w.setMouseTracking(True)
            w.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseMove:
            self.mouse_moved.emit()
        return super().eventFilter(watched, event)

    def mouseMoveEvent(self, event) -> None:
        self.mouse_moved.emit()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.mouse_left.emit()
        super().leaveEvent(event)

    def minimumSizeHint(self) -> QSize:
        return QSize(720, 440)

    def _sync_responsive_geometry(self) -> None:
        self.backdrop.setGeometry(self.rect())
        self.backdrop.lower()

        auto_collapse = self.width() < 1020
        self._apply_sidebar_collapse(self._sidebar_user_collapsed or auto_collapse)
        self.right_drawer.setVisible(self.width() >= 760)

        hero_h = self.hero_frame.height() if self.hero_frame.height() > 140 else max(380, self.height() - 180)
        art_px = max(122, min(276, int(hero_h - 305)))
        self.hero_cover.set_display_size(art_px)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_responsive_geometry()
        QTimer.singleShot(0, self._sync_responsive_geometry)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Skip heavy responsive relayout & cover glow resize when hidden under video playback
        if self.isVisible():
            self._sync_responsive_geometry()

    # ── Liquid Glass Theme & Accessibility Sync ───────────────────────────
    def apply_appearance(
        self,
        preset_id: str | None = None,
        reduce_transparency: bool | None = None,
        reduce_motion: bool | None = None,
    ) -> LiquidThemePalette:
        """Recompute runtime Liquid Glass palette from preset, album art colors, and accessibility flags."""
        if preset_id is not None:
            self._appearance_preset = str(preset_id)
        if reduce_transparency is not None:
            self._reduce_transparency = bool(reduce_transparency)
        if reduce_motion is not None:
            self._reduce_motion = bool(reduce_motion)

        pal = resolve_liquid_palette(
            self._appearance_preset,
            album_blobs=self._album_blobs,
            album_accent=self._album_accent,
            reduce_transparency=self._reduce_transparency,
            reduce_motion=self._reduce_motion,
        )
        self._liquid_palette = pal
        self._palette = (pal.canvas_base, pal.blobs[1], pal.accent)

        self.backdrop.apply_palette(pal, animate=True)
        self.backdrop.setVisible(not pal.reduce_transparency)

        for panel in (
            self.sidebar_frame,
            self.hero_frame,
            self.right_drawer,
            self.carousel_frame,
            self.transport_capsule,
            self.volume_capsule,
            self.dsp_card,
            self.search_capsule,
        ):
            panel.set_palette_tokens(pal)

        for pb in (
            self.btn_sidebar_toggle,
            self.device_pill,
            self.btn_add_folders,
            self.btn_sleep,
            self.btn_mini_card,
            self.btn_fav,
            self.chip_tier,
            self.chip_spec,
            self.chip_channels,
            self.btn_shuffle,
            self.btn_prev,
            self.btn_next,
            self.btn_repeat,
            self.btn_mute,
            self.btn_q_add,
            self.btn_q_up,
            self.btn_q_down,
            self.btn_q_rem,
            self.btn_full_eq,
        ):
            pb.set_palette_tokens(pal)

        for card in self.carousel_container.findChildren(_CarouselTrackCard):
            card.apply_palette_tokens(pal)

        for _nk, nb, _fl, _in in self._nav_buttons:
            nb.set_palette_tokens(pal)

        self.logo_tile.set_palette_tokens(pal)
        self.btn_play.set_palette_tokens(pal)
        self.vol_slider.set_palette_tokens(pal)
        self.seg_ctrl.set_palette_tokens(pal)

        self.hero_cover.set_accent_color(pal.accent, pal.accent_secondary)
        self.hero_cover.set_reduce_motion(pal.reduce_motion)
        self.waveform.set_accent_color(pal.accent, pal.accent_secondary)
        self.waveform.set_light_mode(pal.is_light)
        self.spectrum_bar.set_accent_color(pal.accent, pal.accent_secondary)
        self.lyrics_widget.set_light_mode(pal.is_light)
        self.lyrics_widget.set_reduce_motion(pal.reduce_motion)
        self.lyrics_widget.set_accent_color(pal.accent)
        self.lyrics_focus_view.apply_palette(pal)

        # Typography & list styling matching dark vs Frost light mode (>=4.5:1 contrast)
        self.brand_lbl.setStyleSheet(f"color: {pal.text_primary}; background: transparent;")
        self.title_lbl.setStyleSheet(f"color: {pal.text_primary}; background: transparent;")
        self.artist_lbl.setStyleSheet(f"color: {pal.text_secondary}; background: transparent;")
        self.album_lbl.setStyleSheet(f"color: {pal.text_muted}; background: transparent;")
        self.lbl_pos.setStyleSheet(f"color: {pal.text_muted}; background: transparent;")
        self.lbl_dur.setStyleSheet(f"color: {pal.text_muted}; background: transparent;")
        self.lbl_vol.setStyleSheet(f"color: {pal.text_secondary}; background: transparent;")
        self.lbl_dsp_hdr.setStyleSheet(f"color: {pal.text_muted}; background: transparent; letter-spacing: 0.8px;")
        self.lbl_dsp_preset.setStyleSheet(f"color: {pal.text_primary}; background: transparent;")
        self.lbl_up_next.setStyleSheet(f"color: {pal.text_muted}; background: transparent; letter-spacing: 1.0px;")
        self.lbl_eq_info.setStyleSheet(f"color: {pal.text_muted}; background: transparent;")

        if pal.is_light:
            q_css = (
                f"QListWidget {{ background-color: rgba(255, 255, 255, 130); border: 1px solid rgba(17, 24, 39, 26); "
                f"border-radius: 14px; color: #111827; font-size: 12px; }}"
                f"QListWidget::item {{ padding: 7px 9px; border-radius: 8px; }}"
                f"QListWidget::item:selected {{ background-color: rgba(10, 132, 255, 42); color: #111827; }}"
            )
            eq_css = (
                f"QPushButton {{ text-align: left; color: #111827; background-color: rgba(255, 255, 255, 150); "
                f"border: 1px solid rgba(17, 24, 39, 28); border-radius: 12px; padding: 7px 10px; }}"
                f"QPushButton:hover {{ background-color: rgba(255, 255, 255, 220); }}"
                f"QPushButton:checked {{ background-color: rgba(10, 132, 255, 36); border-color: {pal.accent}; font-weight: 700; }}"
            )
        else:
            q_css = (
                f"QListWidget {{ background-color: rgba(255, 255, 255, 12); border: 1px solid rgba(255, 255, 255, 26); "
                f"border-radius: 14px; color: #FFFFFF; font-size: 12px; }}"
                f"QListWidget::item {{ padding: 7px 9px; border-radius: 8px; }}"
                f"QListWidget::item:selected {{ background-color: rgba(255, 255, 255, 42); }}"
            )
            eq_css = (
                f"QPushButton {{ text-align: left; color: rgba(255, 255, 255, 232); background-color: rgba(255, 255, 255, 16); "
                f"border: 1px solid rgba(255, 255, 255, 28); border-radius: 12px; padding: 7px 10px; }}"
                f"QPushButton:hover {{ background-color: rgba(255, 255, 255, 30); }}"
                f"QPushButton:checked {{ background-color: rgba(255, 255, 255, 42); border-color: {pal.accent}; font-weight: 700; color: #FFFFFF; }}"
            )
        self.queue_list.setStyleSheet(q_css)
        for btn in self._eq_buttons.values():
            btn.setStyleSheet(eq_css)

        if pal.reduce_transparency:
            self.setAutoFillBackground(True)
            p = self.palette()
            p.setColor(self.backgroundRole(), QColor("#F4F6FB" if pal.is_light else "#0B0715"))
            self.setPalette(p)
        else:
            self.setAutoFillBackground(False)

        self.appearance_palette_changed.emit(pal)
        self.update()
        return pal

    def current_liquid_palette(self) -> LiquidThemePalette:
        return self._liquid_palette

    def is_lyrics_focus_active(self) -> bool:
        return self.mode_stack.currentIndex() == 1

    def exit_lyrics_focus(self) -> None:
        self._set_focus_mode(False)

    # ── Navigation & Sidebar ──────────────────────────────────────────────
    def _on_nav_clicked(self, nav_key: str, fn) -> None:
        self._active_nav_key = nav_key
        for nk, btn, _full, _ico in self._nav_buttons:
            btn.blockSignals(True)
            btn.setChecked(nk == nav_key)
            btn.blockSignals(False)
        fn()

    def _toggle_focus_mode(self) -> None:
        self._set_focus_mode(self.mode_stack.currentIndex() == 0)

    def _set_focus_mode(self, enabled: bool) -> None:
        idx = 1 if enabled else 0
        self.mode_stack.setCurrentIndex(idx)
        target_nav = "lyrics_focus" if enabled else "now_playing"
        self._active_nav_key = target_nav
        for nk, btn, _full, _ico in self._nav_buttons:
            btn.blockSignals(True)
            btn.setChecked(nk == target_nav)
            btn.blockSignals(False)
        if enabled:
            self.lyrics_focus_view.set_track_content(
                title=self._current_clean_title,
                artist=self._current_artists,
                cover_pm=self.current_cover_pixmap(),
                lyrics=self._current_lyrics,
                duration=self._duration,
            )
            self.lyrics_focus_view.set_playback_state(paused=self._paused, pos=self._position, dur=self._duration)

    def _toggle_sidebar_manual(self) -> None:
        self._sidebar_user_collapsed = not self._sidebar_user_collapsed
        self._apply_sidebar_collapse(self._sidebar_user_collapsed or self.width() < 1020)
        self.sidebar_toggled.emit(self._sidebar_user_collapsed)

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        self._sidebar_user_collapsed = bool(collapsed)
        self._apply_sidebar_collapse(self._sidebar_user_collapsed or self.width() < 1020)

    def _apply_sidebar_collapse(self, collapsed: bool) -> None:
        self._sidebar_effective_collapsed = bool(collapsed)
        self.brand_lbl.setVisible(False)
        if collapsed:
            self.sidebar_frame.setFixedWidth(78)
            self._sidebar_lay.setContentsMargins(12, 14, 12, 14)
            self._brand_row.setDirection(QBoxLayout.Direction.TopToBottom)
            self._brand_row.setSpacing(8)
            self._brand_spacer.setVisible(False)
            self.lbl_dsp_hdr.setVisible(False)
            self.lbl_dsp_preset.setVisible(False)
            for _nk, btn, _full, _ico in self._nav_buttons:
                btn.setText("")
        else:
            self.sidebar_frame.setFixedWidth(232)
            self._sidebar_lay.setContentsMargins(SPACE_16, SPACE_16, SPACE_16, SPACE_16)
            self._brand_row.setDirection(QBoxLayout.Direction.LeftToRight)
            self._brand_row.setSpacing(10)
            self._brand_spacer.setVisible(True)
            self.lbl_dsp_hdr.setVisible(True)
            self.lbl_dsp_preset.setVisible(True)
            for _nk, btn, full, _ico in self._nav_buttons:
                btn.setText(full)

    def set_right_tab_mode(self, mode: str) -> None:
        mapping = {"lyrics": 0, "queue": 1, "eq": 2}
        self._select_right_tab(mapping.get(mode, 0), emit_signal=False)

    def _select_right_tab(self, idx: int, *, emit_signal: bool = True) -> None:
        if self.mode_stack.currentIndex() != 0 and idx != 0:
            self._set_focus_mode(False)
        idx = max(0, min(2, int(idx)))
        self.right_tabs.setCurrentIndex(idx)
        self.seg_ctrl.set_current_index(idx, animate=True, emit_signal=False)
        if emit_signal:
            names = ("lyrics", "queue", "eq")
            self.right_tab_changed.emit(names[idx])

    # ── Queue & Bottom Carousel Actions ───────────────────────────────────
    def _on_queue_item_dbl_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int):
            self.queue_item_activated.emit(idx)

    def _move_selected_queue(self, delta: int) -> None:
        rows = sorted(
            idx
            for it in self.queue_list.selectedItems()
            if isinstance((idx := it.data(Qt.ItemDataRole.UserRole)), int)
        )
        if not rows:
            return
        src = rows[0]
        dst = max(0, min(self.queue_list.count() - 1, src + delta))
        if src != dst:
            self.queue_move_requested.emit(src, dst)

    def _remove_selected_queue(self) -> None:
        rows = [
            idx
            for it in self.queue_list.selectedItems()
            if isinstance((idx := it.data(Qt.ItemDataRole.UserRole)), int)
        ]
        if rows:
            self.queue_remove_requested.emit(rows)

    def set_queue_items(self, items: list[dict[str, Any]], current_index: int) -> None:
        self.queue_list.blockSignals(True)
        self.queue_list.clear()
        for i, entry in enumerate(items):
            num_prefix = f"{i + 1:02d}. "
            raw_t = str(entry.get("title") or Path(str(entry.get("path", ""))).stem or "Untitled")
            raw_a = str(entry.get("artist") or "")
            clean_t, clean_a, _ = split_song_title_and_subtitle(raw_t, raw_a)
            dur = float(entry.get("duration") or 0.0)
            dur_txt = f"  [{format_timestamp(dur)}]" if dur > 0 else ""
            label = f"{num_prefix}{clean_t}" + (f" — {clean_a}" if raw_a else "") + dur_txt
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, i)
            if i == current_index:
                it.setIcon(line_icon("play", 13, self._liquid_palette.accent))
                it.setForeground(QColor(self._liquid_palette.accent))
            self.queue_list.addItem(it)
        self.queue_list.blockSignals(False)

        while self.carousel_cards_lay.count():
            child = self.carousel_cards_lay.takeAt(0)
            if child.widget() is not None:
                child.widget().deleteLater()
        if items:
            start = max(0, current_index + 1) if len(items) > 1 and current_index >= 0 else 0
            if start >= len(items):
                start = max(0, current_index)
            slice_end = min(len(items), start + 10)
            for idx in range(start, slice_end):
                entry = items[idx]
                path_str = str(entry.get("path") or "")
                thumb = self._thumb_cache.get(path_str) or self._default_art_pm
                card = _CarouselTrackCard(
                    queue_idx=idx,
                    title=str(entry.get("title") or Path(path_str).stem),
                    artist=str(entry.get("artist") or ""),
                    thumb=thumb,
                    is_current=(idx == current_index),
                    pal=self._liquid_palette,
                    parent=self.carousel_container,
                )
                card.clicked.connect(self.queue_item_activated.emit)
                self.carousel_cards_lay.addWidget(card)
        self.carousel_cards_lay.addStretch(1)

    # ── State & Metadata Sync ─────────────────────────────────────────────
    def _on_vol_slider(self, val: int) -> None:
        self._volume = int(val)
        self.lbl_vol.setText(f"{val}%")
        self.volume_changed.emit(int(val))

    def set_playback_state(self, *, paused: bool, position: float, duration: float) -> None:
        self._paused = bool(paused)
        self._position = max(0.0, float(position))
        self._duration = max(0.0, float(duration))
        self.btn_play.set_paused(self._paused, animate=True)
        self.hero_cover.set_paused(self._paused)
        self.waveform.set_duration(self._duration)
        self.waveform.set_position(self._position)
        self.spectrum_bar.update_position(self._position, self._paused)
        self.lyrics_widget.update_position(self._position, self._duration)
        self.lbl_pos.setText(format_timestamp(self._position))
        if self._duration > 0:
            self.lbl_dur.setText(f"-{format_timestamp(max(0.0, self._duration - self._position))}")
        else:
            self.lbl_dur.setText("0:00")
        if self.mode_stack.currentIndex() == 1:
            self.lyrics_focus_view.set_playback_state(
                paused=self._paused,
                pos=self._position,
                dur=self._duration,
            )

    def set_volume(self, vol: int, muted: bool) -> None:
        self._volume = max(0, min(125, int(vol)))
        self._muted = bool(muted)
        self.vol_slider.blockSignals(True)
        self.vol_slider.setValue(self._volume)
        self.vol_slider.blockSignals(False)
        self.lbl_vol.setText(f"{self._volume}%")
        self.btn_mute.set_icon_name("mute" if self._muted or self._volume == 0 else "volume")

    def set_transport_modes(self, *, shuffle: bool, repeat_mode: str, favorite: bool) -> None:
        self._repeat_mode = repeat_mode
        self._favorite = bool(favorite)
        self.btn_shuffle.blockSignals(True)
        self.btn_shuffle.setChecked(bool(shuffle))
        self.btn_shuffle.blockSignals(False)

        self.btn_repeat.set_icon_name("repeat_one" if repeat_mode == "one" else "repeat")
        self.btn_repeat.set_active_tint(repeat_mode in ("all", "one"))
        self.btn_repeat.setToolTip(f"Repeat: {repeat_mode.title()}")

        self.btn_fav.blockSignals(True)
        self.btn_fav.setChecked(self._favorite)
        self.btn_fav.set_icon_name("heart_filled" if self._favorite else "heart")
        self.btn_fav.blockSignals(False)

    def set_cover_style_mode(self, mode: str) -> None:
        self.hero_cover.set_style_mode(mode)

    def set_content_and_device_badges(
        self,
        *,
        content_label: str,
        eq_preset: str,
        device_label: str,
        eq_engine: str,
    ) -> None:
        self.content_mode_pill.setText(content_label)
        clean_dev = (device_label or "Headphones").replace("Output:", "").strip()
        is_spk = "speaker" in clean_dev.lower() and "headphone" not in clean_dev.lower()
        self.device_pill.setText(clean_dev or "Headphones")
        self.device_pill.set_icon_name("speaker" if is_spk else "headphones")

        self.lbl_dsp_preset.setText(eq_preset or "Clean Bass")
        self.lbl_eq_info.setText(f"Engine: {eq_engine.upper()}  •  Active: {eq_preset}")
        for pname, btn in self._eq_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(pname == eq_preset)
            btn.blockSignals(False)

    def set_lyrics(self, lyrics: ParsedLyrics) -> None:
        self._current_lyrics = lyrics or ParsedLyrics()
        self.lyrics_widget.set_lyrics(self._current_lyrics, duration=self._duration)
        if self.mode_stack.currentIndex() == 1:
            self.lyrics_focus_view.set_track_content(
                title=self._current_clean_title,
                artist=self._current_artists,
                cover_pm=self.current_cover_pixmap(),
                lyrics=self._current_lyrics,
                duration=self._duration,
            )

    def set_lyrics_sync_offset(self, offset_sec: float) -> None:
        self.lyrics_widget.set_sync_offset(offset_sec)
        self.lyrics_focus_view.lyrics_widget.set_sync_offset(offset_sec)

    def set_audio_waveform(self, peaks: list[float], spec_seq: list[list[float]], duration: float) -> None:
        self.waveform.set_peaks(peaks)
        self.spectrum_bar.set_spectrum_sequence(spec_seq, duration)

    def _set_default_art(self) -> None:
        self._cover_bytes = None
        self._cover_key = ""
        self._album_blobs = None
        self._album_accent = ""
        if not self._default_art_pm.isNull():
            self.hero_cover.set_cover_pixmap(self._default_art_pm)
            self.cover_label.setPixmap(
                self._default_art_pm.scaled(220, 220, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        else:
            self.hero_cover.set_cover_pixmap(QPixmap())
        self.apply_appearance()

    def apply_rich_art_and_lyrics(
        self,
        *,
        media_path: str,
        cover_bytes: bytes | None,
        lyrics: ParsedLyrics | None = None,
        title: str = "",
        artist: str = "",
        album: str = "",
    ) -> None:
        if media_path != self._media_path:
            return
        if title or artist or album:
            clean_t, clean_a, clean_alb = split_song_title_and_subtitle(
                title or self._current_clean_title,
                artist or self._current_artists,
                album,
            )
            self._current_clean_title = clean_t
            self._current_artists = clean_a
            self.title_lbl.setText(clean_t)
            self.artist_lbl.setText(clean_a)
            if clean_alb:
                self.album_lbl.setText(clean_alb)
            self.lyrics_widget.set_artists_hint(clean_a)
        if lyrics is not None:
            self.set_lyrics(lyrics)

        if cover_bytes:
            pm = QPixmap()
            if pm.loadFromData(cover_bytes):
                self._cover_bytes = cover_bytes
                self._cover_key = media_path
                self._album_blobs = extract_palette_blobs(cover_bytes)
                self._album_accent = extract_dominant_palette(cover_bytes)[2]
                self.hero_cover.set_cover_pixmap(pm)
                self.cover_label.setPixmap(
                    pm.scaled(240, 240, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
                self._thumb_cache[media_path] = pm.scaled(
                    48, 48, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
                )
                while len(self._thumb_cache) > 80:
                    self._thumb_cache.popitem(last=False)
                self.apply_appearance()
                if self.mode_stack.currentIndex() == 1:
                    self.lyrics_focus_view.set_track_content(
                        title=self._current_clean_title,
                        artist=self._current_artists,
                        cover_pm=pm,
                        lyrics=self._current_lyrics,
                        duration=self._duration,
                    )
                return

        self._set_default_art()

    def current_cover_pixmap(self) -> QPixmap:
        if self._cover_bytes:
            pm = QPixmap()
            if pm.loadFromData(self._cover_bytes):
                return pm
        return self._default_art_pm

    def current_accent_hex(self) -> str:
        return self._liquid_palette.accent

    def active_lyric_text(self) -> str:
        return self.lyrics_widget.active_line_text()

    def apply_measured_source_specs(self, *, media_path: str, bits_per_sample: int = 0, bitrate_bps: int = 0, sample_rate: int = 0, codec: str = "") -> None:
        """Apply true source file bit depth/bitrate from background PyAV/ffprobe analysis."""
        if not media_path or media_path != self._media_path:
            return
        if bits_per_sample > 0:
            self._measured_bit_depth = int(bits_per_sample)
        if bitrate_bps > 0:
            self._measured_bitrate_bps = int(bitrate_bps)
        ap = {"samplerate": int(sample_rate)} if sample_rate > 0 else {}
        self._refresh_spec_chip_text(
            codec_u=short_codec_name(codec) if codec else (self.chip_spec.text().split(" · ")[0] or "AUDIO"),
            sr=int(sample_rate or 0),
            bit_perfect=bool(self.chip_tier.text() == "Bit-Perfect"),
        ) if not ap else None
        if bits_per_sample > 0 or bitrate_bps > 0 or sample_rate > 0:
            cur_txt = self.chip_spec.text().split(" · ")
            cur_codec = short_codec_name(codec) if codec else (cur_txt[0] if cur_txt else "AUDIO")
            cur_sr = int(sample_rate or 0)
            if cur_sr <= 0:
                for part in cur_txt:
                    if part.endswith("kHz"):
                        try:
                            cur_sr = int(round(float(part.replace("kHz", "").strip()) * 1000.0))
                        except ValueError:
                            pass
            self._refresh_spec_chip_text(
                codec_u=cur_codec,
                sr=cur_sr,
                bit_perfect=bool(self.chip_tier.text() == "Bit-Perfect"),
            )

    def _refresh_spec_chip_text(self, *, codec_u: str, sr: int, bit_perfect: bool) -> None:
        sr_txt = f"{sr / 1000:.1f} kHz" if sr > 0 else "-"
        is_lossless = codec_u in ("FLAC", "ALAC", "WAV", "AIFF", "PCM", "MLP", "TRUEHD", "WAVPACK", "APE", "TTA", "WMA LOSSLESS") or bit_perfect
        self.chip_tier.setText("Bit-Perfect" if bit_perfect else ("Lossless" if is_lossless else "Audio"))
        spec_parts = [codec_u or "AUDIO"]
        if self._measured_bit_depth > 0 and is_lossless:
            spec_parts.append(f"{self._measured_bit_depth}-bit")
        elif not is_lossless and self._measured_bitrate_bps > 0:
            spec_parts.append(f"{max(1, int(round(self._measured_bitrate_bps / 1000.0)))} kbps")
        if sr_txt != "-":
            spec_parts.append(sr_txt)
        self.chip_spec.setText(" · ".join(spec_parts))

    def update_metadata(
        self,
        media_path: str,
        media_title: str,
        metadata: dict[str, Any],
        audio_params: dict[str, Any],
        audio_codec: str,
        bit_perfect: bool,
        *,
        track_bit_depth: int = 0,
        track_bitrate_bps: int = 0,
    ) -> None:
        path_changed = media_path != self._media_path
        self._media_path = media_path
        if path_changed:
            self._measured_bit_depth = 0
            self._measured_bitrate_bps = 0

        if int(track_bit_depth or 0) > 0:
            self._measured_bit_depth = int(track_bit_depth)
        if int(track_bitrate_bps or 0) > 0:
            self._measured_bitrate_bps = int(track_bitrate_bps)

        meta_lower = {str(k).lower(): str(v) for k, v in (metadata or {}).items()}
        raw_title = meta_lower.get("title") or media_title or (Path(media_path).stem if media_path else "") or "Unknown Title"
        raw_artist = meta_lower.get("artist") or meta_lower.get("album_artist") or meta_lower.get("albumartist") or "Unknown Artist"
        raw_album = meta_lower.get("album") or ""
        raw_date = meta_lower.get("date") or meta_lower.get("year") or ""

        clean_title, clean_artists, clean_album = split_song_title_and_subtitle(
            raw_title, raw_artist, raw_album, raw_date
        )
        self._current_clean_title = clean_title
        self._current_artists = clean_artists
        self.title_lbl.setText(clean_title)
        self.artist_lbl.setText(clean_artists)
        self.album_lbl.setText(clean_album)
        self.lyrics_widget.set_artists_hint(clean_artists)

        # Format badge under waveform using TRUE measured source bit depth/bitrate (never decoder floatp = 32-bit!)
        codec_u = short_codec_name(audio_codec)
        sr = int(audio_params.get("samplerate") or 0)
        ch = str(audio_params.get("channels") or "Stereo")
        fmt = str(audio_params.get("format") or "")
        sr_txt = f"{sr / 1000:.1f} kHz" if sr > 0 else "-"
        is_lossless = codec_u in ("FLAC", "ALAC", "WAV", "AIFF", "PCM", "MLP", "TRUEHD", "WAVPACK", "APE", "TTA", "WMA LOSSLESS") or bit_perfect
        if self._measured_bit_depth <= 0 and is_lossless:
            # Allow strictly unambiguous uncompressed integer PCM fallback only if no float/padded conversion
            fmt_l = fmt.lower()
            if fmt_l in ("u8", "u8p"):
                self._measured_bit_depth = 8
            elif fmt_l in ("s16", "s16p", "s16le", "s16be"):
                self._measured_bit_depth = 16
            elif fmt_l in ("s24", "s24p", "s24le", "s24be"):
                self._measured_bit_depth = 24
        self._refresh_spec_chip_text(codec_u=codec_u, sr=sr, bit_perfect=bit_perfect)

        ch_clean = "Stereo" if ch.lower() in ("stereo", "2", "2.0") else ch.title()
        self.chip_channels.setText(ch_clean)

        mode_txt = "BIT-PERFECT WASAPI" if bit_perfect else "Standard Output"
        self.format_badge.setText(f"{codec_u}  •  {sr_txt}  •  {ch}  •  {fmt}  •  {mode_txt}")

        if path_changed:
            self.waveform.set_peaks([])
            self.spectrum_bar.set_spectrum_sequence([], 0.0)
            self.set_lyrics(ParsedLyrics())
            loaded_fast = False
            if media_path and media_path in self._thumb_cache and self._cover_key == media_path:
                loaded_fast = True
            elif media_path and Path(media_path).is_file():
                folder_art = find_folder_cover_art(media_path)
                if folder_art is not None:
                    try:
                        raw = folder_art.read_bytes()
                        pm = QPixmap()
                        if pm.loadFromData(raw):
                            self._cover_bytes = raw
                            self._cover_key = media_path
                            self._album_blobs = extract_palette_blobs(raw)
                            self._album_accent = extract_dominant_palette(raw)[2]
                            self.hero_cover.set_cover_pixmap(pm)
                            self.apply_appearance()
                            loaded_fast = True
                    except OSError:
                        pass
            if not loaded_fast:
                self._set_default_art()
