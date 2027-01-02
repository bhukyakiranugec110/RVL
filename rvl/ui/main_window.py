"""Main VLC-style desktop window for RVL with Windows 11 integration, Library, PiP, Tools, and AI Subs."""

from __future__ import annotations

import hashlib
import json
import re
import os
from pathlib import Path
import time
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRunnable, QSize, QStandardPaths, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QHideEvent,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QMoveEvent,
    QResizeEvent,
    QShortcut,
    QShowEvent,
    QDesktopServices,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QInputDialog,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from rvl import __app_name__
from rvl.config.profiles import QUALITY_PROFILES
from rvl.config.settings import (
    DEFAULT_ENABLED_CROPS,
    AppConfig,
    ConfigStore,
    apply_audio_profile_to_config,
    apply_content_look,
    apply_output_profile_to_audio,
    RESET_AREAS,
    apply_setup,
    capture_setup,
    format_crop_label,
    reset_area,
    save_current_to_output_profile,
    settle_video_look,
)
from rvl.config.video_looks import CONTENT_LABELS
from rvl.engine.audio_metadata import AudioDetails, ParsedLyrics
from rvl.engine.content_classifier import ContentCategory, ContentClassification, classify_media
from rvl.engine.video_kind import VideoKind, detect_video_kind
from rvl.engine.dll_loader import get_resource_path
from rvl.engine.audiophile import log_freqs, peq_response_db, set_audiophile_mode
from rvl.engine.bluetooth_codec import CodecProbeWorker, CodecReading
from rvl.engine.dac_probe import read_windows_volume_db
from rvl.engine.mpv_controller import MpvController
from rvl.engine.option_mapper import apply_quality_profile_to_config, eq_frequencies_for_mode
from rvl.engine.track_formatter import format_audio_track_label
from rvl.engine.win32_display import invalidate_display_caches, query_windows_hdr_info, set_sleep_inhibition
from rvl.engine.win32_shell import (
    SmtcBridge,
    TaskbarController,
    ToastNotifier,
    Win32NativeEventFilter,
    apply_overlay_dwm_backdrop,
    apply_rounded_window_region,
    apply_win11_window_style,
    set_caption_color,
    set_process_windows_session_volume,
    update_windows_jump_list,
)
from rvl.playlist.item import PlaylistItem, is_network_folder_path, normalize_local_target, set_network_folders_allowed
from rvl.storage.database import RvlDatabase, migrate_legacy_database
from rvl.storage.thumbnails import SingleSpriteWorker
from rvl.ui.audio_view import AudioOnlyView
from rvl.ui.fullscreen_controller import (
    FloatingControlBar,
    FullscreenController,
    StatusBadgeDetailPopup,
)
from rvl.ui.ios_video_overlays import (
    IosBottomDock,
    IosGlassMenuPopup,
    IosHudRipple,
    IosMenuCapsule,
    IosScrimOverlay,
    IosToastOverlay,
    IosTopBar,
)
from rvl.ui.library_view import LibraryView
from rvl.ui.defaults_choices import (
    END_CHOICES,
    GLASS_CHOICES,
    RESUME_CHOICES,
    SKIP_CHOICES,
    VIEW_CHOICES,
    VOLUME_CHOICES,
    WINDOW_CHOICES,
    end_choice,
    set_end_choice,
    set_window_choice,
    window_choice,
)
from rvl.ui.frost import FROST_EVENTS, FrostGlass
from rvl.ui.frosted_popups import HINT, LIST, FrostedPopups
from rvl.ui.look_picker import choose_look, current_choice, look_choices
from rvl.ui.material import MaterialRoot, solid_bg, window_material
from rvl.ui.palette_dots import ICON_PREFIX, palette_icon
from rvl.ui.music_lists import add_menu_item, clean_names
from rvl.ui.music_mini_card import MusicMiniCard
from rvl.ui.pip_overlay import PipMiniControls
from rvl.ui.playlist_panel import PlaylistPanel
from rvl.ui.reveal_effect import GlassMenuBarHost, prepare_translucent_menu
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.stats_overlay import StatsOverlayWidget
from rvl.ui.themes import apply_theme, resolve_is_dark
from rvl.ui.tokens import (
    ACCENT_PRESETS,
    APP_STYLE_LABELS,
    APPEARANCE_PRESET_LABELS,
    COLOR_PALETTES,
    RVL_BLUE,
    LiquidThemePalette,
    VideoStyleTokens,
    os_prefers_transparency,
    resolve_video_style_tokens,
    accent_hex,
    color_palette,
    palette_by_id,
    set_force_transparency,
    set_look_choices,
)
from rvl.ui.touch_controller import TouchGestureController
from rvl.ui.transport_keys import Winder
from rvl.ui.video_fit import VideoFit
from rvl.ui.video_surface import IdleLogoView, VideoSurface
from rvl.ui.window_fit import fit_to_screen, visible_window_rect


MEDIA_FILE_FILTER = (
    "All Supported Media (*.mkv *.mp4 *.m4v *.mov *.avi *.wmv *.asf *.flv *.webm "
    "*.ts *.m2ts *.mts *.mpg *.mpeg *.vob *.ogv *.3gp *.rm *.rmvb *.mxf "
    "*.flac *.alac *.wav *.aiff *.aif *.ape *.wv *.tta *.wma *.mka *.mp3 *.aac "
    "*.m4a *.ogg *.opus *.dsf *.dff *.ac3 *.dts *.thd *.iso *.cue *.m3u *.m3u8);;"
    "Video Files (*.mkv *.mp4 *.m4v *.mov *.avi *.wmv *.webm *.ts *.m2ts *.mpg *.vob *.ogv *.mxf);;"
    "Audio Files (*.flac *.alac *.wav *.aiff *.ape *.wv *.tta *.mp3 *.aac *.m4a *.ogg *.opus *.dsf *.dff);;"
    "Disc Images & Playlists (*.iso *.cue *.m3u *.m3u8);;All Files (*.*)"
)


class _AudioAnalysisSignals(QObject):
    """Qt signals emitted from background audio metadata, artwork, and waveform extraction."""

    details_ready = Signal(int, str, object, str)  # gen_id, path, AudioDetails, cached_cover_path
    waveform_ready = Signal(int, str, list, list, float, object, object)  # gen, path, peaks, spec, dur, lufs, peak_db


_WATCHED_EVENTS = FROST_EVENTS | {
    QEvent.Type.Wheel,
    QEvent.Type.Polish,
    QEvent.Type.MouseButtonPress,
    QEvent.Type.KeyPress,
    QEvent.Type.KeyRelease,
    QEvent.Type.ShortcutOverride,
}


class _AudioAnalysisWorker(QRunnable):
    """Non-blocking worker extracting PyAV tags, cover art, synced lyrics, and RMS waveform."""

    def __init__(
        self,
        gen_id: int,
        path: str,
        thumbs_dir: Path,
        *,
        need_waveform: bool = True,
    ) -> None:
        super().__init__()
        self.gen_id = int(gen_id)
        self.path = path
        self.thumbs_dir = thumbs_dir
        self.need_waveform = bool(need_waveform)
        self.signals = _AudioAnalysisSignals()

    def run(self) -> None:
        try:
            from rvl.engine.audio_metadata import extract_audio_details, extract_waveform_and_loudness

            details = extract_audio_details(self.path, include_cover=True)
            cover_file = ""
            if details.cover_bytes:
                try:
                    self.thumbs_dir.mkdir(parents=True, exist_ok=True)
                    h = hashlib.sha1(self.path.encode("utf-8", errors="ignore")).hexdigest()[:16]
                    target = self.thumbs_dir / f"art_{h}.jpg"
                    target.write_bytes(details.cover_bytes)
                    cover_file = str(target)
                except OSError:
                    cover_file = ""
            self.signals.details_ready.emit(self.gen_id, self.path, details, cover_file)

            if self.need_waveform:
                peaks, spec_seq, lufs, peak_db = extract_waveform_and_loudness(self.path)
                self.signals.waveform_ready.emit(
                    self.gen_id,
                    self.path,
                    peaks,
                    spec_seq,
                    float(details.duration_sec or 0.0),
                    lufs,
                    peak_db,
                )
        except Exception:
            pass


