"""Apple iOS 26 / macOS Tahoe 'Liquid Glass' Music Shell for RVL Music."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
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
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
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
)
from rvl.engine.dll_loader import get_resource_path
from rvl.ui.eq_curve import EqCurveView
from rvl.ui.fullscreen_controller import AnimatedPlayPauseButton
from rvl.ui.icons import line_icon
from rvl.ui.liquid_glass import (
    ElidedLabel,
    GlassPanel,
    GlassPillButton,
    GlassSegmentedControl,
    GlassVolumeSlider,
    LiquidMeshBackdrop,
    WindowButtons,
    is_white_like,
)
from rvl.ui.lyrics_focus_view import ImmersiveLyricsFocusView
from rvl.ui.lyrics_widget import SyncedLyricsWidget
from rvl.ui.music_lists import MusicBrowsePage, TrackInfoLoader, TrackListView, add_menu_item, clean_names, paint_cover, show_plain_menu
from rvl.ui.music_seekbar import GlowSeekbar, SlimSeekbar
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.tokens import (
    RADIUS_PILL,
    RVL_BLUE,
    SPACE_8,
    SPACE_12,
    SPACE_16,
    LiquidThemePalette,
    color_palette,
    resolve_liquid_palette,
    short_codec_name,
    split_song_title_and_subtitle,
    ui_font,
)
from rvl.ui.transport_keys import TIP_BACK, TIP_FORWARD, TIP_NEXT, TIP_PREV, name_key, wire_back_and_forward
from rvl.ui.vinyl_cover import HeroCoverWidget


_PANEL_RADIUS = 26  # music always wears the iOS look, whatever style the rest of RVL uses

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
    """Glossy primary Play/Pause button (clean white Apple Music circle in auto mode)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(50, 50)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._accent = QColor("#FFFFFF")
        self._accent2 = QColor("#CBD5E1")
        self._ink = QColor("#0F172A")
        self._pressed = False

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        c1 = QColor(pal.accent)
        c2 = QColor(pal.accent_secondary)
        if c1.isValid():
            self._accent = c1
        if c2.isValid():
            self._accent2 = c2
        self._ink = QColor(pal.accent_ink)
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

        is_white_mode = is_white_like(self._accent)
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
        glyph_c = self._ink
        self._paint_morph_glyph(p, scale_factor=1.0, glyph_color=glyph_c)
        p.end()