class MainWindow(QMainWindow):
    """Primary VLC-style window hosting libmpv wid, Library, Multi-tab Playlists, PiP, and Win11 shell."""

    playback_started_broadcast = Signal(object)  # sender MainWindow

    def __init__(
        self,
        store: ConfigStore,
        config: AppConfig,
        initial_files: list[str] | None = None,
        spawn_new_window_cb: Callable[[list[str]], None] | None = None,
        db: RvlDatabase | None = None,
    ) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._is_closing: bool = False
        self._ui_ready: bool = False
        self._pending_initial_files: list[str] = []
        self._pending_initial_replace: bool = True
        self._pending_resume_seek_pos: float | None = None
        self._pending_sprite_args: tuple[str, float] | None = None
        self.store = store
        self.config = config
        set_network_folders_allowed(config.playlist.network_folders)
        self._spawn_new_window_cb = spawn_new_window_cb
        self.db = db or RvlDatabase(migrate_legacy_database(self.store.data_dir_for(self.config)))

        from rvl.playlist.manager import PlaylistManager

        initial_pm = PlaylistManager(resume_map=self.store.load_resume_map())
        initial_pm.repeat_mode = config.playlist.repeat_mode
        initial_pm.set_shuffle(config.playlist.shuffle)

        self._duration: float = 0.0
        self._position: float = 0.0
        self._paused: bool = False
        self._idle: bool = True
        self._is_fullscreen: bool = False
        self._fs_transitioning: bool = False
        self._fs_transition_gen: int = 0
        self._is_pip: bool = False
        self._minimal_mode: bool = False
        self._library_active: bool = False
        self._was_maximized: bool = False
        self._pre_pip_geom: QRect | None = None
        self._pre_fs_geom: QRect | None = None
        self._touch_drag_anchor: tuple[int, int] | None = None
        self._last_sub_pos_osd_pct: int | None = None
        self._last_fs_hud_sync_ts: float = 0.0
        self._last_fs_hud_sync_pos: float = -1.0
        self._last_ctrl_hud_sync_ts: float = 0.0
        self._last_taskbar_prog_ts: float = 0.0
        self._last_ctrl_hud_sync_pos: float = -1.0
        self._active_badge_source: FloatingControlBar | None = None
        self._trim_in: float | None = None
        self._trim_out: float | None = None
        self._current_tracks: list[dict[str, Any]] = []
        self._current_chapters: list[dict[str, Any]] = []
        self._current_meta: dict[str, Any] = {}
        self._current_vparams: dict[str, Any] = {}
        self._current_aparams: dict[str, Any] = {}
        self._shortcuts: list[QShortcut] = []
        self._effects_dialog: Any = None
        self._defaults_dialog: Any = None
        self._quick_effects: Any = None
        self._quick_eq_backing: Any = None
        self._tools_dialog: Any = None
        self._ai_dialog: Any = None
        self._update_dialog: Any = None
        self._startup_update_worker: Any = None
        self._touch_drag_origin: tuple[int, int] | None = None
        self._audio_detail_gen: int = 0
        self._audio_analysis_started_for: tuple[int, str] | None = None
        self._cached_cover_art_path: str = ""
        self._last_classified_key: str = ""
        self._video_kind = VideoKind("", "")
        self._video_kind_key: tuple[Any, ...] = ()
        self._kind_choices: dict[str, str] = {}  # what the user said a file is, also in private mode
        self._content_auto_was_on: bool = bool(self.config.audio.content_auto_mode)
        self._last_classification: ContentClassification | None = None
        self._sleep_timer_remaining_sec: int = 0
        self._device_name_cache: tuple[str, str] = ("", "")

        set_force_transparency(bool(getattr(config.interface, "force_transparency", False)))
        set_look_choices(config.interface.accent_color, config.interface.glass_solidity, config.interface.color_palette)
        self._seen_os_transparency: bool = os_prefers_transparency()
        self._caption_rgb: tuple[int, int, int] | None = None
        self.setWindowTitle(__app_name__)
        self.setAcceptDrops(True)
        ico = get_resource_path("assets", "icons", "rvl.ico")
        if ico.is_file():
            self.setWindowIcon(QIcon(str(ico)))

        self.winder = Winder(self)
        self._build_ui(initial_pm)
        self._build_menus()

        # Load persisted playlist tabs
        saved_tabs = self.db.load_all_playlists()
        if saved_tabs:
            self.playlist_panel.load_saved_tabs(saved_tabs, initial_pm.resume_positions)

        # Ensure native HWND exists before creating libmpv & Win32 shell hooks
        self.video_surface.winId()
        self.mpv = MpvController(int(self.video_surface.winId()), self.config, self)
        self.frost = FrostGlass(self)
        self.frosted_popups = FrostedPopups(self)
        self.media_stack.currentChanged.connect(self._on_view_changed)
        self._connect_mpv_signals()
        self._rebuild_shortcuts()
        self._apply_start_playback()
        self._sync_ui_from_config()
        self._sync_app_style(apply_qss=False)
        self._ui_ready = True
        self._restore_geometry()

        # Touch gesture controllers on audio view & central container
        self.touch_ctrl_audio = TouchGestureController(self.audio_view, self)
        for tc in (self.touch_ctrl_audio,):
            tc.tap_pause.connect(self.toggle_play_pause)
            tc.double_tap_fullscreen.connect(self.toggle_fullscreen)
            tc.horizontal_seek.connect(lambda d: self.mpv.seek_relative(d))
            tc.vertical_volume.connect(self._adjust_volume)
            tc.vertical_brightness.connect(self._adjust_brightness_step)
            tc.pinch_zoom.connect(self._apply_pinch_zoom)
        self.touch_ctrl_audio.set_enabled(self.config.interface.touch_mode)
        self.video_surface.set_touch_mode(self.config.interface.touch_mode)

        # Windows 11 DWM + Taskbar + SMTC + Toasts + Global Media Keys
        self._hwnd = int(self.winId())
        self._apply_win11_chrome()
        self.taskbar = TaskbarController(self._hwnd)
        self.smtc = SmtcBridge(self)
        self.smtc.play_requested.connect(lambda: self.mpv.set_paused(False))
        self.smtc.pause_requested.connect(lambda: self.mpv.set_paused(True))
        self.smtc.next_requested.connect(self.play_next)
        self.smtc.prev_requested.connect(self.play_previous)
        self.smtc.stop_requested.connect(self.stop_playback)
        self.toast = ToastNotifier(self)

        self._native_filter = Win32NativeEventFilter(
            hwnd=self._hwnd,
            on_play_pause=self.toggle_play_pause,
            on_prev=self.play_previous,
            on_next=self.play_next,
            on_stop=self.stop_playback,
            on_taskbar_created=self._on_taskbar_created,
            on_display_change=self._on_display_changed,
        )
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.installNativeEventFilter(self._native_filter)
            app.installEventFilter(self)
        self._native_filter.register_media_hotkeys()

        self._fs_hide_timer = QTimer(self)
        self._fs_hide_timer.setSingleShot(True)
        self._fs_hide_timer.timeout.connect(self._hide_fullscreen_overlay)

        self._fs_settle_timer = QTimer(self)
        self._fs_settle_timer.setSingleShot(True)
        self._fs_settle_timer.setInterval(65)
        self._fs_settle_target_gen: int = 0
        self._fs_settle_timer.timeout.connect(self._on_fs_settle_timeout)

        self._sub_save_timer = QTimer(self)
        self._sub_save_timer.setSingleShot(True)
        self._sub_save_timer.setInterval(250)
        self._sub_save_timer.timeout.connect(self._flush_sub_config_save)

        self._hdr_banner_counted_for_open: bool = False
        self._hdr_banner_expired: bool = False
        self._showing_hdr_popup: bool = False
        self._hdr_banner_timer = QTimer(self)
        self._hdr_banner_timer.setSingleShot(True)
        self._hdr_banner_timer.setInterval(10000)
        self._hdr_banner_timer.timeout.connect(self._on_hdr_banner_timeout)

        self._thumb_btn_timer = QTimer(self)
        self._thumb_btn_timer.setSingleShot(True)
        self._thumb_btn_timer.setInterval(120)
        self._thumb_btn_timer.timeout.connect(self._on_thumb_btn_timeout)

        self._initial_open_timer = QTimer(self)
        self._initial_open_timer.setSingleShot(True)
        self._initial_open_timer.setInterval(0)
        self._initial_open_timer.timeout.connect(self._on_initial_open_timeout)

        self._display_change_timer = QTimer(self)
        self._display_change_timer.setSingleShot(True)
        self._display_change_timer.setInterval(150)
        self._display_change_timer.timeout.connect(self._handle_display_changed)

        self._resume_seek_timer = QTimer(self)
        self._resume_seek_timer.setSingleShot(True)
        self._resume_seek_timer.setInterval(350)
        self._resume_seek_timer.timeout.connect(self._on_resume_seek_timeout)

        self._sprite_worker_timer = QTimer(self)
        self._sprite_worker_timer.setSingleShot(True)
        self._sprite_worker_timer.setInterval(1500)
        self._sprite_worker_timer.timeout.connect(self._on_sprite_worker_timeout)

        self._hdr_banner_check_timer = QTimer(self)
        self._hdr_banner_check_timer.setSingleShot(True)
        self._hdr_banner_check_timer.setInterval(50)
        self._hdr_banner_check_timer.timeout.connect(self._check_hdr_banner)

        self._sleep_timer = QTimer(self)
        self._sleep_timer.setInterval(1000)
        self._sleep_timer.timeout.connect(self._on_sleep_timer_tick)

        self._update_check_timer = QTimer(self)
        self._update_check_timer.setSingleShot(True)
        self._update_check_timer.setInterval(2500)
        self._update_check_timer.timeout.connect(self._maybe_auto_check_updates)
        if (
            self.config.interface.auto_check_updates
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and os.environ.get("QT_QPA_PLATFORM") != "offscreen"
        ):
            self._update_check_timer.start(2500)

        self._thumb_btn_timer.start(120)

        self._save_resume_timer = QTimer(self)
        self._save_resume_timer.setInterval(5000)
        self._save_resume_timer.timeout.connect(self._persist_resume_tick)
        self._save_resume_timer.start()

        if initial_files:
            enqueue = any(str(f).lower() in ("--enqueue", "-e") for f in initial_files)
            clean_files = [f for f in initial_files if str(f).lower() not in ("--enqueue", "-e")]
            if clean_files:
                self._pending_initial_files = clean_files
                self._pending_initial_replace = not enqueue
                self._initial_open_timer.start(0)

    @property
    def playlist(self):
        return self.playlist_panel.manager

    def _on_thumb_btn_timeout(self) -> None:
        if self._is_closing:
            return
        self.taskbar.ensure_thumb_buttons()

    def _on_initial_open_timeout(self) -> None:
        if self._is_closing or not self._pending_initial_files:
            return
        files = list(self._pending_initial_files)
        replace = self._pending_initial_replace
        self._pending_initial_files.clear()
        self.open_external_targets(files, replace=replace)

    def _on_taskbar_created(self) -> None:
        if self._is_closing:
            return
        self.taskbar.ensure_thumb_buttons()

    def _on_display_changed(self) -> None:
        if self._is_closing:
            return
        self._display_change_timer.start(150)

    def _handle_display_changed(self) -> None:
        if self._is_closing or not hasattr(self, "mpv") or self.mpv._is_shutdown:
            return
        invalidate_display_caches()
        self.mpv.apply_config(self.config)
        self._check_hdr_banner()
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()

    def _set_window_backdrop(self, backdrop: str) -> None:
        if backdrop == "none":
            backdrop = "frost"  # the old Solid choice
        clean = backdrop if backdrop in ("mica", "acrylic", "frost") else "acrylic"
        self.config.interface.win11_backdrop = clean
        self._apply_runtime_appearance(reapply_qss=True)
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _apply_win11_chrome(self) -> None:
        dark = resolve_is_dark(
            self.config.interface.theme,
            getattr(self.config.interface, "appearance_preset", "auto"),
        )
        eff_bd = (
            "none"
            if bool(getattr(self.config.interface, "reduce_transparency", False))
            else getattr(self.config.interface, "win11_backdrop", "acrylic")
        )
        apply_win11_window_style(int(self.winId()), dark, eff_bd)
        self._caption_rgb = None
        self._sync_window_material(eff_bd)

    def _sync_window_material(self, backdrop: str) -> None:
        """Show Mica / Acrylic / Frosted Glass / solid behind the idle screen, library and playlist."""
        mat = window_material()
        mat.configure(backdrop, self._current_video_tokens().effective_transparency)
        root = self.centralWidget()
        if isinstance(root, MaterialRoot):
            root.solid = QColor(solid_bg(mat.backdrop))
        self._repaint_window_material()
        self.frost.sync()

    def _repaint_window_material(self) -> None:
        """Re-align the material with the screen. Skipped while video covers the window."""
        root = self.centralWidget()
        if root is None or (self.media_stack.currentWidget() is self.video_surface and not self.playlist_panel.isVisible()):
            return
        root.update()
        self._sync_caption_color()

    def _sync_caption_color(self) -> None:
        if self._is_pip or self._is_fullscreen:
            return
        mat = window_material()
        c = mat.caption_color(self, solid_bg(mat.backdrop))
        rgb = (c.red(), c.green(), c.blue())
        if rgb != self._caption_rgb:
            self._caption_rgb = rgb
            set_caption_color(int(self.winId()), *rgb)

    def _refresh_system_appearance(self) -> None:
        """Follow a wallpaper or Windows 'Transparency effects' change made while RVL was in the background."""
        seen = os_prefers_transparency()
        if seen != self._seen_os_transparency:
            self._seen_os_transparency = seen
            self._apply_runtime_appearance(reapply_qss=True)
        if window_material().refresh_wallpaper():
            self._repaint_window_material()

    def _choose_window_backdrop(self, backdrop: str) -> None:
        self._set_window_backdrop(backdrop)
        self._explain_solid_panels()

    def _explain_solid_panels(self) -> None:
        """Say why the glass looks solid when Windows has transparency switched off, and offer both fixes."""
        ic = self.config.interface
        if ic.reduce_transparency or os_prefers_transparency():
            return
        box = QMessageBox(self)
        box.setWindowTitle("Glass is turned off in Windows")
        box.setText(
            "Windows 'Transparency effects' is off on this PC (battery saver can also turn it off), "
            "so RVL shows solid panels."
        )
        keep = box.addButton("Use Glass in RVL Anyway", QMessageBox.ButtonRole.AcceptRole)
        opn = box.addButton("Open Windows Settings", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Keep Solid", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is keep:
            self._set_force_transparency(True)
        elif clicked is opn:
            QDesktopServices.openUrl(QUrl("ms-settings:colors"))

    def _set_force_transparency(self, on: bool) -> None:
        self.config.interface.force_transparency = bool(on)
        self._apply_runtime_appearance(reapply_qss=True)
        self._seen_os_transparency = os_prefers_transparency()
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _restore_geometry(self) -> None:
        ic = self.config.interface
        size = QSize(max(760, ic.window_width), max(480, ic.window_height))
        saved = ic.remember_window and (ic.window_x, ic.window_y) != (-1, -1)  # -1,-1 = never saved
        screens = [s.availableGeometry() for s in QGuiApplication.screens()]
        rect = visible_window_rect(QPoint(ic.window_x, ic.window_y) if saved else None, size, screens)
        if rect is None:
            self.resize(size)
        else:
            self.setGeometry(rect)
        if ic.start_maximized or (ic.remember_window and ic.window_maximized):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _build_ui(self, initial_pm) -> None:
        central = MaterialRoot()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self._main_layout = main_layout
        self._menubar_clearance_px: int = 0

        self.hdr_banner = QLabel()
        self.hdr_banner.setObjectName("BannerWarn")
        self.hdr_banner.setVisible(False)
        self.hdr_banner.setWordWrap(True)
        self.hdr_banner.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        main_layout.addWidget(self.hdr_banner)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(2)

        self.media_stack = QStackedWidget()
        self.idle_logo_view = IdleLogoView()
        self.video_surface = VideoSurface()
        self.video_surface.set_subtitle_hit_test(self._is_point_on_subtitle_caption)
        self.audio_view = AudioOnlyView()
        self.library_view = LibraryView(self.db, self.store, self.config)
        self.media_stack.addWidget(self.idle_logo_view)
        self.media_stack.addWidget(self.video_surface)
        self.media_stack.addWidget(self.audio_view)
        self.media_stack.addWidget(self.library_view)
        self.media_stack.setCurrentWidget(self.idle_logo_view)

        self.playlist_panel = PlaylistPanel(initial_pm)
        self.playlist_panel.setMinimumWidth(250)
        self.playlist_panel.setVisible(self.config.interface.playlist_visible)

        self.splitter.addWidget(self.media_stack)
        self.splitter.addWidget(self.playlist_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([860, max(260, self.config.interface.playlist_width)])
        main_layout.addWidget(self.splitter, 1)

        # Owned translucent Acrylic top menu bar floating over live video / idle backdrop
        self.menuBar().setVisible(False)
        self._menubar_host = GlassMenuBarHost(self)
        self._menu_bar = self._menubar_host.menu_bar
        self._menubar_host.hide()

        # Unified translucent floating control bar (windowed + fullscreen) & floating overlays
        self.control_bar = FloatingControlBar(self, fullscreen_mode=False)
        self.control_bar.prewarm()
        self.fs_controller = FullscreenController(self)
        self.fs_controller.prewarm()
        self.stats_overlay = StatsOverlayWidget(self)
        self.stats_overlay.close_requested.connect(lambda: self.mpv.toggle_stats())
        self.stats_overlay.codec_requested.connect(self.detect_bluetooth_codec)
        self._codec_probe: CodecProbeWorker | None = None
        self.status_popup = StatusBadgeDetailPopup(self)
        self._status_popup_tick = 0
        self._status_popup_timer = QTimer(self)
        self._status_popup_timer.setInterval(350)
        self._status_popup_timer.timeout.connect(self._on_status_popup_live_tick)
        self.pip_controls = PipMiniControls(self)
        self.music_mini_card = MusicMiniCard(self)
        self.music_mini_card.hide()

        # Part B: iOS Liquid Glass full-bleed floating overlays (hidden in Windows style)
        self.ios_scrim = IosScrimOverlay(self)
        self.ios_top_bar = IosTopBar(self)
        self.ios_dock = IosBottomDock(self)
        self.ios_menu_capsule = IosMenuCapsule(self)
        self.ios_toast = IosToastOverlay(self)
        self.ios_hud = IosHudRipple(self)
        self._active_ios_popup: IosGlassMenuPopup | None = None
        self._active_ios_popup_tag: str = ""
        self._last_ios_popup_closed: tuple[str, float] = ("", 0.0)
        self._ios_menu_alt_pinned = False
        self._home_active = False  # the home screen is in front while a song plays on
        self._alt_chord_used = False
        self._ios_hide_timer = QTimer(self)
        self._ios_hide_timer.setSingleShot(True)
        self._ios_hide_timer.setInterval(2500)
        self._ios_hide_timer.timeout.connect(self._hide_ios_overlays)
        self._ios_video_tokens: VideoStyleTokens = self._current_video_tokens()
        for ov in (self.ios_scrim, self.ios_top_bar, self.ios_dock, self.ios_menu_capsule, self.ios_toast, self.ios_hud):
            ov.hide()
        self.audio_view.set_cover_style_mode(self.config.interface.music_cover_style)
        self.audio_view.set_right_tab_mode(self.config.interface.music_right_tab)
        self.audio_view.set_sidebar_collapsed(self.config.interface.music_sidebar_collapsed)
        self.audio_view.set_lyrics_sync_offset(self.config.interface.lyrics_sync_offset_sec)
        self.audio_view.apply_appearance(
            preset_id=getattr(self.config.interface, "appearance_preset", "auto"),
            reduce_transparency=bool(getattr(self.config.interface, "reduce_transparency", False)),
            reduce_motion=bool(getattr(self.config.interface, "reduce_motion", False)),
        )

        # Compatibility attributes for existing callers/tests
        self.seek_slider = self.control_bar.seek_slider
        self.status_badge = self.control_bar.status_badge
        self.btn_play = self.control_bar.btn_play
        self.btn_prev = self.control_bar.btn_prev
        self.btn_next = self.control_bar.btn_next
        self.btn_effects = self.control_bar.btn_effects
        self.btn_mute = self.control_bar.btn_mute
        self.vol_slider = self.control_bar.vol_slider
        self.lbl_vol = self.control_bar.vol_lbl
        self.lbl_elapsed = self.control_bar.lbl_elapsed
        self.lbl_remaining = self.control_bar.lbl_remaining
        self.btn_fullscreen = self.control_bar.btn_fullscreen

        # Signals
        self.splitter.splitterMoved.connect(lambda *_: self._reposition_floating_overlays())
        self.idle_logo_view.double_clicked.connect(self.toggle_fullscreen)
        self.idle_logo_view.files_dropped.connect(lambda paths: self.open_external_targets(paths, replace=True))
        self.idle_logo_view.context_menu_requested.connect(self._show_context_menu)
        self.idle_logo_view.mouse_moved.connect(self._on_fullscreen_mouse_move)
        self.idle_logo_view.mouse_left.connect(self._on_fullscreen_mouse_leave)
        self.audio_view.mouse_moved.connect(self._on_fullscreen_mouse_move)
        self.audio_view.mouse_left.connect(self._on_fullscreen_mouse_leave)
        self.audio_view.play_pause_requested.connect(self.toggle_play_pause)
        self.audio_view.prev_requested.connect(self.play_previous)
        self.audio_view.next_requested.connect(self.play_next)
        self.audio_view.chapter_requested.connect(self.winder.chapter)
        self.audio_view.wind_started.connect(self.winder.start)
        self.audio_view.wind_ended.connect(self.winder.stop)
        self.audio_view.seek_requested.connect(lambda s: self.mpv.seek_absolute(s))
        self.audio_view.volume_changed.connect(self._on_volume_slider)
        self.audio_view.mute_toggled.connect(self.toggle_mute)
        self.audio_view.shuffle_toggled.connect(self._set_shuffle_state)
        self.audio_view.repeat_cycled.connect(self.cycle_repeat_mode)
        self.audio_view.favorite_toggled.connect(self._toggle_current_favorite)
        self.audio_view.queue_item_activated.connect(self.play_index)
        self.audio_view.queue_move_requested.connect(self._on_playlist_reordered)
        self.audio_view.queue_remove_requested.connect(self._on_playlist_remove)
        self.audio_view.browse_folders_requested.connect(self.open_multi_folder_picker)
        self.audio_view.home_requested.connect(self.go_home)
        self.audio_view.open_menu_requested.connect(self._show_music_open_menu)
        self.audio_view.more_menu_requested.connect(self._show_music_more_menu)
        self.audio_view.fullscreen_requested.connect(self.toggle_fullscreen)
        self.audio_view.minimize_requested.connect(self._minimize_window)
        self.audio_view.close_requested.connect(self.close)
        self.audio_view.present_menu = self._present_music_menu
        self.audio_view.browse_page.present_menu = self._present_music_menu
        self.idle_logo_view.open_file_requested.connect(self.open_file)
        self.idle_logo_view.open_folder_requested.connect(self._open_folder_now)
        self.idle_logo_view.now_playing_requested.connect(self.show_music)
        browse = self.audio_view.browse_page
        browse.provider = self._music_library_rows
        browse.play_tracks_requested.connect(self._play_music_tracks)
        browse.shuffle_tracks_requested.connect(self._shuffle_music_tracks)
        browse.play_next_requested.connect(self._enqueue_paths_next)
        browse.enqueue_requested.connect(lambda paths: self.open_external_targets(paths, replace=False))
        browse.favorite_requested.connect(self._set_track_favorite)
        self.audio_view.open_effects_requested.connect(lambda: self.open_effects_dialog(1))
        self.audio_view.switch_eq_preset_requested.connect(self._apply_quick_eq_preset)
        self.audio_view.toggle_mini_card_requested.connect(self.toggle_music_mini_card)
        self.audio_view.open_command_palette_requested.connect(self.open_command_palette)
        self.audio_view.content_mode_override_requested.connect(self._on_music_surface_override)
        self.audio_view.lyrics_offset_changed.connect(self._on_lyrics_offset_changed)
        self.audio_view.cover_style_changed.connect(self._on_cover_style_changed)
        self.audio_view.right_tab_changed.connect(self._on_music_right_tab_changed)
        self.audio_view.sidebar_toggled.connect(self._on_music_sidebar_toggled)
        self.audio_view.output_device_requested.connect(self._show_music_device_menu)
        self.audio_view.sound_details_requested.connect(self.open_audiophile_page)
        self.audio_view.sleep_timer_requested.connect(self._show_sleep_menu)
        self.audio_view.appearance_palette_changed.connect(self._on_audio_palette_changed)

        self.music_mini_card.play_pause_requested.connect(self.toggle_play_pause)
        self.music_mini_card.prev_requested.connect(self.play_previous)
        self.music_mini_card.next_requested.connect(self.play_next)
        self.music_mini_card.expand_requested.connect(self._expand_from_music_mini_card)
        self.music_mini_card.closed.connect(self._sync_music_mini_action)
        self.video_surface.clicked.connect(self._on_video_surface_clicked)
        self.video_surface.double_clicked.connect(self.toggle_fullscreen)
        self.video_surface.wheel_scrolled.connect(self._on_wheel_volume)
        self.video_surface.ctrl_wheel_scrolled.connect(self._on_ctrl_wheel_sub_size)
        self.video_surface.sub_drag_delta.connect(self._on_subtitle_drag_delta)
        self.video_surface.sub_drag_ended.connect(self._on_subtitle_drag_ended)
        self.video_surface.mouse_moved.connect(self._on_fullscreen_mouse_move)
        self.video_surface.mouse_left.connect(self._on_fullscreen_mouse_leave)
        self.video_surface.resize_settled.connect(self._on_video_surface_resize_settled)
        self.video_fit = VideoFit(self.video_surface, lambda: self.mpv.drawn_size, self)
        self.video_surface.files_dropped.connect(lambda paths: self.open_external_targets(paths, replace=True))
        self.video_surface.context_menu_requested.connect(self._show_context_menu)

        self.control_bar.play_pause_clicked.connect(self.toggle_play_pause)
        self.control_bar.prev_clicked.connect(self.play_previous)
        self.control_bar.next_clicked.connect(self.play_next)
        self.control_bar.seek_requested.connect(lambda s: self.mpv.seek_absolute(s))
        self.control_bar.volume_changed.connect(self._on_volume_slider)
        self.control_bar.mute_clicked.connect(self.toggle_mute)
        self.control_bar.effects_clicked.connect(self.toggle_quick_effects)
        self.control_bar.fullscreen_clicked.connect(self.toggle_fullscreen)
        self.control_bar.status_badge_clicked.connect(lambda: self._toggle_status_popup(self.control_bar))

        self.fs_controller.play_pause_clicked.connect(self.toggle_play_pause)
        self.fs_controller.prev_clicked.connect(self.play_previous)
        self.fs_controller.next_clicked.connect(self.play_next)
        self.fs_controller.seek_requested.connect(lambda s: self.mpv.seek_absolute(s))
        self.fs_controller.volume_changed.connect(self._on_volume_slider)
        self.fs_controller.mute_clicked.connect(self.toggle_mute)
        self.fs_controller.effects_clicked.connect(self.toggle_quick_effects)
        self.fs_controller.exit_fullscreen_clicked.connect(self.exit_fullscreen)
        self.fs_controller.status_badge_clicked.connect(lambda: self._toggle_status_popup(self.fs_controller))
        self.fs_controller.user_interacted.connect(self._on_fullscreen_mouse_move)
        self.fs_controller.mouse_left.connect(self._on_fullscreen_mouse_leave)
        self.fs_controller.interaction_finished.connect(self._on_fullscreen_mouse_move)

        # Part B: iOS Liquid Glass overlay signal bindings (share exact same backend actions)
        self.ios_top_bar.output_device_clicked.connect(self._show_ios_output_device_popup)
        self.ios_top_bar.effects_clicked.connect(self.toggle_quick_effects)
        self.ios_top_bar.user_interacted.connect(self._on_ios_user_activity)

        self.ios_dock.play_pause_clicked.connect(self.toggle_play_pause)
        self.ios_dock.prev_clicked.connect(self.play_previous)
        self.ios_dock.next_clicked.connect(self.play_next)
        for bar in (self.control_bar, self.fs_controller, self.ios_dock):
            bar.chapter_clicked.connect(self.winder.chapter)
            bar.wind_started.connect(self.winder.start)
            bar.wind_ended.connect(self.winder.stop)
        self.ios_dock.seek_requested.connect(lambda s: self.mpv.seek_absolute(s))
        self.ios_dock.volume_changed.connect(self._on_volume_slider)
        self.ios_dock.mute_clicked.connect(self.toggle_mute)
        self.ios_dock.speed_clicked.connect(self._show_ios_speed_popup)
        self.ios_dock.subtitles_clicked.connect(lambda: self.mpv.cycle_track("sub", secondary=False))
        self.ios_dock.effects_clicked.connect(self.toggle_quick_effects)
        self.ios_dock.status_badge_clicked.connect(lambda: self._toggle_ios_status_popup())
        self.ios_dock.pip_clicked.connect(self.toggle_pip)
        self.ios_dock.fullscreen_clicked.connect(self.toggle_fullscreen)
        self.ios_dock.user_interacted.connect(self._on_ios_user_activity)

        self.ios_menu_capsule.category_clicked.connect(lambda name, btn: self._open_ios_menu_by_name(name, anchor=btn))
        self.ios_menu_capsule.user_interacted.connect(self._on_ios_user_activity)
        self.ios_toast.action_clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:display")))

        self.pip_controls.play_pause_clicked.connect(self.toggle_play_pause)
        self.pip_controls.prev_clicked.connect(self.play_previous)
        self.pip_controls.next_clicked.connect(self.play_next)
        self.pip_controls.mute_clicked.connect(self.toggle_mute)
        self.pip_controls.opacity_changed.connect(self._set_pip_opacity)
        self.pip_controls.snap_corner_clicked.connect(self._snap_pip_corner)
        self.pip_controls.restore_clicked.connect(self.exit_pip)

        self.playlist_panel.item_activated.connect(self.play_index)
        self.playlist_panel.add_files_requested.connect(self.open_multiple_files)
        self.playlist_panel.add_folder_requested.connect(self.open_folder)
        self.playlist_panel.browse_folders_requested.connect(self.open_multi_folder_picker)
        self.playlist_panel.load_m3u_requested.connect(self.load_m3u_dialog)
        self.playlist_panel.save_m3u_requested.connect(self.save_m3u_dialog)
        self.playlist_panel.files_dropped.connect(lambda paths: self.open_external_targets(paths, replace=False))
        self.playlist_panel.order_changed.connect(self._on_playlist_reordered)
        self.playlist_panel.multi_order_changed.connect(self._on_playlist_multi_reordered)
        self.playlist_panel.play_next_requested.connect(self._on_playlist_move_to_next)
        self.playlist_panel.remove_requested.connect(self._on_playlist_remove)
        self.playlist_panel.clear_requested.connect(self._on_playlist_clear)
        self.playlist_panel.playlists_changed.connect(self._persist_playlists_to_db)

        self.library_view.play_requested.connect(self._play_from_library)
        self.library_view.add_to_playlist_requested.connect(lambda p: self.open_external_targets([p], replace=False))
        self.library_view.now_playing_requested.connect(self._back_to_now_playing)
        self.audio_view.browse_page.add_folder_requested.connect(self.library_view._add_watched_folder)
        self.library_view.scan_updated.connect(self.audio_view.browse_page.show_scan)
        self.library_view.play_batch_requested.connect(lambda paths: self.open_external_targets(paths, replace=True))
        self.library_view.play_next_batch_requested.connect(self._enqueue_paths_next)
        self.library_view.enqueue_batch_requested.connect(lambda paths: self.open_external_targets(paths, replace=False))
        self.library_view.browse_folders_requested.connect(self.open_multi_folder_picker)
        self.library_view.reset_file_settings_requested.connect(self._reset_per_file_settings)

    def _build_menus(self) -> None:
        mb = self._menu_bar

        # Media
        m_media = mb.addMenu("&Media")
        m_media.addAction("Open File...", self.open_file)
        m_media.addAction("Open Multiple Files...", self.open_multiple_files)
        m_media.addAction("Open Folder...", self.open_folder)
        m_media.addAction("Browse Multiple Folders & Tracks...", self.open_multi_folder_picker)
        m_media.addAction("Open Disc (DVD / Blu-ray)...", self.open_disc_dialog)
        m_media.addAction("Open Capture Device / Screen Record...", lambda: self.open_tools_dialog(4))
        self.recent_menu = m_media.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        m_media.addSeparator()
        m_media.addAction("Open New Window (Ctrl+N)", self.open_new_window)
        m_media.addAction("Save Playlist to File (M3U8)...", self.save_m3u_dialog)
        m_media.addSeparator()
        m_media.addAction("Quit", self.close)

        # Playback
        m_play = mb.addMenu("&Playback")
        m_play.addAction("Play / Pause", self.toggle_play_pause)
        m_play.addAction("Stop", self.stop_playback)
        m_play.addAction("Previous", self.play_previous)
        m_play.addAction("Next", self.play_next)
        m_play.addSeparator()
        m_play.addAction("Frame Step Forward (W)", lambda: self.mpv.frame_step())
        m_play.addAction("Frame Step Backward (E)", lambda: self.mpv.frame_back_step())
        self.speed_menu = m_play.addMenu("Speed")
        self.speed_menu.aboutToShow.connect(self._populate_speed_menu)
        m_play.addSeparator()
        self.title_menu = m_play.addMenu("Title (Disc / Edition)")
        self.title_menu.aboutToShow.connect(self._populate_title_menu)
        self.chapter_menu = m_play.addMenu("Chapter")
        self.chapter_menu.aboutToShow.connect(self._populate_chapter_menu)
        m_play.addSeparator()
        m_play.addAction("Toggle A-B Loop", lambda: self.mpv.toggle_ab_loop())
        m_play.addAction("Set Trim Mark In (I)", self.set_trim_mark_in)
        m_play.addAction("Set Trim Mark Out (O)", self.set_trim_mark_out)
        m_play.addAction("Clear Trim Marks", self.clear_trim_marks)
        m_play.addAction("Jump to Time...", self.open_goto_dialog)

        # Audio
        m_audio = mb.addMenu("&Audio")
        self.audio_track_menu = m_audio.addMenu("Audio Track")
        self.audio_track_menu.aboutToShow.connect(lambda: self._populate_track_menu(self.audio_track_menu, "audio"))
        self.audio_device_menu = m_audio.addMenu("Audio Device")
        self.audio_device_menu.aboutToShow.connect(self._populate_audio_device_menu)
        m_out_mode = m_audio.addMenu("Virtual Surround & Output Mode")
        self._out_mode_actions: dict[str, QAction] = {}
        for om_id, om_lbl in (
            ("hrtf_51", "Virtual 5.1/7.1 Cinema (Binaural HRTF)"),
            ("normalized_stereo", "Pure Stereo (Normalized Downmix)"),
            ("passthrough", "Direct / Multichannel Passthrough"),
        ):
            act = m_out_mode.addAction(om_lbl, lambda checked=False, m=om_id: self._set_audio_output_mode(m))
            act.setCheckable(True)
            act.setChecked(self.config.audio.audio_output_mode == om_id)
            self._out_mode_actions[om_id] = act
        m_out_prof = m_audio.addMenu("Output Device Profile")
        self._out_profile_actions: dict[str, QAction] = {}
        for pk, plbl in (
            ("headphones", "Headphones (Bluetooth / 3.5mm AUX)"),
            ("speakers", "External / Laptop Speakers"),
        ):
            act = m_out_prof.addAction(plbl, lambda checked=False, k=pk: self._set_output_profile(k))
            act.setCheckable(True)
            act.setChecked(self.config.audio.active_output_profile == pk)
            self._out_profile_actions[pk] = act
        m_out_prof.addSeparator()
        self.act_force_headphones = m_out_prof.addAction(
            "Force Headphones Mode (3.5mm AUX / BT Override)", self._toggle_force_headphones_override
        )
        self.act_force_headphones.setCheckable(True)
        self.act_force_headphones.setChecked(self.config.audio.force_headphones_override)
        self.act_auto_out_profile = m_out_prof.addAction(
            "Auto-Switch on Headphone / BT Connect", self._toggle_auto_output_profile
        )
        self.act_auto_out_profile.setCheckable(True)
        self.act_auto_out_profile.setChecked(self.config.audio.auto_switch_output_profile)
        m_stereo = m_audio.addMenu("Stereo Mode")
        self._stereo_mode_actions: dict[str, QAction] = {}
        for mode_id, label in (
            ("auto", "Original / Auto"),
            ("stereo", "Stereo"),
            ("mono", "Mono"),
            ("left", "Left Channel Only"),
            ("right", "Right Channel Only"),
            ("reverse", "Reverse Stereo"),
        ):
            act = m_stereo.addAction(label, lambda checked=False, m=mode_id: self._set_stereo_mode(m))
            act.setCheckable(True)
            act.setChecked(self.config.audio.stereo_mode == mode_id)
            self._stereo_mode_actions[mode_id] = act
        m_vis = m_audio.addMenu("Audio Visualization")
        for vid, vlbl in (
            ("none", "None (Cover Art)"),
            ("spectrum", "Spectrum Analyzer"),
            ("waveform", "Waveform"),
            ("vectorscope", "Vectorscope"),
            ("cqt", "Musical CQT"),
        ):
            m_vis.addAction(vlbl, lambda checked=False, v=vid: self._set_visualization(v))
        m_audio.addSeparator()
        self.act_audiophile = m_audio.addAction("Audiophile Mode", self._toggle_audiophile_mode)
        self.act_audiophile.setCheckable(True)
        m_audio.addAction("Sound Path, Parametric EQ && DAC...", self.open_audiophile_page)
        self.act_bit_perfect = m_audio.addAction("Bit-Perfect Mode (WASAPI Exclusive)", self._toggle_bit_perfect_audio)
        self.act_bit_perfect.setCheckable(True)
        self.act_hdmi_passthrough = m_audio.addAction("HDMI Bitstream Passthrough (AC3/DTS/TrueHD)", self._toggle_hdmi_passthrough)
        self.act_hdmi_passthrough.setCheckable(True)
        m_audio.addSeparator()
        m_audio.addAction("Delay -10 ms (J)", lambda: self._adjust_audio_delay(-0.01))
        m_audio.addAction("Delay +10 ms (K)", lambda: self._adjust_audio_delay(0.01))
        self.act_bt_sync = m_audio.addAction("Bluetooth A/V Delay Offset (-220 ms)", self._sync_bluetooth_av_delay)
        self.act_bt_sync.setCheckable(True)
        m_audio.addAction("Detect Bluetooth Codec...", self.detect_bluetooth_codec)
        m_audio.addAction("Increase Volume", lambda: self._adjust_volume(self.config.interface.volume_step))
        m_audio.addAction("Decrease Volume", lambda: self._adjust_volume(-self.config.interface.volume_step))
        m_audio.addAction("Mute", self.toggle_mute)

        # Video
        m_video = mb.addMenu("&Video")
        self.video_track_menu = m_video.addMenu("Video Track")
        self.video_track_menu.aboutToShow.connect(lambda: self._populate_track_menu(self.video_track_menu, "video"))
        self.look_menu = m_video.addMenu("Video Profile")
        self.look_menu.aboutToShow.connect(lambda: self._populate_look_menu(self.look_menu))
        self.profile_menu = m_video.addMenu("Quality Profile")
        self.profile_menu.aboutToShow.connect(self._populate_profile_menu)
        m_video.addSeparator()
        m_video.addAction("Fullscreen", self.toggle_fullscreen)
        m_video.addAction("Picture-in-Picture", self.toggle_pip)
        self.act_ontop = m_video.addAction("Always on Top", self._toggle_always_on_top)
        self.act_ontop.setCheckable(True)
        self.act_unscaled = m_video.addAction("1:1 Original Pixel Size", self._toggle_unscaled)
        self.act_unscaled.setCheckable(True)
        m_aspect = m_video.addMenu("Aspect Ratio")
        for val, lbl in (("auto", "Auto"), ("16:9", "16:9"), ("16:10", "16:10"), ("4:3", "4:3"), ("21:9", "21:9"), ("1:1", "1:1")):
            m_aspect.addAction(lbl, lambda checked=False, v=val: self._set_aspect(v))
        m_aspect.addSeparator()
        m_aspect.addAction("Custom Aspect Ratio...", self._prompt_custom_aspect)
        self.crop_menu = m_video.addMenu("Crop")
        self.crop_menu.aboutToShow.connect(self._populate_crop_menu)
        self._populate_crop_menu()
        m_rot = m_video.addMenu("Transform (Rotate / Flip)")
        for deg in (0, 90, 180, 270):
            m_rot.addAction(f"Rotate {deg}°", lambda checked=False, d=deg: self._set_rotate(d))
        m_rot.addSeparator()
        self.act_hflip = m_rot.addAction("Flip Horizontally", self._toggle_hflip)
        self.act_hflip.setCheckable(True)
        self.act_vflip = m_rot.addAction("Flip Vertically", self._toggle_vflip)
        self.act_vflip.setCheckable(True)
        m_deint = m_video.addMenu("Deinterlace")
        for val, lbl in (("auto", "Auto"), ("yes", "On"), ("no", "Off")):
            m_deint.addAction(lbl, lambda checked=False, v=val: self._set_deinterlace(v))
        m_video.addSeparator()
        m_video.addAction("Take Snapshot", lambda: self.mpv.take_snapshot())
        m_video.addAction("Switch SDR / HDR Look (Shift+H)", self._cycle_hdr_mode)
        m_video.addAction("Reset This File's Settings", self._reset_current_file_settings)

        # Subtitle
        m_sub = mb.addMenu("&Subtitle")
        m_sub.addAction("Cycle Subtitle Track (S)", lambda: self.mpv.cycle_track("sub", secondary=False))
        self.sub_track_menu = m_sub.addMenu("Primary Subtitle Track")
        self.sub_track_menu.aboutToShow.connect(lambda: self._populate_track_menu(self.sub_track_menu, "sub"))
        self.sub2_track_menu = m_sub.addMenu("Secondary Subtitle Track (Dual)")
        self.sub2_track_menu.aboutToShow.connect(lambda: self._populate_track_menu(self.sub2_track_menu, "sub", secondary=True))
        m_sub.addAction("Add Subtitle File...", lambda: self.add_subtitle_dialog(False))
        m_sub.addAction("Add Secondary Subtitle File (Dual)...", lambda: self.add_subtitle_dialog(True))
        m_sub.addSeparator()
        m_sub.addAction("Subtitle Size +2 (Ctrl+Wheel Up)", lambda: self._adjust_sub_font_size(2.0))
        m_sub.addAction("Subtitle Size -2 (Ctrl+Wheel Down)", lambda: self._adjust_sub_font_size(-2.0))
        m_sub.addAction("Reset Subtitle Position", lambda: self._set_sub_pos(100.0))
        m_sub.addAction("Subtitle Styling && Live Preview...", lambda: self.open_effects_dialog(3))
        m_sub.addAction("AI Subtitles && Offline Translation...", lambda: self.open_ai_subtitle_dialog(0))
        m_sub.addAction("Auto-Sync Subtitle to Audio...", lambda: self.open_ai_subtitle_dialog(1))
        m_sub.addAction("Find / Download Subtitles Online...", lambda: self.open_ai_subtitle_dialog(2))
        m_sub.addSeparator()
        m_sub.addAction("Delay -10 ms (G)", lambda: self._adjust_sub_delay(-0.01))
        m_sub.addAction("Delay +10 ms (H)", lambda: self._adjust_sub_delay(0.01))
        m_sub.addAction("Reset Delay", lambda: self._set_sub_delay(0.0))
        m_sub.addSeparator()
        self.act_sub_vis = m_sub.addAction("Show Subtitles", self._toggle_sub_visibility)
        self.act_sub_vis.setCheckable(True)
        self.act_sub_vis.setChecked(self.config.subtitles.visibility)

        # Tools
        m_tools = mb.addMenu("&Tools")
        m_tools.addAction("Quick Effects", self.toggle_quick_effects)
        m_tools.addAction("Effects && Filters (All Controls)...", lambda: self.open_effects_dialog(0))
        m_tools.addAction("Track Synchronization...", lambda: self.open_effects_dialog(2))
        m_tools.addAction("Trim / Cut Current Media...", lambda: self.open_tools_dialog(0))
        m_tools.addAction("Convert / Transcode Queue...", lambda: self.open_tools_dialog(1))
        m_tools.addAction("Extract Audio Track...", lambda: self.open_tools_dialog(2))
        m_tools.addAction("Frame Comparison && PSNR/SSIM...", lambda: self.open_tools_dialog(3))
        m_tools.addAction("Screen Recording && Capture...", lambda: self.open_tools_dialog(4))
        m_tools.addSeparator()
        m_tools.addAction("Media Information...", self.open_media_info_dialog)
        self.act_stats = m_tools.addAction("Stats for Nerds (Ctrl+Shift+I)", lambda: self.mpv.toggle_stats())
        self.act_stats.setCheckable(True)
        self.act_stats.setChecked(False)
        m_tools.addAction("Command Palette... (Ctrl+K)", self.open_command_palette)
        m_tools.addAction("Music Sleep Timer...", self.open_sleep_timer_dialog)
        m_tools.addSeparator()
        m_tools.addAction("Preferences...", self.open_preferences_dialog)

        # View
        m_view = mb.addMenu("&View")
        self.act_library = m_view.addAction("Media Library", self.toggle_library_view)
        self.act_library.setCheckable(True)
        self.act_playlist = m_view.addAction("Show Playlist", self.toggle_playlist)
        self.act_playlist.setCheckable(True)
        self.act_music_mini = m_view.addAction("Music Mini Card (Ctrl+Shift+M)", self.toggle_music_mini_card)
        self.act_music_mini.setCheckable(True)
        self.act_touch_mode = m_view.addAction("Touch Mode", self.toggle_touch_mode)
        self.act_touch_mode.setCheckable(True)
        self.act_private_mode = m_view.addAction("Private Mode", self.toggle_private_mode)
        self.act_private_mode.setCheckable(True)
        self.act_minimal = m_view.addAction("Minimal Interface", self.toggle_minimal_interface)
        self.act_minimal.setCheckable(True)
        self.act_theatre_mode = m_view.addAction("Theatre Mode (Cinema Immersion)", self.toggle_theatre_mode)
        self.act_theatre_mode.setCheckable(True)
        self.act_start_fullscreen = m_view.addAction("Start in Fullscreen")
        self.act_start_fullscreen.triggered.connect(self._toggle_start_fullscreen)
        self.act_start_fullscreen.setCheckable(True)
        self.act_start_fullscreen.setChecked(bool(getattr(self.config.interface, "start_fullscreen", True)))

        # Defaults: how RVL opens, plays and reacts, plus saved setups. The window holds the same choices and more.
        ic = self.config.interface
        self._choice_actions: list[tuple[QAction, Callable[[], bool]]] = []
        m_defaults = mb.addMenu("&Defaults")
        self._defaults_menu = m_defaults
        m_defaults.aboutToShow.connect(self._sync_choice_actions)
        m_defaults.addAction("All Defaults...", self.open_defaults_dialog)
        m_defaults.addSeparator()
        m_open = m_defaults.addMenu("When RVL Opens")
        self._add_choices(m_open, WINDOW_CHOICES, lambda: window_choice(ic), self._set_window_choice)
        m_open.addSeparator()
        self._add_choices(m_open, VIEW_CHOICES, lambda: ic.start_view, self._set_start_view)
        m_plays = m_defaults.addMenu("When a Video Starts")
        self._add_choices(m_plays, RESUME_CHOICES, lambda: ic.resume_playback, self._set_resume_choice)
        m_end = m_defaults.addMenu("When Something Ends")
        self._add_choices(m_end, END_CHOICES, lambda: end_choice(self.config), self._set_end_choice)
        m_skip = m_defaults.addMenu("Skip Length")
        self._add_choices(m_skip, [(n, f"{n} seconds") for n in SKIP_CHOICES], lambda: ic.skip_seconds, self._set_skip_seconds)
        m_step = m_defaults.addMenu("Volume Step")
        self._add_choices(m_step, [(n, f"{n}%") for n in VOLUME_CHOICES], lambda: ic.volume_step, self._set_volume_step)
        m_defaults.addSeparator()
        self._setups_menu = m_defaults.addMenu("My Setups")
        self._setups_menu.aboutToShow.connect(self._populate_setups_menu)
        self._populate_setups_menu()
        m_defaults.addSeparator()
        m_defaults.addAction("Make RVL the Default Player...", lambda: self.open_default_player_dialog(from_startup=False))
        m_defaults.addAction("Reset to Original...", lambda: self.open_defaults_dialog("Reset"))

        # Personalise: every style & appearance choice in one place, right beside Defaults
        m_pers = mb.addMenu("Pe&rsonalise")
        self._personalise_menu = m_pers
        m_style = m_pers.addMenu("App Style")
        style_grp = QActionGroup(self)
        self._app_style_actions: dict[str, QAction] = {}
        cur_style = getattr(self.config.interface, "app_style", "windows")
        for sid, slabel in APP_STYLE_LABELS:
            act = m_style.addAction(slabel, lambda checked=False, s=sid: self._set_app_style(s))
            act.setCheckable(True)
            act.setChecked(cur_style == sid)
            style_grp.addAction(act)
            self._app_style_actions[sid] = act

        m_palette = m_pers.addMenu("Color Palette")
        m_palette.setObjectName("PaletteMenu")
        self._add_choices(
            m_palette, [(p.id, p.name) for p in COLOR_PALETTES], lambda: color_palette().id, self._set_color_palette
        )
        for act, pal in zip(m_palette.actions(), COLOR_PALETTES):
            act.setIcon(palette_icon(pal))
            act.setProperty("icon_name", ICON_PREFIX + pal.id)

        m_app = m_pers.addMenu("Background Colors")
        app_grp = QActionGroup(self)
        self._appearance_actions: dict[str, QAction] = {}
        cur_ap = getattr(self.config.interface, "appearance_preset", "auto")
        for pid, plabel in APPEARANCE_PRESET_LABELS:
            act = m_app.addAction(plabel, lambda checked=False, p=pid: self._set_appearance_preset(p))
            act.setCheckable(True)
            act.setChecked(cur_ap == pid)
            app_grp.addAction(act)
            self._appearance_actions[pid] = act
        m_app.addSeparator()
        self.act_reduce_transp = m_app.addAction("Reduce Transparency", self._toggle_reduce_transparency)
        self.act_reduce_transp.setCheckable(True)
        self.act_reduce_transp.setChecked(bool(getattr(self.config.interface, "reduce_transparency", False)))
        self.act_reduce_motion = m_app.addAction("Reduce Motion", self._toggle_reduce_motion)
        self.act_reduce_motion.setCheckable(True)
        self.act_reduce_motion.setChecked(bool(getattr(self.config.interface, "reduce_motion", False)))

        m_backdrop = m_pers.addMenu("Window Backdrop")
        bd_grp = QActionGroup(self)
        self._backdrop_actions: dict[str, QAction] = {}
        for bid, blabel in (("mica", "Mica"), ("acrylic", "Acrylic"), ("frost", "Frosted Glass")):
            act = m_backdrop.addAction(blabel, lambda checked=False, b=bid: self._choose_window_backdrop(b))
            act.setCheckable(True)
            act.setChecked(self.config.interface.win11_backdrop == bid)
            bd_grp.addAction(act)
            self._backdrop_actions[bid] = act
        m_backdrop.addSeparator()
        self.act_force_glass = m_backdrop.addAction("Use Glass Even If Windows Transparency Is Off")
        self.act_force_glass.setCheckable(True)
        self.act_force_glass.setChecked(bool(getattr(self.config.interface, "force_transparency", False)))
        self.act_force_glass.triggered.connect(self._set_force_transparency)
        m_accent = m_pers.addMenu("Highlight Color")
        self._add_choices(m_accent, [(v, n) for n, v in ACCENT_PRESETS], lambda: ic.accent_color, self._set_accent_color)
        m_accent.addAction("Your Own Color...", self.pick_accent_color)
        m_glass = m_pers.addMenu("Glass")
        self._add_choices(m_glass, GLASS_CHOICES, lambda: ic.glass_solidity, self._set_glass_solidity)
        m_pers.aboutToShow.connect(self._sync_choice_actions)
        m_pers.addSeparator()
        self.act_pers_reduce_transp = m_pers.addAction("Reduce Transparency (Solid Panels)", self._toggle_reduce_transparency)
        self.act_pers_reduce_transp.setCheckable(True)
        self.act_pers_reduce_motion = m_pers.addAction("Reduce Motion", self._toggle_reduce_motion)
        self.act_pers_reduce_motion.setCheckable(True)
        m_pers.addSeparator()
        m_pers.addAction("More Look Settings...", lambda: self.open_defaults_dialog("Look"))

        # Help
        m_help = mb.addMenu("&Help")
        m_help.addAction("HDR & Formats Guide", self._show_hdr_guide)
        m_help.addAction("Check for Updates...", self.open_update_dialog)
        m_help.addAction("About RVL...", self.open_about_dialog)

        # Enable true per-pixel translucency + Acrylic blur on every QMenu & submenu before first show
        for menu in self._menubar_host.findChildren(QMenu):
            prepare_translucent_menu(menu)
        for menu in self.findChildren(QMenu):
            prepare_translucent_menu(menu)

    def _connect_mpv_signals(self) -> None:
        self.mpv.position_changed.connect(self._on_pos_changed)
        self.mpv.duration_changed.connect(self._on_dur_changed)
        self.mpv.paused_changed.connect(self._on_paused_changed)
        self.mpv.idle_changed.connect(self._on_idle_changed)
        self.mpv.eof_reached.connect(self._on_eof)
        self.mpv.tracks_changed.connect(self._on_tracks_changed)
        self.mpv.chapters_changed.connect(self._on_chapters_changed)
        self.mpv.metadata_changed.connect(self._on_metadata_changed)
        self.mpv.media_title_changed.connect(self._on_media_title_changed)
        self.mpv.video_params_changed.connect(self._on_video_params_changed)
        self.mpv.audio_params_changed.connect(self._on_audio_params_changed)
        self.mpv.audio_endpoint_changed.connect(self._on_audio_endpoint_changed)
        self.mpv.sub_visibility_changed.connect(self._on_sub_visibility_changed)
        self.mpv.hwdec_changed.connect(lambda _: self._refresh_telemetry_ui())
        self.mpv.stream_info_ready.connect(lambda _st: (self._refresh_telemetry_ui(), self._refresh_audio_view()))
        self.mpv.stats_toggled.connect(self._on_stats_toggled)
        self.mpv.stats_updated.connect(self._on_stats_updated)
        self.mpv.file_loaded.connect(self._on_file_loaded)
        self.mpv.error_occurred.connect(self._on_engine_error)
        self.mpv.renderer_fallback_notice.connect(self._on_renderer_notice)
        self.mpv.input_action_triggered.connect(self._dispatch_action_id)
        self.mpv.mouse_moved_over_video.connect(self._on_mpv_mouse_pos)

    def _action_dispatch_table(self) -> dict[str, Callable[[], Any]]:
        return {
            "play_pause": self.toggle_play_pause,
            "stop": self.stop_playback,
            "next_track": self.play_next,
            "prev_track": self.play_previous,
            "frame_step": lambda: self.mpv.frame_step(),
            "frame_step_back": lambda: self.mpv.frame_back_step(),
            "speed_slower": lambda: self._set_speed(float(self.mpv.get_prop("speed", 1.0)) - 0.1),
            "speed_faster": lambda: self._set_speed(float(self.mpv.get_prop("speed", 1.0)) + 0.1),
            "speed_normal": self._reset_speed,
            "goto_time": self.open_goto_dialog,
            "ab_loop": lambda: self.mpv.toggle_ab_loop(),
            "cycle_loop": self.cycle_repeat_mode,
            "toggle_shuffle": self.toggle_shuffle,
            "seek_back_tiny": lambda: self.mpv.seek_relative(-3),
            "seek_fwd_tiny": lambda: self.mpv.seek_relative(3),
            "seek_back_short": lambda: self._skip(-1),
            "seek_fwd_short": lambda: self._skip(1),
            "seek_back_medium": lambda: self.mpv.seek_relative(-30),
            "seek_fwd_medium": lambda: self.mpv.seek_relative(30),
            "seek_back_long": lambda: self.mpv.seek_relative(-60),
            "seek_fwd_long": lambda: self.mpv.seek_relative(60),
            "volume_up": lambda: self._adjust_volume(self.config.interface.volume_step),
            "volume_down": lambda: self._adjust_volume(-self.config.interface.volume_step),
            "mute": self.toggle_mute,
            "cycle_audio": lambda: self.mpv.cycle_track("audio"),
            "audio_delay_minus": lambda: self._adjust_audio_delay(-0.01),
            "audio_delay_plus": lambda: self._adjust_audio_delay(0.01),
            "fullscreen": self.toggle_fullscreen,
            "exit_fullscreen": self._on_escape,
            "pip_toggle": self.toggle_pip,
            "cycle_aspect": self._cycle_aspect,
            "cycle_crop": self._cycle_crop,
            "cycle_zoom": self._toggle_unscaled,
            "cycle_deinterlace": self._cycle_deinterlace,
            "snapshot": lambda: self.mpv.take_snapshot(),
            "always_on_top": self._toggle_always_on_top,
            "cycle_hdr_mode": self._cycle_hdr_mode,
            "toggle_stats": lambda: self.mpv.toggle_stats(),
            "cycle_subtitle": lambda: self.mpv.cycle_track("sub", secondary=False),
            "cycle_secondary_sub": lambda: self.mpv.cycle_track("sub", secondary=True),
            "sub_size_up": lambda: self._adjust_sub_font_size(2.0),
            "sub_size_down": lambda: self._adjust_sub_font_size(-2.0),
            "sub_delay_minus": lambda: self._adjust_sub_delay(-0.01),
            "sub_delay_plus": lambda: self._adjust_sub_delay(0.01),
            "mark_in": self.set_trim_mark_in,
            "mark_out": self.set_trim_mark_out,
            "frame_compare": lambda: self.open_tools_dialog(3),
            "ai_subtitles": self.open_ai_subtitle_dialog,
            "effects_filters": lambda: self.open_effects_dialog(0),
            "media_info": self.open_media_info_dialog,
            "track_sync": lambda: self.open_effects_dialog(2),
            "preferences": self.open_preferences_dialog,
            "open_file": self.open_file,
            "open_multiple": self.open_multiple_files,
            "open_folder": self.open_folder,
            "open_disc": self.open_disc_dialog,
            "new_window": self.open_new_window,
            "toggle_playlist": self.toggle_playlist,
            "toggle_library": self.toggle_library_view,
            "toggle_touch_mode": self.toggle_touch_mode,
            "toggle_music_mini": self.toggle_music_mini_card,
            "command_palette": self.open_command_palette,
            "context_menu": lambda: self._show_context_menu(QCursor.pos()),
            "quit": self.close,
        }

    def _dispatch_action_id(self, action_id: str) -> None:
        fn = self._action_dispatch_table().get(action_id)
        if fn:
            fn()

    def _on_video_surface_clicked(self) -> None:
        action_id = self.config.mouse_bindings.get("MBTN_LEFT", "none")
        if action_id and action_id != "none":
            self._dispatch_action_id(action_id)

    def _bind_guarded_shortcut(self, action_id: str, fn: Callable[[], Any], key_str: str) -> QShortcut:
        sc = QShortcut(QKeySequence(key_str), self)
        sc.setContext(Qt.ShortcutContext.ApplicationShortcut)
        seq_str = QKeySequence(key_str).toString(QKeySequence.SequenceFormat.PortableText)
        has_modifier = any(mod in seq_str for mod in ("Ctrl+", "Alt+", "Meta+"))

        def _invoke() -> None:
            if not has_modifier:
                fw = QApplication.focusWidget()
                if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QKeySequenceEdit, QAbstractSpinBox)):
                    return
            fn()

        sc.activated.connect(_invoke)
        return sc

    def _rebuild_shortcuts(self) -> None:
        for sc in self._shortcuts:
            sc.setParent(None)
            sc.deleteLater()
        self._shortcuts.clear()

        dispatch = self._action_dispatch_table()
        seen_keys: set[str] = set()
        priority = ("toggle_stats", "toggle_music_mini", "command_palette")
        ordered_ids = [aid for aid in priority if aid in self.config.hotkeys] + [
            aid for aid in self.config.hotkeys if aid not in priority
        ]
        for action_id in ordered_ids:
            key_str = self.config.hotkeys.get(action_id, "")
            fn = dispatch.get(action_id)
            if fn and key_str:
                norm = QKeySequence(key_str).toString(QKeySequence.SequenceFormat.PortableText)
                norm_low = norm.lower()
                if not norm_low or norm_low in seen_keys:
                    continue
                seen_keys.add(norm_low)
                self._shortcuts.append(self._bind_guarded_shortcut(action_id, fn, norm))
        if hasattr(self, "act_stats"):
            stats_key = self.config.hotkeys.get("toggle_stats", "Ctrl+Shift+I") or "Ctrl+Shift+I"
            self.act_stats.setText(f"Stats for Nerds ({stats_key})")
        if hasattr(self, "mpv"):
            self.mpv.sync_input_bindings(self.config)

    def _sync_bars_state(self) -> None:
        item = self.playlist.current_item()
        title = item.title if item else __app_name__
        self.control_bar.sync_state(
            title,
            self._position,
            self._duration,
            self._paused,
            self.config.audio.volume,
            self.config.audio.muted,
            self.playlist.repeat_mode,
            self.playlist.shuffle,
        )
        self.fs_controller.sync_state(
            title,
            self._position,
            self._duration,
            self._paused,
            self.config.audio.volume,
            self.config.audio.muted,
            self.playlist.repeat_mode,
            self.playlist.shuffle,
        )
        self.audio_view.set_volume(int(round(self.config.audio.volume)), self.config.audio.muted)
        if hasattr(self, "ios_dock") and self._should_show_ios_video_ui():
            spd = self.mpv.get_cached_speed() if hasattr(self, "mpv") else 1.0
            self.ios_dock.sync_state(
                pos=self._position,
                dur=self._duration,
                paused=self._paused,
                volume=self.config.audio.volume,
                muted=self.config.audio.muted,
                speed=spd,
                fullscreen=self._is_fullscreen,
            )
            self.ios_top_bar.set_track_info(title)

    def _sound_curve(self, bit_perfect: bool, audiophile: bool) -> tuple[str, list[tuple[float, float]], bool]:
        """Name, (Hz, dB) points and on/off of the equalizer that is really shaping the sound."""
        a = self.config.audio
        if bit_perfect:
            return "Bit-Perfect (no EQ)", [], False
        if audiophile:
            if not (a.peq_enabled and a.peq_bands):
                return "Audiophile Mode (no EQ)", [], False
            freqs = log_freqs(72)
            return "Audiophile EQ", list(zip(freqs, peq_response_db(a.peq_bands, freqs))), True
        if not a.eq_enabled:
            return "Equalizer Off", [], False
        passes = 2.0 if a.eq_2pass else 1.0
        freqs = eq_frequencies_for_mode(a.eq_bands_count, a.eq_freq_mode)
        return a.eq_preset_name or "Custom", [(float(f), float(g) * passes) for f, g in zip(freqs, a.eq_bands)], True

    def _sync_ui_from_config(self) -> None:
        self._sync_bars_state()
        fav = False
        cur = self.playlist.current_item()
        if cur is not None and not cur.disc_type:
            rec = self.db.get_library_item(cur.path)
            fav = bool(rec and rec.is_favorite)
        self.audio_view.set_transport_modes(
            shuffle=self.playlist.shuffle,
            repeat_mode=self.playlist.repeat_mode,
            favorite=fav,
        )
        cat_lbl = self._last_classification.category.badge_label if self._last_classification else (
            "MUSIC AUDIO" if (cur and cur.is_audio_only) else "VIDEO"
        )
        is_bp = self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect"
        is_ap = self.mpv.is_audiophile_active()
        eq_name = "Bit-Perfect Bypass" if is_bp else "Audiophile Mode" if is_ap else (self.config.audio.eq_preset_name if self.config.audio.eq_enabled else "Flat (EQ Off)")
        self.audio_view.set_content_and_device_badges(
            content_label=f"{cat_lbl} • {eq_name}",
            eq_preset=self.config.audio.eq_preset_name,
            device_label=self._output_device_name(),
            eq_engine="FIR" if (self.config.audio.eq_engine in ("auto", "fir") and (cur and cur.is_audio_only)) else "IIR",
        )
        self.audio_view.set_sound_curve(*self._sound_curve(is_bp, is_ap))
        if hasattr(self, "act_music_mini"):
            self.act_music_mini.setChecked(self.music_mini_card.isVisible())
        self._sync_audio_queue_ui()
        self.act_playlist.setChecked(self.config.interface.playlist_visible)
        self.act_touch_mode.setChecked(self.config.interface.touch_mode)
        self.act_private_mode.setChecked(self.config.interface.private_mode)
        self.act_bit_perfect.setChecked(self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect")
        self.act_audiophile.setChecked(self.config.audio.audiophile_mode)
        self.act_hdmi_passthrough.setChecked(self.config.audio.hdmi_passthrough)
        self.act_unscaled.setChecked(self.config.video.unscaled)
        self.act_hflip.setChecked(self.config.video.hflip)
        self.act_vflip.setChecked(self.config.video.vflip)
        for mode_id, act in self._stereo_mode_actions.items():
            act.setChecked(self.config.audio.stereo_mode == mode_id)
        for om_id, act in self._out_mode_actions.items():
            act.setChecked(self.config.audio.audio_output_mode == om_id)
        for pk, act in self._out_profile_actions.items():
            act.setChecked(self.config.audio.active_output_profile == pk)
        self.act_force_headphones.setChecked(self.config.audio.force_headphones_override)
        self.act_auto_out_profile.setChecked(self.config.audio.auto_switch_output_profile)
        self.act_bt_sync.setChecked(abs(float(self.config.audio.audio_delay) + 0.22) < 0.02)
        if hasattr(self, "_app_style_actions"):
            cur_st = getattr(self.config.interface, "app_style", "windows")
            for sid, act in self._app_style_actions.items():
                act.setChecked(sid == cur_st)
        if hasattr(self, "_appearance_actions"):
            cur_ap = getattr(self.config.interface, "appearance_preset", "auto")
            for pid, act in self._appearance_actions.items():
                act.setChecked(pid == cur_ap)
        if hasattr(self, "act_reduce_transp"):
            self.act_reduce_transp.setChecked(bool(getattr(self.config.interface, "reduce_transparency", False)))
        if hasattr(self, "act_reduce_motion"):
            self.act_reduce_motion.setChecked(bool(getattr(self.config.interface, "reduce_motion", False)))
        if hasattr(self, "act_pers_reduce_transp"):
            self.act_pers_reduce_transp.setChecked(bool(getattr(self.config.interface, "reduce_transparency", False)))
            self.act_pers_reduce_motion.setChecked(bool(getattr(self.config.interface, "reduce_motion", False)))
        if hasattr(self, "act_ask_default_player"):
            self.act_ask_default_player.setChecked(bool(getattr(self.config.interface, "ask_default_player", True)))
        sf = bool(getattr(self.config.interface, "start_fullscreen", True))
        if hasattr(self, "act_start_fullscreen"):
            self.act_start_fullscreen.setChecked(sf)
        self._sync_choice_actions()
        for bid, act in getattr(self, "_backdrop_actions", {}).items():
            act.setChecked(self.config.interface.win11_backdrop == bid)
        if hasattr(self, "act_force_glass"):
            self.act_force_glass.setChecked(bool(getattr(self.config.interface, "force_transparency", False)))
        self._update_repeat_button()
        self._refresh_telemetry_ui()

    def _on_sub_visibility_changed(self, visible: bool) -> None:
        self.act_sub_vis.setChecked(bool(visible))

    def _on_mpv_mouse_pos(self, x: int, y: int, down: bool) -> None:
        if self._should_show_ios_video_ui():
            self._on_ios_user_activity()
        elif self._is_fullscreen:
            self._show_fullscreen_overlay()
        elif self._is_pip:
            self._show_pip_controls()
        if self.config.interface.touch_mode:
            if down:
                if self._touch_drag_anchor is None:
                    self._touch_drag_anchor = (x, y)
                else:
                    ax, ay = self._touch_drag_anchor
                    dx, dy = x - ax, y - ay
                    if abs(dx) >= 36 and abs(dx) > abs(dy) * 1.4:
                        self.mpv.seek_relative(round(dx / 10.0, 1))
                        self._touch_drag_anchor = (x, y)
                    elif abs(dy) >= 28 and abs(dy) > abs(dx) * 1.4:
                        step = -2 if dy > 0 else 2
                        surf_w = max(1, self.video_surface.width())
                        if ax < surf_w // 2:
                            self._adjust_brightness_step(step)
                        else:
                            self._adjust_volume(step * 2)
                        self._touch_drag_anchor = (x, y)
            else:
                self._touch_drag_anchor = None
        else:
            self._touch_drag_anchor = None

    # --- Multi-Window & File Loading ---

    def open_new_window(self) -> None:
        if self._spawn_new_window_cb:
            self._spawn_new_window_cb([])

    def _confirm_network_folders(self) -> bool:
        """Ask once before RVL may open files from a NAS or another PC."""
        answer = QMessageBox.question(
            self,
            __app_name__,
            "This file is on another device in your network, such as a NAS or a shared PC.\n\n"
            "Allow RVL to open network folders? Windows signs in to that device for you, so only say yes on a network you trust. "
            "You can change this in Preferences > Playlist.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        self.config.playlist.network_folders = True
        set_network_folders_allowed(True)
        self.store.save(self.config)
        return True

    def open_external_targets(self, targets: list[str], replace: bool = True) -> None:
        if not self.config.playlist.network_folders and any(is_network_folder_path(t) for t in targets):
            if not self._confirm_network_folders():
                targets = [t for t in targets if not is_network_folder_path(t)]
                if not targets:
                    return
        if replace:
            self._home_active = False
            self._persist_current_resume()
            self.playlist.clear()
        first_new_idx = len(self.playlist.items)
        added_any = False
        blocked_any = False
        for t in targets:
            if str(t).lower().startswith("av://dshow:"):
                self.playlist.items.append(PlaylistItem(path=t, title=f"Capture: {t}"))
                added_any = True
                continue
            added = self.playlist.add_target(t, recursive=self.config.playlist.recursive_folder)
            if added:
                added_any = True
                if not Path(t).is_dir() and not self.config.interface.private_mode:
                    self._push_recent(t)
            else:
                blocked_any = True
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._persist_playlists_to_db()
        if added_any and (replace or self._idle):
            self.play_index(first_new_idx if not replace else 0)
        elif blocked_any and not added_any:
            QMessageBox.warning(
                self,
                __app_name__,
                "RVL could not open this. It plays files, folders and discs, and does not play internet links."
                if any("://" in t or Path(t).exists() for t in targets)
                else "RVL could not find this file. It may have been moved, renamed or deleted, or its drive is not connected.",
            )
        self.raise_()
        self.activateWindow()

    def _sync_audio_queue_ui(self) -> None:
        if not hasattr(self, "audio_view"):
            return
        entries = [
            {
                "path": it.path,
                "title": it.title,
                "artist": str((it.metadata or {}).get("artist") or ""),
                "duration": it.duration or 0.0,
            }
            for it in self.playlist.items
        ]
        self.audio_view.set_queue_items(entries, self.playlist.current_index, self._peek_next_index())

    def _peek_next_index(self) -> int | None:
        """The song "Next" would play, without disturbing the shuffle order."""
        pm = self.playlist
        order = pm._shuffle_order if pm.shuffle and len(pm._shuffle_order) == len(pm.items) else None
        if pm.shuffle and pm.repeat_mode == "all" and order and pm.current_index == order[-1]:
            return None  # a fresh shuffle is drawn at that point
        return pm.next_index(manual=True)

    def _music_library_rows(self) -> list[dict]:
        """Every song RVL knows: the library plus whatever is in the queue."""
        rows = [
            {
                "path": r.path, "title": r.title, "artist": r.artist, "album": r.album,
                "duration": r.duration, "favorite": r.is_favorite, "added": r.date_added,
            }
            for r in self.db.query_library_items(media_type_filter="audio")
        ]
        known = {r["path"].lower() for r in rows}
        for it in self.playlist.items:
            if it.is_audio_only and "://" not in it.path and it.path.lower() not in known:
                known.add(it.path.lower())
                info = self.audio_view.track_info.info(it.path)
                rows.append({
                    "path": it.path, "title": (info.title if info else "") or it.title,
                    "artist": info.artist if info else "", "album": info.album if info else "",
                    "duration": it.duration or (info.duration if info else 0.0), "favorite": False, "added": 0.0,
                })
        return rows

    def _play_music_tracks(self, paths: list[str], start: int) -> None:
        """Queue *paths* and start at the chosen song, staying on the page it was picked from."""
        items = [PlaylistItem(path=p) for p in paths if Path(p).is_file()]
        if not items:
            self.mpv.show_osd("That file is no longer there")
            return
        wanted = paths[max(0, min(start, len(paths) - 1))]
        self._persist_current_resume()
        self.playlist.clear()
        self.playlist.items.extend(items)
        idx = next((i for i, it in enumerate(items) if it.path == wanted), 0)
        self.playlist.current_index = idx
        self.playlist._rebuild_shuffle()
        self.play_index(idx)
        self._persist_playlists_to_db()

    def _shuffle_music_tracks(self, paths: list[str]) -> None:
        import random

        self.playlist.set_shuffle(True)
        self.config.playlist.shuffle = True
        self.store.save(self.config)
        self._play_music_tracks(paths, random.randrange(len(paths)))

    def _set_track_favorite(self, path: str, fav: bool) -> None:
        if not self.config.interface.private_mode:
            self.db.set_favorite(path, fav)
        self._sync_ui_from_config()
        self.audio_view.browse_page.reload()

    def _enqueue_paths_next(self, paths: list[str]) -> None:
        if not paths:
            return
        if self._idle and not self.playlist.items:
            self.open_external_targets(paths, replace=True)
            return
        new_items: list[PlaylistItem] = []
        for raw in paths:
            norm = normalize_local_target(raw)
            if norm is not None:
                p = Path(norm)
                if p.is_file():
                    new_items.append(PlaylistItem(path=norm, title=p.stem))
        if new_items:
            self.playlist.enqueue_next(new_items)
            self.playlist_panel.refresh()
            self._sync_audio_queue_ui()
            self._persist_playlists_to_db()
            self.mpv.show_osd(f"Queued {len(new_items)} track(s) to Play Next")

    def open_multi_folder_picker(self) -> None:
        cur = self.playlist.current_item()
        init_dir = str(Path(cur.path).parent) if (cur and cur.path and Path(cur.path).parent.is_dir()) else ""
        audio_def = (not self._idle and self.media_stack.currentWidget() is self.audio_view) or bool(cur and cur.is_audio_only)
        from rvl.ui.media_picker_dialog import MediaPickerDialog

        dlg = MediaPickerDialog(initial_dir=init_dir, audio_only_default=audio_def, parent=self)
        if dlg.exec() == MediaPickerDialog.DialogCode.Accepted and dlg.selected_paths:
            if dlg.selected_action == "play_now":
                self.open_external_targets(dlg.selected_paths, replace=True)
            elif dlg.selected_action == "play_next":
                self._enqueue_paths_next(dlg.selected_paths)
            else:
                self.open_external_targets(dlg.selected_paths, replace=self._idle and not self.playlist.items)
        dlg.deleteLater()

    def _play_from_library(self, path: str, resume_pos: float) -> None:
        self._resume_seek_timer.stop()
        self._pending_resume_seek_pos = None
        self._library_active = False
        self.act_library.setChecked(False)
        # Let play_index() honor resume_playback ("always" / "ask" / "never") consistently.
        self.open_external_targets([path], replace=True)

    def _on_resume_seek_timeout(self) -> None:
        if self._is_closing or not hasattr(self, "mpv") or self.mpv._is_shutdown:
            return
        pos = self._pending_resume_seek_pos
        self._pending_resume_seek_pos = None
        if pos is not None:
            self.mpv.seek_absolute(pos)

    def _open_dialog_start_dir(self) -> str:
        """Folder the Open dialogs start in: last opened folder, else the playing file's folder, else Videos."""
        last = str(getattr(self.config.interface, "last_open_dir", "") or "")
        if last and Path(last).is_dir():
            return last
        item = self.playlist.current_item() if hasattr(self, "playlist") else None
        if item and not item.disc_type and "://" not in item.path:
            parent = Path(item.path).parent
            if parent.is_dir():
                return str(parent)
        videos = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        return videos if videos and Path(videos).is_dir() else str(Path.home())

    def _remember_open_dir(self, folder: str | Path) -> None:
        folder = str(folder or "")
        if folder and Path(folder).is_dir() and folder != getattr(self.config.interface, "last_open_dir", ""):
            self.config.interface.last_open_dir = folder
            self.store.save(self.config)

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open Media File", self._open_dialog_start_dir(), MEDIA_FILE_FILTER)
        if path:
            self._remember_open_dir(Path(path).parent)
            self.open_external_targets([path], replace=True)

    def open_multiple_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Open Multiple Media Files", self._open_dialog_start_dir(), MEDIA_FILE_FILTER)
        if paths:
            self._remember_open_dir(Path(paths[0]).parent)
            self.open_external_targets(paths, replace=self._idle)

    def open_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Open Media Folder", self._open_dialog_start_dir())
        if folder:
            self._remember_open_dir(Path(folder).parent if Path(folder).parent.is_dir() else folder)
            self.open_external_targets([folder], replace=self._idle and not self.playlist.items)

    def open_disc_dialog(self) -> None:
        from rvl.ui.dialogs.disc_dialog import OpenDiscDialog

        dlg = OpenDiscDialog(self)
        accepted = dlg.exec() == OpenDiscDialog.DialogCode.Accepted
        dtype, dev = dlg.selection()
        dlg.deleteLater()
        if accepted:
            if not dev:
                return
            if dtype == "auto":
                self.open_external_targets([dev], replace=True)
            else:
                scheme = "bd://" if dtype == "bluray" else "dvd://"
                self._persist_current_resume()
                self.playlist.clear()
                self.playlist.items.append(
                    PlaylistItem(path=scheme, title=f"[{dtype.upper()}] {Path(dev).name}", disc_type=dtype, disc_device=dev)
                )
                self.playlist_panel.refresh()
                self.play_index(0)

    def load_m3u_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load Playlist", self._open_dialog_start_dir(), "Playlists (*.m3u *.m3u8 *.cue)")
        if path:
            self._remember_open_dir(Path(path).parent)
            self.open_external_targets([path], replace=False)

    def save_m3u_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save Playlist", "playlist.m3u8", "M3U8 Playlist (*.m3u8);;M3U Playlist (*.m3u)")
        if path:
            self.playlist.save_m3u(path)

    def _push_recent(self, path: str) -> None:
        rec = [p for p in self.config.interface.recent_files if p != path]
        rec.insert(0, path)
        self.config.interface.recent_files = rec[:20]
        update_windows_jump_list(self.config.interface.recent_files)

    def _populate_recent_menu(self, menu: QMenu | None = None) -> None:
        menu = menu or self.recent_menu
        menu.clear()
        if not self.config.interface.recent_files:
            act = menu.addAction("(Empty)")
            act.setEnabled(False)
            return
        for p in self.config.interface.recent_files:
            name = Path(p).name or p
            name = name if len(name) <= 64 else name[:40] + "…" + name[-20:]
            act = menu.addAction(name.replace("&", "&&"), lambda checked=False, fp=p: self.open_external_targets([fp], replace=True))
            act.setToolTip(p)
        menu.addSeparator()
        menu.addAction("Clear Recent", self.config.interface.recent_files.clear)

    def play_index(self, idx: int) -> None:
        if not (0 <= idx < len(self.playlist.items)):
            return
        self.winder.stop()  # before the speed of this file is remembered
        self._persist_current_resume()
        self._save_current_per_file_settings()
        self.playlist.current_index = idx
        item = self.playlist.items[idx]
        start_pos = 0.0
        if self.config.interface.resume_playback != "never" and item.start_time is None and not self.config.interface.private_mode:
            saved = self.playlist.get_resume_position(item)
            # Songs start at the beginning; only long audio (podcasts, audiobooks, mixes) picks up where it stopped.
            if item.is_audio_only and max(saved, item.duration or 0.0) < 1200.0:
                saved = 0.0
            if saved >= 5.0:
                if self.config.interface.resume_playback == "always":
                    start_pos = saved
                else:
                    self.raise_()
                    self.activateWindow()
                    box = QMessageBox(
                        QMessageBox.Icon.Question,
                        "Resume Playback",
                        f"Resume '{item.title}' from {format_timestamp(saved)}?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        self,
                    )
                    box.setDefaultButton(QMessageBox.StandardButton.Yes)
                    box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
                    if box.exec() == QMessageBox.StandardButton.Yes:
                        start_pos = saved

        self.clear_trim_marks()
        self._audio_detail_gen += 1
        self._audio_analysis_started_for = None
        self._cached_cover_art_path = ""
        self._last_classified_key = ""
        self._video_kind_key = ()
        self._last_classification = None
        self._hdr_banner_timer.stop()
        self._hdr_banner_counted_for_open = False
        self._hdr_banner_expired = False
        self._showing_hdr_popup = False
        self.hdr_banner.setVisible(False)
        if self._library_active or self.act_library.isChecked():
            self._library_active = False
            self.act_library.setChecked(False)
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._idle = False
        self.mpv.load_item(item, start_pos=start_pos)
        self.setWindowTitle(f"{item.title} — {__app_name__}")
        self._update_media_surface_mode()
        self._load_sprite_for_item(item)

    def _load_sprite_for_item(self, item: PlaylistItem) -> None:
        self.seek_slider.set_sprite_sheet("", 0, 0, 0.0)
        self.fs_controller.seek_slider.set_sprite_sheet("", 0, 0, 0.0)
        if hasattr(self, "ios_dock"):
            self.ios_dock.seek_bar.set_media_path(item.path if (not item.disc_type and not item.is_audio_only) else "")
            self.ios_dock.seek_bar.set_sprite_sheet("", 0, 0, 0.0)
        if item.disc_type or item.is_audio_only or self.config.interface.private_mode:
            return
        rec = self.db.get_library_item(item.path)
        if rec and rec.sprite_path and Path(rec.sprite_path).is_file():
            self.seek_slider.set_sprite_sheet(rec.sprite_path, rec.sprite_cols, rec.sprite_rows, rec.sprite_interval)
            self.fs_controller.seek_slider.set_sprite_sheet(rec.sprite_path, rec.sprite_cols, rec.sprite_rows, rec.sprite_interval)
            if hasattr(self, "ios_dock"):
                self.ios_dock.seek_bar.set_sprite_sheet(rec.sprite_path, rec.sprite_cols, rec.sprite_rows, rec.sprite_interval)

    def play_next(self) -> None:
        nxt = self.playlist.next_index(manual=True)
        if len(self.playlist.items) == 1 and not self._idle:
            self._play_from_start()
        elif nxt is not None:
            self.play_index(nxt)
        else:
            self.mpv.show_osd("This is the last item in the playlist")

    def play_previous(self) -> None:
        """The one before in the folder or playlist. A single file, or the first one, starts again from 0."""
        prev = self.playlist.prev_index()
        if prev is None:
            return
        if prev == self.playlist.current_index and not self._idle:
            self._play_from_start()
        else:
            self.play_index(prev)

    def _play_from_start(self) -> None:
        self.winder.stop()
        self.mpv.seek_absolute(0.0)
        self.mpv.set_paused(False)

    def toggle_play_pause(self) -> None:
        if self._idle and self.playlist.items:
            idx = self.playlist.current_index if 0 <= self.playlist.current_index < len(self.playlist.items) else 0
            self.play_index(idx)
            return
        if self._idle and self.isActiveWindow():  # Play with nothing loaded asks what to play
            self.open_file()
            return
        self.mpv.play_pause()

    def stop_playback(self) -> None:
        self.winder.stop()
        self._persist_current_resume()
        self._save_current_per_file_settings()
        self.mpv.stop()
        self._idle = True
        self._position = 0.0
        self._duration = 0.0
        self._hdr_banner_timer.stop()
        self._hdr_banner_counted_for_open = False
        self._hdr_banner_expired = False
        self._showing_hdr_popup = False
        self.hdr_banner.setVisible(False)
        self._home_active = False
        self.idle_logo_view.set_now_playing("")
        self._sync_bars_state()
        if not self._library_active:
            self.media_stack.setCurrentWidget(self.idle_logo_view)
        self._sync_floating_control_bar_visibility()
        self.setWindowTitle(__app_name__)
        self._update_sleep_inhibit(playing=False)
        self.taskbar.update_play_pause_icon(True)
        self.taskbar.set_progress(0, 0, False, True)
        self.smtc.update_state(__app_name__, "", False, True, True)

    def _on_playlist_reordered(self, src: int, dst: int) -> None:
        self.playlist.move_item(src, dst)
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._persist_playlists_to_db()

    def _on_playlist_multi_reordered(self, src_indices: list[int], insert_slot: int) -> None:
        self.playlist.move_items(src_indices, insert_slot)
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._persist_playlists_to_db()

    def _on_playlist_move_to_next(self, rows: list[int]) -> None:
        cur = self.playlist.current_index
        movable = [r for r in rows if r != cur]
        if not movable:
            return
        slot = (cur + 1) if cur >= 0 else 0
        self.playlist.move_items(movable, slot)
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._persist_playlists_to_db()

    def _on_playlist_remove(self, indices: list[int]) -> None:
        self.playlist.remove_indices(indices)
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._persist_playlists_to_db()

    def _on_playlist_clear(self) -> None:
        self.stop_playback()
        self.playlist.clear()
        self.playlist_panel.refresh()
        self._sync_audio_queue_ui()
        self._persist_playlists_to_db()

    def _persist_playlists_to_db(self) -> None:
        if not self.config.interface.private_mode:
            self.db.save_all_playlists(self.playlist_panel.export_tabs_state())

    # --- Per-File Settings Memory ---

    def _save_current_per_file_settings(self) -> None:
        if not self.config.video.per_file_settings_enabled or self.config.interface.private_mode:
            return
        item = self.playlist.current_item()
        if not item or self._idle or item.disc_type:
            return
        self.db.save_per_file_settings(
            item.path,
            {
                "audio_track": str(self.mpv.get_prop("aid", "")),
                "sub_track": str(self.mpv.get_prop("sid", "")),
                "secondary_sub_track": str(self.mpv.get_prop("secondary-sid", "")),
                "audio_delay": float(self.config.audio.audio_delay),
                "sub_delay": float(self.config.subtitles.delay),
                "zoom": float(self.mpv.get_prop("video-zoom", 0.0) or 0.0),
                "pan_x": float(self.mpv.get_prop("video-pan-x", 0.0) or 0.0),
                "pan_y": float(self.mpv.get_prop("video-pan-y", 0.0) or 0.0),
                "aspect": self.config.video.aspect_override,
                "rotate": int(self.config.video.rotate),
                "speed": float(self.mpv.get_prop("speed", 1.0) or 1.0),
                "overrides": (self.db.get_per_file_settings(item.path) or {}).get("overrides", {}),
            },
        )

    def _apply_per_file_settings(self, path: str) -> None:
        if not self.config.video.per_file_settings_enabled or self.config.interface.private_mode:
            return
        saved = self.db.get_per_file_settings(path)
        if not saved:
            return
        if saved.get("audio_track"):
            val = saved["audio_track"]
            self.mpv.set_prop("aid", int(val) if val.isdigit() else val)
        if saved.get("sub_track"):
            val = saved["sub_track"]
            self.mpv.set_prop("sid", int(val) if val.isdigit() else val)
        if saved.get("secondary_sub_track"):
            val = saved["secondary_sub_track"]
            self.mpv.set_prop("secondary-sid", int(val) if val.isdigit() else val)
        self.mpv.set_prop("audio-delay", float(saved.get("audio_delay", 0.0)))
        self.mpv.set_prop("sub-delay", float(saved.get("sub_delay", 0.0)))
        self.mpv.set_prop("video-zoom", float(saved.get("zoom", 0.0)))
        self.mpv.set_prop("video-pan-x", float(saved.get("pan_x", 0.0)))
        self.mpv.set_prop("video-pan-y", float(saved.get("pan_y", 0.0)))
        if saved.get("aspect"):
            self.mpv.set_prop("video-aspect-override", "no" if saved["aspect"] == "auto" else saved["aspect"])
        self.mpv.set_prop("video-rotate", int(saved.get("rotate", 0)))
        spd = float(saved.get("speed", 1.0))
        if abs(spd - 1.0) > 0.01:
            self._set_speed(spd)

    def _reset_current_file_settings(self) -> None:
        item = self.playlist.current_item()
        if item:
            self._reset_per_file_settings(item.path)

    def _reset_per_file_settings(self, path: str) -> None:
        self.db.delete_per_file_settings(path)
        self.mpv.set_prop("video-zoom", 0.0)
        self.mpv.set_prop("video-pan-x", 0.0)
        self.mpv.set_prop("video-pan-y", 0.0)
        self._set_speed(1.0)
        self.mpv.show_osd("Per-file settings reset")

    # --- mpv Event Handlers ---

    def _on_pos_changed(self, pos: float) -> None:
        self._position = pos
        now = time.monotonic()
        if (now - self._last_taskbar_prog_ts) >= 0.25 or pos <= 0.05:
            self._last_taskbar_prog_ts = now
            self.taskbar.set_progress(pos, self._duration, self._paused, self._idle)
        if not self._idle and self.media_stack.currentWidget() is self.audio_view:
            self.audio_view.set_playback_state(paused=self._paused, position=pos, duration=self._duration)
        if self.music_mini_card.isVisible():
            self.music_mini_card.set_progress(pos, self._duration)
            self.music_mini_card.set_lyric_line(self.audio_view.active_lyric_text())
        if self._is_fullscreen and self.fs_controller.isVisible():
            if (
                (now - self._last_fs_hud_sync_ts) >= 0.10
                or abs(pos - self._last_fs_hud_sync_pos) >= 0.25
            ):
                self._last_fs_hud_sync_ts = now
                self._last_fs_hud_sync_pos = pos
                item = self.playlist.current_item()
                self.fs_controller.sync_state(
                    item.title if item else __app_name__,
                    pos,
                    self._duration,
                    self._paused,
                    self.config.audio.volume,
                    self.config.audio.muted,
                    self.playlist.repeat_mode,
                    self.playlist.shuffle,
                )
        elif not self._is_fullscreen and not self._is_pip and self.control_bar.isVisible():
            if (
                (now - self._last_ctrl_hud_sync_ts) >= 0.10
                or abs(pos - self._last_ctrl_hud_sync_pos) >= 0.25
                or pos <= 0.05
            ):
                self._last_ctrl_hud_sync_ts = now
                self._last_ctrl_hud_sync_pos = pos
                item = self.playlist.current_item()
                self.control_bar.sync_state(
                    item.title if item else __app_name__,
                    pos,
                    self._duration,
                    self._paused,
                    self.config.audio.volume,
                    self.config.audio.muted,
                    self.playlist.repeat_mode,
                    self.playlist.shuffle,
                )
            else:
                self.control_bar.seek_slider.set_position(pos)
        if hasattr(self, "ios_dock") and self.ios_dock.isVisible():
            self.ios_dock.seek_bar.set_duration(self._duration)
            self.ios_dock.seek_bar.set_position(pos)
            rem = max(0.0, self._duration - pos)
            el_txt = format_timestamp(pos)
            if self.ios_dock.lbl_elapsed.text() != el_txt:
                self.ios_dock.lbl_elapsed.setText(el_txt)
            rm_txt = f"-{format_timestamp(rem)}" if self._duration > 0 else "00:00"
            if self.ios_dock.lbl_rem.text() != rm_txt:
                self.ios_dock.lbl_rem.setText(rm_txt)

    def _on_dur_changed(self, dur: float) -> None:
        if self._is_closing:
            return
        self._duration = dur
        self.control_bar.seek_slider.set_duration(dur)
        self.fs_controller.seek_slider.set_duration(dur)
        if hasattr(self, "ios_dock"):
            self.ios_dock.seek_bar.set_duration(dur)
        if not self._idle and self.media_stack.currentWidget() is self.audio_view:
            self.audio_view.set_playback_state(paused=self._paused, position=self._position, duration=dur)
        item = self.playlist.current_item()
        if item and dur > 0 and item.end_time is None:
            item.duration = dur
            self.playlist_panel.refresh()
            self._sync_audio_queue_ui()
            self._maybe_apply_smart_content_profile()
            self._maybe_apply_video_look()
            if not item.is_audio_only and not item.disc_type and not self.config.interface.private_mode:
                rec = self.db.get_library_item(item.path)
                if not rec or not rec.sprite_path:
                    self._pending_sprite_args = (item.path, dur)
                    self._sprite_worker_timer.start(1500)

    def _on_sprite_worker_timeout(self) -> None:
        if self._is_closing:
            return
        args = self._pending_sprite_args
        self._pending_sprite_args = None
        if args is not None:
            self._start_sprite_worker_if_active(args[0], args[1])

    def _start_sprite_worker_if_active(self, target_path: str, dur: float) -> None:
        if self._is_closing or self._idle or self.mpv._is_shutdown or self.config.interface.private_mode:
            return
        item = self.playlist.current_item()
        if not item or item.path != target_path:
            return
        rec = self.db.get_library_item(item.path)
        if rec and rec.sprite_path:
            return
        worker = SingleSpriteWorker(self.db, self.store.data_dir_for(self.config), item.path, dur)
        worker.signals.item_ready.connect(lambda _p, it=item: self._load_sprite_for_item(it))
        QThreadPool.globalInstance().start(worker)

    def _on_paused_changed(self, paused: bool) -> None:
        self._paused = paused
        self.control_bar.set_paused_state(paused)
        self.fs_controller.set_paused_state(paused)
        if hasattr(self, "ios_dock"):
            self.ios_dock.set_paused_state(paused)
        self.audio_view.set_playback_state(paused=paused, position=self._position, duration=self._duration)
        self.music_mini_card.set_paused(paused)
        self._update_sleep_inhibit(playing=(not paused and not self._idle))
        self.taskbar.update_play_pause_icon(paused)
        self.taskbar.set_progress(self._position, self._duration, paused, self._idle)
        if self._is_pip:
            self.pip_controls.sync_to_pip_window(self.geometry(), paused, self.config.audio.muted)
        item = self.playlist.current_item()
        meta_low = {str(k).lower(): str(v) for k, v in self._current_meta.items()}
        self.smtc.update_state(
            title=meta_low.get("title") or (item.title if item else __app_name__),
            artist=meta_low.get("artist") or "",
            paused=paused,
            idle=self._idle,
            is_video=(self.media_stack.currentWidget() is self.video_surface),
            art_path=self._cached_cover_art_path,
        )
        if not paused and not self._idle:
            self.playback_started_broadcast.emit(self)

    def _on_idle_changed(self, idle: bool) -> None:
        self._idle = idle
        if idle:
            self.control_bar.set_paused_state(True)
            self.fs_controller.set_paused_state(True)
            if hasattr(self, "ios_dock"):
                self.ios_dock.set_paused_state(True)
            self.audio_view.set_playback_state(paused=True, position=0.0, duration=0.0)
            self.music_mini_card.set_paused(True)
            self._hdr_banner_timer.stop()
            self._showing_hdr_popup = False
            self.hdr_banner.setVisible(False)
            self._update_sleep_inhibit(playing=False)
            self._video_kind, self._video_kind_key = VideoKind("", ""), ()
            self.mpv.video_kind = ""
            self.taskbar.update_play_pause_icon(True)
            self.taskbar.set_progress(0, 0, False, True)
        else:
            self.taskbar.update_play_pause_icon(self._paused)
        self._update_media_surface_mode()
        self._refresh_telemetry_ui()

    def _on_eof(self, reason: str) -> None:
        if reason in ("stop", "quit"):
            return
        item = self.playlist.current_item()
        if reason == "eof" and item is not None and not self.config.interface.private_mode:
            self.playlist.record_position(item, self._duration, self._duration)
            self.db.record_history(item.path, item.title, self._duration, self._duration)
        if reason == "eof" and self.config.playlist.auto_advance:
            nxt = self.playlist.next_index(manual=False)
            if nxt is not None:
                self.play_index(nxt)
            else:
                self.toast.notify("Playlist Finished", "Playback reached the end of the playlist.", self.config.interface.toast_notifications)

    def _on_tracks_changed(self, tracks: list[dict[str, Any]]) -> None:
        self._current_tracks = tracks
        self._update_media_surface_mode()
        self._maybe_apply_smart_content_profile()
        self._maybe_apply_video_look()
        self._refresh_telemetry_ui()

    def _on_chapters_changed(self, chapters: list[dict[str, Any]]) -> None:
        self._current_chapters = chapters
        self.seek_slider.set_chapters(chapters)
        self.fs_controller.seek_slider.set_chapters(chapters)
        if hasattr(self, "ios_dock"):
            self.ios_dock.seek_bar.set_chapters(chapters)

    def _on_metadata_changed(self, meta: dict[str, Any]) -> None:
        self._current_meta = meta
        self._refresh_audio_view()

    def _on_media_title_changed(self, title: str) -> None:
        if title:
            self.setWindowTitle(f"{title} — {__app_name__}")
        self._refresh_audio_view()

    def _on_video_params_changed(self, vp: dict[str, Any]) -> None:
        self._current_vparams = vp
        self._check_hdr_banner()
        if self._effects_dialog is not None and hasattr(self._effects_dialog, "sync_hdr_controls"):
            self._effects_dialog.sync_hdr_controls()
        self._refresh_telemetry_ui()

    def _on_audio_params_changed(self, ap: dict[str, Any]) -> None:
        self._current_aparams = ap
        self._refresh_audio_view()
        self._refresh_telemetry_ui()

    def _on_audio_endpoint_changed(self, _ep: Any) -> None:
        self._sync_ui_from_config()
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.store.save(self.config)

    def _on_file_loaded(self) -> None:
        self.video_fit.watch()
        self.taskbar.ensure_thumb_buttons()
        self._update_sleep_inhibit(playing=(not self._paused))
        self._check_hdr_banner()
        self._refresh_telemetry_ui()
        self._refresh_audio_view()
        item = self.playlist.current_item()
        if item and not item.disc_type:
            self._apply_per_file_settings(item.path)
            self._maybe_apply_smart_content_profile()
        if item:
            self._maybe_apply_video_look(loaded=True)
        if item and not item.disc_type:
            if not self.config.interface.private_mode:
                self.db.record_history(item.path, item.title, self._position, self._duration)

    def _on_engine_error(self, msg: str) -> None:
        self.mpv.show_osd(f"Error: {msg}")

    def _on_renderer_notice(self, msg: str) -> None:
        self._hdr_banner_timer.stop()
        self._showing_hdr_popup = False
        self.hdr_banner.setObjectName("BannerInfo")
        self.hdr_banner.setText(msg)
        self.hdr_banner.setVisible(True)
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _update_media_surface_mode(self) -> None:
        if self._library_active:
            return
        if self._idle:
            self._home_active = False
            self.idle_logo_view.set_now_playing("")
            self.media_stack.setCurrentWidget(self.idle_logo_view)
            self._sync_floating_control_bar_visibility()
            return
        tracks = self._current_tracks
        non_art_video = [t for t in tracks if t.get("type") == "video" and not t.get("albumart")]
        item = self.playlist.current_item()
        is_audio = (len(non_art_video) == 0 and len(tracks) > 0) or (
            item is not None and item.is_audio_only and len(non_art_video) == 0
        )
        self.mpv.set_audio_only_state(is_audio)
        vis_active = (
            is_audio
            and self.config.audio.visualization != "none"
            and not (self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect")
            and not self.mpv.is_audiophile_active()
        )
        if is_audio and self._home_active:
            self.media_stack.setCurrentWidget(self.idle_logo_view)
            self._refresh_audio_view()
        elif is_audio and not vis_active:
            self.media_stack.setCurrentWidget(self.audio_view)
            self._refresh_audio_view()
        else:
            self._home_active = False
            self.media_stack.setCurrentWidget(self.video_surface)
        self._sync_floating_control_bar_visibility()

    def _refresh_audio_view(self) -> None:
        if not self._music_in_front() and not self._home_active:
            return
        item = self.playlist.current_item()
        media_path = item.path if item else ""
        snap = self.mpv.get_stats_snapshot() if hasattr(self.mpv, "get_stats_snapshot") else {}
        ap = dict(self._current_aparams or {})
        if not ap.get("samplerate") and snap.get("track_sample_rate_hz"):
            ap["samplerate"] = int(snap["track_sample_rate_hz"])
        self.audio_view.update_metadata(
            media_path=media_path,
            media_title=item.title if item else "",
            metadata=self._current_meta,
            audio_params=ap,
            audio_codec=str(self.mpv.get_prop("audio-codec", "") or ""),
            bit_perfect=(
                self.config.audio.bit_perfect
                or self.config.video.profile == "bit_perfect"
                or (self.mpv.is_audiophile_active() and self.mpv.get_sound_path().verdict == "perfect")
            ),
            track_bit_depth=int(snap.get("track_bit_depth") or 0),
            track_bitrate_bps=int(snap.get("track_bitrate_bps") or 0),
        )
        if self._home_active:
            self.idle_logo_view.set_now_playing(self.audio_view.current_title_artist()[0])
        self._sync_ui_from_config()
        if media_path and not self._idle:
            self._start_audio_analysis_if_needed(media_path)

    def _start_audio_analysis_if_needed(self, path: str) -> None:
        if self._is_closing or not path or not Path(path).is_file():
            return
        key = (self._audio_detail_gen, path)
        if self._audio_analysis_started_for == key:
            return
        self._audio_analysis_started_for = key

        rec = self.db.get_library_item(path)
        need_waveform = True
        if rec is not None and rec.waveform_json:
            try:
                wf = json.loads(rec.waveform_json)
                peaks = wf.get("peaks") or []
                if peaks:
                    need_waveform = False
                    self._apply_cached_static_lufs_trim(rec.integrated_lufs)
            except Exception:
                need_waveform = True

        thumbs_dir = self.store.data_dir_for(self.config) / "thumbs"
        worker = _AudioAnalysisWorker(self._audio_detail_gen, path, thumbs_dir, need_waveform=need_waveform)
        worker.signals.details_ready.connect(self._on_audio_details_ready)
        worker.signals.waveform_ready.connect(self._on_audio_waveform_ready)
        QThreadPool.globalInstance().start(worker)

    def _apply_cached_static_lufs_trim(self, integrated_lufs: float | None) -> None:
        meta_low = {str(k).lower(): str(v) for k, v in (self._current_meta or {}).items()}
        has_rg_tag = bool(meta_low.get("replaygain_track_gain") or meta_low.get("replaygain_album_gain"))
        is_bp = self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect"
        if is_bp or has_rg_tag or integrated_lufs is None:
            self.mpv.set_static_lufs_trim(0.0)
            return
        # Gently even out loud untagged tracks (max -4 dB: a full -10 dB cut made playback obviously too quiet)
        diff = float(self.config.audio.lufs_target) - float(integrated_lufs)
        trim = max(-4.0, min(0.0, diff)) if diff < -0.5 else 0.0
        self.mpv.set_static_lufs_trim(trim)

    def _on_audio_details_ready(self, gen_id: int, path: str, details: AudioDetails, cover_path: str) -> None:
        if self._is_closing or gen_id != self._audio_detail_gen:
            return
        item = self.playlist.current_item()
        if not item or item.path != path:
            return
        self._cached_cover_art_path = cover_path
        album_disp = details.album
        if album_disp and details.date:
            album_disp = f"{album_disp} ({details.date})"
        self.audio_view.apply_rich_art_and_lyrics(
            media_path=path,
            cover_bytes=details.cover_bytes,
            lyrics=details.lyrics,
            title=details.title or item.title,
            artist=details.artist or "Unknown Artist",
            album=album_disp,
        )
        self.audio_view.apply_measured_source_specs(
            media_path=path,
            bits_per_sample=int(details.bits_per_sample or 0),
            bitrate_bps=int(details.bitrate_bps or 0),
            sample_rate=int(details.sample_rate or 0),
            codec=str(details.codec or ""),
        )
        shown_title, shown_artist = self.audio_view.current_title_artist()
        self.music_mini_card.set_track_info(
            title=shown_title,
            artist=shown_artist,
            cover_pm=self.audio_view.current_cover_pixmap(),
            accent_hex=self.audio_view.current_accent_hex(),
        )
        self.smtc.update_state(
            title=details.title or item.title,
            artist=details.artist or "",
            paused=self._paused,
            idle=self._idle,
            is_video=(self.media_stack.currentWidget() is self.video_surface),
            art_path=cover_path,
        )
        if not self.config.interface.private_mode:
            has_lyr = bool(details.lyrics and details.lyrics.lines)
            self.db.update_library_audio_analysis(
                path,
                has_lyrics=has_lyr,
                artist=details.artist or None,
                album=details.album or None,
                genre=details.genre or None,
                thumb_path=cover_path or None,
            )

    def _on_audio_waveform_ready(
        self,
        gen_id: int,
        path: str,
        peaks: list,
        spec_seq: list,
        dur: float,
        lufs: object,
        peak_db: object,
    ) -> None:
        if self._is_closing:
            return
        wf_json = json.dumps({"peaks": peaks, "spec": spec_seq}) if peaks else ""
        if not self.config.interface.private_mode:
            self.db.update_library_audio_analysis(
                path,
                waveform_json=wf_json or None,
                integrated_lufs=float(lufs) if isinstance(lufs, (int, float)) else None,
                true_peak_db=float(peak_db) if isinstance(peak_db, (int, float)) else None,
            )
        if gen_id != self._audio_detail_gen:
            return
        item = self.playlist.current_item()
        if item and item.path == path:
            if isinstance(lufs, (int, float)):
                self._apply_cached_static_lufs_trim(float(lufs))

    def _maybe_apply_video_look(self, loaded: bool = False) -> None:
        """Recognise a movie, a series, anime or a short video and give it the look that suits it."""
        item = self.playlist.current_item()
        v = self.config.video
        if self._is_closing or self._idle or item is None:
            return
        tracks = self._current_tracks
        if not any(t.get("type") == "video" and not t.get("albumart") for t in tracks) and not item.disc_type:
            return
        length = self._duration
        if loaded and length <= 0:
            length = float(self.mpv.get_prop("duration", 0.0) or 0.0)
        if length <= 0 and not loaded and not item.disc_type:
            return  # its length tells a lot and arrives in a moment
        on = v.auto_look and v.profile != "bit_perfect"
        hdr = self.mpv.is_hdr_video()
        key = (item.path, len(tracks), length > 0, hdr, on, v.profile)
        if key == self._video_kind_key:
            return
        self._video_kind_key = key
        saved = {} if self.config.interface.private_mode or item.disc_type else (self.db.get_per_file_settings(item.path) or {})
        music = classify_media(
            media_path=item.path, disc_type=item.disc_type, duration_sec=length, tracks=tracks, metadata=self._current_meta
        ).category in (ContentCategory.MUSIC_AUDIO, ContentCategory.MUSIC_VIDEO)
        self._video_kind = detect_video_kind(
            item.path, disc_type=item.disc_type, duration_sec=length, tracks=tracks, metadata=self._current_meta,
            is_hdr=hdr, is_music=music, override=self._kind_choices.get(item.path) or str(saved.get("video_kind", "")),
        )
        self.mpv.video_kind = self._video_kind.kind
        if on and apply_content_look(v, self._video_kind.kind):
            self.mpv.apply_config(self.config)
        for panel in (self._effects_dialog, getattr(self, "_quick_effects", None)):
            if panel is not None and panel.isVisible():
                panel.refresh_from_config()

    def _pick_video_look(self, choice: tuple[str, str]) -> None:
        if not choose_look(self.config.video, choice):
            return
        self._on_live_config_updated()
        for panel in (self._effects_dialog, getattr(self, "_quick_effects", None)):
            if panel is not None and panel.isVisible():
                panel.refresh_from_config()
        self.mpv.show_osd(f"Video Profile: {dict(look_choices(self.config.video, self._video_kind.kind)).get(choice, choice[1])}")

    def _say_video_kind(self, kind: str) -> None:
        """The user says what this file is. "" goes back to recognising it."""
        item = self.playlist.current_item()
        if item is None:
            return
        self._kind_choices[item.path] = kind
        if not self.config.interface.private_mode and not item.disc_type:
            saved = self.db.get_per_file_settings(item.path) or {}
            saved.setdefault("overrides", {}).pop("video_kind", None)
            saved["video_kind"] = kind
            self.db.save_per_file_settings(item.path, saved)
        self._video_kind_key = ()
        self._pick_video_look(("auto", ""))

    def _populate_look_menu(self, menu: QMenu) -> None:
        menu.clear()
        v = self.config.video
        now = current_choice(v)
        for choice, text in look_choices(v, self._video_kind.kind):
            act = menu.addAction(text.replace("&", "&&"), lambda checked=False, c=choice: self._pick_video_look(c))
            act.setCheckable(True)
            act.setChecked(choice == now)
            if choice[0] == "auto":
                sub = menu.addMenu("This Video Is")
                item = self.playlist.current_item()
                sub.setEnabled(item is not None and not self._idle and not item.is_audio_only)
                mine = self._video_kind.kind if self._video_kind.by_hand else None
                seen = CONTENT_LABELS.get(self._video_kind.kind, "something else")
                first = "Let RVL recognise it" if mine is not None else f"Recognised: {seen}"
                for kind, label in (("", first), *CONTENT_LABELS.items(), ("other", "Something Else")):
                    a = sub.addAction(label, lambda checked=False, k=kind: self._say_video_kind(k))
                    a.setCheckable(True)
                    a.setChecked(kind == "" if mine is None else (kind == (mine or "other")))
                menu.addSeparator()

    def _maybe_apply_smart_content_profile(self) -> None:
        if self._is_closing or self._idle:
            return
        item = self.playlist.current_item()
        if not item or not self.config.audio.content_auto_mode:
            return
        if self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect":
            return
        tracks = self._current_tracks
        if not tracks and not item.is_audio_only:
            return
        non_art_video = [t for t in tracks if t.get("type") == "video" and not t.get("albumart")]
        is_audio = (len(non_art_video) == 0 and len(tracks) > 0) or (
            item.is_audio_only and len(non_art_video) == 0
        )
        key = f"{item.path}|{int(is_audio)}|{len(tracks)}|{int(self._duration > 0)}"
        if key == self._last_classified_key:
            return
        self._last_classified_key = key

        saved = {} if self.config.interface.private_mode else (self.db.get_per_file_settings(item.path) or {})
        rec = self.db.get_library_item(item.path) if not item.disc_type else None
        cls = classify_media(
            media_path=item.path,
            disc_type=item.disc_type,
            duration_sec=self._duration,
            tracks=tracks,
            metadata=self._current_meta,
            is_audio_only=is_audio,
            integrated_lufs=rec.integrated_lufs if rec else None,
            has_lyrics=bool(rec and rec.has_lyrics),
            user_override=str(saved.get("audio_profile_override", "")),
        )
        self._last_classification = cls

        if saved.get("audio_profile_override") and saved.get("audio_profile_override") not in ("music_audio", "music_video", "movie_cinema", "regular_video"):
            target_prof = str(saved["audio_profile_override"])
        elif cls.category in (ContentCategory.MUSIC_AUDIO, ContentCategory.MUSIC_VIDEO):
            target_prof = self.config.audio.music_audio_profile
        elif cls.category == ContentCategory.MOVIE_CINEMA:
            target_prof = self.config.audio.movie_audio_profile
        else:
            target_prof = self.config.audio.regular_audio_profile

        prev_preset = self.config.audio.eq_preset_name
        if apply_audio_profile_to_config(self.config.audio, target_prof, is_audio_only=is_audio):
            self.mpv.apply_config(self.config)
            if prev_preset != self.config.audio.eq_preset_name and self._effects_dialog is not None and self._effects_dialog.isVisible():
                self._effects_dialog.refresh_from_config()
        self._sync_ui_from_config()

    def _on_hdr_banner_timeout(self) -> None:
        if self._is_closing:
            return
        self._hdr_banner_expired = True
        if self._showing_hdr_popup:
            self._showing_hdr_popup = False
            self.hdr_banner.setVisible(False)

    def _check_hdr_banner(self) -> None:
        if self._is_closing:
            return
        if self._idle or self.config.video.hdr_mode == "sdr_to_hdr":
            self._hdr_banner_timer.stop()
            self._showing_hdr_popup = False
            self.hdr_banner.setVisible(False)
            return
        vp = self._current_vparams
        gamma = str(vp.get("gamma", "")).lower()
        prim = str(vp.get("primaries", "")).lower()
        is_hdr_content = gamma in ("pq", "hlg", "st2084", "arib-std-b67") or "2020" in prim
        if not is_hdr_content:
            self._hdr_banner_timer.stop()
            self._showing_hdr_popup = False
            self.hdr_banner.setVisible(False)
            return
        hdr_info = query_windows_hdr_info(int(self.winId()))
        dc = self.mpv.get_display_capabilities() if hasattr(self.mpv, "get_display_capabilities") else None
        hdr_cap = bool(dc.hdr_capable) if dc is not None else bool(hdr_info.supported)
        if not hdr_info.enabled:
            if not hdr_cap:
                if self._hdr_banner_expired:
                    self._showing_hdr_popup = False
                    self.hdr_banner.setVisible(False)
                    return
                if not self._hdr_banner_counted_for_open:
                    if int(self.config.video.hdr_popup_shown_count) >= 2:
                        self._hdr_banner_expired = True
                        self._showing_hdr_popup = False
                        self.hdr_banner.setVisible(False)
                        return
                    self.config.video.hdr_popup_shown_count = int(self.config.video.hdr_popup_shown_count) + 1
                    self._hdr_banner_counted_for_open = True
                    self.store.save(self.config)
                    self._hdr_banner_timer.start(10000)
                self._showing_hdr_popup = True
                disp_txt = f"{dc.pnp_id} · {dc.peak_nits} nits / {dc.target_contrast_option}:1" if (dc and dc.pnp_id) else "SDR display"
                msg = f"HDR video on an SDR screen ({disp_txt}). Converted to fit your panel; Shift+H changes the look."
                if self._is_ios_video_style():
                    self.hdr_banner.setVisible(False)
                    self.ios_toast.show_toast(msg, anchor_area=self._media_stack_global_rect(), auto_ms=5000)
                else:
                    self.hdr_banner.setObjectName("BannerInfo")
                    self.hdr_banner.setText(msg)
                    self.hdr_banner.setVisible(True)
                return
            if self._hdr_banner_expired:
                self._showing_hdr_popup = False
                self.hdr_banner.setVisible(False)
                return
            if not self._hdr_banner_counted_for_open:
                if int(self.config.video.hdr_popup_shown_count) >= 2:
                    self._hdr_banner_expired = True
                    self._showing_hdr_popup = False
                    self.hdr_banner.setVisible(False)
                    return
                self.config.video.hdr_popup_shown_count = int(self.config.video.hdr_popup_shown_count) + 1
                self._hdr_banner_counted_for_open = True
                self.store.save(self.config)
                self._hdr_banner_timer.start(10000)
            self._showing_hdr_popup = True
            if self._is_ios_video_style():
                self.hdr_banner.setVisible(False)
                self.ios_toast.show_toast(
                    "Windows HDR is off. HDR is tone-mapped to SDR.",
                    anchor_area=self._media_stack_global_rect(),
                    action_label="Fix",
                    auto_ms=5000,
                )
            else:
                self.hdr_banner.setObjectName("BannerWarn")
                self.hdr_banner.setText(
                    f"HDR video detected ({gamma.upper() or 'HDR'}), but Windows 'Use HDR' is OFF on this display. "
                    f"RVL is tone-mapping to SDR ({self.config.video.tone_mapping}) with dark-scene lift. "
                    "Enable Windows Settings > System > Display > Use HDR for native HDR passthrough."
                )
                self.hdr_banner.setVisible(True)
        else:
            self._hdr_banner_timer.stop()
            self._showing_hdr_popup = False
            self.hdr_banner.setVisible(False)

    def _media_stack_global_rect(self) -> QRect:
        tl = self.media_stack.mapToGlobal(QPoint(0, 0))
        return QRect(tl.x(), tl.y(), self.media_stack.width(), self.media_stack.height())

    def _is_always_on_top(self) -> bool:
        return bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

    def _is_ios_video_style(self) -> bool:
        return getattr(self.config.interface, "app_style", "windows") == "ios"

    def _music_in_front(self) -> bool:
        return self.media_stack.currentWidget() is self.audio_view

    def _effects_tokens(self) -> VideoStyleTokens:
        """Look of the effects windows and music menus: always iOS over the music player."""
        return self._current_video_tokens("ios" if self._music_in_front() else None)

    def _current_video_tokens(self, style: str | None = None) -> VideoStyleTokens:
        ic = self.config.interface
        return resolve_video_style_tokens(
            style or getattr(ic, "app_style", "windows"),
            reduce_transparency=bool(getattr(ic, "reduce_transparency", False)),
            reduce_motion=bool(getattr(ic, "reduce_motion", False)),
            is_light=False,
            backdrop=getattr(ic, "win11_backdrop", "acrylic"),
            over_video=self._video_in_front(),
        )

    def _video_in_front(self) -> bool:
        return self.media_stack.currentWidget() is self.video_surface

    def _on_view_changed(self, _index: int) -> None:
        self.frost.schedule()
        # Glass over a playing video has only a hint of the palette's colour; everywhere else it has all of it.
        if self._ui_ready and color_palette().id != RVL_BLUE:
            self._sync_app_style(apply_qss=False)

    def _should_show_ios_video_ui(self) -> bool:
        if not self._is_ios_video_style():
            return False
        if self._is_closing or not self._ui_ready or self._is_pip or self._minimal_mode or self._fs_transitioning or self.isMinimized():
            return False
        return self.media_stack.currentWidget() in (self.video_surface, self.idle_logo_view)

    def _should_show_floating_control_bar(self) -> bool:
        if self._is_ios_video_style() and self.media_stack.currentWidget() in (self.video_surface, self.idle_logo_view):
            return False
        if (
            self._is_closing
            or not self._ui_ready
            or self._is_fullscreen
            or self._is_pip
            or self._minimal_mode
            or self._fs_transitioning
            or self.isMinimized()
        ):
            return False
        if not self._idle and self.media_stack.currentWidget() is self.audio_view:
            return False
        return True

    def _should_show_menubar_host(self) -> bool:
        return (
            not self._is_closing
            and self._ui_ready
            and self.isVisible()
            and not self.isMinimized()
            and not self._is_fullscreen
            and not self._is_pip
            and not self._minimal_mode
            and not self._fs_transitioning
            and not self._should_show_ios_video_ui()
            and not self._music_in_front()  # music has its own menu button
        )

    def _sync_menubar_clearance(self, px: int) -> None:
        pad = max(0, int(px))
        if hasattr(self, "audio_view") and hasattr(self.audio_view, "_np_root_layout"):
            self.audio_view.set_top_clearance(pad)
        if hasattr(self, "library_view") and hasattr(self.library_view, "_root_layout"):
            self.library_view._root_layout.setContentsMargins(10, 10 + pad, 10, 78)
        if hasattr(self, "playlist_panel") and hasattr(self.playlist_panel, "_root_layout"):
            self.playlist_panel._root_layout.setContentsMargins(8, 8 + pad, 8, 8)
        hdr_pad = pad if self.hdr_banner.isVisible() else 0
        self._main_layout.setContentsMargins(0, hdr_pad, 0, 0)
        self._menubar_clearance_px = pad

    def _set_menubar_visible(self, visible: bool) -> None:
        want = bool(visible) and self._should_show_menubar_host()
        if want:
            area = self.centralWidget()
            if area is not None and area.width() > 0:
                tl = area.mapToGlobal(QPoint(0, 0))
                h = self._menubar_host.position_over_area(tl.x(), tl.y(), area.width())
                self._sync_menubar_clearance(h)
                if not self._menubar_host.isVisible():
                    self._menubar_host.show()
                    self._menubar_host.raise_()
        else:
            if self._menubar_host.isVisible():
                self._menubar_host.hide()
            if not self._is_closing:
                self._sync_menubar_clearance(0)

    def _sync_floating_control_bar_visibility(self) -> None:
        if self._should_show_ios_video_ui():
            self.control_bar.hide_immediately()
            self.fs_controller.hide_immediately()
            self._set_menubar_visible(False)
            self.hdr_banner.setVisible(False)
            self._show_ios_overlays(force_reposition=True)
            return
        self._hide_ios_overlays(immediate=True)
        if not self._is_fullscreen and not self._is_pip and not self._minimal_mode:
            self._set_menubar_visible(True)
        else:
            self._set_menubar_visible(False)
        if self._should_show_floating_control_bar():
            self._reposition_floating_overlays()
            if not self.control_bar.isVisible():
                self.control_bar.show()
        else:
            self._dismiss_status_popup()
            self.control_bar.hide_immediately()

    def _sync_floating_z_order(self) -> None:
        ontop = self._is_always_on_top()
        self._menubar_host.apply_video_tokens(self._current_video_tokens(), owner=self, allow_topmost=ontop)
        self.control_bar.set_always_on_top(ontop)
        if self._should_show_ios_video_ui():
            if self.ios_scrim.isVisible():
                self.ios_scrim.raise_()
            for ov in (self.ios_top_bar, self.ios_dock, self.ios_menu_capsule, self.ios_toast, self.ios_hud):
                if ov.isVisible():
                    ov.raise_()
        self.stats_overlay.set_always_on_top(self._is_fullscreen or ontop)
        self.status_popup.set_always_on_top(self._is_fullscreen or ontop)
        if hasattr(self, "music_mini_card"):
            self.music_mini_card.set_always_on_top(self._is_fullscreen or ontop)

    def _reposition_stats_overlay(self) -> None:
        if self._is_fullscreen:
            screen = self.screen() or QApplication.primaryScreen()
            area = screen.geometry() if screen else self._media_stack_global_rect()
        else:
            area = self._media_stack_global_rect()
        self.stats_overlay.position_over_area(area)

    def _position_status_popup(self, bar: Any) -> None:
        if self._is_fullscreen:
            screen = self.screen() or QApplication.primaryScreen()
            bounds = screen.geometry() if screen else None
        else:
            bounds = self._media_stack_global_rect()
        anchor = getattr(bar, "status_badge", None) or getattr(bar, "btn_chip_aud", None)
        bar_top = bar.frameGeometry().top() if (isinstance(bar, QWidget) and bar.isVisible()) else None
        if anchor is not None:
            self.status_popup.show_above_widget(anchor, bounds=bounds, clearance_top_y=bar_top, gap=18)

    def _on_status_popup_live_tick(self) -> None:
        if self._is_closing or not self.status_popup.isVisible():
            self._status_popup_timer.stop()
            return
        self._status_popup_tick += 1
        if (self._status_popup_tick % 7) == 1:
            self.mpv.poll_audio_endpoint_async()
        snap = self.mpv.get_stats_snapshot()
        prev_h = self.status_popup.height()
        self.status_popup.update_from_snapshot(snap)
        if self._active_badge_source is not None and self.status_popup.height() != prev_h:
            self._position_status_popup(self._active_badge_source)

    def _reposition_floating_overlays(self) -> None:
        if (
            self._is_closing
            or not self._ui_ready
            or self.isMinimized()
            or not self.isVisible()
            or self._is_pip
            or self._fs_transitioning
        ):
            return
        if self._should_show_ios_video_ui():
            area = (self.screen() or QApplication.primaryScreen()).geometry() if self._is_fullscreen else self._media_stack_global_rect()
            if area.width() > 0 and area.height() > 0:
                if not self.ios_scrim.is_fading_out():
                    self.ios_scrim.setGeometry(area)
                if not self.ios_top_bar.is_fading_out():
                    self.ios_top_bar.position_over_area(area)
                if not self.ios_dock.is_fading_out():
                    self.ios_dock.position_over_area(area)
                if not self.ios_menu_capsule.is_fading_out():
                    self._position_ios_menu_capsule(area)
        elif not self._is_fullscreen and not self._minimal_mode:
            central = self.centralWidget()
            if central is not None and central.width() > 0 and self._should_show_menubar_host():
                tl = central.mapToGlobal(QPoint(0, 0))
                h = self._menubar_host.position_over_area(tl.x(), tl.y(), central.width())
                self._sync_menubar_clearance(h)
            area = self._media_stack_global_rect()
            if area.width() > 0 and area.height() > 0:
                self.control_bar.position_over_area(area, bottom_margin=14, max_width=760, horizontal_pad=16)
        elif self._is_fullscreen:
            screen = self.screen() or QApplication.primaryScreen()
            if screen:
                self.fs_controller.position_over_screen(screen.geometry())
        if self.mpv.stats_visible:
            self._reposition_stats_overlay()
        if self.status_popup.isVisible() and self._active_badge_source is not None:
            self._position_status_popup(self._active_badge_source)

    def _toggle_status_popup(self, source_bar: FloatingControlBar) -> None:
        if self.status_popup.isVisible() and self._active_badge_source is source_bar:
            self._dismiss_status_popup()
            return
        self._active_badge_source = source_bar
        self._status_popup_tick = 0
        self.mpv.set_status_popup_open(True)
        self.mpv.poll_audio_endpoint_async()
        snap = self.mpv.get_stats_snapshot()
        self.status_popup.update_from_snapshot(snap)
        self._sync_floating_z_order()
        self._position_status_popup(source_bar)
        self.control_bar.set_popup_open(source_bar is self.control_bar)
        self.fs_controller.set_popup_open(source_bar is self.fs_controller)
        self._status_popup_timer.start()

    def _dismiss_status_popup(self) -> None:
        self._status_popup_timer.stop()
        self.mpv.set_status_popup_open(False)
        self._active_badge_source = None
        self.control_bar.set_popup_open(False)
        self.fs_controller.set_popup_open(False)
        if self.status_popup.isVisible():
            self.status_popup.hide()

    def _on_stats_toggled(self, visible: bool) -> None:
        if self._is_closing:
            return
        if hasattr(self, "act_stats"):
            self.act_stats.setChecked(bool(visible))
        if visible:
            snap = self.mpv.get_stats_snapshot()
            self.stats_overlay.update_snapshot(snap)
            self._sync_floating_z_order()
            self._reposition_stats_overlay()
            if self.isVisible() and not self.isMinimized() and not self._is_pip:
                self.stats_overlay.show()
                self.stats_overlay.raise_()
        else:
            self.stats_overlay.hide()

    def _on_stats_updated(self, snap: dict[str, Any]) -> None:
        if self._is_closing:
            return
        if self.mpv.stats_visible:
            self.stats_overlay.update_snapshot(snap)
            self._reposition_stats_overlay()
        self._apply_telemetry_snapshot(snap)

    def _apply_telemetry_snapshot(self, snap: dict[str, Any]) -> None:
        badge_txt = str(snap.get("collapsed_badge_text") or "No Media | SDR | - | -")
        self.control_bar.set_status_badge_text(badge_txt)
        self.fs_controller.set_status_badge_text(badge_txt)
        if hasattr(self, "ios_dock"):
            self.ios_dock.set_format_chips_from_badge(badge_txt)
            if self._duration > 0.0 and not self._idle:
                try:
                    cache_t = self.mpv.get_prop("demuxer-cache-time", 0.0)
                    if isinstance(cache_t, (int, float)) and cache_t > 0.0:
                        self.ios_dock.seek_bar.set_buffered(min(1.0, float(cache_t) / self._duration))
                except Exception:
                    pass
            dev_name = str(snap.get("device_name") or "System Default")
            is_spk = "speaker" in dev_name.lower() and "headphone" not in dev_name.lower()
            self.ios_top_bar.set_output_device_tooltip(dev_name, is_speaker=is_spk)
            item = self.playlist.current_item()
            if item:
                self.ios_top_bar.set_track_info(item.title, subtitle=badge_txt)
        if self.status_popup.isVisible():
            self.status_popup.update_from_snapshot(snap)
            if self._active_badge_source is not None:
                self._position_status_popup(self._active_badge_source)

    def _refresh_telemetry_ui(self) -> None:
        if self._is_closing or not hasattr(self, "mpv") or self._fs_transitioning:
            return
        snap = self.mpv.get_stats_snapshot()
        self._apply_telemetry_snapshot(snap)
        if self.mpv.stats_visible:
            self.stats_overlay.update_snapshot(snap)
            self._reposition_stats_overlay()

    def _update_status_badge(self) -> None:
        self._refresh_telemetry_ui()

    def _cycle_hdr_mode(self) -> None:
        """Switch between the looks that differ for the video on screen, so every press is visible."""
        cur = self.config.video.hdr_mode
        snap = self.mpv.get_stats_snapshot()
        if not snap.get("windows_hdr_enabled"):
            nxt = {"passthrough": "sdr_to_hdr", "sdr_to_hdr": "tonemap"}.get(cur, "passthrough")
        elif snap.get("is_hdr_content"):
            nxt = "auto" if cur == "tonemap" else "tonemap"
        else:
            nxt = "auto" if cur == "sdr_to_hdr" else "sdr_to_hdr"

        self.config.video.hdr_mode = nxt
        settle_video_look(self.config.video)
        self.mpv.apply_config(self.config)
        self.store.save(self.config)
        self._check_hdr_banner()
        self._refresh_telemetry_ui()
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        label = {"passthrough": "HDR", "tonemap": "SDR", "sdr_to_hdr": "SDR to HDR"}.get(nxt)
        label = label or ("HDR" if self.mpv.is_hdr_video() else "SDR")
        self.mpv.show_osd(f"{label}\n{self.mpv.picture_mode_text()}")

    def _update_sleep_inhibit(self, playing: bool) -> None:
        if not self.config.interface.inhibit_sleep or not playing:
            set_sleep_inhibition(False, False)
            return
        is_audio = self.media_stack.currentWidget() is self.audio_view
        set_sleep_inhibition(inhibit_display=not is_audio, inhibit_system=True)

    def _persist_resume_tick(self) -> None:
        """Periodic autosave: skip the resume.json rewrite + DB write when nothing moved (e.g. paused)."""
        item = self.playlist.current_item()
        if item is not None:
            snap = (item.path, round(float(self._position), 1), round(float(self._duration), 1))
            if snap == getattr(self, "_last_persisted_resume", None):
                return
        self._persist_current_resume()

    def _persist_current_resume(self) -> None:
        if self.config.interface.private_mode:
            return
        item = self.playlist.current_item()
        if item is not None and not self._idle and item.start_time is None:
            self._last_persisted_resume = (item.path, round(float(self._position), 1), round(float(self._duration), 1))
            self.playlist.record_position(item, self._position, self._duration)
            self.store.save_resume_map(self.playlist.resume_positions)
            self.db.record_history(item.path, item.title, self._position, self._duration)

    # --- Fullscreen, PiP, Library, Touch Mode, Private Mode ---

    def toggle_fullscreen(self) -> None:
        if self._is_pip:
            self.exit_pip()
        if self._is_fullscreen:
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def _schedule_fs_settle(self, gen: int) -> None:
        self._fs_settle_target_gen = gen
        self._fs_settle_timer.start(65)

    def _on_fs_settle_timeout(self) -> None:
        if self._is_closing:
            return
        if self._fs_settle_target_gen != self._fs_transition_gen:
            return
        self._fs_transitioning = False
        self.mpv.set_transitioning(False)
        if self._is_pip:
            return
        if self._is_fullscreen:
            if self._should_show_ios_video_ui():
                self.fs_controller.hide_immediately()
                self.control_bar.hide_immediately()
                self._sync_floating_z_order()
                self._show_ios_overlays(force_reposition=True)
            else:
                self._sync_floating_z_order()
                self._show_fullscreen_overlay(force_reposition=True)
            if self.mpv.stats_visible:
                self._reposition_stats_overlay()
                self.stats_overlay.show()
                self.stats_overlay.raise_()
        else:
            if not self._minimal_mode:
                self._set_menubar_visible(True)
                self._sync_bars_state()
                self._sync_floating_control_bar_visibility()
            want_pl = bool(self.config.interface.playlist_visible)
            if self.playlist_panel.isVisible() != want_pl:
                self.playlist_panel.setVisible(want_pl)
            self._sync_floating_z_order()
            self._reposition_floating_overlays()
            if self.mpv.stats_visible:
                self.stats_overlay.show()
                self.stats_overlay.raise_()
            if not self._hdr_banner_expired:
                self._hdr_banner_check_timer.start(50)

    def _on_escape(self) -> None:
        """One step back: full-screen lyrics first, then full screen."""
        if self._music_in_front() and self.audio_view.is_lyrics_focus_active():
            self.audio_view.exit_lyrics_focus()
        else:
            self.exit_fullscreen()

    def _minimize_window(self) -> None:
        self.setWindowState(self.windowState() | Qt.WindowState.WindowMinimized)  # comes back as it was

    def enter_fullscreen(self) -> None:
        if self._is_fullscreen:
            return
        self._fs_settle_timer.stop()
        self._fs_transition_gen += 1
        gen = self._fs_transition_gen

        self._is_fullscreen = True
        self.audio_view.set_fullscreen(True)
        self._fs_transitioning = True
        self.mpv.set_transitioning(True)
        self._fs_hide_timer.stop()
        self._dismiss_status_popup()
        self._was_maximized = self.isMaximized()
        self._pre_fs_geom = self.normalGeometry() if self._was_maximized else self.geometry()

        self.control_bar.hide_immediately()
        self.fs_controller.hide_immediately()
        self._hide_ios_overlays(immediate=True)
        self.setUpdatesEnabled(False)
        try:
            self._set_menubar_visible(False)
            self.playlist_panel.setVisible(False)
            self.hdr_banner.setVisible(False)

            # Multi-monitor fullscreen target selection (never alters OS refresh rate here)
            mon_pref = self.config.interface.fullscreen_monitor
            screens = QGuiApplication.screens()
            if mon_pref != "current" and mon_pref.isdigit():
                idx = int(mon_pref)
                if 0 <= idx < len(screens):
                    target_geom = screens[idx].geometry()
                    if self.geometry() != target_geom:
                        self.setGeometry(target_geom)
            self.showFullScreen()
        finally:
            self.setUpdatesEnabled(True)

        self._schedule_fs_settle(gen)

    def exit_fullscreen(self) -> None:
        if not self._is_fullscreen:
            return
        self._fs_settle_timer.stop()
        self._fs_transition_gen += 1
        gen = self._fs_transition_gen

        self._is_fullscreen = False
        self.audio_view.set_fullscreen(False)
        self._fs_transitioning = True
        self.mpv.set_transitioning(True)
        self._fs_hide_timer.stop()
        self._dismiss_status_popup()
        self.fs_controller.hide_immediately()
        self._hide_ios_overlays(immediate=True)
        self.video_surface.unsetCursor()
        self.unsetCursor()

        self.setUpdatesEnabled(False)
        try:
            if self._was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
                if self._pre_fs_geom is not None and self.geometry() != self._pre_fs_geom:
                    self.setGeometry(self._pre_fs_geom)
        finally:
            self.setUpdatesEnabled(True)

        self._schedule_fs_settle(gen)

    def _on_video_surface_resize_settled(self, _size) -> None:
        if self._is_closing:
            return
        self.video_fit.watch()
        if self._is_fullscreen and not self._fs_transitioning:
            if self._should_show_ios_video_ui():
                self.fs_controller.hide_immediately()
                if self.ios_dock.isVisible():
                    self._show_ios_overlays(force_reposition=True)
            else:
                screen = self.screen() or QApplication.primaryScreen()
                if screen:
                    self.fs_controller.position_over_screen(screen.geometry())
        elif self._is_pip and self.pip_controls.isVisible():
            self.pip_controls.sync_to_pip_window(self.geometry(), self._paused, self.config.audio.muted)
        elif not self._is_fullscreen and not self._is_pip and not self._fs_transitioning:
            self._reposition_floating_overlays()

    def _show_fullscreen_overlay(self, force_reposition: bool = False) -> None:
        if not self._is_fullscreen or self._fs_transitioning:
            return
        if self._should_show_ios_video_ui():
            self._fs_hide_timer.stop()
            self.fs_controller.hide_immediately()
            self._show_ios_overlays(force_reposition=force_reposition)
            return
        if not self._idle and self.media_stack.currentWidget() is self.audio_view:
            self.fs_controller.hide_immediately()
            return
        was_visible = self.fs_controller.isVisible()
        if not was_visible or force_reposition:
            item = self.playlist.current_item()
            self._last_fs_hud_sync_ts = time.monotonic()
            self._last_fs_hud_sync_pos = self._position
            self.fs_controller.sync_state(
                item.title if item else __app_name__,
                self._position,
                self._duration,
                self._paused,
                self.config.audio.volume,
                self.config.audio.muted,
                self.playlist.repeat_mode,
                self.playlist.shuffle,
            )
            screen = self.screen() or QApplication.primaryScreen()
            if screen:
                self.fs_controller.position_over_screen(screen.geometry())
        self.fs_controller.fade_in(120)
        if self.video_surface.cursor().shape() == Qt.CursorShape.BlankCursor:
            self.video_surface.unsetCursor()
        if self.fs_controller.is_pointer_busy():
            self._fs_hide_timer.stop()
        else:
            self._fs_hide_timer.start(max(500, self.config.interface.auto_hide_cursor_ms))

    def _on_fullscreen_mouse_leave(self) -> None:
        if self._should_show_ios_video_ui():
            return
        if not self._is_fullscreen or self._fs_transitioning:
            return
        if self.fs_controller.isVisible() and not self.fs_controller.is_pointer_busy():
            self._fs_hide_timer.start(400)

    def _hide_fullscreen_overlay(self) -> None:
        if self._is_closing or not self._is_fullscreen:
            return
        if self._should_show_ios_video_ui():
            self._fs_hide_timer.stop()
            self.fs_controller.hide_immediately()
            return
        if not self.fs_controller.is_pointer_busy():
            self.fs_controller.fade_out(250)
            self.video_surface.setCursor(Qt.CursorShape.BlankCursor)
        else:
            self._fs_hide_timer.start(max(500, self.config.interface.auto_hide_cursor_ms))

    def _on_fullscreen_mouse_move(self) -> None:
        if self._should_show_ios_video_ui():
            self._on_ios_user_activity()
            return
        if self._is_fullscreen and not self._fs_transitioning:
            self._show_fullscreen_overlay()

    def toggle_pip(self) -> None:
        if self._is_pip:
            self.exit_pip()
        else:
            self.enter_pip()

    def enter_pip(self) -> None:
        if self._is_pip:
            return
        if self._is_fullscreen:
            self.exit_fullscreen()
        self._is_pip = True
        self._pre_pip_geom = self.geometry()
        self._set_menubar_visible(False)
        self.control_bar.hide_immediately()
        self._dismiss_status_popup()
        self.stats_overlay.hide()
        self.playlist_panel.setVisible(False)
        self.hdr_banner.setVisible(False)
        self._library_active = False
        self.act_library.setChecked(False)
        self._update_media_surface_mode()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        # The library page's minimum width would otherwise force the mini player to ~860 px, past the screen edge.
        self.setMinimumSize(240, 135)
        saved_pip = self.config.interface.pip_geometry
        # Ignore a spot on an unplugged monitor, and the ~860 px wide size that older versions saved.
        if (
            len(saved_pip) == 4
            and saved_pip[2] <= 640
            and any(s.availableGeometry().contains(QRect(*saved_pip)) for s in QGuiApplication.screens())
        ):
            self.setGeometry(saved_pip[0], saved_pip[1], saved_pip[2], saved_pip[3])
        else:
            self._snap_pip_corner("bottom_right")
        self.setWindowOpacity(self.config.interface.pip_opacity)
        self.show()
        self._show_pip_controls()

    def exit_pip(self) -> None:
        if not self._is_pip:
            return
        self._is_pip = False
        g = self.geometry()
        self.config.interface.pip_geometry = [g.x(), g.y(), g.width(), g.height()]
        self.pip_controls.hide()
        self.setWindowOpacity(1.0)
        self.setWindowFlags(Qt.WindowType.Window)
        self.setMinimumSize(0, 0)
        if not self._minimal_mode:
            self._set_menubar_visible(True)
            self._sync_floating_control_bar_visibility()
        self.playlist_panel.setVisible(self.config.interface.playlist_visible)
        if self._pre_pip_geom is not None:
            self.setGeometry(self._pre_pip_geom)
        self.show()
        self._apply_win11_chrome()
        self._sync_floating_z_order()
        self._reposition_floating_overlays()
        if self.mpv.stats_visible:
            self.stats_overlay.show()
            self.stats_overlay.raise_()
        self._check_hdr_banner()

    def _show_pip_controls(self) -> None:
        if not self._is_pip:
            return
        self.pip_controls.sync_to_pip_window(self.geometry(), self._paused, self.config.audio.muted)
        self.pip_controls.show()
        self.pip_controls.raise_()

    def _set_pip_opacity(self, opacity: float) -> None:
        self.config.interface.pip_opacity = max(0.25, min(1.0, opacity))
        if self._is_pip:
            self.setWindowOpacity(self.config.interface.pip_opacity)

    def _snap_pip_corner(self, corner: str) -> None:
        scr = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        vp = self._current_vparams
        vw = int(vp.get("dw") or vp.get("w") or 16)
        vh = int(vp.get("dh") or vp.get("h") or 9)
        w = 400
        h = max(180, min(320, int(round(w * (vh / max(1, vw))))))
        margin = 18
        if corner == "top_left":
            x, y = scr.x() + margin, scr.y() + margin
        elif corner == "top_right":
            x, y = scr.right() - w - margin, scr.y() + margin
        elif corner == "bottom_left":
            x, y = scr.x() + margin, scr.bottom() - h - margin
        else:
            x, y = scr.right() - w - margin, scr.bottom() - h - margin
        self.setGeometry(x, y, w, h)
        if self._is_pip:
            self._show_pip_controls()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._is_closing or not self._ui_ready:
            return
        if self.status_popup.isVisible():
            self._dismiss_status_popup()
        if self._is_pip and self.pip_controls.isVisible():
            self.pip_controls.sync_to_pip_window(self.geometry(), self._paused, self.config.audio.muted)
        else:
            self._reposition_floating_overlays()

    def moveEvent(self, event: QMoveEvent) -> None:
        super().moveEvent(event)
        if self._is_closing or not self._ui_ready:
            return
        if window_material().active:
            self._repaint_window_material()
        self._reposition_floating_overlays()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._is_closing or not self._ui_ready:
            return
        if not getattr(self, "_screen_changed_connected", False):
            wh = self.windowHandle()
            if wh is not None:
                wh.screenChanged.connect(lambda _s: self._on_display_changed())
                self._screen_changed_connected = True
        if not self._is_fullscreen and not self._is_pip and not self._minimal_mode and not self.isMinimized():
            self._sync_bars_state()
            self._sync_floating_z_order()
            self._sync_floating_control_bar_visibility()
        # Re-apply Windows 11 Acrylic/Mica after the HWND is mapped & visible (DWM ignores/resets pre-show calls on 22H2/24H2)
        self._apply_win11_chrome()
        QTimer.singleShot(0, self._apply_win11_chrome)
        if self.mpv.stats_visible and not self.isMinimized() and not self._is_pip:
            self._reposition_stats_overlay()
            self.stats_overlay.show()
            self.stats_overlay.raise_()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._ui_ready:
            self._dismiss_status_popup()
            self._menubar_host.hide()
            self.control_bar.hide_immediately()
            self.fs_controller.hide_immediately()
            self._hide_ios_overlays(immediate=True)
            self.stats_overlay.hide()
        super().hideEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if self._is_closing or not self._ui_ready:
            return
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self._dismiss_status_popup()
                self._menubar_host.hide()
                self.control_bar.hide_immediately()
                self.fs_controller.hide_immediately()
                self._hide_ios_overlays(immediate=True)
                self.stats_overlay.hide()
            elif self.isVisible() and not self._is_pip and not self._fs_transitioning:
                self._apply_win11_chrome()
                if not self._is_fullscreen and not self._minimal_mode:
                    self._sync_floating_z_order()
                    self._sync_floating_control_bar_visibility()
                if self.mpv.stats_visible:
                    self._reposition_stats_overlay()
                    if not self.stats_overlay.isVisible():
                        self.stats_overlay.show()
                    self.stats_overlay.raise_()
        elif event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow() and self.isVisible() and not self.isMinimized() and not self._is_pip:
                self._sync_floating_control_bar_visibility()
                self._refresh_system_appearance()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if self._is_closing or not self._ui_ready:
            return False
        et = event.type()
        if et not in _WATCHED_EVENTS:  # every event of the app passes here: leave early for the many that don't matter
            return False
        if et in FROST_EVENTS and watched.isWidgetType() and watched.isWindow():
            self.frost.schedule()
        if et == QEvent.Type.Wheel and isinstance(watched, QComboBox):
            # Disable accidental scroll-wheel changes on closed dropdowns; click to pick cleanly.
            try:
                popup_open = watched.view().isVisible()
            except Exception:
                popup_open = False
            if not popup_open:
                event.ignore()
                return True
        if et == QEvent.Type.Polish and isinstance(watched, QWidget) and watched.metaObject().className() in (LIST, HINT):
            self.frosted_popups.dress(watched, watched.metaObject().className())
        elif et == QEvent.Type.Show and isinstance(watched, QDialog):
            fit_to_screen(watched)
        elif isinstance(watched, QMenu):
            if et == QEvent.Type.Polish:
                prepare_translucent_menu(watched)
            elif et == QEvent.Type.Show:
                tok = self._current_video_tokens()
                over = color_palette().id != RVL_BLUE and self._video_in_front()
                if bool(watched.property("overVideo")) != over:
                    watched.setProperty("overVideo", over)
                    watched.style().unpolish(watched)
                    watched.style().polish(watched)
                m_hwnd = int(watched.winId())
                m_key = (not tok.is_light, tok.dwm_bar_mode, tok.effective_transparency, watched.width(), watched.height(), tok.menu_radius)
                if watched.property("_rvl_menu_dwm_key") != m_key:
                    watched.setProperty("_rvl_menu_dwm_key", m_key)
                    apply_overlay_dwm_backdrop(
                        m_hwnd,
                        dark=not tok.is_light,
                        mode=tok.dwm_bar_mode,
                        corner="none" if tok.dwm_bar_mode in ("clear", "none") else "round",
                        tint_abgr=0x38FBF6F4 if tok.is_light else 0x1F16161C,
                        enabled=tok.effective_transparency,
                        extend_frame=False,
                    )
                    rad = float(tok.menu_radius) if (tok.menu_radius > 9 or tok.dwm_bar_mode == "clear") else 0.0
                    apply_rounded_window_region(m_hwnd, watched.width(), watched.height(), rad, watched.devicePixelRatioF())
        if self.status_popup.isVisible():
            if et == QEvent.Type.MouseButtonPress:
                gpos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else QCursor.pos()
                in_popup = self.status_popup.geometry().contains(gpos)
                in_ctrl_badge = self.control_bar.isVisible() and self.control_bar.status_badge.rect().contains(
                    self.control_bar.status_badge.mapFromGlobal(gpos)
                )
                in_fs_badge = self.fs_controller.isVisible() and self.fs_controller.status_badge.rect().contains(
                    self.fs_controller.status_badge.mapFromGlobal(gpos)
                )
                in_ios_chip = self.ios_dock.isVisible() and any(
                    ch.isVisible() and ch.rect().contains(ch.mapFromGlobal(gpos))
                    for ch in (self.ios_dock.btn_chip_res, self.ios_dock.btn_chip_hdr, self.ios_dock.btn_chip_aud)
                )
                if not (in_popup or in_ctrl_badge or in_fs_badge or in_ios_chip):
                    self._dismiss_status_popup()
            elif et in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) and isinstance(event, QKeyEvent):
                if event.key() == Qt.Key.Key_Escape:
                    self._dismiss_status_popup()
                    event.accept()
                    return True
        if isinstance(event, QKeyEvent) and self._should_show_ios_video_ui():
            if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                if event.key() == Qt.Key.Key_Alt:
                    self._alt_chord_used = False
                elif event.modifiers() & Qt.KeyboardModifier.AltModifier:
                    self._alt_chord_used = True
            elif (
                event.type() == QEvent.Type.KeyRelease
                and event.key() == Qt.Key.Key_Alt
                and not event.isAutoRepeat()
                and not self._alt_chord_used
            ):
                self._toggle_ios_menu_capsule()
                event.accept()
                return True
        if isinstance(event, QKeyEvent) and self._music_in_front() and self._alt_tapped(event):
            self._show_music_more_menu()
            event.accept()
            return True
        if (
            not self._is_fullscreen
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
            and self.media_stack.currentWidget() is self.audio_view
            and self.audio_view.is_lyrics_focus_active()
        ):
            self.audio_view.exit_lyrics_focus()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def _alt_tapped(self, event: QKeyEvent) -> bool:
        """True when Alt was pressed and released on its own."""
        if event.isAutoRepeat():
            return False
        if event.type() == QEvent.Type.KeyPress:
            self._alt_chord_used = event.key() != Qt.Key.Key_Alt
            return False
        if event.type() != QEvent.Type.KeyRelease or event.key() != Qt.Key.Key_Alt or self._alt_chord_used:
            return False
        self._alt_chord_used = True  # the same release reaches this filter once per receiver
        return True

    def go_home(self) -> None:
        """Leave the music player for the home screen; the song plays on."""
        self._library_active = False
        self.act_library.setChecked(False)
        self._home_active = not self._idle
        self.audio_view.exit_lyrics_focus()
        self._update_media_surface_mode()

    def show_music(self) -> None:
        self._home_active = False
        self._library_active = False
        self.act_library.setChecked(False)
        self._update_media_surface_mode()

    def toggle_library_view(self) -> None:
        show_lib = self.media_stack.currentWidget() is not self.library_view
        self._library_active = show_lib
        self.act_library.setChecked(show_lib)
        if show_lib:
            self.library_view.btn_now_playing.setVisible(not self._idle)
            self.library_view.refresh_cards()
            self.media_stack.setCurrentWidget(self.library_view)
            self._sync_floating_control_bar_visibility()
        else:
            self._update_media_surface_mode()

    def toggle_playlist(self) -> None:
        vis = not self.playlist_panel.isVisible()
        self.config.interface.playlist_visible = vis
        if not self._is_fullscreen and not self._is_pip:
            self.playlist_panel.setVisible(vis)
            self._reposition_floating_overlays()
        self.act_playlist.setChecked(vis)

    def toggle_touch_mode(self) -> None:
        self.config.interface.touch_mode = not self.config.interface.touch_mode
        self.act_touch_mode.setChecked(self.config.interface.touch_mode)
        self.touch_ctrl_audio.set_enabled(self.config.interface.touch_mode)
        self.video_surface.set_touch_mode(self.config.interface.touch_mode)
        self._apply_runtime_appearance(reapply_qss=True)
        self.mpv.show_osd("Touch Mode: ON" if self.config.interface.touch_mode else "Touch Mode: OFF")

    def toggle_private_mode(self) -> None:
        self.config.interface.private_mode = not self.config.interface.private_mode
        self.act_private_mode.setChecked(self.config.interface.private_mode)
        self._update_status_badge()
        self.mpv.show_osd("Private Mode: ON" if self.config.interface.private_mode else "Private Mode: OFF")

    def toggle_minimal_interface(self) -> None:
        self._minimal_mode = not self._minimal_mode
        self.act_minimal.setChecked(self._minimal_mode)
        if not self._is_fullscreen and not self._is_pip:
            self._set_menubar_visible(not self._minimal_mode)
            if self._minimal_mode:
                self._dismiss_status_popup()
                self.control_bar.hide_immediately()
            else:
                self._sync_floating_control_bar_visibility()

    def toggle_theatre_mode(self) -> None:
        """One-click Cinema Theatre immersion: panel-tuned video, Laptop Cinema dynamics, dimmed subs & fullscreen."""
        active = bool(getattr(self, "_theatre_mode_active", False))
        if not active:
            self._theatre_prev_state = (
                self.config.video.display_tuning_mode,
                self.config.audio.cinema_dynamic_mode,
                int(self.config.subtitles.hdr_peak_nits),
                bool(self._is_fullscreen),
            )
            self._theatre_mode_active = True
            self.config.video.display_tuning_mode = "cinema"
            self.config.audio.cinema_dynamic_mode = "laptop_cinema"
            self.config.subtitles.hdr_peak_nits = min(160, int(self.config.subtitles.hdr_peak_nits or 203))
            self.act_theatre_mode.setChecked(True)
            self.mpv.apply_config(self.config)
            if not self._is_fullscreen:
                self.toggle_fullscreen()
            self.mpv.show_osd("Theatre Mode: ON")
        else:
            self._theatre_mode_active = False
            prev = getattr(self, "_theatre_prev_state", None)
            if prev is not None:
                dt, cd, spk, was_fs = prev
                self.config.video.display_tuning_mode = dt
                self.config.audio.cinema_dynamic_mode = cd
                self.config.subtitles.hdr_peak_nits = spk
                self.mpv.apply_config(self.config)
                if not was_fs and self._is_fullscreen:
                    self.toggle_fullscreen()
            self.act_theatre_mode.setChecked(False)
            self.mpv.show_osd("Theatre Mode: OFF")
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()

    def _set_appearance_preset(self, preset_id: str) -> None:
        if preset_id == "frost":
            preset_id = "auto"  # light Frost palette retired: RVL is dark-only
        self.config.interface.appearance_preset = preset_id
        if preset_id in ("aurora", "lagoon", "sunset_vice"):
            self.config.interface.theme = "dark"
        self._apply_runtime_appearance(reapply_qss=True)
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _toggle_reduce_transparency(self) -> None:
        self.config.interface.reduce_transparency = not bool(getattr(self.config.interface, "reduce_transparency", False))
        self._apply_runtime_appearance(reapply_qss=True)
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _toggle_reduce_motion(self) -> None:
        self.config.interface.reduce_motion = not bool(getattr(self.config.interface, "reduce_motion", False))
        self._apply_runtime_appearance(reapply_qss=False)
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _on_audio_palette_changed(self, pal: LiquidThemePalette) -> None:
        if hasattr(self, "music_mini_card"):
            self.music_mini_card.apply_palette(pal)
        if hasattr(self, "idle_logo_view"):
            self.idle_logo_view.apply_palette_colors(
                base_hex=pal.canvas_base,
                accent=pal.home_glow[0],
                secondary=pal.home_glow[1],
                is_light=pal.is_light,
            )

    def _close_active_ios_popup(self) -> None:
        old = self._active_ios_popup
        self._active_ios_popup = None
        self._active_ios_popup_tag = ""
        if old is not None:
            try:
                old._dismissed_by_switch = True
                old._close_chain()
            except RuntimeError:
                pass
        if hasattr(self, "ios_menu_capsule"):
            self.ios_menu_capsule.set_active_name("")

    def _set_app_style(self, style_id: str) -> None:
        clean = "ios" if str(style_id or "").strip().lower() == "ios" else "windows"
        self.config.interface.app_style = clean
        self._dismiss_status_popup()
        self._close_active_ios_popup()
        if hasattr(self, "_app_style_actions"):
            for sid, act in self._app_style_actions.items():
                act.setChecked(sid == clean)
        if clean == "windows":
            self.video_surface.unsetCursor()
        # Re-present Effects dialog live in the newly selected style without interrupting playback
        # (the old one is dropped before restyling, so it is not restyled just to be thrown away)
        was_vis = False
        if self._effects_dialog is not None:
            was_vis = self._effects_dialog.isVisible()
            old_dlg = self._effects_dialog
            self._effects_dialog = None
            try:
                if hasattr(old_dlg, "dispose"):
                    old_dlg.dispose()
                else:
                    old_dlg.close()
                self._delete_now(old_dlg)
            except RuntimeError:
                pass
        self._apply_runtime_appearance(reapply_qss=True)
        if was_vis:
            self.open_effects_dialog(0)
        if clean == "windows":
            self._check_hdr_banner()
            if self._is_fullscreen:
                self._show_fullscreen_overlay()
        elif clean == "ios":
            self._refresh_telemetry_ui()
            self._sync_floating_z_order()
        self._sync_ui_from_config()
        self.store.save(self.config)

    def _sync_app_style(self, *, apply_qss: bool = True) -> None:
        tok = self._current_video_tokens()
        self._ios_video_tokens = tok
        self.control_bar.apply_video_tokens(tok, owner=self, allow_topmost=self._is_always_on_top())
        self._menubar_host.apply_video_tokens(tok, owner=self, allow_topmost=self._is_always_on_top())
        self.fs_controller.apply_video_tokens(tok, owner=self, allow_topmost=self._is_fullscreen or self._is_always_on_top())
        self.status_popup.apply_video_tokens(tok)
        self.stats_overlay.restyle()
        self.pip_controls.restyle()
        for ov in (self.ios_scrim, self.ios_top_bar, self.ios_dock, self.ios_menu_capsule, self.ios_toast, self.ios_hud):
            ov.apply_video_tokens(tok, allow_topmost=self._is_fullscreen or self._is_always_on_top())
        fx_tok = self._effects_tokens()
        if self._effects_dialog is not None and hasattr(self._effects_dialog, "apply_video_tokens"):
            self._effects_dialog.apply_video_tokens(fx_tok)
        if self._quick_effects is not None:
            self._quick_effects.apply_video_tokens(fx_tok)
        if self._defaults_dialog is not None:
            self._defaults_dialog.apply_video_tokens(tok)
        self._sync_floating_control_bar_visibility()

    def _position_ios_menu_capsule(self, area: QRect) -> QRect:
        left_w = max(0, self.ios_top_bar.title_cap.sizeHint().width())
        right_w = max(0, self.ios_top_bar.right_cap.sizeHint().width())
        return self.ios_menu_capsule.position_over_area(
            area, left_reserved=left_w, right_reserved=right_w
        )

    def _show_ios_overlays(self, *, force_reposition: bool = False) -> None:
        if not self._should_show_ios_video_ui():
            return
        area = (self.screen() or QApplication.primaryScreen()).geometry() if self._is_fullscreen else self._media_stack_global_rect()
        if area.width() <= 0 or area.height() <= 0:
            return
        if force_reposition or not self.ios_dock.isVisible():
            item = self.playlist.current_item()
            if self._idle or item is None:
                self.ios_top_bar.set_track_info(
                    __app_name__,
                    "Drop a video, audio file, folder, or disc to play",
                    clear_thumb=True,
                )
            else:
                self.ios_top_bar.set_track_info(item.title)
            self.ios_scrim.setGeometry(area)
            r_top = self.ios_top_bar.position_over_area(area)
            r_dock = self.ios_dock.position_over_area(area)
            r_menu = self._position_ios_menu_capsule(area)
            self.ios_scrim.fade_in_slide(area, slide_dy=0, duration_ms=190)
            self.ios_top_bar.fade_in_slide(r_top, slide_dy=-8, duration_ms=200)
            self.ios_dock.fade_in_slide(r_dock, slide_dy=8, duration_ms=200)
            self.ios_menu_capsule.fade_in_slide(r_menu, slide_dy=-6, duration_ms=200)
            # Explicitly stack interactive glass capsules ABOVE the scrim so clicks are never blocked
            self.ios_scrim.raise_()
            self.ios_top_bar.raise_()
            self.ios_dock.raise_()
            self.ios_menu_capsule.raise_()
            spd = float(self.mpv.get_prop("speed", 1.0) or 1.0) if hasattr(self, "mpv") else 1.0
            self.ios_dock.sync_state(
                pos=self._position,
                dur=self._duration,
                paused=self._paused,
                volume=self.config.audio.volume,
                muted=self.config.audio.muted,
                speed=spd,
                fullscreen=self._is_fullscreen,
            )
        if self.video_surface.cursor().shape() == Qt.CursorShape.BlankCursor:
            self.video_surface.unsetCursor()
        if self._idle:
            self._ios_hide_timer.stop()
        else:
            self._ios_hide_timer.start(2500)

    def _hide_ios_overlays(self, *, immediate: bool = False) -> None:
        if immediate:
            self._ios_hide_timer.stop()
            self._close_active_ios_popup()
            for ov in (self.ios_scrim, self.ios_top_bar, self.ios_dock, self.ios_menu_capsule, self.ios_toast, self.ios_hud):
                ov.hide_immediately()
            if not self._is_ios_video_style():
                self.video_surface.unsetCursor()
            return
        if (
            (self._active_ios_popup is not None and self._active_ios_popup.isVisible())
            or self.status_popup.isVisible()
            or self.ios_dock.is_pointer_busy()
            or self.ios_top_bar.underMouse()
            or self.ios_menu_capsule.underMouse()
        ):
            self._ios_hide_timer.start(2500)
            return
        self.ios_scrim.fade_out_slide(slide_dy=0, duration_ms=200)
        self.ios_top_bar.fade_out_slide(slide_dy=-8, duration_ms=200)
        self.ios_dock.fade_out_slide(slide_dy=8, duration_ms=200)
        self.ios_menu_capsule.fade_out_slide(slide_dy=-6, duration_ms=200)
        if self._should_show_ios_video_ui():
            self.video_surface.setCursor(Qt.CursorShape.BlankCursor)

    def _on_ios_user_activity(self) -> None:
        if self._should_show_ios_video_ui():
            self._show_ios_overlays()

    def _toggle_ios_menu_capsule(self) -> None:
        if self.ios_menu_capsule.isVisible() and not self.ios_menu_capsule.is_fading_out():
            self.ios_menu_capsule.fade_out_slide(slide_dy=-6, duration_ms=160)
        else:
            area = (self.screen() or QApplication.primaryScreen()).geometry() if self._is_fullscreen else self._media_stack_global_rect()
            r = self._position_ios_menu_capsule(area)
            self.ios_menu_capsule.fade_in_slide(r, slide_dy=-6, duration_ms=170)
            self.ios_menu_capsule.raise_()

    def _on_ios_popup_closed(self, pop: IosGlassMenuPopup) -> None:
        if self._active_ios_popup is pop:
            if not getattr(pop, "_dismissed_by_action", False) and not getattr(pop, "_dismissed_by_switch", False):
                self._last_ios_popup_closed = (self._active_ios_popup_tag, time.monotonic())
            self._active_ios_popup = None
            self._active_ios_popup_tag = ""
            self.ios_menu_capsule.set_active_name("")
        pop.deleteLater()

    def _should_skip_reopen_ios_popup(self, tag: str) -> bool:
        if self._active_ios_popup is not None and self._active_ios_popup_tag == tag:
            self._close_active_ios_popup()
            return True
        prev_tag, prev_ts = self._last_ios_popup_closed
        if prev_tag == tag and (time.monotonic() - prev_ts) < 0.25:
            self._last_ios_popup_closed = ("", 0.0)
            return True
        return False

    def _skip(self, direction: int) -> None:
        self._seek_relative_with_hud(direction * self.config.interface.skip_seconds)

    def _seek_relative_with_hud(self, delta_sec: float) -> None:
        self.mpv.seek_relative(delta_sec)
        if self._should_show_ios_video_ui():
            txt = f"+{int(delta_sec)}s" if delta_sec > 0 else f"{int(delta_sec)}s"
            ico = f"seek_{'fwd' if delta_sec > 0 else 'back'}_{abs(int(delta_sec))}"
            self.ios_hud.show_hud(txt, ico, self._media_stack_global_rect(), align="right" if delta_sec > 0 else "left")

    def _show_ios_output_device_popup(self) -> None:
        tag = "output"
        if self._should_skip_reopen_ios_popup(tag):
            return
        self._close_active_ios_popup()
        pop = IosGlassMenuPopup(self, title="Audio Output Device")
        pop.apply_video_tokens(self._ios_video_tokens)
        pop.about_to_close.connect(lambda p=pop: self._on_ios_popup_closed(p))
        cur = self.config.audio.device
        for dev in self.mpv.get_audio_devices():
            name = dev["name"]
            desc = dev["description"] or name
            pop.add_item("headphones" if "headphone" in desc.lower() else "speaker", desc, callback=lambda n=name: self._select_audio_device(n), checked=(cur == name))
        self._active_ios_popup = pop
        self._active_ios_popup_tag = tag
        gp = self.ios_top_bar.btn_output.mapToGlobal(QPoint(-140, self.ios_top_bar.btn_output.height() + 8))
        pop.show_animated(gp)
        pop.raise_()

    def _show_ios_speed_popup(self) -> None:
        tag = "speed"
        if self._should_skip_reopen_ios_popup(tag):
            return
        self._close_active_ios_popup()
        pop = IosGlassMenuPopup(self, title="Playback Speed")
        pop.apply_video_tokens(self._ios_video_tokens)
        pop.about_to_close.connect(lambda p=pop: self._on_ios_popup_closed(p))
        cur_spd = float(self.mpv.get_prop("speed", 1.0) or 1.0)
        keep_p = bool(self.mpv.get_prop("audio-pitch-correction", True))
        pop.add_speed_grid(
            cur_spd,
            keep_p,
            lambda s: self._set_speed(s),
            lambda kp: self.mpv.set_prop("audio-pitch-correction", bool(kp)),
        )
        self._active_ios_popup = pop
        self._active_ios_popup_tag = tag
        pop.adjustSize()
        gp = self.ios_dock.btn_speed.mapToGlobal(QPoint(-100, -pop.sizeHint().height() - 10))
        pop.show_animated(gp)
        pop.raise_()

    def _toggle_ios_status_popup(self) -> None:
        if self.status_popup.isVisible() and self._active_badge_source is self.ios_dock:
            self._dismiss_status_popup()
            return
        self._active_badge_source = self.ios_dock  # type: ignore[assignment]
        self._status_popup_tick = 0
        self.mpv.set_status_popup_open(True)
        self.mpv.poll_audio_endpoint_async()
        snap = self.mpv.get_stats_snapshot()
        self.status_popup.update_from_snapshot(snap)
        area = (self.screen() or QApplication.primaryScreen()).geometry() if self._is_fullscreen else self._media_stack_global_rect()
        dock_top = self.ios_dock.frameGeometry().top() if self.ios_dock.isVisible() else None
        self.status_popup.show_above_widget(self.ios_dock.btn_chip_aud, bounds=area, clearance_top_y=dock_top, gap=18)
        self._status_popup_timer.start()

    def _open_ios_menu_by_name(self, name: str, *, anchor: QWidget | None = None, snapshot_only: bool = False) -> None:
        tag = f"menu:{name.lower()}"
        if not snapshot_only and self._should_skip_reopen_ios_popup(tag):
            return
        self._close_active_ios_popup()
        pop = IosGlassMenuPopup(self)
        pop.apply_video_tokens(self._ios_video_tokens)
        pop.about_to_close.connect(lambda p=pop: self._on_ios_popup_closed(p))
        self.ios_menu_capsule.set_active_name(name)
        if name == "Playback":
            pop.add_item("play" if self._paused else "pause", "Play / Pause", "Space", self.toggle_play_pause)
            pop.add_item("stop", "Stop", "X", self.stop_playback)
            pop.add_item("prev", "Previous", "P", self.play_previous)
            pop.add_item("next", "Next", "N", self.play_next)
            pop.add_separator()
            pop.add_header("FRAME")
            pop.add_item("next", "Frame Step Forward", "W", self.mpv.frame_step)
            pop.add_item("prev", "Frame Step Backward", "E", self.mpv.frame_back_step)
            pop.add_item("gauge", "Speed", "", submenu_builder=lambda: self._build_ios_speed_submenu())
            pop.add_separator()
            pop.add_header("LOOP & TRIM")
            pop.add_item("repeat", "Toggle A-B Loop", "", lambda: self.mpv.toggle_ab_loop())
            pop.add_trim_pair(self.set_trim_mark_in, self.set_trim_mark_out)
            pop.add_item("clock", "Jump to Time...", "Ctrl T", self.open_goto_dialog)
        else:
            # Mirror exact existing QMenu actions (including nested submenus like App Style, Theme, Tracks)
            for act in self._menu_bar.actions():
                if act.text().replace("&", "").strip().lower() == name.lower() and act.menu() is not None:
                    self._populate_ios_popup_from_qmenu(pop, act.menu())
                    break
        self._active_ios_popup = pop
        self._active_ios_popup_tag = tag
        if anchor is not None:
            gp = anchor.mapToGlobal(QPoint(0, anchor.height() + 8))
        else:
            gp = self.ios_menu_capsule.mapToGlobal(QPoint(12, self.ios_menu_capsule.height() + 8))
        if not snapshot_only:
            pop.show_animated(gp)
            pop.raise_()
        else:
            pop.setWindowFlags(
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint
            )
            pop.reset_dwm_key()
            pop.move(pop.clamp_to_screen(gp))
            pop.show()

    def _populate_ios_popup_from_qmenu(self, pop: IosGlassMenuPopup, qmenu: QMenu) -> None:
        try:
            qmenu.aboutToShow.emit()
        except Exception:
            pass
        for sub in qmenu.actions():
            if not sub.isVisible():
                continue
            if sub.isSeparator():
                pop.add_separator()
            elif sub.text():
                lbl = re.sub(r"&(\S)", r"\1", sub.text())  # "&File" → "File", "A && B" and "A & B" → "A & B"
                ico = str(sub.property("icon_name") or "")
                child_menu = sub.menu()
                if child_menu is not None:
                    pop.add_item(
                        ico,
                        lbl,
                        "",
                        checked=False,
                        enabled=sub.isEnabled(),
                        submenu_builder=lambda m=child_menu, t=lbl: self._build_ios_submenu_from_qmenu(m, t),
                    )
                else:
                    pop.add_item(ico, lbl, sub.shortcut().toString(), sub.trigger, checked=sub.isChecked(), enabled=sub.isEnabled())

    def _build_ios_submenu_from_qmenu(self, qmenu: QMenu, title: str = "") -> IosGlassMenuPopup:
        sub = IosGlassMenuPopup(self, title=title)
        sub.apply_video_tokens(self._ios_video_tokens)
        self._populate_ios_popup_from_qmenu(sub, qmenu)
        return sub

    def _build_ios_speed_submenu(self) -> IosGlassMenuPopup:
        sub = IosGlassMenuPopup(self, title="Speed")
        sub.apply_video_tokens(self._ios_video_tokens)
        cur_spd = float(self.mpv.get_prop("speed", 1.0) or 1.0)
        keep_p = bool(self.mpv.get_prop("audio-pitch-correction", True))
        sub.add_speed_grid(cur_spd, keep_p, self._set_speed, lambda kp: self.mpv.set_prop("audio-pitch-correction", bool(kp)))
        return sub

    def _apply_runtime_appearance(self, *, reapply_qss: bool = True) -> None:
        ic = self.config.interface
        set_force_transparency(bool(getattr(ic, "force_transparency", False)))
        set_look_choices(ic.accent_color, ic.glass_solidity, ic.color_palette)
        # Dark-only: the retired Frost light palette falls back to Auto.
        if getattr(ic, "appearance_preset", "auto") == "frost":
            ic.appearance_preset = "auto"
        pal = self.audio_view.apply_appearance(
            preset_id=getattr(ic, "appearance_preset", "auto"),
            reduce_transparency=bool(getattr(ic, "reduce_transparency", False)),
            reduce_motion=bool(getattr(ic, "reduce_motion", False)),
        )
        if reapply_qss:
            app = QApplication.instance()
            if isinstance(app, QApplication):
                self._drop_closed_effects()
                # Restyling sends several events per widget; running them all through our Python
                # filter only slows the switch down.
                app.removeEventFilter(self)
                try:
                    self._reapply_theme(app, ic, pal)
                finally:
                    app.installEventFilter(self)
        self._apply_win11_chrome()
        self._sync_app_style(apply_qss=False)

    @staticmethod
    def _delete_now(widget: QWidget) -> None:
        """deleteLater() alone runs after the restyle, which would still spend seconds on the doomed widgets."""
        widget.deleteLater()
        QApplication.sendPostedEvents(widget, int(QEvent.Type.DeferredDelete))

    def _drop_closed_effects(self) -> None:
        """Free the closed effects windows (rebuilt from config when opened): they hold most of RVL's widgets."""
        if self._effects_dialog is not None and not self._effects_dialog.isVisible():
            old, self._effects_dialog = self._effects_dialog, None
            backing = getattr(old, "_backing_dlg", None)
            if hasattr(old, "dispose"):
                old.dispose()
            if backing is not None:
                self._delete_now(backing)
            self._delete_now(old)
        if self._quick_effects is not None and self._quick_effects.isVisible():
            return
        for dlg in (self._quick_effects, self._quick_eq_backing):
            if dlg is not None:
                self._delete_now(dlg)
        self._quick_effects = None
        self._quick_eq_backing = None

    @staticmethod
    def _reapply_theme(app: QApplication, ic, pal) -> None:
        apply_theme(
            app,
            ic.theme,
            ic.win11_backdrop,
            ic.touch_mode,
            app_style=getattr(ic, "app_style", "windows"),
            appearance_preset=getattr(ic, "appearance_preset", "auto"),
            reduce_transparency=bool(getattr(ic, "reduce_transparency", False)),
            reduce_motion=bool(getattr(ic, "reduce_motion", False)),
            album_blobs=list(pal.blobs),
            album_accent=pal.accent,
        )

    # --- Defaults Menu & Startup Default Player ---

    def _current_playback_snapshot(self) -> dict[str, Any]:
        spd = float(self.mpv.get_prop("speed", 1.0) or 1.0) if hasattr(self, "mpv") else 1.0
        kp = bool(self.mpv.get_prop("audio-pitch-correction", True)) if hasattr(self, "mpv") else True
        return {
            "speed": round(spd, 2),
            "keep_pitch": kp,
            "repeat_mode": str(self.playlist.repeat_mode),
            "shuffle": bool(self.playlist.shuffle),
        }

    def _apply_start_playback(self) -> None:
        """Speed, repeat and shuffle RVL opens with: from the chosen setup, else the plain start speed."""
        ic = self.config.interface
        pb = ic.setups.get(ic.start_setup, {}).get("playback") if ic.start_setup else None
        if isinstance(pb, dict):
            self._apply_playback_values(pb)
        elif ic.start_speed != 1.0:
            self._set_speed(ic.start_speed)

    def _apply_playback_values(self, pb: dict[str, Any]) -> None:
        try:
            self._set_speed(float(pb.get("speed", 1.0)))
        except (TypeError, ValueError):
            pass
        self.mpv.set_prop("audio-pitch-correction", bool(pb.get("keep_pitch", True)))
        if pb.get("repeat_mode") in ("off", "one", "all"):
            self.playlist.repeat_mode = self.config.playlist.repeat_mode = str(pb["repeat_mode"])
        if "shuffle" in pb:
            self.playlist.set_shuffle(bool(pb["shuffle"]))
            self.config.playlist.shuffle = bool(pb["shuffle"])

    def open_first_screen(self) -> None:
        """What RVL shows when it is opened without a file (Defaults > When RVL Opens)."""
        ic = self.config.interface
        if self._is_closing or not self._idle:
            return
        if ic.start_view == "library":
            if self.media_stack.currentWidget() is not self.library_view:
                self.toggle_library_view()
        elif ic.start_view == "last" and not ic.private_mode:
            allowed = self.config.playlist.network_folders
            last = next((p for p in self._last_played_paths() if (allowed or not is_network_folder_path(p)) and Path(p).is_file()), "")
            if not last:
                return
            idx = next((i for i, it in enumerate(self.playlist.items) if it.path == last), -1)
            if idx >= 0:
                self.play_index(idx)
            else:
                self.open_external_targets([last], replace=False)

    def _last_played_paths(self) -> list[str]:
        played = [h.path for h in self.db.get_recent_history(20)]
        return list(dict.fromkeys([*played, *self.config.interface.recent_files]))

    def open_defaults_dialog(self, page: str = "") -> None:
        from rvl.ui.dialogs.defaults_dialog import PAGES, DefaultsDialog

        if self._defaults_dialog is None:
            self._defaults_dialog = DefaultsDialog(
                self, tokens=self._current_video_tokens(), page=PAGES.index(page) if page in PAGES else 0
            )
        if page in PAGES:
            self._defaults_dialog.show_page(PAGES.index(page))
        self._defaults_dialog.show()
        self._defaults_dialog.raise_()
        self._defaults_dialog.activateWindow()

    def _add_choices(self, menu: QMenu, items: Any, current: Callable[[], Any], choose: Callable[[Any], None]) -> None:
        group = QActionGroup(menu)
        for value, label in items:
            act = menu.addAction(label, lambda checked=False, v=value: choose(v))
            act.setCheckable(True)
            group.addAction(act)
            self._choice_actions.append((act, lambda v=value: current() == v))

    def _sync_choice_actions(self) -> None:
        for act, is_on in self._choice_actions:
            on = is_on()
            group = act.actionGroup()
            if group is not None and not on and act.isChecked():
                group.setExclusive(False)  # lets a value that is not in the list leave every line unticked
                act.setChecked(False)
                group.setExclusive(True)
            elif on:
                act.setChecked(True)

    def _keep_choice(self, text: str = "") -> None:
        self.store.save(self.config)
        self._sync_ui_from_config()
        if text:
            self.mpv.show_osd(text)

    def _set_window_choice(self, choice: str) -> None:
        set_window_choice(self.config.interface, choice)
        self._keep_choice(f"RVL will open: {dict(WINDOW_CHOICES)[choice]}")

    def _set_start_view(self, view: str) -> None:
        self.config.interface.start_view = view
        self._keep_choice(f"RVL will open with: {dict(VIEW_CHOICES)[view]}")

    def _set_resume_choice(self, mode: str) -> None:
        self.config.interface.resume_playback = mode
        self._keep_choice(dict(RESUME_CHOICES)[mode])

    def _set_end_choice(self, choice: str) -> None:
        set_end_choice(self.config, choice)
        self.playlist.repeat_mode = self.config.playlist.repeat_mode
        self._keep_choice(f"When something ends: {dict(END_CHOICES)[choice]}")

    def _set_skip_seconds(self, seconds: int) -> None:
        self.config.interface.skip_seconds = int(seconds)
        self._keep_choice(f"Skip length: {seconds} seconds")

    def _set_volume_step(self, step: int) -> None:
        self.config.interface.volume_step = int(step)
        self._keep_choice(f"Volume step: {step}%")

    def _set_color_palette(self, palette_id: str) -> None:
        """One click changes the whole look. A highlight colour or glow the user picked stays on top."""
        self.config.interface.color_palette = palette_by_id(palette_id).id
        self._apply_look_choices()

    def _set_accent_color(self, value: str) -> None:
        self.config.interface.accent_color = value
        self._apply_look_choices()

    def pick_accent_color(self, parent: QWidget | None = None) -> None:
        c = QColorDialog.getColor(QColor(accent_hex(self.config.interface.app_style)), parent or self, "Highlight color")
        if c.isValid():
            self._set_accent_color(c.name().upper())

    def _set_glass_solidity(self, value: int) -> None:
        self.config.interface.glass_solidity = int(value)
        self._apply_look_choices()

    def _apply_look_choices(self) -> None:
        self._apply_runtime_appearance(reapply_qss=True)
        self._sync_ui_from_config()
        if self._defaults_dialog is not None and self._defaults_dialog.isVisible():
            self._defaults_dialog.refresh()  # its circles show the choice, also when it was made in a menu
        self.store.save(self.config)

    def _refresh_open_effects(self) -> None:
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        if self._quick_effects is not None and self._quick_effects.isVisible():
            self._quick_effects.refresh_from_config()

    def _populate_setups_menu(self) -> None:
        m = self._setups_menu
        m.clear()
        for name in self.config.interface.setups:
            m.addAction(name.replace("&", "&&"), lambda checked=False, n=name: self.use_setup(n))
        if self.config.interface.setups:
            m.addSeparator()
        m.addAction("Save or Change Setups...", lambda: self.open_defaults_dialog("My setups"))

    def save_setup(self, name: str, parts: list[str] | None = None) -> None:
        self.config.interface.setups[name] = capture_setup(self.config, self._current_playback_snapshot(), parts)
        self._keep_choice(f"Saved setup: {name}")

    def use_setup(self, name: str) -> None:
        ic = self.config.interface
        style = ic.app_style
        used = apply_setup(self.config, name)
        if not used:
            self.mpv.show_osd("This setup is empty")
            return
        if "sound" in used and not self.config.audio.content_auto_mode:
            self.config.audio.user_tuned = True  # keep this sound after a restart too
        if "playback" in used:
            self._apply_playback_values(ic.setups[name]["playback"])
        self._on_live_config_updated()
        if "look" in used:
            self._set_app_style(ic.app_style) if ic.app_style != style else self._apply_look_choices()
        self._refresh_open_effects()
        self.mpv.show_osd(f"Setup: {name}")

    def reset_defaults_area(self, area: str) -> None:
        areas = [a for a, _t, _h in RESET_AREAS] if area == "all" else [area]
        ic = self.config.interface
        style = ic.app_style
        for a in areas:
            reset_area(self.config, a)
        if "opening" in areas:
            self._apply_playback_values({"repeat_mode": self.config.playlist.repeat_mode, "shuffle": self.config.playlist.shuffle})
        if "controls" in areas:
            self._rebuild_shortcuts()
            self.touch_ctrl_audio.set_enabled(ic.touch_mode)
            self.video_surface.set_touch_mode(ic.touch_mode)
        self._on_live_config_updated()
        if "look" in areas:
            self._set_app_style(ic.app_style) if ic.app_style != style else self._apply_look_choices()
        self._refresh_open_effects()
        self.mpv.show_osd("Back to original")

    def _toggle_start_fullscreen(self, checked: bool) -> None:
        self.config.interface.start_fullscreen = bool(checked)
        self.store.save(self.config)
        self._sync_ui_from_config()
        self.mpv.show_osd("Start in fullscreen: ON" if checked else "Start in fullscreen: OFF")

    def _toggle_ask_default_player(self, checked: bool) -> None:
        self.config.interface.ask_default_player = bool(checked)
        self.store.save(self.config)
        self.mpv.show_osd("Default player prompt: ON" if checked else "Default player prompt: OFF")

    def _maybe_prompt_default_player(self) -> None:
        import os

        if self._is_closing or not self.isVisible():
            return
        if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        if not bool(getattr(self.config.interface, "ask_default_player", True)):
            return
        from rvl.engine.default_player import get_default_player_status

        st = get_default_player_status()
        if st["video_default"] and st["audio_default"]:
            return
        self.open_default_player_dialog(from_startup=True)

    def open_default_player_dialog(self, *, from_startup: bool = False) -> None:
        from rvl.ui.dialogs.default_player_dialog import DefaultPlayerDialog

        dlg = DefaultPlayerDialog(self, show_dont_ask=from_startup)
        res = dlg.exec()
        dont_ask = dlg.dont_ask_again()
        dlg.deleteLater()
        if dont_ask:
            self.config.interface.ask_default_player = False
            self._sync_ui_from_config()
            self.store.save(self.config)
        elif res == DefaultPlayerDialog.DialogCode.Accepted and dlg.did_register:
            self.mpv.show_osd("RVL registered in Windows Default Apps")

    # --- Audio / Video / Subtitle Quick Actions ---

    def _subtitle_active_area(self) -> tuple[float, float, float, float]:
        """Return (left, top, width, height) in VideoSurface logical px where libmpv lays out subtitles."""
        W = float(max(1, int(self.video_surface.width())))
        H = float(max(1, int(self.video_surface.height())))
        if self.config.subtitles.place_in_black_bars or not hasattr(self, "mpv"):
            return (0.0, 0.0, W, H)
        od = self.mpv.get_prop("osd-dimensions", None)
        if not isinstance(od, dict):
            return (0.0, 0.0, W, H)
        try:
            ow = float(od.get("w") or 0.0)
            oh = float(od.get("h") or 0.0)
            if ow <= 0.0 or oh <= 0.0:
                return (0.0, 0.0, W, H)
            mt = max(0.0, float(od.get("mt") or 0.0)) * (H / oh)
            mb = max(0.0, float(od.get("mb") or 0.0)) * (H / oh)
            ml = max(0.0, float(od.get("ml") or 0.0)) * (W / ow)
            mr = max(0.0, float(od.get("mr") or 0.0)) * (W / ow)
            aw = max(40.0, W - ml - mr)
            ah = max(40.0, H - mt - mb)
            return (ml, mt, aw, ah)
        except (TypeError, ValueError):
            return (0.0, 0.0, W, H)

    def _is_active_sub_image(self) -> bool:
        if not hasattr(self, "mpv"):
            return False
        tracks = self.mpv.get_prop("track-list", []) or []
        if not isinstance(tracks, (list, tuple)):
            return False
        for t in tracks:
            if isinstance(t, dict) and t.get("type") == "sub" and t.get("selected"):
                return bool(t.get("image"))
        return False

    def _is_point_on_subtitle_caption(self, x: int, y: int) -> bool:
        """Return True when pointer (x, y) lies inside the active subtitle caption band (DPI & letterbox aware)."""
        if self._idle or not self.config.subtitles.visibility:
            return False
        sid = self.mpv.get_prop("sid", "no") if hasattr(self, "mpv") else "no"
        if sid in (None, False, "no", "", 0):
            return False
        W = max(1, int(self.video_surface.width()))
        H = max(1, int(self.video_surface.height()))
        if x < 0 or x > W or y < 0 or y > H:
            return False

        area_l, area_t, area_w, area_h = self._subtitle_active_area()
        pos_y = max(0.0, min(150.0, float(self.config.subtitles.pos_y)))
        font_sz = max(12.0, float(self.config.subtitles.font_size))
        sub_scale = max(0.3, min(3.0, float(getattr(self.config.subtitles, "sub_scale", 1.0) or 1.0)))
        sub_txt = str(self.mpv.get_prop("sub-text", "") or "").strip() if hasattr(self, "mpv") else ""
        lines = [ln for ln in sub_txt.splitlines() if ln.strip()] if sub_txt else []
        line_count = min(4, max(1, len(lines))) if lines else 2
        eff_line_h = max(24.0, (font_sz * sub_scale / 720.0) * float(H) * 1.48)
        band_h = max(68.0, min(area_h * 0.45, eff_line_h * line_count + 40.0))

        # Exact libmpv formula verified against pixel captures:
        # caption_bottom = area_t + (pos_y / 100) * (area_h - margin_y_px)
        margin_y_px = max(0.0, (float(self.config.subtitles.margin_y) / 720.0) * float(H))
        usable_h = max(24.0, area_h - margin_y_px)
        caption_bottom = area_t + (pos_y / 100.0) * usable_h
        caption_bottom = max(area_t + min(band_h * 0.5, area_h * 0.5), min(float(H), caption_bottom))
        caption_top = max(0.0, caption_bottom - band_h)
        # Generous vertical grab margin (±18 px) so captions near top/bottom are effortless to catch
        hit_top = max(0.0, caption_top - 18.0)
        hit_bot = min(float(H), caption_bottom + 18.0)

        max_chars = max((len(ln) for ln in lines), default=36)
        span_frac = min(0.92, max(0.58 if not lines else 0.48, (max_chars * (font_sz * sub_scale * 0.58)) / max(320.0, area_w * 0.85)))
        x_pad = (1.0 - span_frac) * 0.5 * area_w
        hit_l = area_l + x_pad
        hit_r = area_l + area_w - x_pad
        return (hit_l <= float(x) <= hit_r) and (hit_top <= float(y) <= hit_bot)

    def _on_wheel_volume(self, delta: int) -> None:
        step = self.config.interface.volume_step
        self._adjust_volume(step if delta > 0 else -step)
        if self._should_show_ios_video_ui():
            vol_i = int(round(self.config.audio.volume))
            self.ios_hud.show_hud(f"{vol_i}%", "mute" if self.config.audio.muted or vol_i == 0 else "volume", self._media_stack_global_rect(), align="center")

    def _on_ctrl_wheel_sub_size(self, delta: int, x: int | None = None, y: int | None = None) -> None:
        if x is not None and y is not None and not self._is_point_on_subtitle_caption(int(x), int(y)):
            return
        slot = "Ctrl+WHEEL_UP" if delta > 0 else "Ctrl+WHEEL_DOWN"
        default_action = "sub_size_up" if delta > 0 else "sub_size_down"
        action_id = self.config.mouse_bindings.get(slot, default_action)
        if action_id and action_id != "none":
            self._dispatch_action_id(action_id)

    def _flush_sub_config_save(self) -> None:
        if self._is_closing:
            return
        self.store.save(self.config)

    def _adjust_sub_font_size(self, delta: float) -> None:
        if self._is_active_sub_image():
            step = 0.05 if delta > 0 else -0.05
            new_sc = round(max(0.3, min(3.0, float(getattr(self.config.subtitles, "sub_scale", 1.0) or 1.0) + step)), 2)
            self.config.subtitles.sub_scale = new_sc
            self.mpv.set_prop("sub-scale", new_sc)
            self.mpv.show_osd(f"Subtitle Scale: {int(round(new_sc * 100))}%")
        else:
            new_sz = round(max(12.0, min(120.0, float(self.config.subtitles.font_size) + float(delta))), 1)
            self.config.subtitles.font_size = new_sz
            self.mpv.set_prop("sub-font-size", new_sz)
            self.mpv.show_osd(f"Subtitle Size: {int(round(new_sz))} px")
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self._sub_save_timer.start()

    def _on_subtitle_drag_delta(self, frac_dy: float) -> None:
        H = float(max(120, int(self.video_surface.height())))
        _al, _at, _aw, area_h = self._subtitle_active_area()
        margin_y_px = max(0.0, (float(self.config.subtitles.margin_y) / 720.0) * H)
        usable_h = max(120.0, area_h - margin_y_px)
        new_pos = max(0.0, min(150.0, float(self.config.subtitles.pos_y) + float(frac_dy) * (H / usable_h) * 100.0))
        self.config.subtitles.pos_y = new_pos
        self.mpv.set_prop("sub-pos", new_pos)
        pct = int(round(new_pos))
        if pct != self._last_sub_pos_osd_pct:
            self._last_sub_pos_osd_pct = pct
            self.mpv.show_osd(f"Subtitle Vertical Pos: {pct}%")

    def _set_sub_pos(self, pos_y: float) -> None:
        new_pos = round(max(0.0, min(150.0, float(pos_y))), 2)
        self.config.subtitles.pos_y = new_pos
        self.mpv.set_prop("sub-pos", new_pos)
        pct = int(round(new_pos))
        self._last_sub_pos_osd_pct = pct
        self.mpv.show_osd(f"Subtitle Vertical Pos: {pct}%")
        self._on_subtitle_drag_ended()

    def _on_subtitle_drag_ended(self) -> None:
        self.config.subtitles.pos_y = round(
            max(0.0, min(150.0, float(self.config.subtitles.pos_y))), 2
        )
        self._last_sub_pos_osd_pct = None
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.store.save(self.config)

    def _on_volume_slider(self, val: int) -> None:
        self.mpv.set_volume(float(val))
        is_bp = self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect"
        if is_bp:
            self.config.audio.volume = 100.0
        elif self.config.audio.link_windows_volume and not self.config.audio.wasapi_exclusive:
            set_process_windows_session_volume(min(1.0, val / 100.0))
        self._sync_bars_state()

    def _adjust_volume(self, delta: int) -> None:
        new_vol = max(0, min(200, int(round(self.config.audio.volume + delta))))
        self.vol_slider.setValue(new_vol)

    def _adjust_brightness_step(self, delta: int) -> None:
        self.config.video.brightness = max(-100.0, min(100.0, self.config.video.brightness + delta))
        self.mpv.set_prop("brightness", self.config.video.brightness)
        self.mpv.show_osd(f"Brightness: {int(self.config.video.brightness)}")

    def _apply_pinch_zoom(self, scale_factor: float) -> None:
        cur = float(self.mpv.get_prop("video-zoom", 0.0) or 0.0)
        delta = 0.08 if scale_factor > 1.0 else -0.08
        self.mpv.set_prop("video-zoom", max(-2.0, min(3.0, cur + delta)))

    def toggle_mute(self) -> None:
        self.mpv.toggle_mute()
        self._sync_bars_state()
        self.audio_view.set_volume(int(round(self.config.audio.volume)), self.config.audio.muted)
        if hasattr(self, "ios_dock"):
            spd = float(self.mpv.get_prop("speed", 1.0) or 1.0) if hasattr(self, "mpv") else 1.0
            self.ios_dock.sync_state(
                pos=self._position,
                dur=self._duration,
                paused=self._paused,
                volume=self.config.audio.volume,
                muted=self.config.audio.muted,
                speed=spd,
                fullscreen=self._is_fullscreen,
            )

    def _set_speed(self, spd: float) -> None:
        cap = max(4.0, float(self.config.video.max_speed))
        clamped = max(0.25, min(cap, round(spd, 2)))
        self.mpv.set_speed(clamped)

    def _reset_speed(self) -> None:
        self._set_speed(1.0)

    def cycle_repeat_mode(self) -> None:
        modes = ("off", "one", "all")
        cur = self.playlist.repeat_mode
        self.playlist.repeat_mode = modes[(modes.index(cur) + 1) % len(modes)]
        self.config.playlist.repeat_mode = self.playlist.repeat_mode
        self.store.save(self.config)
        self._update_repeat_button()
        self._sync_ui_from_config()
        self.mpv.show_osd(f"Repeat: {self.playlist.repeat_mode.capitalize()}")

    def _update_repeat_button(self) -> None:
        pass

    def toggle_shuffle(self) -> None:
        self._set_shuffle_state(not self.playlist.shuffle)

    def _set_shuffle_state(self, new_val: bool) -> None:
        self.playlist.set_shuffle(bool(new_val))
        self.config.playlist.shuffle = bool(new_val)
        self.store.save(self.config)
        self._sync_ui_from_config()
        self.mpv.show_osd("Shuffle: On" if new_val else "Shuffle: Off")

    # --- Music Mode Shell, Mini Card, Command Palette & Sleep Timer ---

    def _toggle_current_favorite(self) -> None:
        cur = self.playlist.current_item()
        if not cur or cur.disc_type:
            return
        rec = self.db.get_library_item(cur.path)
        new_fav = not bool(rec and rec.is_favorite)
        if not self.config.interface.private_mode:
            self.db.set_favorite(cur.path, new_fav)
        self._sync_ui_from_config()
        if self.audio_view.center_stack.currentIndex() == 1:
            self.audio_view.browse_page.reload()
        self.mpv.show_osd("Added to Favourites" if new_fav else "Removed from Favourites")

    def _apply_quick_eq_preset(self, preset_name: str) -> None:
        cur = self.playlist.current_item()
        is_audio = bool(cur and cur.is_audio_only)
        apply_audio_profile_to_config(self.config.audio, preset_name, is_audio_only=is_audio)
        if cur and not cur.disc_type and not self.config.interface.private_mode:
            existing = self.db.get_per_file_settings(cur.path) or {}
            existing["audio_profile_override"] = preset_name
            self.db.save_per_file_settings(cur.path, existing)
        self.mpv.apply_config(self.config)
        self._sync_ui_from_config()
        self.store.save(self.config)
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.mpv.show_osd(f"EQ Preset: {preset_name}")

    def _on_lyrics_offset_changed(self, offset_sec: float) -> None:
        self.config.interface.lyrics_sync_offset_sec = round(float(offset_sec), 2)
        self.store.save(self.config)

    def _on_cover_style_changed(self, mode: str) -> None:
        self.config.interface.music_cover_style = "vinyl" if mode == "vinyl" else "art"
        self.store.save(self.config)

    def _on_music_right_tab_changed(self, tab: str) -> None:
        if tab in ("lyrics", "queue", "eq"):
            self.config.interface.music_right_tab = tab
            self.store.save(self.config)

    def _on_music_sidebar_toggled(self, collapsed: bool) -> None:
        self.config.interface.music_sidebar_collapsed = bool(collapsed)
        self.store.save(self.config)

    def _open_library_music_section(self, mode: str) -> None:
        self._library_active = True
        self.act_library.setChecked(True)
        self.library_view.btn_now_playing.setVisible(not self._idle)
        self.library_view.apply_section_filter(mode)
        self.media_stack.setCurrentWidget(self.library_view)
        self._sync_floating_control_bar_visibility()

    def _back_to_now_playing(self) -> None:
        self.show_music()

    def _on_music_surface_override(self, mode: str) -> None:
        if mode == "video":
            # There is no picture to show while a song plays, so open the video library instead.
            self._open_library_music_section("video")

    def _output_device_name(self) -> str:
        dev = str(self.config.audio.device or "auto")
        if dev == "auto":
            return "System Default"
        if self._device_name_cache[0] != dev:
            # Listing devices asks Windows each time, so only do it when the choice changes.
            name = next((d["description"] for d in self.mpv.get_audio_devices() if d["name"] == dev), "")
            self._device_name_cache = (dev, name or "Chosen Device")
        return self._device_name_cache[1]

    def _present_music_menu(self, menu: QMenu | QMenuBar, pos: QPoint, tag: str = "music") -> None:
        """Show *menu* as the iOS-style glass menu, the only menu style the music player uses.

        A QMenu is thrown away afterwards. The menu bar is only read, never owned or changed.
        """
        if tag != "music" and self._should_skip_reopen_ios_popup(tag):
            if isinstance(menu, QMenu):
                menu.deleteLater()
            return
        self._close_active_ios_popup()
        pop = IosGlassMenuPopup(self)
        pop.apply_video_tokens(self._current_video_tokens("ios"))
        pop.about_to_close.connect(lambda p=pop: self._on_ios_popup_closed(p))
        if isinstance(menu, QMenu):
            # The chosen action runs just after the popup has gone, so its menu has to outlive it
            pop.about_to_close.connect(lambda m=menu: QTimer.singleShot(2000, m, m.deleteLater))
        self._populate_ios_popup_from_qmenu(pop, menu)
        self._active_ios_popup, self._active_ios_popup_tag = pop, tag
        pop.show_animated(pos)
        pop.raise_()

    def _popup_under(self, menu: QMenu | QMenuBar, button: QWidget) -> None:
        self._present_music_menu(menu, button.mapToGlobal(QPoint(0, button.height() + 6)), f"music:{button.toolTip()[:12]}:{id(button)}")

    def _music_open_menu(self) -> QMenu:
        menu = QMenu(self)
        add_menu_item(menu, "play", "Open File...", self.open_file)
        add_menu_item(menu, "folder", "Open Folder...", self._open_folder_now)
        add_menu_item(menu, "songs", "Add to the Queue...", self.open_multi_folder_picker)
        menu.addSeparator()
        self._populate_recent_menu(menu.addMenu("Open Recent"))
        add_menu_item(menu, "video", "Video Library", lambda: self._open_library_music_section("video"))
        return menu

    def _show_music_open_menu(self) -> None:
        self._popup_under(self._music_open_menu(), self.audio_view.btn_open)

    def _show_music_more_menu(self) -> None:
        """Every RVL menu, one level down."""
        if self.audio_view.is_lyrics_focus_active():
            self.audio_view.exit_lyrics_focus()
        self._popup_under(self._menu_bar, self.audio_view.btn_more)

    def _open_folder_now(self) -> None:
        """Pick a folder and play it straight away."""
        folder = QFileDialog.getExistingDirectory(self, "Open Media Folder", self._open_dialog_start_dir())
        if folder:
            self._remember_open_dir(Path(folder).parent if Path(folder).parent.is_dir() else folder)
            self.open_external_targets([folder], replace=True)

    def _music_device_menu(self) -> QMenu:
        menu = QMenu(self)
        cur = str(self.config.audio.device or "auto")
        for dev in self.mpv.get_audio_devices():
            name, desc = dev["name"], dev["description"] or dev["name"]
            if name == "auto":
                desc = "System Default"
            elif not name.startswith("wasapi/"):
                continue  # the same devices again through older Windows drivers; all are in the Audio menu
            act = menu.addAction(desc.replace("&", "&&"), lambda n=name: self._select_audio_device(n))
            act.setCheckable(True)
            act.setChecked(name == cur)
        menu.addSeparator()
        menu.addAction("Sound Path, DAC && Audiophile Mode...", self.open_audiophile_page)
        menu.addAction("Audio Effects...", lambda: self.open_effects_dialog(1))
        return menu

    def _show_music_device_menu(self) -> None:
        self._popup_under(self._music_device_menu(), self.audio_view.device_pill)

    def _sleep_menu(self) -> QMenu:
        menu = QMenu(self)
        left = self._sleep_timer_remaining_sec if self._sleep_timer.isActive() else 0
        if left > 0:
            menu.addAction(f"Turn Off ({max(1, round(left / 60))} min left)", lambda: self._start_sleep_timer(0))
            menu.addSeparator()
        for mins in (15, 30, 45, 60, 90, 120):
            menu.addAction(f"{mins} minutes", lambda m=mins: self._start_sleep_timer(m * 60))
        song_left = int(self._duration - self._position)
        if song_left > 1:
            menu.addAction("End of this song", lambda: self._start_sleep_timer(max(1, int(self._duration - self._position))))
        return menu

    def _show_sleep_menu(self) -> None:
        self._popup_under(self._sleep_menu(), self.audio_view.btn_sleep)

    def _start_sleep_timer(self, seconds: int) -> None:
        self._sleep_timer_remaining_sec = max(0, int(seconds))
        if seconds > 0:
            self._sleep_timer.start(1000)
            self.mpv.show_osd(f"Sleep Timer: {max(1, round(seconds / 60))} min")
        else:
            self._sleep_timer.stop()
            self.mpv.show_osd("Sleep Timer Cancelled")
        self.audio_view.set_sleep_remaining(self._sleep_timer_remaining_sec)

    def toggle_music_mini_card(self) -> None:
        if self.music_mini_card.isVisible():
            self.music_mini_card.hide()
        else:
            cur = self.playlist.current_item()
            title, artist = self.audio_view.current_title_artist()
            self.music_mini_card.set_track_info(
                title=title if cur else __app_name__,
                artist=artist if cur else "",
                cover_pm=self.audio_view.current_cover_pixmap(),
                accent_hex=self.audio_view.current_accent_hex(),
            )
            self.music_mini_card.set_paused(self._paused)
            self.music_mini_card.set_progress(self._position, self._duration)
            self.music_mini_card.set_lyric_line(self.audio_view.active_lyric_text())
            self._sync_floating_z_order()
            scr = (self.screen() or QApplication.primaryScreen()).availableGeometry()
            self.music_mini_card.move(scr.right() - self.music_mini_card.width() - 24, scr.bottom() - self.music_mini_card.height() - 24)
            self.music_mini_card.show()
            self.music_mini_card.raise_()
        self._sync_music_mini_action()

    def _expand_from_music_mini_card(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _sync_music_mini_action(self) -> None:
        if hasattr(self, "act_music_mini"):
            self.act_music_mini.setChecked(self.music_mini_card.isVisible())

    def open_command_palette(self) -> None:
        entries: list[tuple[str, str, str, object]] = [
            ("Action", "Browse Multiple Folders & Tracks...", "browse_folders", None),
            ("Action", "Open Audio Effects & EQ Studio", "effects", 1),
            ("Action", "Toggle Stats for Nerds", "stats", None),
            ("Action", "Toggle Music Mini Card", "mini_card", None),
            ("Action", "Toggle Audiophile Mode", "audiophile", None),
            ("Action", "Open Sound Path, Parametric EQ & DAC", "audiophile_page", None),
            ("Action", "Toggle Bit-Perfect Mode", "bit_perfect", None),
            ("Action", "Detect Bluetooth Codec...", "bt_codec", None),
            ("Action", "Set Music Sleep Timer...", "sleep_timer", None),
            ("Action", "Open Media Library", "library", None),
            ("Action", "Open Preferences", "preferences", None),
        ]
        for pname in (
            "Clean Bass / Controlled V-Shape",
            "Reference / Balanced Audiophile",
            "Vocal & Acoustic Clarity",
            "Warm & Fatigue-Free",
            "Immersive Detail & Soundstage",
            "RVK",
            "Flat",
        ):
            entries.append(("EQ Preset", pname, "eq_preset", pname))
        for i, it in enumerate(self.playlist.items[:200]):
            title, artist = clean_names(it.path, it.title, "")
            entries.append(("Queue", f"{title} · {artist}" if artist else title, "play_index", i))
        for rec in self.db.query_library_items(media_type_filter="audio", sort_by="artist")[:5000]:
            title, artist = clean_names(rec.path, rec.title, rec.artist)
            entries.append(("Song", " · ".join(x for x in (title, artist, rec.album) if x), "play_song", rec.path))

        from rvl.ui.command_palette import CommandPaletteDialog

        dlg = CommandPaletteDialog(entries, self)
        dlg.command_selected.connect(self._on_palette_command)
        dlg.exec()
        dlg.deleteLater()

    def _on_palette_command(self, act_id: str, payload: object) -> None:
        if act_id == "play_index" and isinstance(payload, int):
            self.play_index(payload)
        elif act_id == "play_song" and isinstance(payload, str):
            self._play_from_library(payload, 0.0)
        elif act_id == "eq_preset" and isinstance(payload, str):
            self._apply_quick_eq_preset(payload)
        elif act_id == "browse_folders":
            self.open_multi_folder_picker()
        elif act_id == "effects":
            self.open_effects_dialog(1)
        elif act_id == "stats":
            self.mpv.toggle_stats()
        elif act_id == "mini_card":
            self.toggle_music_mini_card()
        elif act_id == "bit_perfect":
            self._toggle_bit_perfect_audio()
        elif act_id == "bt_codec":
            self.detect_bluetooth_codec()
        elif act_id == "audiophile":
            self._toggle_audiophile_mode()
        elif act_id == "audiophile_page":
            self.open_audiophile_page()
        elif act_id == "sleep_timer":
            self.open_sleep_timer_dialog()
        elif act_id == "library":
            self.toggle_library_view()
        elif act_id == "preferences":
            self.open_preferences_dialog()

    def open_sleep_timer_dialog(self) -> None:
        opts = ["Off (Cancel Timer)", "15 minutes", "30 minutes", "45 minutes", "60 minutes", "90 minutes"]
        choice, ok = QInputDialog.getItem(self, "Music Sleep Timer", "Stop playback after:", opts, 1, False)
        if not ok:
            return
        self._start_sleep_timer(0 if choice.startswith("Off") else int(choice.split()[0]) * 60)

    def _on_sleep_timer_tick(self) -> None:
        if self._is_closing or self._sleep_timer_remaining_sec <= 0:
            self._sleep_timer.stop()
            return
        self._sleep_timer_remaining_sec -= 1
        self.audio_view.set_sleep_remaining(self._sleep_timer_remaining_sec)
        if self._sleep_timer_remaining_sec <= 0:
            self._sleep_timer.stop()
            self.stop_playback()
            self.mpv.show_osd("Sleep Timer Ended — Playback Stopped")

    def _set_audio_output_mode(self, mode_id: str) -> None:
        self.config.audio.audio_output_mode = mode_id
        save_current_to_output_profile(self.config.audio)
        self._sync_ui_from_config()
        self.mpv.apply_config(self.config)
        self.store.save(self.config)
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        lbl = {
            "hrtf_51": "Virtual 5.1/7.1 Cinema (HRTF)",
            "normalized_stereo": "Pure Stereo (Normalized)",
            "passthrough": "Direct / Passthrough",
        }.get(mode_id, mode_id)
        self.mpv.show_osd(f"Output Mode: {lbl}")

    def _set_output_profile(self, profile_key: str) -> None:
        apply_output_profile_to_audio(self.config.audio, profile_key)
        self._sync_ui_from_config()
        self.mpv.apply_config(self.config)
        self.store.save(self.config)
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.mpv.show_osd(
            "Output Profile: Headphones (BT/AUX)" if profile_key == "headphones" else "Output Profile: Speakers"
        )

    def _toggle_force_headphones_override(self) -> None:
        forced = not self.config.audio.force_headphones_override
        self.config.audio.force_headphones_override = forced
        if forced:
            apply_output_profile_to_audio(self.config.audio, "headphones")
        self._sync_ui_from_config()
        self.mpv.apply_config(self.config)
        self.store.save(self.config)
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.mpv.show_osd(
            "Headphones Mode Forced (BT/AUX Override ON)" if forced else "Headphones Override OFF (Auto-Detect)"
        )

    def _toggle_auto_output_profile(self) -> None:
        self.config.audio.auto_switch_output_profile = not self.config.audio.auto_switch_output_profile
        self.act_auto_out_profile.setChecked(self.config.audio.auto_switch_output_profile)
        self.store.save(self.config)
        self.mpv.show_osd(
            f"Auto-Switch Output Profile: {'ON' if self.config.audio.auto_switch_output_profile else 'OFF'}"
        )

    def _sync_bluetooth_av_delay(self) -> None:
        self.mpv.sync_bluetooth_av_delay()
        self._sync_ui_from_config()
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.store.save(self.config)

    def detect_bluetooth_codec(self) -> None:
        """Find out which codec the Bluetooth device uses. Windows tells this only to an administrator, so ask first."""
        if self._codec_probe is not None:
            self.mpv.show_osd("Already reading the Bluetooth codec...")
            return
        ep = self.mpv.get_audio_endpoint_info()
        if not ep.is_bluetooth:
            QMessageBox.information(
                self,
                "Bluetooth codec",
                f"RVL plays through {ep.friendly_name or 'a device'} now, which is not a Bluetooth device.\n\n"
                "Connect your Bluetooth headphones or speaker, choose it under Audio > Audio Device, and try again.",
            )
            return
        if self.mpv.bluetooth_codec_is_live():
            self.mpv.show_osd(f"Bluetooth codec: {self.mpv.bluetooth_codec().codec}")
            return
        answer = QMessageBox.question(
            self,
            "Bluetooth codec",
            f"Read the codec of {ep.friendly_name or 'your Bluetooth device'}?\n\n"
            "Windows shares this only with an administrator, so it will ask for your permission. "
            "RVL then records Windows' Bluetooth messages for about 16 seconds, never your sound. "
            "Playback pauses for a few seconds.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        playing = not self._idle and not self._paused
        worker = CodecProbeWorker(int(self.winId()), open_device=not playing)
        worker.setAutoDelete(False)
        self._codec_probe = worker
        worker.signals.recording.connect(self._restart_sound_for_codec)
        worker.signals.finished.connect(lambda reading, problem, dev=ep.device_id: self._on_codec_read(dev, reading, problem))
        QThreadPool.globalInstance().start(worker)

    def _restart_sound_for_codec(self) -> None:
        """Windows names the codec when a Bluetooth stream ends and starts, so pause and continue."""
        self.mpv.show_osd("Reading the Bluetooth codec, about 16 seconds...")
        if self._idle or self._paused or self._is_closing:
            return
        media = self.playlist.current_item()
        self.mpv.set_paused(True)

        def go_on() -> None:
            if not self._is_closing and not self._idle and self._paused and self.playlist.current_item() is media:
                self.mpv.set_paused(False)

        QTimer.singleShot(7000, self, go_on)

    def _on_codec_read(self, device_id: str, reading: CodecReading, problem: str) -> None:
        self._codec_probe = None
        if self._is_closing:
            return
        if reading.codec:
            self.config.interface.bluetooth_codecs[device_id] = reading.as_dict()
            self.store.save(self.config)
            text = f"Your device uses {reading.codec}" + (f" at {reading.kbps} kbps." if reading.kbps else ".")
            unused = [c for c in reading.supported if c != reading.codec and c != "SBC"]
            if unused:
                text += f"\n\nIt also supports {' and '.join(unused) if len(unused) < 3 else ', '.join(unused)}, but Windows chose {reading.codec}."
            QMessageBox.information(self, "Bluetooth codec", text + "\n\nYou can see this any time in Stats for Nerds, under Sound.")
            return
        if problem == "declined":
            self.mpv.show_osd("Bluetooth codec not read: permission was not given")
            return
        QMessageBox.information(
            self,
            "Bluetooth codec",
            "Windows did not report a codec this time.\n\n"
            "Close other apps that play sound, start a song in RVL and try again. If that doesn't help, turn your headphones "
            "off and on while RVL is reading.",
        )

    def _set_stereo_mode(self, mode_id: str) -> None:
        self.config.audio.stereo_mode = mode_id
        for mid, act in self._stereo_mode_actions.items():
            act.setChecked(mid == mode_id)
        self.mpv.apply_config(self.config)
        self.store.save(self.config)
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        is_bp = self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect"
        if is_bp and mode_id != "auto":
            self.mpv.show_osd(f"Stereo Mode: {mode_id} (bypassed while Bit-Perfect Mode is ON)")
        else:
            self.mpv.show_osd(f"Stereo Mode: {mode_id}")

    def _set_visualization(self, vis_id: str) -> None:
        self.config.audio.visualization = vis_id
        self.mpv.apply_config(self.config)
        self._update_media_surface_mode()
        self.mpv.show_osd(f"Audio Visualization: {vis_id}")

    def _toggle_audiophile_mode(self) -> None:
        on = not self.config.audio.audiophile_mode
        set_audiophile_mode(self.config, on)
        if on:
            self.mpv.retry_audiophile_output()
        self._on_live_config_updated()
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.mpv.show_osd("Audiophile Mode: ON" if on else "Audiophile Mode: OFF")

    def open_audiophile_page(self) -> None:
        self.open_effects_dialog(1)
        dlg = getattr(self._effects_dialog, "_backing_dlg", None) or self._effects_dialog
        dlg.show_audiophile_page()

    def _confirm_full_volume(self) -> bool:
        """Bit-Perfect skips every volume control on devices without their own: warn before it gets loud."""
        if self.mpv.dac_caps().hardware_volume:
            return True
        level = read_windows_volume_db(self.mpv.get_audio_endpoint_info().device_id)
        if level is None or level[0] > -6.0:
            return True
        ans = QMessageBox.question(
            self,
            "Full volume",
            "Your audio device has no volume of its own, so Bit-Perfect Mode will play at full volume and ignore the "
            "Windows slider.\n\nTurn down your amp or headphones first. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ans == QMessageBox.StandardButton.Yes

    def _toggle_bit_perfect_audio(self) -> None:
        enable = not (self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect")
        if enable and not self._confirm_full_volume():
            self._sync_ui_from_config()
            return
        if enable:
            self.config.audio.audiophile_mode = False
            # Non-destructive audio Bit-Perfect: keep user's video profile, hwdec, EQ & volume saved
            # while option_mapper dynamically bypasses every audio DSP stage and locks 100% / WASAPI Exclusive.
            self.config.audio.bit_perfect = True
            self.config.audio.wasapi_exclusive = True
            try:
                cur_spd = float(self.mpv.get_prop("speed", 1.0) or 1.0)
                if abs(cur_spd - 1.0) > 0.005:
                    self.mpv.set_prop("speed", 1.0)
            except (TypeError, ValueError):
                pass
        else:
            self.config.audio.bit_perfect = False
            if not self.config.audio.hdmi_passthrough:
                self.config.audio.wasapi_exclusive = False
            if self.config.video.profile == "bit_perfect":
                apply_quality_profile_to_config(self.config, "high_quality")
        self.mpv.apply_config(self.config)
        self._sync_ui_from_config()
        self._refresh_audio_view()
        self.store.save(self.config)
        if enable:
            ep = self.mpv.get_audio_endpoint_info()
            if ep.is_bluetooth:
                self.mpv.show_osd("Bit-Perfect Mode: ON (Note: BT A2DP is lossy; use wired DAC for bit-exact)")
            else:
                self.mpv.show_osd("Bit-Perfect Mode: ON (WASAPI Exclusive)")
        else:
            self.mpv.show_osd("Bit-Perfect Mode: OFF")

    def _toggle_hdmi_passthrough(self) -> None:
        self.config.audio.hdmi_passthrough = not self.config.audio.hdmi_passthrough
        if self.config.audio.hdmi_passthrough:
            self.config.audio.wasapi_exclusive = True
        self.act_hdmi_passthrough.setChecked(self.config.audio.hdmi_passthrough)
        self.mpv.apply_config(self.config)
        self.mpv.show_osd(f"HDMI Passthrough: {'ON' if self.config.audio.hdmi_passthrough else 'OFF'}")

    def _set_quality_profile(self, profile_id: str) -> None:
        apply_quality_profile_to_config(self.config, profile_id)
        self.mpv.apply_config(self.config)
        self._sync_ui_from_config()
        prof = QUALITY_PROFILES.get(profile_id)
        self.mpv.show_osd(f"Quality Profile: {prof.name if prof else profile_id}")

    def _toggle_always_on_top(self) -> None:
        ontop = not bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, ontop)
        self.show()
        self._apply_win11_chrome()
        self.act_ontop.setChecked(ontop)
        self._sync_floating_z_order()
        self.mpv.show_osd(f"Always on Top: {'ON' if ontop else 'OFF'}")

    def _toggle_unscaled(self) -> None:
        self.config.video.unscaled = not self.config.video.unscaled
        self.act_unscaled.setChecked(self.config.video.unscaled)
        self.mpv.set_unscaled_fast(self.config.video.unscaled)
        self._sub_save_timer.start()
        self.mpv.show_osd("1:1 Original Size" if self.config.video.unscaled else "Fit Window")

    def _set_aspect(self, aspect: str) -> None:
        self.config.video.aspect_override = aspect
        self.mpv.set_aspect_fast(aspect)
        self._sub_save_timer.start()
        self.mpv.show_osd(f"Aspect Ratio: {aspect}")

    def _prompt_custom_aspect(self) -> None:
        txt, ok = QInputDialog.getText(
            self, "Custom Aspect Ratio", "Enter ratio (e.g. 2.39:1, 1.85:1, 16:9, or auto):", text=self.config.video.aspect_override
        )
        if ok and txt.strip():
            self._set_aspect(txt.strip())

    def _cycle_aspect(self) -> None:
        opts = ("auto", "16:9", "4:3", "21:9", "1:1")
        cur = self.config.video.aspect_override
        nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else "16:9"
        self._set_aspect(nxt)

    def _populate_crop_menu(self) -> None:
        self.crop_menu.clear()
        cur = self.config.video.crop or ""
        cur_ps = float(getattr(self.config.video, "panscan", 0.0) or 0.0)
        a_none = self.crop_menu.addAction("None (Original)", lambda checked=False: self._set_crop(""))
        a_none.setCheckable(True)
        a_none.setChecked(cur == "" and cur_ps < 0.05)
        enabled = list(getattr(self.config.video, "enabled_crops", DEFAULT_ENABLED_CROPS))
        for ratio in enabled:
            act = self.crop_menu.addAction(
                format_crop_label(ratio),
                lambda checked=False, v=ratio: self._set_crop(v),
            )
            act.setCheckable(True)
            act.setChecked(cur == ratio)
        self.crop_menu.addSeparator()
        a_auto = self.crop_menu.addAction("Auto Remove Black Bars", self._set_auto_remove_black_bars)
        a_auto.setCheckable(True)
        a_auto.setChecked(cur == "auto_bars")
        a_fill = self.crop_menu.addAction("Fill Screen (Zoom / Remove Black Bars)", self._toggle_panscan_fill)
        a_fill.setCheckable(True)
        a_fill.setChecked(cur_ps >= 0.5 and cur != "auto_bars")
        self.crop_menu.addAction("Reset Crop && Fill", self._reset_crop_and_fill)
        self.crop_menu.addAction("Customize Crops...", self._open_crop_presets_dialog)

    def _open_crop_presets_dialog(self) -> None:
        from rvl.ui.dialogs.crop_presets_dialog import CropPresetsDialog

        dlg = CropPresetsDialog(self.config, self, tokens=self._current_video_tokens())
        if dlg.exec() == CropPresetsDialog.DialogCode.Accepted:
            self.config.video.enabled_crops = dlg.selected_ratios()
            self.store.save(self.config)
            self._populate_crop_menu()
        dlg.deleteLater()

    def _set_crop(self, crop: str) -> None:
        # Picking any ratio or None always resets panscan to 0.0 so Fill Screen never hides the crop.
        self.config.video.crop = crop
        self.config.video.panscan = 0.0
        self.mpv.set_panscan_fast(0.0)
        _rect, info = self.mpv.set_crop_fast(crop)
        self._sub_save_timer.start()
        if not crop:
            self.mpv.show_osd("Crop: None (Original)")
        elif info == "Already this shape":
            self.mpv.show_osd(f"Crop: {format_crop_label(crop)} — Already this shape")
        elif info:
            sep = " → " if "x" in info and "detect" not in info else " — "
            self.mpv.show_osd(f"Crop: {format_crop_label(crop)}{sep}{info}")
        else:
            self.mpv.show_osd(f"Crop: {format_crop_label(crop)}")

    def _set_auto_remove_black_bars(self) -> None:
        self.config.video.crop = "auto_bars"
        self.config.video.panscan = 1.0
        self.mpv.set_panscan_fast(1.0)
        rect, info = self.mpv.set_crop_fast("auto_bars")
        self._sub_save_timer.start()
        if rect:
            self.mpv.show_osd(f"Auto Remove Black Bars → {rect}")
        elif info:
            self.mpv.show_osd(f"Auto Remove Black Bars: {info}")
        else:
            self.mpv.show_osd("Auto Remove Black Bars")

    def _toggle_panscan_fill(self) -> None:
        cur_ps = float(getattr(self.config.video, "panscan", 0.0) or 0.0)
        new_ps = 0.0 if cur_ps >= 0.5 else 1.0
        self.config.video.panscan = new_ps
        self.mpv.set_panscan_fast(new_ps)
        self._sub_save_timer.start()
        self.mpv.show_osd("Fill Screen (Zoom / Remove Black Bars): ON" if new_ps > 0.5 else "Fill Screen: OFF (Fit Window)")

    def _reset_crop_and_fill(self) -> None:
        self.config.video.crop = ""
        self.config.video.panscan = 0.0
        self.mpv.set_crop_fast("")
        self.mpv.set_panscan_fast(0.0)
        self._sub_save_timer.start()
        self.mpv.show_osd("Crop & Fill Reset (Original)")

    def _cycle_crop(self) -> None:
        enabled = list(getattr(self.config.video, "enabled_crops", DEFAULT_ENABLED_CROPS))
        opts = ["", *enabled]
        cur = self.config.video.crop or ""
        if len(opts) <= 1:
            self._set_crop("")
            return
        nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[1]
        self._set_crop(nxt)

    def _set_rotate(self, deg: int) -> None:
        self.config.video.rotate = deg
        self.mpv.set_rotate_fast(deg)
        self._sub_save_timer.start()
        self.mpv.show_osd(f"Rotate: {deg}°")

    def _toggle_hflip(self) -> None:
        self.config.video.hflip = not self.config.video.hflip
        self.act_hflip.setChecked(self.config.video.hflip)
        self.mpv.apply_config(self.config)
        self._sub_save_timer.start()

    def _toggle_vflip(self) -> None:
        self.config.video.vflip = not self.config.video.vflip
        self.act_vflip.setChecked(self.config.video.vflip)
        self.mpv.apply_config(self.config)
        self._sub_save_timer.start()

    def _set_deinterlace(self, mode: str) -> None:
        self.config.video.deinterlace = mode
        self.mpv.apply_config(self.config)
        self.mpv.show_osd(f"Deinterlace: {mode}")

    def _cycle_deinterlace(self) -> None:
        opts = ("auto", "yes", "no")
        cur = self.config.video.deinterlace
        nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else "yes"
        self._set_deinterlace(nxt)

    def set_trim_mark_in(self) -> None:
        self._trim_in = round(self._position, 2)
        self.control_bar.seek_slider.set_trim_marks(self._trim_in, self._trim_out)
        self.fs_controller.seek_slider.set_trim_marks(self._trim_in, self._trim_out)
        self.mpv.show_osd(f"Trim In: {format_timestamp(self._trim_in)}")

    def set_trim_mark_out(self) -> None:
        self._trim_out = round(self._position, 2)
        self.control_bar.seek_slider.set_trim_marks(self._trim_in, self._trim_out)
        self.fs_controller.seek_slider.set_trim_marks(self._trim_in, self._trim_out)
        self.mpv.show_osd(f"Trim Out: {format_timestamp(self._trim_out)}")

    def clear_trim_marks(self) -> None:
        self._trim_in = None
        self._trim_out = None
        self.control_bar.seek_slider.set_trim_marks(None, None)
        self.fs_controller.seek_slider.set_trim_marks(None, None)

    def add_subtitle_dialog(self, as_secondary: bool = False) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Add Secondary Subtitle File" if as_secondary else "Add Subtitle File",
            "",
            "Subtitles (*.srt *.ass *.ssa *.vtt *.sub *.idx *.sup *.smi *.ttml *.dfxp);;All Files (*.*)",
        )
        if path:
            self.mpv.add_subtitle_file(path, as_secondary=as_secondary)

    def _adjust_sub_delay(self, delta: float) -> None:
        self.config.subtitles.delay = round(self.config.subtitles.delay + delta, 3)
        self.mpv.set_prop("sub-delay", self.config.subtitles.delay)
        self.mpv.show_osd(f"Subtitle Delay: {int(round(self.config.subtitles.delay * 1000))} ms")

    def _set_sub_delay(self, val: float) -> None:
        self.config.subtitles.delay = round(float(val), 3)
        self.mpv.set_prop("sub-delay", self.config.subtitles.delay)
        self.mpv.show_osd(f"Subtitle Delay: {int(round(self.config.subtitles.delay * 1000))} ms")

    def _adjust_audio_delay(self, delta: float) -> None:
        self.config.audio.audio_delay = round(self.config.audio.audio_delay + delta, 3)
        self.mpv.set_prop("audio-delay", self.config.audio.audio_delay)
        self.mpv.show_osd(f"Audio Delay: {int(round(self.config.audio.audio_delay * 1000))} ms")

    def _toggle_sub_visibility(self) -> None:
        self.config.subtitles.visibility = not self.config.subtitles.visibility
        self.act_sub_vis.setChecked(self.config.subtitles.visibility)
        self.mpv.set_prop("sub-visibility", self.config.subtitles.visibility)
        self.mpv.show_osd("Subtitles: On" if self.config.subtitles.visibility else "Subtitles: Off")

    # --- Dynamic Submenus & Context Menu ---

    def _populate_speed_menu(self) -> None:
        self.speed_menu.clear()
        speeds = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0]
        if self.config.video.max_speed >= 15.0:
            speeds.extend([6.0, 8.0, 12.0, 16.0])
        for spd in speeds:
            self.speed_menu.addAction(f"{spd:.2f}x", lambda checked=False, s=spd: self._set_speed(s))

    def _populate_track_menu(self, menu: QMenu, track_type: str, secondary: bool = False) -> None:
        menu.clear()
        prop = "secondary-sid" if (track_type == "sub" and secondary) else {"audio": "aid", "sub": "sid", "video": "vid"}[track_type]
        cur = self.mpv.get_prop(prop, "no")
        matching = [t for t in self._current_tracks if t.get("type") == track_type]
        act_off = menu.addAction("Disable", lambda: self._select_track(prop, "no", secondary))
        act_off.setCheckable(True)
        act_off.setChecked(cur in ("no", False, None))
        menu.addSeparator()
        for t in matching:
            tid = t.get("id")
            if track_type == "audio":
                t_eff = dict(t)
                if t_eff.get("selected") and not t_eff.get("demux-bitrate"):
                    live_bps = self.mpv.get_prop("audio-bitrate", 0)
                    if live_bps:
                        t_eff["demux-bitrate"] = live_bps
                label = format_audio_track_label(t_eff, self.mpv.get_ff_stream_for_track(t_eff))
            else:
                title = t.get("title") or ""
                lang = t.get("lang") or ""
                codec = t.get("codec") or ""
                label = f"Track {tid}"
                if lang:
                    label += f" [{lang}]"
                if title:
                    label += f" — {title}"
                if codec:
                    label += f" ({codec})"
            act = menu.addAction(label, lambda checked=False, i=tid: self._select_track(prop, i, secondary))
            act.setCheckable(True)
            act.setChecked(cur == tid)

    def _select_track(self, prop: str, val: object, secondary: bool) -> None:
        self.mpv.set_prop(prop, val)
        if secondary:
            self.config.subtitles.dual_enabled = val != "no"
            self.mpv.set_prop("secondary-sub-visibility", val != "no")

    def _populate_audio_device_menu(self) -> None:
        self.audio_device_menu.clear()
        cur = self.config.audio.device
        for dev in self.mpv.get_audio_devices():
            name = dev["name"]
            desc = dev["description"] or name
            act = self.audio_device_menu.addAction(desc, lambda checked=False, n=name: self._select_audio_device(n))
            act.setCheckable(True)
            act.setChecked(cur == name)

    def _select_audio_device(self, dev_name: str) -> None:
        self.config.audio.device = dev_name
        self.mpv.set_prop("audio-device", dev_name)
        self.mpv.get_audio_endpoint_info()
        self.mpv.apply_config(self.config)
        self.store.save(self.config)
        self._refresh_telemetry_ui()
        if self._effects_dialog is not None and self._effects_dialog.isVisible():
            self._effects_dialog.refresh_from_config()
        self.mpv.show_osd(f"Audio Device: {dev_name}")

    def _populate_title_menu(self) -> None:
        self.title_menu.clear()
        editions = self.mpv.get_prop("edition-list", []) or []
        cur = self.mpv.get_prop("current-edition", -1)
        if not editions:
            act = self.title_menu.addAction("(No multiple titles/editions)")
            act.setEnabled(False)
            return
        for ed in editions:
            eid = ed.get("id", 0)
            title = ed.get("title") or f"Title {eid + 1}"
            act = self.title_menu.addAction(title, lambda checked=False, i=eid: self.mpv.set_prop("edition", i))
            act.setCheckable(True)
            act.setChecked(cur == eid)

    def _populate_chapter_menu(self) -> None:
        self.chapter_menu.clear()
        chapters = self._current_chapters or []
        cur = self.mpv.get_prop("chapter", -1)
        if not chapters:
            act = self.chapter_menu.addAction("(No chapters)")
            act.setEnabled(False)
            return
        for idx, ch in enumerate(chapters):
            t = ch.get("time", 0.0)
            title = ch.get("title") or f"Chapter {idx + 1}"
            act = self.chapter_menu.addAction(
                f"{idx + 1}. {title} ({format_timestamp(float(t))})",
                lambda checked=False, i=idx: self.mpv.set_prop("chapter", i),
            )
            act.setCheckable(True)
            act.setChecked(cur == idx)

    def _populate_profile_menu(self) -> None:
        self.profile_menu.clear()
        for pid, prof in QUALITY_PROFILES.items():
            act = self.profile_menu.addAction(prof.name, lambda checked=False, p=pid: self._set_quality_profile(p))
            act.setCheckable(True)
            act.setChecked(self.config.video.profile == pid)

    def _show_context_menu(self, global_pos) -> None:
        menu = QMenu(self)
        prepare_translucent_menu(menu)
        menu.addAction("Play / Pause", self.toggle_play_pause)
        menu.addAction("Stop", self.stop_playback)
        menu.addSeparator()

        a_sub = menu.addMenu("Audio Track")
        self._populate_track_menu(a_sub, "audio")
        s_sub = menu.addMenu("Subtitle Track")
        self._populate_track_menu(s_sub, "sub")
        s2_sub = menu.addMenu("Secondary Subtitle (Dual)")
        self._populate_track_menu(s2_sub, "sub", secondary=True)

        asp_sub = menu.addMenu("Aspect Ratio")
        for val, lbl in (("auto", "Auto"), ("16:9", "16:9"), ("4:3", "4:3"), ("21:9", "21:9"), ("1:1", "1:1")):
            asp_sub.addAction(lbl, lambda checked=False, v=val: self._set_aspect(v))
        asp_sub.addAction("Custom...", self._prompt_custom_aspect)

        spd_sub = menu.addMenu("Speed")
        for spd in (0.5, 1.0, 1.25, 1.5, 2.0, 4.0):
            spd_sub.addAction(f"{spd:.2f}x", lambda checked=False, s=spd: self._set_speed(s))

        self._populate_look_menu(menu.addMenu("Video Profile"))
        prof_sub = menu.addMenu("Quality Profile")
        for pid, prof in QUALITY_PROFILES.items():
            a = prof_sub.addAction(prof.name, lambda checked=False, p=pid: self._set_quality_profile(p))
            a.setCheckable(True)
            a.setChecked(self.config.video.profile == pid)

        menu.addSeparator()
        menu.addAction("Take Screenshot", lambda: self.mpv.take_snapshot())
        menu.addAction("Add File to Active Playlist...", self.open_multiple_files)
        menu.addAction("Picture-in-Picture", self.toggle_pip)
        menu.addAction("Fullscreen", self.toggle_fullscreen)
        menu.addSeparator()
        menu.addAction("Effects & Filters...", lambda: self.open_effects_dialog(0))
        menu.addAction("Properties / Media Info...", self.open_media_info_dialog)
        menu.exec(global_pos)

    # --- Dialogs ---

    def open_goto_dialog(self) -> None:
        from rvl.ui.dialogs.goto_dialog import GoToDialog

        dlg = GoToDialog(self._position, self)
        if dlg.exec() == GoToDialog.DialogCode.Accepted:
            secs = dlg.target_seconds()
            if secs is not None:
                self.mpv.seek_absolute(secs)
        dlg.deleteLater()

    def open_media_info_dialog(self) -> None:
        from rvl.ui.dialogs.media_info_dialog import MediaInfoDialog

        snap = self.mpv.get_media_snapshot()
        dlg = MediaInfoDialog(snap, self)
        dlg.exec()
        dlg.deleteLater()

    def open_effects_dialog(self, tab_index: int = 0) -> None:
        want_ios = self._is_ios_video_style() or self._music_in_front()
        if self._effects_dialog is not None:
            from rvl.ui.ios_effects_sheet import IosEffectsSheet

            is_ios_inst = isinstance(self._effects_dialog, IosEffectsSheet)
            is_dead = bool(
                getattr(self._effects_dialog, "_disposing", False)
                or (is_ios_inst and getattr(self._effects_dialog, "_backing_dlg", None) is None)
            )
            if is_ios_inst != want_ios or is_dead:
                old_dlg = self._effects_dialog
                self._effects_dialog = None
                try:
                    if hasattr(old_dlg, "dispose"):
                        old_dlg.dispose()
                    else:
                        old_dlg.close()
                    old_dlg.deleteLater()
                except RuntimeError:
                    pass
        if self._effects_dialog is None:
            if want_ios:
                from rvl.ui.ios_effects_sheet import IosEffectsSheet

                self._effects_dialog = IosEffectsSheet(
                    self.config,
                    self.mpv,
                    self,
                    tokens=self._effects_tokens(),
                    initial_tab=tab_index,
                )
            else:
                from rvl.ui.dialogs.effects_dialog import EffectsDialog

                self._effects_dialog = EffectsDialog(self.config, self.mpv, self)
                self._effects_dialog.apply_video_tokens(self._current_video_tokens())
            self._effects_dialog.config_applied.connect(self._on_live_config_updated)
            if hasattr(self._effects_dialog, "compact_requested"):
                self._effects_dialog.compact_requested.connect(self._effects_to_compact)
        self._effects_dialog.refresh_from_config(tab_index)
        self._effects_dialog.show()
        self._effects_dialog.raise_()

    def _quick_eq_backend(self) -> Any:
        """Hidden full EffectsDialog reused for EQ preset maths (no duplicated DSP code)."""
        if self._quick_eq_backing is None:
            from rvl.ui.dialogs.effects_dialog import EffectsDialog

            self._quick_eq_backing = EffectsDialog(self.config, self.mpv, None)
            self._quick_eq_backing.config_applied.connect(self._on_live_config_updated)
        else:
            self._quick_eq_backing.refresh_from_config()
        return self._quick_eq_backing

    def _effects_to_compact(self) -> None:
        """Minimise the full Effects window into the Quick Effects card (Expand brings it back)."""
        if self._effects_dialog is not None:
            self._effects_dialog.hide()
        if self._quick_effects is None or not self._quick_effects.isVisible():
            self.toggle_quick_effects()

    def toggle_quick_effects(self) -> None:
        """Show/hide the compact Quick Effects card (full window via its "All Controls…" button)."""
        if self._quick_effects is not None and self._quick_effects.isVisible():
            self._quick_effects.hide()
            return
        if self._quick_effects is None:
            from rvl.ui.effects_quick_panel import EffectsQuickPanel

            self._quick_effects = EffectsQuickPanel(
                self.config,
                self.mpv,
                self,
                tokens=self._effects_tokens(),
                eq_backend=self._quick_eq_backend,
            )
            self._quick_effects.config_applied.connect(self._on_live_config_updated)
            self._quick_effects.open_all_requested.connect(self.open_effects_dialog)
        else:
            self._quick_effects.apply_video_tokens(self._effects_tokens())
        if self._is_fullscreen:
            area = (self.screen() or QApplication.primaryScreen()).geometry()
        else:
            area = self._media_stack_global_rect()
            if area.width() <= 0 or area.height() <= 0:
                area = self.frameGeometry()
        self._quick_effects.show_near(area)

    def open_tools_dialog(self, tab_index: int = 0) -> None:
        from rvl.ui.dialogs.media_tools_dialog import MediaToolsDialog

        item = self.playlist.current_item()
        cur_path = item.path if (item and not item.disc_type) else ""
        if self._tools_dialog is None:
            self._tools_dialog = MediaToolsDialog(self.mpv, cur_path, self._trim_in, self._trim_out, self)
            self._tools_dialog.job_completed.connect(
                lambda title, out: self.toast.notify(f"{title} Finished", Path(out).name, self.config.interface.toast_notifications)
            )
            self._tools_dialog.play_capture_requested.connect(
                lambda uri: self.open_external_targets([uri], replace=True)
            )
        else:
            self._tools_dialog.set_trim_bounds(self._trim_in, self._trim_out, cur_path)
        self._tools_dialog.select_tab(tab_index)
        self._tools_dialog.show()
        self._tools_dialog.raise_()

    def open_ai_subtitle_dialog(self, tab_index: int = 0) -> None:
        from rvl.ui.dialogs.ai_subtitle_dialog import AISubtitleDialog

        item = self.playlist.current_item()
        cur_path = item.path if (item and not item.disc_type and Path(item.path).is_file()) else ""
        if self._ai_dialog is None:
            self._ai_dialog = AISubtitleDialog(self.config, self.store, self.mpv, cur_path, self)
            self._ai_dialog.subtitle_generated.connect(
                lambda p, sec: self.mpv.add_subtitle_file(p, as_secondary=sec, silent=False)
            )
            self._ai_dialog.live_subtitle_updated.connect(
                lambda p, sec: self.mpv.add_subtitle_file(p, as_secondary=sec, silent=True)
            )
            self._ai_dialog.sub_delay_requested.connect(self._set_sub_delay)
            self._ai_dialog.open_preferences_requested.connect(
                lambda idx: self.open_preferences_dialog(initial_tab=idx)
            )
            self._ai_dialog.job_completed.connect(
                lambda title, out: self.toast.notify(title, Path(out).name, self.config.interface.toast_notifications)
            )
        else:
            self._ai_dialog.set_media_path(cur_path)
        self._ai_dialog.select_tab(int(tab_index))
        self._ai_dialog.show()
        self._ai_dialog.raise_()

    def open_preferences_page(self, name: str) -> None:
        self.open_preferences_dialog(name)

    def open_preferences_dialog(self, initial_tab: int | str | None = None) -> None:
        from rvl.ui.dialogs.preferences_dialog import PreferencesDialog

        prev_style = getattr(self.config.interface, "app_style", "windows")
        prev_backdrop = self.config.interface.win11_backdrop
        dlg = PreferencesDialog(self.config, self.store, self.db, self.mpv, self, tokens=self._current_video_tokens())
        if isinstance(initial_tab, str):
            initial_tab = next((i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == initial_tab), None)
        if initial_tab is not None and 0 <= initial_tab < dlg.tabs.count():
            dlg.tabs.setCurrentIndex(initial_tab)
        accepted = dlg.exec() == PreferencesDialog.DialogCode.Accepted
        # Free the ~640 widgets now: leftovers were restyled on every theme change and froze the app.
        dlg.release()
        QApplication.sendPostedEvents(dlg, int(QEvent.Type.DeferredDelete))
        if accepted:
            new_style = getattr(self.config.interface, "app_style", "windows")
            self._on_live_config_updated()
            self._rebuild_shortcuts()
            if new_style != prev_style:
                self._set_app_style(new_style)
            else:
                self._apply_runtime_appearance(reapply_qss=True)
            self.touch_ctrl_audio.set_enabled(self.config.interface.touch_mode)
            self.video_surface.set_touch_mode(self.config.interface.touch_mode)
            self.store.save(self.config)
            self.library_view.refresh_cards()
            if self.config.interface.win11_backdrop != prev_backdrop:
                self._explain_solid_panels()

    def _on_live_config_updated(self) -> None:
        auto_on = bool(self.config.audio.content_auto_mode)
        if auto_on and not self._content_auto_was_on:
            self._last_classified_key = ""  # Smart Auto EQ re-enabled: pick this file's profile right away
            self._content_auto_was_on = True
            self._maybe_apply_smart_content_profile()
        self._content_auto_was_on = auto_on
        self._maybe_apply_video_look(loaded=True)  # only acts when something about it changed
        set_network_folders_allowed(self.config.playlist.network_folders)
        self.mpv.apply_config(self.config)
        self._sync_ui_from_config()
        self._check_hdr_banner()
        self._update_media_surface_mode()
        self._refresh_audio_view()
        self.store.save(self.config)

    def open_about_dialog(self) -> None:
        from rvl.ui.dialogs.about_dialog import AboutDialog

        dlg = AboutDialog(
            mpv_version=str(self.mpv.get_prop("mpv-version", "")),
            ffmpeg_version=str(self.mpv.get_prop("ffmpeg-version", "")),
            parent=self,
        )
        dlg.exec()
        dlg.deleteLater()

    def open_update_dialog(self, initial_info: Any = None) -> None:
        from rvl.ui.dialogs.update_dialog import UpdateDialog

        if self._update_dialog is None:
            dlg = UpdateDialog(
                self.config,
                self.store,
                self,
                initial_info=initial_info,
                auto_check=(initial_info is None),
            )
            dlg.restart_for_update.connect(self.close)
            self._update_dialog = dlg
        else:
            if initial_info is not None:
                self._update_dialog._apply_release_info(initial_info)
            else:
                self._update_dialog.start_check()
        self._update_dialog.show()
        self._update_dialog.raise_()
        self._update_dialog.activateWindow()

    def _maybe_auto_check_updates(self) -> None:
        if (
            self._is_closing
            or not self.config.interface.auto_check_updates
            or os.environ.get("PYTEST_CURRENT_TEST")
            or os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        ):
            return
        from rvl.engine.updater import UpdateCheckWorker

        worker = UpdateCheckWorker()
        self._startup_update_worker = worker
        worker.signals.finished.connect(self._on_startup_update_check_finished)
        QThreadPool.globalInstance().start(worker)

    def _on_startup_update_check_finished(self, info: Any, err: str) -> None:
        self._startup_update_worker = None
        if self._is_closing or err or info is None:
            return
        from rvl import __version__
        from rvl.engine.updater import is_newer_version

        if is_newer_version(info.version, __version__):
            self.open_update_dialog(initial_info=info)

    def _open_releases_page(self) -> None:
        QDesktopServices.openUrl(QUrl("https://github.com/bhukyakiranugec110/RVL/releases"))

    def _show_hdr_guide(self) -> None:
        hdr = query_windows_hdr_info(int(self.winId()))
        status = "ON" if hdr.enabled else ("OFF (Display supports HDR)" if hdr.supported else "OFF / SDR Display")
        QMessageBox.information(
            self,
            "HDR & Formats Guide",
            f"Windows HDR Status on current monitor: {status}\n"
            f"SDR White Level: {hdr.sdr_white_nits:.0f} nits\n\n"
            "• For native HDR10/HDR10+/HLG/Dolby Vision P5/P8 passthrough, turn ON 'Use HDR' in Windows Display Settings and keep HDR Mode on 'Auto'.\n"
            "• When Windows HDR is OFF, RVL converts HDR videos to fit your panel.\n"
            "• Press Shift+H to switch between SDR, HDR and SDR to HDR. On a screen without HDR these are looks made for your panel, not real HDR.\n"
            "• Bit-Perfect WASAPI Exclusive mode bypasses the Windows Volume Mixer and all audio/video DSP.",
        )

    # --- Drag & Drop / Lifecycle ---

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.open_external_targets(paths, replace=True)
            event.acceptProposedAction()

    def _keep_open_for_job(self) -> bool:
        """Ask before closing throws away a running conversion or recording."""
        job = self._tools_dialog.busy_text() if self._tools_dialog is not None and not self._is_closing else ""
        if not job:
            return False
        answer = QMessageBox.question(self, __app_name__, f"RVL is still working on {job}. Stop it and close RVL?")
        return answer != QMessageBox.StandardButton.Yes

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._keep_open_for_job():
            event.ignore()
            return
        self._is_closing = True
        self._save_resume_timer.stop()
        self._thumb_btn_timer.stop()
        self._initial_open_timer.stop()
        self._display_change_timer.stop()
        self._resume_seek_timer.stop()
        self._sprite_worker_timer.stop()
        self._hdr_banner_check_timer.stop()
        self._fs_transition_gen += 1
        self._fs_settle_timer.stop()
        self._sub_save_timer.stop()
        self._hdr_banner_timer.stop()
        self._ios_hide_timer.stop()
        self._fs_hide_timer.stop()
        self._sleep_timer.stop()
        self.audio_view.track_info.stop()
        self._update_check_timer.stop()
        self.video_surface._click_timer.stop()
        self.video_surface._resize_coalesce_timer.stop()
        self.touch_ctrl_audio._tap_timer.stop()
        if self.config.interface.remember_window and not self._is_fullscreen and not self._is_pip:
            ic = self.config.interface
            ic.window_maximized = self.isMaximized()
            if not self.isMaximized():
                g = self.geometry()
                ic.window_x = g.x()
                ic.window_y = g.y()
                ic.window_width = g.width()
                ic.window_height = g.height()
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sizes[1] > 50:
                ic.playlist_width = sizes[1]
        # Hide window & all floating overlays immediately so closing feels instant while teardown runs
        self._dismiss_status_popup()
        self.status_popup.hide()
        self.stats_overlay.hide()
        self.control_bar.hide_immediately()
        self._menubar_host.hide()
        self.fs_controller.hide_immediately()
        self._hide_ios_overlays(immediate=True)
        if self._active_ios_popup is not None:
            self._active_ios_popup.hide()
        self.pip_controls.hide()
        self.music_mini_card.hide()
        for dlg in (self._effects_dialog, self._quick_effects, self._quick_eq_backing, self._tools_dialog, self._ai_dialog, self._update_dialog):
            if dlg is not None:
                try:
                    dlg.hide()
                except Exception:
                    pass
        self.hide()
        self._persist_current_resume()
        self._save_current_per_file_settings()
        self._persist_playlists_to_db()
        self.store.save(self.config)
        self.taskbar.close()
        self.status_popup.close()
        self.stats_overlay.close()
        self.control_bar.close()
        self._menubar_host.close()
        self.fs_controller.close()
        if self._active_ios_popup is not None:
            self._active_ios_popup.close()
            self._active_ios_popup = None
        self.ios_dock.seek_bar.shutdown()
        for ov in (self.ios_scrim, self.ios_top_bar, self.ios_dock, self.ios_menu_capsule, self.ios_toast, self.ios_hud):
            ov.close()
        self.pip_controls.close()
        self.music_mini_card.close()
        for dlg in (self._effects_dialog, self._quick_effects, self._quick_eq_backing, self._tools_dialog, self._ai_dialog, self._update_dialog):
            if dlg is not None:
                try:
                    if hasattr(dlg, "dispose"):
                        dlg.dispose()
                    else:
                        dlg.close()
                except Exception:
                    pass
        self._quick_eq_backing = None
        self._quick_effects = None
        self._update_dialog = None
        self.toast.close()
        set_sleep_inhibition(False, False)
        self._native_filter.unregister_media_hotkeys()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.removeNativeEventFilter(self._native_filter)
            app.removeEventFilter(self)
        self.smtc.close()
        if self._codec_probe is not None:
            self._codec_probe.stopped = True
        self.mpv.shutdown()
        try:
            QThreadPool.globalInstance().waitForDone(400)
        except Exception:
            pass
        super().closeEvent(event)