class _SearchCapsuleButton(GlassPanel):
    """Search button that opens the song and command search (Ctrl K)."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(material="clear", radius=RADIUS_PILL, hover_lift=True, parent=parent)
        self.setFixedHeight(36)
        self.setMinimumWidth(120)
        self.setMaximumWidth(390)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(8)

        self.ico = QLabel()
        self.ico.setFixedSize(16, 16)
        self.lbl = ElidedLabel("Search songs, artists and actions")
        self.lbl.setFont(ui_font(12, QFont.Weight.Medium))
        self.kbd = QLabel("Ctrl K")
        self.kbd.setFont(ui_font(10, QFont.Weight.DemiBold))
        self.kbd.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.kbd.setFixedHeight(22)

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
    """Sidebar card with the sound preset in use and its equalizer curve."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(material="clear", radius=_PANEL_RADIUS - 6, hover_lift=True, parent=parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Open Audio Effects & Equalizer Studio (Ctrl+E)")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class _BarTrack(QWidget):
    """Small cover with two lines in the player bar: what plays next, or what is playing while browsing."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(50)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pm: QPixmap | None = None
        self._icon = "songs"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(60, 6, 0, 6)
        lay.setSpacing(0)
        self.top = ElidedLabel("")
        self.top.setFont(ui_font(13, QFont.Weight.DemiBold))
        self.sub = ElidedLabel("")
        self.sub.setFont(ui_font(11, QFont.Weight.Medium))
        for w in (self.top, self.sub):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(w)

    def set_content(self, pm: QPixmap | None, top: str, sub: str, tip: str) -> None:
        self._pm = pm
        self.top.setText(top)
        self.sub.setText(sub)
        self.setToolTip(tip)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_cover(p, QRectF(0, 1, 48, 48), self._pm, 9)
        p.end()


class AudioOnlyView(QWidget):
    """Liquid Glass Music Shell matching Now Playing + Immersive Lyrics Focus specs."""

    mouse_moved = Signal()
    mouse_left = Signal()

    play_pause_requested = Signal()
    prev_requested = Signal()
    next_requested = Signal()
    chapter_requested = Signal(int)  # -1 back, 1 forward
    wind_started = Signal(int)
    wind_ended = Signal()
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
    open_menu_requested = Signal()
    more_menu_requested = Signal()
    home_requested = Signal()
    minimize_requested = Signal()
    fullscreen_requested = Signal()
    close_requested = Signal()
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
    sound_details_requested = Signal()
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
        self._cover_pm: QPixmap | None = None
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
        self._sidebar_user_collapsed: bool = True
        self._panel_shown: bool = True  # lyrics / queue / EQ panel in a wide window
        self._panel_front: bool = False  # narrow window: that panel instead of the cover
        self._narrow: bool = False
        self._top_clearance: int = 0
        self._next_index: int | None = None
        self._device_label: str = "System Default"
        self._sleep_label: str = ""
        self._styled_for: tuple[LiquidThemePalette, str] | None = None
        self.track_info = TrackInfoLoader(self)
        self.track_info.ready.connect(self._on_track_info)
        self.present_menu = show_plain_menu  # the main window swaps in the iOS-style menu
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
        self.brand_lbl = QLabel("", self)
        self.brand_lbl.hide()
        self.album_lbl = QLabel("", self)
        self.album_lbl.hide()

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
        outer.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)  # we fit ourselves to the window
        self.mode_stack = QStackedWidget(self)
        outer.addWidget(self.mode_stack)

        np_page = QWidget()
        root = QVBoxLayout(np_page)
        self._np_root_layout = root
        root.setContentsMargins(SPACE_12, SPACE_12, SPACE_12, SPACE_12)
        root.setSpacing(SPACE_12)
        body = QHBoxLayout()
        body.setSpacing(SPACE_12)
        body.addWidget(self._build_sidebar(), 0)
        work = QVBoxLayout()
        work.setSpacing(SPACE_12)
        self._top_bar = self._build_top_bar()
        work.addLayout(self._top_bar)
        self.center_stack = QStackedWidget()
        split_page = QWidget()
        split = QHBoxLayout(split_page)
        split.setContentsMargins(0, 0, 0, 0)
        split.setSpacing(SPACE_12)
        split.addWidget(self._build_hero(), 1)
        split.addWidget(self._build_right_panel(), 0)
        self.center_stack.addWidget(split_page)
        self.browse_frame = GlassPanel(material="regular", radius=_PANEL_RADIUS)
        bl = QVBoxLayout(self.browse_frame)
        bl.setContentsMargins(SPACE_16, SPACE_12, SPACE_12, SPACE_12)
        self.browse_page = MusicBrowsePage(self.track_info, self.browse_frame)
        bl.addWidget(self.browse_page)
        self.center_stack.addWidget(self.browse_frame)
        work.addWidget(self.center_stack, 1)
        body.addLayout(work, 1)
        root.addLayout(body, 1)
        root.addWidget(self._build_player_bar(), 0)
        self.mode_stack.addWidget(np_page)

        # Full-window lyrics
        self.lyrics_focus_view = ImmersiveLyricsFocusView(self)
        self.lyrics_focus_view.play_pause_requested.connect(self.play_pause_requested.emit)
        self.lyrics_focus_view.prev_requested.connect(self.prev_requested.emit)
        self.lyrics_focus_view.next_requested.connect(self.next_requested.emit)
        self.lyrics_focus_view.chapter_requested.connect(self.chapter_requested.emit)
        self.lyrics_focus_view.wind_started.connect(self.wind_started.emit)
        self.lyrics_focus_view.wind_ended.connect(self.wind_ended.emit)
        self.lyrics_focus_view.seek_requested.connect(self.seek_requested.emit)
        self.lyrics_focus_view.sync_offset_changed.connect(self.lyrics_offset_changed.emit)
        self.lyrics_focus_view.exit_requested.connect(lambda: self._set_focus_mode(False))
        for wb in (self.window_buttons, self.lyrics_focus_view.window_buttons):
            wb.minimize_requested.connect(self.minimize_requested.emit)
            wb.fullscreen_requested.connect(self.fullscreen_requested.emit)
            wb.close_requested.connect(self.close_requested.emit)
        self.mode_stack.addWidget(self.lyrics_focus_view)

        self._select_right_tab(0, emit_signal=False)
        self._update_queue_buttons()
        self._sync_bar_track()

    def _build_sidebar(self) -> QWidget:
        self.sidebar_frame = GlassPanel(material="regular", radius=_PANEL_RADIUS)
        self.sidebar_frame.setObjectName("MusicSidebar")
        sb = QVBoxLayout(self.sidebar_frame)
        sb.setContentsMargins(10, 12, 10, 10)
        sb.setSpacing(3)
        self._sidebar_lay = sb
        self.logo_tile = _LogoBadgeWidget(self.sidebar_frame)
        self.btn_sidebar_toggle = GlassPillButton("", icon_name="menu", circle=True, flat=True, icon_size=17)
        self.btn_sidebar_toggle.setFixedSize(36, 34)
        self.btn_sidebar_toggle.clicked.connect(self._toggle_sidebar_manual)
        sb.addWidget(self.logo_tile, 0, Qt.AlignmentFlag.AlignHCenter)
        sb.addWidget(self.btn_sidebar_toggle, 0, Qt.AlignmentFlag.AlignHCenter)
        sb.addSpacing(4)

        self._nav_buttons: list[tuple[str, GlassPillButton, str, str]] = []
        for key, label, icon, handler in (
            ("now_playing", "Now Playing", "now_playing", self.show_now_playing),
            ("songs", "Songs", "songs", lambda: self.show_library("all")),
            ("albums", "Albums", "albums", lambda: self.show_library("albums")),
            ("artists", "Artists", "artists", lambda: self.show_library("artists")),
            ("favorites", "Favourites", "heart", lambda: self.show_library("favorites")),
            ("lyrics_focus", "Full-Screen Lyrics", "lyrics", self._toggle_focus_mode),
            ("eq", "Equalizer", "sliders", lambda: self._select_right_tab(2)),
            ("video", "Video Library", "video", lambda: self.content_mode_override_requested.emit("video")),
        ):
            btn = GlassPillButton(label, icon_name=icon, flat=True, icon_size=17)
            btn.setCheckable(True)
            btn.setFixedHeight(36)
            btn.setFont(ui_font(13, QFont.Weight.Medium))
            btn.setToolTip(label)
            btn.clicked.connect(lambda _c=False, fn=handler: (fn(), self._sync_nav()))
            sb.addWidget(btn)
            self._nav_buttons.append((key, btn, label, icon))
        sb.addStretch(1)

        self.dsp_card = _ClickableDspCard(self.sidebar_frame)
        self.dsp_card.clicked.connect(self.open_effects_requested.emit)
        self.btn_effects_rail = self.dsp_card  # Backwards-compatible alias
        dl = QVBoxLayout(self.dsp_card)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(4)
        self.lbl_dsp_hdr = QLabel("Sound")
        self.lbl_dsp_hdr.setFont(ui_font(11, QFont.Weight.Medium))
        self.lbl_dsp_preset = ElidedLabel("Flat", max_lines=2)
        self.lbl_dsp_preset.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.eq_curve = EqCurveView(height_px=44, parent=self.dsp_card)
        for w in (self.lbl_dsp_hdr, self.lbl_dsp_preset, self.eq_curve):
            dl.addWidget(w)
        sb.addWidget(self.dsp_card)
        return self.sidebar_frame

    def _build_top_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(SPACE_8)
        self.search_capsule = _SearchCapsuleButton(self)
        self.search_capsule.clicked.connect(self.open_command_palette_requested.emit)
        self.btn_cmd_palette = self.search_capsule  # Alias

        def pill(text: str, icon: str, tip: str, sig) -> GlassPillButton:
            b = GlassPillButton(text, icon_name=icon, icon_size=15)
            b.setFixedHeight(36)
            b.setFont(ui_font(12, QFont.Weight.DemiBold))
            b.setToolTip(tip)
            b.clicked.connect(sig.emit)
            return b

        self.device_pill = pill("System Default", "speaker", "Choose where the sound plays", self.output_device_requested)
        self.btn_open = pill("Open", "folder", "Open and play a song, a video or a folder", self.open_menu_requested)
        self.btn_sleep = pill("Sleep", "moon", "Stop the music after a while", self.sleep_timer_requested)
        self.btn_mini_card = pill("Mini", "mini_player", "Open the mini player (Ctrl+Shift+M)", self.toggle_mini_card_requested)
        self.btn_home = pill("Home", "home", "Leave the music player. The song keeps playing.", self.home_requested)
        self.btn_more = GlassPillButton("", icon_name="more", circle=True, icon_size=16)
        self.btn_more.setFixedSize(36, 36)
        self.btn_more.setToolTip("All RVL menus (Alt)")
        self.btn_more.clicked.connect(self.more_menu_requested.emit)
        self.window_buttons = WindowButtons()
        bar.addWidget(self.btn_home)
        bar.addWidget(self.search_capsule, 3)
        bar.addStretch(1)
        for b in (self.btn_open, self.device_pill, self.btn_sleep, self.btn_mini_card, self.btn_more, self.window_buttons):
            bar.addWidget(b)
        return bar

    def _build_hero(self) -> QWidget:
        self.hero_frame = GlassPanel(material="regular", radius=_PANEL_RADIUS)
        self.hero_frame.setObjectName("MusicHeroPane")
        outer = QVBoxLayout(self.hero_frame)
        outer.setContentsMargins(SPACE_16, SPACE_12, SPACE_16, SPACE_12)
        outer.setSpacing(SPACE_8)
        outer.addStretch(1)
        self.hero_cover = HeroCoverWidget(size_px=180, margin_glow=12, parent=self.hero_frame)
        self.hero_cover.style_toggled.connect(self.cover_style_changed.emit)
        outer.addWidget(self.hero_cover, 0, Qt.AlignmentFlag.AlignHCenter)

        def centred(row: QHBoxLayout) -> QHBoxLayout:
            wrap = QHBoxLayout()
            wrap.addStretch(1)
            wrap.addLayout(row)
            wrap.addStretch(1)
            return wrap

        meta = QHBoxLayout()
        meta.setSpacing(12)
        txt = QVBoxLayout()
        txt.setSpacing(2)
        self.title_lbl = ElidedLabel("No Track Playing", max_lines=2)
        self.title_lbl.setFont(ui_font(20, QFont.Weight.ExtraBold, tight_tracking=True))
        self.artist_lbl = ElidedLabel("")
        self.artist_lbl.setFont(ui_font(13, QFont.Weight.Medium))
        txt.addWidget(self.title_lbl)
        txt.addWidget(self.artist_lbl)
        self.btn_fav = GlassPillButton("", icon_name="heart", circle=True, flat=True, icon_size=19)
        self.btn_fav.setCheckable(True)
        self.btn_fav.setFixedSize(38, 38)
        self.btn_fav.setToolTip("Add to Favourites")
        self.btn_fav.clicked.connect(self.favorite_toggled.emit)
        meta.addLayout(txt, 1)
        meta.addWidget(self.btn_fav, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(centred(meta))

        # Hidden tier/channel chips kept for callers
        self.chip_tier = GlassPillButton("Lossless", parent=self.hero_frame)
        self.chip_tier.hide()
        self.chip_channels = GlassPillButton("Stereo", parent=self.hero_frame)
        self.chip_channels.hide()

        self.hero_seek = GlowSeekbar(self.hero_frame)
        self.hero_seek.seek_requested.connect(self.seek_requested.emit)
        outer.addWidget(self.hero_seek, 0, Qt.AlignmentFlag.AlignHCenter)

        times = QHBoxLayout()
        self.lbl_pos = QLabel("0:00")
        self.lbl_pos.setFont(ui_font(12, QFont.Weight.Medium, tabular=True))
        self.chip_spec = GlassPillButton("FLAC · 44.1 kHz", flat=True)
        self.chip_spec.setFixedHeight(24)
        self.chip_spec.setFont(ui_font(11, QFont.Weight.Medium, tabular=True))
        self.chip_spec.setToolTip("See how this song reaches your headphones or speakers")
        self.chip_spec.clicked.connect(self.sound_details_requested.emit)
        self.lbl_dur = QLabel("-0:00")
        self.lbl_dur.setFont(ui_font(12, QFont.Weight.Medium, tabular=True))
        self.lbl_dur.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for w in (self.lbl_pos, self.lbl_dur):
            w.setFixedWidth(64)
        times.addWidget(self.lbl_pos)
        times.addStretch(1)
        times.addWidget(self.chip_spec)
        times.addStretch(1)
        times.addWidget(self.lbl_dur)
        self._times_holder = QWidget()
        times.setContentsMargins(0, 0, 0, 0)
        self._times_holder.setLayout(times)
        outer.addWidget(self._times_holder, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)
        return self.hero_frame

    def _build_right_panel(self) -> QWidget:
        self.right_drawer = GlassPanel(material="regular", radius=_PANEL_RADIUS)
        self.right_drawer.setObjectName("MusicRightDrawer")
        rd = QVBoxLayout(self.right_drawer)
        rd.setContentsMargins(SPACE_12, SPACE_12, SPACE_12, SPACE_12)
        rd.setSpacing(SPACE_8)
        self.seg_ctrl = GlassSegmentedControl(("Lyrics", "Up Next", "EQ"), self.right_drawer)
        self.seg_ctrl.current_changed.connect(lambda i: self._select_right_tab(i, emit_signal=True))
        rd.addWidget(self.seg_ctrl)
        self.right_tabs = QStackedWidget()
        rd.addWidget(self.right_tabs, 1)

        self.lyrics_widget = SyncedLyricsWidget(immersive=False, parent=self.right_drawer)
        self.lyrics_widget.seek_requested.connect(self.seek_requested.emit)
        self.lyrics_widget.sync_offset_changed.connect(self.lyrics_offset_changed.emit)
        self.right_tabs.addWidget(self.lyrics_widget)

        q_page = QWidget()
        ql = QVBoxLayout(q_page)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(2)
        self.lbl_queue = QLabel("No songs")
        self.lbl_queue.setFont(ui_font(11, QFont.Weight.Medium))
        head.addWidget(self.lbl_queue)
        head.addStretch(1)

        def tool(icon: str, tip: str, fn) -> GlassPillButton:
            b = GlassPillButton("", icon_name=icon, circle=True, flat=True, icon_size=15)
            b.setFixedSize(30, 30)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            head.addWidget(b)
            return b

        self.btn_q_add = tool("folder", "Add songs or folders", self.browse_folders_requested.emit)
        self.btn_q_up = tool("up", "Move the selected songs up", lambda: self._move_selected_queue(-1))
        self.btn_q_down = tool("down", "Move the selected songs down", lambda: self._move_selected_queue(1))
        self.btn_q_rem = tool("close", "Remove the selected songs (Delete)", self._remove_selected_queue)
        ql.addLayout(head)
        self.queue_list = TrackListView(self.track_info, reorder=True)
        self.queue_list.play_row.connect(self.queue_item_activated.emit)
        self.queue_list.delete_pressed.connect(self._remove_selected_queue)
        self.queue_list.row_dropped.connect(self._on_queue_row_dropped)
        self.queue_list.menu_requested.connect(self._show_queue_menu)
        self.queue_list.selectionModel().selectionChanged.connect(lambda *_: self._update_queue_buttons())
        ql.addWidget(self.queue_list, 1)
        self.right_tabs.addWidget(q_page)

        eq_page = QWidget()
        el = QVBoxLayout(eq_page)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(SPACE_8)
        self.lbl_eq_info = ElidedLabel("Sound presets")
        self.lbl_eq_info.setFont(ui_font(11, QFont.Weight.Medium))
        el.addWidget(self.lbl_eq_info)
        self.eq_graph = EqCurveView(height_px=112, labels=True)
        self.eq_graph.setToolTip("How much each part of the sound is raised or lowered right now")
        el.addWidget(self.eq_graph)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
        holder = QWidget()
        pl = QVBoxLayout(holder)
        pl.setContentsMargins(0, 0, 4, 0)
        pl.setSpacing(6)
        self._eq_buttons: dict[str, QPushButton] = {}
        for preset_name, subtitle in _QUICK_EQ_PRESETS:
            # "&&": Qt reads a single "&" as a shortcut mark and hides it
            b = QPushButton(f"{preset_name}\n{subtitle}".replace("&", "&&"))
            b.setCheckable(True)
            b.setFont(ui_font(11, QFont.Weight.Medium))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            b.setToolTip(subtitle)
            b.clicked.connect(lambda _c=False, pn=preset_name: self._on_eq_clicked(pn))
            pl.addWidget(b)
            self._eq_buttons[preset_name] = b
        pl.addStretch(1)
        scroll.setWidget(holder)
        el.addWidget(scroll, 1)
        self.btn_full_eq = GlassPillButton("All Audio Effects", icon_name="sliders", icon_size=15)
        self.btn_full_eq.setFixedHeight(36)
        self.btn_full_eq.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.btn_full_eq.clicked.connect(self.open_effects_requested.emit)
        self.btn_eq = self.btn_full_eq
        el.addWidget(self.btn_full_eq)
        self.right_tabs.addWidget(eq_page)
        return self.right_drawer

    def _build_player_bar(self) -> QWidget:
        self.player_bar = GlassPanel(material="regular", radius=_PANEL_RADIUS)
        self.player_bar.setObjectName("MusicPlayerBar")
        lay = QVBoxLayout(self.player_bar)
        lay.setContentsMargins(SPACE_12, SPACE_8, SPACE_12, SPACE_8)
        lay.setSpacing(4)

        # Seek line: only while browsing, because Now Playing has its own large one
        self.seek_row = QWidget()
        sl = QHBoxLayout(self.seek_row)
        sl.setContentsMargins(4, 0, 4, 0)
        sl.setSpacing(10)
        self.bar_pos = QLabel("0:00")
        self.bar_dur = QLabel("0:00")
        for w in (self.bar_pos, self.bar_dur):
            w.setFont(ui_font(11, QFont.Weight.Medium, tabular=True))
        self.bar_seek = SlimSeekbar()
        self.bar_seek.seek_requested.connect(self.seek_requested.emit)
        sl.addWidget(self.bar_pos)
        sl.addWidget(self.bar_seek, 1)
        sl.addWidget(self.bar_dur)
        self.seek_row.hide()
        lay.addWidget(self.seek_row)

        row = QHBoxLayout()
        row.setSpacing(SPACE_12)
        left = QWidget()
        ll = QHBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.bar_track = _BarTrack()
        self.bar_track.clicked.connect(self._on_bar_track_clicked)
        ll.addWidget(self.bar_track, 1)

        self.transport_capsule = QWidget()
        tl = QHBoxLayout(self.transport_capsule)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(SPACE_8)

        def icon_btn(icon: str, tip: str, size: int = 38, icon_px: int = 17) -> GlassPillButton:
            b = GlassPillButton("", icon_name=icon, circle=True, flat=True, icon_size=icon_px)
            b.setFixedSize(size, size)
            b.setToolTip(tip)
            return b

        self.btn_shuffle = icon_btn("shuffle", "Shuffle")
        self.btn_shuffle.setCheckable(True)
        self.btn_shuffle.toggled.connect(self.shuffle_toggled.emit)
        self.btn_prev = icon_btn("prev", TIP_PREV, 42, 20)
        self.btn_prev.clicked.connect(self.prev_requested.emit)
        self.btn_play = _LiquidPlayPauseButton(self.transport_capsule)
        self.btn_play.setToolTip("Play / Pause (Space)")
        self.btn_play.clicked.connect(self.play_pause_requested.emit)
        self.btn_back = icon_btn("rewind", TIP_BACK, 42, 21)
        self.btn_forward = icon_btn("forward", TIP_FORWARD, 42, 21)
        self.hold_keys = wire_back_and_forward(self, self.btn_back, self.btn_forward, self.chapter_requested)
        self.btn_next = icon_btn("next", TIP_NEXT, 42, 20)
        for b in (self.btn_prev, self.btn_back, self.btn_forward, self.btn_next):
            name_key(b, b.toolTip())
        self.btn_next.clicked.connect(self.next_requested.emit)
        self.btn_repeat = icon_btn("repeat", "Repeat: Off")
        self.btn_repeat.clicked.connect(self.repeat_cycled.emit)
        for b in (self.btn_shuffle, self.btn_play, self.btn_prev, self.btn_back, self.btn_forward, self.btn_next, self.btn_repeat):
            tl.addWidget(b)

        self.volume_capsule = QWidget()
        vl = QHBoxLayout(self.volume_capsule)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(4)
        vl.addStretch(1)
        self.btn_mute = icon_btn("volume", "Mute (M)", 36)
        self.btn_mute.clicked.connect(self.mute_toggled.emit)
        self.vol_slider = GlassVolumeSlider(self.volume_capsule)
        self.vol_slider.setToolTip("Volume. The mark is 100%; past it RVL boosts the sound.")
        self.vol_slider.valueChanged.connect(self._on_vol_slider)
        self.lbl_vol = QLabel("100%")
        self.lbl_vol.setFixedWidth(40)
        self.lbl_vol.setFont(ui_font(12, QFont.Weight.DemiBold, tabular=True))
        self.btn_panel = icon_btn("lyrics", "Show or hide lyrics, queue and EQ", 36)
        self.btn_panel.setCheckable(True)
        self.btn_panel.clicked.connect(self._toggle_panel)
        for w in (self.btn_mute, self.vol_slider, self.lbl_vol, self.btn_panel):
            vl.addWidget(w)
        for w in (left, self.volume_capsule):
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(left, 1)
        row.addWidget(self.transport_capsule, 0)
        row.addWidget(self.volume_capsule, 1)
        lay.addLayout(row)
        return self.player_bar

    def _install_mouse_filters(self) -> None:
        for w in (
            self.mode_stack,
            self.sidebar_frame,
            self.hero_frame,
            self.right_drawer,
            self.player_bar,
            self.browse_frame,
            self.hero_cover,
            self.title_lbl,
            self.artist_lbl,
            self.hero_seek,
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

    def set_top_clearance(self, px: int) -> None:
        """Keep clear of the floating menu bar."""
        self._top_clearance = max(0, int(px))
        self._np_root_layout.setContentsMargins(SPACE_12, SPACE_12 + self._top_clearance, SPACE_12, SPACE_12)
        if self.isVisible():
            QTimer.singleShot(0, self._sync_responsive_geometry)

    def set_fullscreen(self, on: bool) -> None:
        for wb in (self.window_buttons, self.lyrics_focus_view.window_buttons):
            wb.set_fullscreen(on)

    def _sync_responsive_geometry(self) -> None:
        w, h = self.width(), self.height()
        self.backdrop.setGeometry(self.rect())
        self.backdrop.lower()
        side = 210 if not self._sidebar_user_collapsed else 60
        work_w = w - side - SPACE_12 * 3
        browsing = self.center_stack.currentIndex() == 1
        self._narrow = work_w < 700

        # Sidebar: drop the logo and the sound card before the menu itself runs out of room
        bar_h = 66 + (20 if browsing else 0)
        side_h = h - bar_h - SPACE_12 * 3 - self._top_clearance
        nav_h = 24 + 38 + 39 * len(self._nav_buttons)
        self.logo_tile.setVisible(side_h > nav_h + 40)
        self.lbl_dsp_preset.setFixedHeight(self.lbl_dsp_preset.height_for(210 - 20 - 24))
        self.dsp_card.setVisible(not self._sidebar_user_collapsed and side_h > nav_h + 40 + 124)

        # Top bar: names while there is room, icons otherwise
        roomy = work_w >= 980
        for btn, text in (
            (self.btn_home, "Home"),
            (self.btn_open, "Open"),
            (self.device_pill, self._device_label),
            (self.btn_sleep, self._sleep_label or "Sleep"),
            (self.btn_mini_card, "Mini"),
        ):
            show = text if roomy or (btn is self.btn_sleep and self._sleep_label) else ""
            if btn.text() != show:
                btn.setText(show)
                btn.updateGeometry()
        self.search_capsule.kbd.setVisible(work_w >= 560)

        # Cover and panel side by side, or one at a time when it is narrow
        panel_on = self._panel_front if self._narrow else self._panel_shown
        if self._narrow:
            self.right_drawer.setMinimumWidth(0)
            self.right_drawer.setMaximumWidth(16777215)
            panel_w = 0
        else:
            panel_w = max(300, min(430, int(work_w * 0.38)))
            self.right_drawer.setFixedWidth(panel_w)
        self.right_drawer.setVisible(panel_on)
        self.hero_frame.setVisible(not (self._narrow and panel_on))
        self.btn_panel.setVisible(not browsing)
        self.btn_panel.setChecked(panel_on)
        self.seek_row.setVisible(browsing)

        # Volume takes what is left of its third of the bar
        tight = w < 900
        for b in (self.btn_prev, self.btn_back, self.btn_forward, self.btn_next):
            b.setFixedSize(*((34, 38) if tight else (42, 42)))
        self.transport_capsule.layout().setSpacing(2 if tight else SPACE_8)
        side_w = (w - SPACE_12 * 6 - self.transport_capsule.sizeHint().width()) // 2
        show_pct = side_w >= 260
        self.lbl_vol.setVisible(show_pct)
        fixed = 36 + 8 + (44 if show_pct else 0) + (0 if browsing else 40)
        self.vol_slider.setFixedWidth(max(70, min(170, side_w - fixed)))

        # Cover: as large as the height and width allow, with nothing overlapping
        hero_w = work_w - (panel_w + SPACE_12 if panel_on and not self._narrow else 0) - SPACE_16 * 2
        hero_h = side_h - max(36, self._top_bar.sizeHint().height()) - SPACE_12 - SPACE_12 * 2  # Touch Mode makes buttons taller
        hero_w -= 2 * int(self.hero_seek._PAD)  # the seek bar's glow needs a little room at both ends
        col_w = max(200, min(hero_w, 560))
        text_w = col_w - 50
        self.title_lbl.set_max_lines(2 if hero_h > 330 else 1)
        title_h = self.title_lbl.height_for(text_w)
        artist_h = self.artist_lbl.sizeHint().height()
        art = min(hero_h - title_h - artist_h - 2 - self.hero_seek.height() - max(24, self._times_holder.sizeHint().height()) - SPACE_8 * 5 - 24, hero_w - 24, 420)
        self.hero_cover.setVisible(art >= 96)
        if art >= 96:
            self.hero_cover.set_display_size(art)
            col_w = min(hero_w, max(col_w, art))
        self.title_lbl.setFixedSize(col_w - 50, title_h)
        self.artist_lbl.setFixedSize(col_w - 50, artist_h)
        self.hero_seek.setFixedWidth(col_w + 2 * int(self.hero_seek._PAD))  # the line itself lines up with the text
        self._times_holder.setFixedWidth(col_w)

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
        if (pal, self._album_accent) == self._styled_for:
            return pal
        self._styled_for = (pal, self._album_accent)
        self._liquid_palette = pal
        self._palette = (pal.canvas_base, pal.blobs[1], pal.accent)

        self.backdrop.apply_palette(pal, animate=True)
        self.backdrop.setVisible(not pal.reduce_transparency)
        for w in (
            self.sidebar_frame, self.hero_frame, self.right_drawer, self.browse_frame, self.player_bar,
            self.dsp_card, self.search_capsule, self.browse_page, self.queue_list,
            self.btn_sidebar_toggle, self.btn_home, self.btn_open, self.device_pill, self.btn_sleep, self.btn_mini_card,
            self.btn_more, self.window_buttons,
            self.btn_fav, self.chip_tier, self.chip_spec, self.chip_channels,
            self.btn_shuffle, self.btn_prev, self.btn_back, self.btn_forward, self.btn_next, self.btn_repeat, self.btn_mute, self.btn_panel,
            self.btn_q_add, self.btn_q_up, self.btn_q_down, self.btn_q_rem, self.btn_full_eq,
            self.logo_tile, self.btn_play, self.vol_slider, self.seg_ctrl,
            *(nb for _k, nb, _l, _i in self._nav_buttons),
        ):
            w.set_palette_tokens(pal)

        self.hero_cover.set_accent_color(pal.accent, pal.accent_secondary)
        self.hero_cover.set_reduce_motion(pal.reduce_motion)
        tint = self._album_tint(pal)
        for graph in (self.eq_curve, self.eq_graph):
            graph.set_look(tint, not pal.reduce_motion)
        for seek in (self.hero_seek, self.bar_seek):
            seek.set_accent_color(tint)
            seek.set_light_mode(pal.is_light)
        self.lyrics_widget.set_light_mode(pal.is_light)
        self.lyrics_widget.set_reduce_motion(pal.reduce_motion)
        self.lyrics_widget.set_accent_color(tint)
        self.lyrics_focus_view.lyrics_widget.set_accent_color(tint)
        self.lyrics_focus_view.apply_palette(pal)

        def css(widget: QWidget, sheet: str) -> None:
            if widget.styleSheet() != sheet:  # restyling is slow, and most songs change only the accent
                widget.setStyleSheet(sheet)

        for color, labels in (
            (pal.text_primary, (self.title_lbl, self.lbl_dsp_preset, self.bar_track.top)),
            (pal.text_secondary, (self.artist_lbl, self.lbl_vol, self.bar_track.sub, self.lbl_pos, self.lbl_dur)),
            (pal.text_muted, (self.lbl_dsp_hdr, self.lbl_eq_info, self.lbl_queue, self.bar_pos, self.bar_dur)),
        ):
            for lbl in labels:
                css(lbl, f"color: {color}; background: transparent;")
        fg, a = ("#111827", "17, 24, 39") if pal.is_light else ("rgba(255, 255, 255, 232)", "255, 255, 255")
        eq_css = (
            f"QPushButton {{ text-align: left; color: {fg}; background-color: rgba({a}, 14); "
            f"border: 1px solid transparent; border-radius: 12px; padding: 8px 11px; }}"
            f"QPushButton:hover {{ background-color: rgba({a}, 28); }}"
            f"QPushButton:checked {{ background-color: rgba({a}, 40); border-color: {pal.accent}; font-weight: 700; }}"
        )
        for btn in self._eq_buttons.values():
            css(btn, eq_css)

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

    def _album_tint(self, pal: LiquidThemePalette) -> str:
        """The cover's own colour, made light enough to read on dark glass; the theme's when there is no cover.

        A colour palette other than RVL Blue colours the whole look, so it is used instead of the cover's colour.
        """
        c = QColor(self._album_accent)
        if not self._album_accent or not c.isValid() or pal.is_light or color_palette().id != RVL_BLUE:
            return pal.accent
        h, s, lum, _ = c.getHslF()
        return QColor.fromHslF(max(0.0, h), min(s, 0.80), max(0.70, min(0.84, lum))).name()

    def current_liquid_palette(self) -> LiquidThemePalette:
        return self._liquid_palette

    def is_lyrics_focus_active(self) -> bool:
        return self.mode_stack.currentIndex() == 1

    def exit_lyrics_focus(self) -> None:
        self._set_focus_mode(False)

    # ── Navigation & Sidebar ──────────────────────────────────────────────
    def _sync_nav(self) -> None:
        """Light up the entry for what is really on screen."""
        if self.mode_stack.currentIndex() == 1:
            key = "lyrics_focus"
        elif self.center_stack.currentIndex() == 1:
            key = {"all": "songs"}.get(self.browse_page.section, self.browse_page.section)
        elif self.btn_panel.isChecked() and self.right_tabs.currentIndex() == 2:
            key = "eq"
        else:
            key = "now_playing"
        self._active_nav_key = key
        for nk, btn, _full, _ico in self._nav_buttons:
            btn.setChecked(nk == key)

    def show_now_playing(self) -> None:
        if self.mode_stack.currentIndex() == 1:
            self._set_focus_mode(False)
        self._panel_front = False
        if self.right_tabs.currentIndex() == 2:
            self._select_right_tab(0, emit_signal=False)
            self._panel_front = False
        self._show_center(0)

    def show_library(self, section: str) -> None:
        """Songs, Albums, Artists or Favourites, with the player still at hand."""
        if self.mode_stack.currentIndex() == 1:
            self._set_focus_mode(False)
        self.browse_page.open_section(section)
        self.browse_page.set_current_path(self._media_path)
        self._show_center(1)

    def _show_center(self, idx: int) -> None:
        self.center_stack.setCurrentIndex(idx)
        self._sync_responsive_geometry()
        self._sync_bar_track()
        self._sync_nav()

    def _toggle_panel(self) -> None:
        if self._narrow:
            self._panel_front = not self._panel_front
        else:
            self._panel_shown = not self._panel_shown
        self._sync_responsive_geometry()
        self._sync_nav()

    def _toggle_focus_mode(self) -> None:
        self._set_focus_mode(self.mode_stack.currentIndex() == 0)

    def _set_focus_mode(self, enabled: bool) -> None:
        self.mode_stack.setCurrentIndex(1 if enabled else 0)
        if enabled:
            self._push_focus_track()
            self.lyrics_focus_view.set_playback_state(paused=self._paused, pos=self._position, dur=self._duration)
        self._sync_nav()

    def _push_focus_track(self) -> None:
        self.lyrics_focus_view.set_track_content(
            title=self._current_clean_title,
            artist=self._current_artists,
            cover_pm=self.current_cover_pixmap(),
            lyrics=self._current_lyrics,
            duration=self._duration,
        )

    def _toggle_sidebar_manual(self) -> None:
        self.set_sidebar_collapsed(not self._sidebar_user_collapsed)
        self.sidebar_toggled.emit(self._sidebar_user_collapsed)

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        self._sidebar_user_collapsed = bool(collapsed)
        self.sidebar_frame.setFixedWidth(60 if collapsed else 210)
        side = Qt.AlignmentFlag.AlignHCenter if collapsed else Qt.AlignmentFlag.AlignLeft
        self._sidebar_lay.setAlignment(self.logo_tile, side)
        self._sidebar_lay.setAlignment(self.btn_sidebar_toggle, side)
        self.btn_sidebar_toggle.setToolTip("Show names" if collapsed else "Show icons only")
        for _nk, btn, full, _ico in self._nav_buttons:
            btn.setText("" if collapsed else full)
        self._sync_responsive_geometry()

    def set_right_tab_mode(self, mode: str) -> None:
        mapping = {"lyrics": 0, "queue": 1, "eq": 2}
        self._select_right_tab(mapping.get(mode, 0), emit_signal=False)
        self._sync_nav()

    def _select_right_tab(self, idx: int, *, emit_signal: bool = True) -> None:
        idx = max(0, min(2, int(idx)))
        self.right_tabs.setCurrentIndex(idx)
        self.seg_ctrl.set_current_index(idx, animate=True, emit_signal=False)
        if emit_signal:
            # Asked for by the user: make sure it can be seen
            self.mode_stack.setCurrentIndex(0)
            self._panel_shown = self._panel_front = True
            self._show_center(0)
            self.right_tab_changed.emit(("lyrics", "queue", "eq")[idx])

    def _on_eq_clicked(self, preset_name: str) -> None:
        self._eq_buttons[preset_name].setChecked(True)  # a second click must not look like "off"
        self.switch_eq_preset_requested.emit(preset_name)

    # ── Player bar ────────────────────────────────────────────────────────
    def _sync_bar_track(self) -> None:
        """Left of the bar: the next song on Now Playing, the current song while browsing."""
        if self.center_stack.currentIndex() == 1:
            info = self.track_info.info(self._media_path) if self._media_path else None
            pm = info.thumb if info and info.thumb is not None else self._cover_pm
            self.bar_track.set_content(pm, self._current_clean_title, self._current_artists, "Back to Now Playing")
            return
        rows = self.queue_list.tracks.rows
        idx = self._next_index
        if idx is None or not 0 <= idx < len(rows):
            self.bar_track.set_content(None, "Nothing up next", "Add songs to keep listening", "Open the queue")
            return
        title, artist, *_ = self.queue_list.tracks.names(idx)
        info = self.track_info.info(str(rows[idx].get("path") or ""))
        self.bar_track.set_content(info.thumb if info else None, title, f"Up next · {artist}" if artist else "Up next", "Open the queue")

    def _on_bar_track_clicked(self) -> None:
        if self.center_stack.currentIndex() == 1:
            self.show_now_playing()
        else:
            self._select_right_tab(1)

    def _on_track_info(self, path: str) -> None:
        rows = self.queue_list.tracks.rows
        if len(rows) <= 400:
            self._sync_queue_label()
        nxt = self._next_index
        if path == self._media_path or (nxt is not None and nxt < len(rows) and rows[nxt].get("path") == path):
            self._sync_bar_track()
        if path == self._media_path and self._cover_pm is None:
            info = self.track_info.info(path)
            if info and info.thumb is not None:
                self.hero_cover.set_cover_pixmap(info.thumb)  # until the full-size cover arrives

    # ── Queue ─────────────────────────────────────────────────────────────
    def _update_queue_buttons(self) -> None:
        rows, n = self.queue_list.selected_rows(), self.queue_list.tracks.rowCount()
        self.btn_q_up.setEnabled(bool(rows) and rows[0] > 0)
        self.btn_q_down.setEnabled(bool(rows) and rows[-1] < n - 1)
        self.btn_q_rem.setEnabled(bool(rows))

    def _move_selected_queue(self, delta: int) -> None:
        rows, n = self.queue_list.selected_rows(), self.queue_list.tracks.rowCount()
        if not rows or not (0 <= rows[0] + delta and rows[-1] + delta < n):
            return
        for r in rows if delta < 0 else reversed(rows):
            self.queue_move_requested.emit(r, r + delta)
        self.queue_list.select_rows([r + delta for r in rows])

    def _on_queue_row_dropped(self, src: int, dst: int) -> None:
        self.queue_move_requested.emit(src, dst)
        self.queue_list.select_rows([dst])

    def _remove_selected_queue(self) -> None:
        rows = self.queue_list.selected_rows()
        if rows:
            self.queue_remove_requested.emit(rows)
            left = self.queue_list.tracks.rowCount()
            self.queue_list.select_rows([min(rows[0], left - 1)] if left else [])

    def _show_queue_menu(self, pos: QPoint) -> None:
        rows = self.queue_list.selected_rows()
        if not rows:
            return
        cur = self.queue_list.tracks.current
        menu = QMenu(self)
        add_menu_item(menu, "play", "Play", lambda: self.queue_item_activated.emit(rows[0]))
        if len(rows) == 1 and cur >= 0 and rows[0] not in (cur, cur + 1):
            dst = cur + 1 if rows[0] > cur else cur
            add_menu_item(menu, "next", "Play Next", lambda: self._on_queue_row_dropped(rows[0], dst))
        add_menu_item(menu, "close", "Remove", self._remove_selected_queue)
        others = [i for i in range(self.queue_list.tracks.rowCount()) if i != cur]
        if others:
            menu.addSeparator()
            menu.addAction("Clear the Queue", lambda: self.queue_remove_requested.emit(others))
        self.present_menu(menu, pos)

    def _sync_queue_label(self) -> None:
        """Song count, plus the total length once every song's length is known."""
        rows = self.queue_list.tracks.rows
        secs = 0.0
        for r in rows:
            d = float(r.get("duration") or 0.0) or self.track_info.known_duration(str(r.get("path") or ""))
            if d <= 0:
                secs = 0.0
                break
            secs += d
        n = len(rows)
        text = f"{n} song{'' if n == 1 else 's'}" if n else "No songs"
        if secs:
            m = max(1, round(secs / 60))
            text += f" · {m // 60} h {m % 60} min" if m >= 60 else f" · {m} min"
        self.lbl_queue.setText(text)

    def set_queue_items(self, items: list[dict[str, Any]], current_index: int, next_index: int | None = None) -> None:
        keep = [self.queue_list.tracks.rows[r] for r in self.queue_list.selected_rows()]
        old_cur = self.queue_list.tracks.current
        changed = self.queue_list.tracks.set_rows(items, current_index)
        if changed:
            if keep:
                wanted = {id(r): r for r in keep}.values()
                rows = [i for i, r in enumerate(items) if r in wanted]
                self.queue_list.select_rows(rows[: len(keep)])
            self._sync_queue_label()
            self._update_queue_buttons()
        if (changed or old_cur != current_index) and not keep and 0 <= current_index < len(items):
            self.queue_list.scrollTo(self.queue_list.tracks.index(current_index))
        if next_index is None and not items:
            self._next_index = None
        else:
            self._next_index = next_index
        self.btn_next.setEnabled(self._next_index is not None or self._repeat_mode == "all" or len(items) == 1)
        self._sync_bar_track()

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
        self.backdrop.set_playing(not self._paused)
        for seek in (self.hero_seek, self.bar_seek):
            seek.set_duration(self._duration)
            seek.set_position(self._position)
        self.lyrics_widget.update_position(self._position, self._duration)
        self.lbl_pos.setText(format_timestamp(self._position))
        self.bar_pos.setText(self.lbl_pos.text())
        self.bar_dur.setText(format_timestamp(self._duration))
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
        self.btn_repeat.setToolTip({"one": "Repeat: This song", "all": "Repeat: Whole queue"}.get(repeat_mode, "Repeat: Off"))

        self.btn_fav.blockSignals(True)
        self.btn_fav.setChecked(self._favorite)
        self.btn_fav.set_icon_name("heart_filled" if self._favorite else "heart")
        self.btn_fav.blockSignals(False)
        self.btn_fav.setToolTip("Remove from Favourites" if self._favorite else "Add to Favourites")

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
        dev = (device_label or "System Default").strip()
        if dev != self._device_label:
            self._device_label = dev if len(dev) <= 24 else dev[:23].rstrip() + "…"
            self.device_pill.setToolTip(f"Sound plays on: {dev}")
            self.device_pill.set_icon_name("headphones" if "head" in dev.lower() else "speaker")
            if self.device_pill.text():
                self.device_pill.setText(self._device_label)
                self.device_pill.updateGeometry()

        self.lbl_eq_info.setToolTip(f"{eq_engine.upper()} equalizer")
        for pname, btn in self._eq_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(pname == eq_preset)
            btn.blockSignals(False)

    def set_sound_curve(self, label: str, points: list[tuple[float, float]], on: bool) -> None:
        """Name and shape of the equalizer really in use; *on* is False when nothing is being shaped."""
        if label != self.lbl_dsp_preset.text():
            self.lbl_dsp_preset.setText(label)
            self.lbl_dsp_preset.setFixedHeight(self.lbl_dsp_preset.height_for(210 - 20 - 24))
        self.lbl_eq_info.setText(f"Now using: {label}")
        for view in (self.eq_curve, self.eq_graph):
            view.set_curve(points, on)

    def set_sleep_remaining(self, seconds: int) -> None:
        label = "" if seconds <= 0 else (f"{-(-seconds // 60)} min" if seconds > 60 else f"{seconds} s")
        if label != self._sleep_label:
            self._sleep_label = label
            self.btn_sleep.set_active_tint(bool(label))
            self.btn_sleep.setToolTip(f"Music stops in {label}" if label else "Stop the music after a while")
            self._sync_responsive_geometry()

    def set_lyrics(self, lyrics: ParsedLyrics) -> None:
        self._current_lyrics = lyrics or ParsedLyrics()
        self.lyrics_widget.set_lyrics(self._current_lyrics, duration=self._duration)
        if self.mode_stack.currentIndex() == 1:
            self._push_focus_track()

    def set_lyrics_sync_offset(self, offset_sec: float) -> None:
        self.lyrics_widget.set_sync_offset(offset_sec)
        self.lyrics_focus_view.lyrics_widget.set_sync_offset(offset_sec)

    def _set_default_art(self) -> None:
        self._cover_pm = None
        self._album_blobs = None
        self._album_accent = ""
        self.hero_cover.set_cover_pixmap(self._default_art_pm)
        self.cover_label.setPixmap(self._default_art_pm)
        self.apply_appearance()

    def _set_names(self, title: str, artist: str) -> None:
        self._current_clean_title, self._current_artists = title, artist
        changed = self.title_lbl.text() != title
        self.title_lbl.setText(title)
        self.artist_lbl.setText(artist)
        self.lyrics_widget.set_artists_hint(artist)
        self._sync_bar_track()
        if changed and self.isVisible():
            self._sync_responsive_geometry()  # a title can take one line or two

    def current_title_artist(self) -> tuple[str, str]:
        return self._current_clean_title, self._current_artists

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
            t, a = clean_names(media_path, title or self._current_clean_title, artist or self._current_artists)
            clean_t, clean_a, clean_alb = split_song_title_and_subtitle(t, a or "Unknown Artist", album)
            self._set_names(clean_t, clean_a)
            if clean_alb:
                self.album_lbl.setText(clean_alb)
        if lyrics is not None:
            self.set_lyrics(lyrics)

        if cover_bytes:
            pm = QPixmap()
            if pm.loadFromData(cover_bytes):
                self._cover_pm = pm
                self._album_blobs = extract_palette_blobs(cover_bytes)
                self._album_accent = extract_dominant_palette(cover_bytes)[2]
                self.hero_cover.set_cover_pixmap(pm)
                self.cover_label.setPixmap(pm)
                self.track_info.put_cover(media_path, pm)
                self._sync_bar_track()
                self.apply_appearance()
                if self.mode_stack.currentIndex() == 1:
                    self._push_focus_track()
                return

        self._set_default_art()

    def current_cover_pixmap(self) -> QPixmap:
        return self._cover_pm or self._default_art_pm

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
        raw_artist = meta_lower.get("artist") or meta_lower.get("album_artist") or meta_lower.get("albumartist") or ""
        raw_title, raw_artist = clean_names(media_path, meta_lower.get("title") or media_title, raw_artist)
        raw_album = meta_lower.get("album") or ""
        raw_date = meta_lower.get("date") or meta_lower.get("year") or ""

        clean_title, clean_artists, clean_album = split_song_title_and_subtitle(
            raw_title, raw_artist or "Unknown Artist", raw_album, raw_date
        )
        self._set_names(clean_title, clean_artists)
        self.album_lbl.setText(clean_album)

        # Format badge under the seek bar using TRUE measured source bit depth/bitrate (never decoder floatp = 32-bit!)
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
            self.set_lyrics(ParsedLyrics())
            self.browse_page.set_current_path(media_path)
            # Show the small cover straight away; the full one and its colours follow from the background reader.
            self._cover_pm = None
            info = self.track_info.info(media_path) if media_path else None
            self.hero_cover.set_cover_pixmap(info.thumb if info and info.thumb is not None else self._default_art_pm)
            self._sync_bar_track()
