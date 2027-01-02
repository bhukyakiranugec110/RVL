"""Preferences Dialog: Interface/Win11, Video/GPU, Audio, Subtitles, Hotkeys+Mouse, Privacy/Backup, AI Pack, Advanced."""

from __future__ import annotations

from pathlib import Path
import shutil
import sys

from PySide6.QtCore import QRectF, QSize, Qt, QThreadPool
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizeGrip,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.ai.model_manager import (
    MODEL_CATALOG,
    ModelDownloadWorker,
    import_local_model_folder,
    is_model_installed,
)
from rvl.ai.online_subtitles import SUBTITLE_LANGUAGES
from rvl.ai.transcriber import is_whisper_pack_available, resolve_cpu_threads
from rvl.ai.translator import is_nllb_pack_available
from rvl.config.hotkeys import (
    HOTKEY_DEFINITIONS,
    MOUSE_ACTION_CHOICES,
    MOUSE_SLOTS,
    default_hotkey_bindings,
    default_mouse_bindings,
    export_input_bindings,
    find_hotkey_conflicts,
    import_input_bindings,
)
from rvl.config.profiles import QUALITY_PROFILES, UPSCALE_PRESET_LABELS
from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.dll_loader import get_resource_path, is_portable_mode
from rvl.engine.mpv_controller import MpvController
from rvl.engine.option_mapper import TONE_MAPPING_LABELS, VALID_SCALERS, VALID_TONE_MAPPINGS, apply_quality_profile_to_config
from rvl.engine.win32_display import enumerate_gpu_adapters, set_windows_gpu_preference
from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.storage.database import RvlDatabase
from rvl.storage.sync_bundle import export_local_backup_zip, import_local_backup_zip, relocate_data_folder
from rvl.ui.icons import parse_ui_color
from rvl.ui.window_fit import fit_to_screen, make_tabs_scrollable
from rvl.ui.tokens import (
    APP_STYLE_LABELS,
    APPEARANCE_PRESET_LABELS,
    VideoStyleTokens,
    resolve_video_style_tokens,
)


class PreferencesDialog(QDialog):
    def __init__(
        self,
        config: AppConfig,
        store: ConfigStore,
        db: RvlDatabase,
        mpv_ctrl: MpvController,
        parent: QWidget | None = None,
        *,
        tokens: VideoStyleTokens | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._drag_offset = None
        self.config = config
        self.store = store
        self.db = db
        self.mpv_ctrl = mpv_ctrl
        self._dl_worker: ModelDownloadWorker | None = None
        self._video_tokens: VideoStyleTokens = tokens or resolve_video_style_tokens(
            getattr(config.interface, "app_style", "windows"),
            reduce_transparency=bool(getattr(config.interface, "reduce_transparency", False)),
            reduce_motion=bool(getattr(config.interface, "reduce_motion", False)),
            backdrop=getattr(config.interface, "win11_backdrop", "acrylic"),
        )
        self._dlg_bg = self._video_tokens.dialog_bg
        self.setWindowTitle("RVL Preferences")
        self.resize(860, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 8, 14, 10)

        head = QHBoxLayout()
        head.setSpacing(8)
        ico_lbl = QLabel()
        ico_path = get_resource_path("assets", "icons", "rvl.ico")
        if ico_path.is_file():
            ico_lbl.setPixmap(QIcon(str(ico_path)).pixmap(16, 16))
        head.addWidget(ico_lbl)
        self.lbl_title = QLabel("RVL Preferences")
        self.lbl_title.setObjectName("PrefTitle")
        head.addWidget(self.lbl_title, 1)
        btn_close_x = QPushButton("\u2715")
        btn_close_x.setObjectName("PrefHeadClose")
        btn_close_x.setFixedSize(30, 26)
        btn_close_x.setToolTip("Close")
        btn_close_x.clicked.connect(self.reject)
        head.addWidget(btn_close_x)
        root.addLayout(head)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_interface_tab()
        self._build_video_tab()
        self._build_audio_tab()
        self._build_subtitles_tab()
        self._build_hotkeys_tab()
        self._build_mouse_tab()
        self._build_playlist_privacy_tab()
        self._build_ai_tab()
        self._build_advanced_tab()
        make_tabs_scrollable(self.tabs)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        foot = QHBoxLayout()
        foot.addWidget(buttons, 1)
        self._size_grip = QSizeGrip(self)
        foot.addWidget(self._size_grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addLayout(foot)
        self.apply_video_tokens(self._video_tokens)

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._video_tokens = tokens
        dlg_bg = tokens.dialog_bg if tokens.effective_transparency else tokens.solid_fallback_rgba
        self._dlg_bg = dlg_bg
        self.setStyleSheet(
            f"""
            QDialog {{
                background: transparent;
                color: {tokens.text_primary};
            }}
            QLabel {{ background: transparent; }}
            QLabel#PrefTitle {{ color: {tokens.text_primary}; font-size: 14px; font-weight: 600; padding: 4px 2px; }}
            QPushButton#PrefHeadClose {{ background: transparent; border: none; padding: 0; color: {tokens.text_secondary}; }}
            QPushButton#PrefHeadClose:hover {{ background-color: rgba(232, 17, 35, 200); color: #FFFFFF; }}
            QTabWidget::pane {{
                background-color: rgba(255, 255, 255, 6);
                border: 1px solid {tokens.section_border};
                border-radius: 6px;
                padding: 4px;
            }}
            QTabBar::tab {{
                background: transparent;
                color: {tokens.text_secondary};
                padding: 7px 12px;
                border: none;
            }}
            QTabBar::tab:selected {{
                background-color: {tokens.tab_active_bg};
                color: {tokens.text_primary};
                border-bottom: 2px solid {tokens.accent};
                font-weight: 600;
            }}
            QGroupBox {{
                background-color: {tokens.section_bg};
                border: 1px solid {tokens.section_border};
                border-radius: 6px;
                margin-top: 12px;
                padding: 10px 8px 8px 8px;
            }}
            QComboBox QAbstractItemView {{
                background-color: #181B24;
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 36);
                border-radius: 6px;
                padding: 3px;
                outline: 0;
                selection-background-color: {tokens.accent};
                selection-color: #FFFFFF;
            }}
            """
        )
        self.setWindowOpacity(1.0)
        self.update()
        if self.isVisible():
            self._sync_chrome()

    def _sync_chrome(self) -> None:
        hwnd = int(self.winId())
        apply_overlay_dwm_backdrop(
            hwnd,
            dark=True,
            mode="none",
            corner="none",
            enabled=True,
            extend_frame=False,
        )
        rad = 10.0 if self._video_tokens.app_style == "windows" else 22.0
        apply_rounded_window_region(hwnd, self.width(), self.height(), rad, self.devicePixelRatioF())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            rad = 10.0 if self._video_tokens.app_style == "windows" else 22.0
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), rad, self.devicePixelRatioF())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rad = 10.0 if self._video_tokens.app_style == "windows" else 22.0
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.setBrush(parse_ui_color(self._dlg_bg))
        p.drawRoundedRect(r, rad, rad)
        p.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_to_screen(self, QSize(max(860, self.width()), max(730, self.height())))
        self.setWindowOpacity(1.0)
        self._sync_chrome()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 44:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.position().y() < 44:
            self.showNormal() if self.isMaximized() else self.showMaximized()
            return
        super().mouseDoubleClickEvent(event)

    @staticmethod
    def _set_data(cmb: QComboBox, val: object) -> None:
        idx = cmb.findData(val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    # ---------------- TAB 1: INTERFACE & WINDOWS 11 ----------------

    def _build_interface_tab(self) -> None:
        w = QWidget()
        f = QFormLayout(w)
        ic = self.config.interface

        self.cmb_app_style = QComboBox()
        for sid, lbl in APP_STYLE_LABELS:
            self.cmb_app_style.addItem(lbl, sid)
        self._set_data(self.cmb_app_style, getattr(ic, "app_style", "windows"))

        self.cmb_appearance = QComboBox()
        for pid, lbl in APPEARANCE_PRESET_LABELS:
            self.cmb_appearance.addItem(lbl, pid)
        self._set_data(self.cmb_appearance, getattr(ic, "appearance_preset", "auto"))

        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(6)
        self._swatch_btns: dict[str, QPushButton] = {}
        swatch_meta = (
            ("auto", "Auto", "#FF3D9A", "#7C3AED"),
            ("aurora", "Aurora", "#FF3D9A", "#FF8A3D"),
            ("lagoon", "Lagoon", "#22D3EE", "#1D4ED8"),
            ("sunset_vice", "Sunset", "#FF6B5B", "#FBBF24"),
        )
        for pid, label, c1, c2 in swatch_meta:
            sb = QPushButton(label)
            sb.setCheckable(True)
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            fg = "#FFFFFF"
            sb.setStyleSheet(
                f"QPushButton {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {c1},stop:1 {c2}); "
                f"color: {fg}; border: 2px solid transparent; border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 700; }}"
                f"QPushButton:checked {{ border-color: #FFFFFF; }}"
            )
            sb.clicked.connect(lambda _c=False, p=pid: self._select_appearance_swatch(p))
            swatch_row.addWidget(sb)
            self._swatch_btns[pid] = sb
        swatch_row.addStretch(1)
        self._sync_appearance_swatches(getattr(ic, "appearance_preset", "auto"))
        self.cmb_appearance.currentIndexChanged.connect(
            lambda: self._sync_appearance_swatches(str(self.cmb_appearance.currentData()))
        )

        self.chk_reduce_transparency = QCheckBox("Reduce transparency (use solid dark/light surfaces for readability)")
        self.chk_reduce_transparency.setChecked(bool(getattr(ic, "reduce_transparency", False)))

        self.chk_reduce_motion = QCheckBox("Reduce motion (disable drifting backdrop blobs and mesh animation)")
        self.chk_reduce_motion.setChecked(bool(getattr(ic, "reduce_motion", False)))

        self.cmb_backdrop = QComboBox()
        self.cmb_backdrop.addItem("Mica", "mica")
        self.cmb_backdrop.addItem("Acrylic", "acrylic")
        self.cmb_backdrop.addItem("Frosted Glass", "frost")
        self._set_data(self.cmb_backdrop, ic.win11_backdrop)

        self.chk_touch = QCheckBox("Touch Mode (larger controls + swipe/tap/pinch gestures)")
        self.chk_touch.setChecked(ic.touch_mode)

        self.chk_rem_win = QCheckBox("Remember window size and position")
        self.chk_rem_win.setChecked(ic.remember_window)

        self.cmb_fs_mon = QComboBox()
        self.cmb_fs_mon.addItem("Current Window Monitor", "current")
        for idx, scr in enumerate(QGuiApplication.screens()):
            g = scr.geometry()
            self.cmb_fs_mon.addItem(f"Monitor {idx + 1}: {scr.name()} ({g.width()}x{g.height()})", str(idx))
        self._set_data(self.cmb_fs_mon, ic.fullscreen_monitor)

        self.cmb_resume = QComboBox()
        self.cmb_resume.addItem("Always resume from last position", "always")
        self.cmb_resume.addItem("Ask before resuming", "ask")
        self.cmb_resume.addItem("Never resume", "never")
        self._set_data(self.cmb_resume, ic.resume_playback)

        self.spn_hide_ms = QSpinBox()
        self.spn_hide_ms.setRange(500, 15000)
        self.spn_hide_ms.setSuffix(" ms")
        self.spn_hide_ms.setValue(ic.auto_hide_cursor_ms)

        self.chk_osd = QCheckBox("Show On-Screen Display (OSD)")
        self.chk_osd.setChecked(ic.osd_enabled)

        self.cmb_single = QComboBox()
        self.cmb_single.addItem("Single-instance (reuse active window)", "reuse")
        self.cmb_single.addItem("Always open in a new window", "new_window")
        self._set_data(self.cmb_single, ic.single_instance_mode)

        self.chk_pause_others = QCheckBox("Auto-pause other RVL windows when playing")
        self.chk_pause_others.setChecked(ic.auto_pause_other_windows)
        self.chk_mute_others = QCheckBox("Auto-mute other RVL windows when playing")
        self.chk_mute_others.setChecked(ic.auto_mute_other_windows)

        self.chk_sleep = QCheckBox("Prevent Windows sleep/screensaver during playback")
        self.chk_sleep.setChecked(ic.inhibit_sleep)
        self.chk_toast = QCheckBox("Windows Toast notifications (conversion/AI/recording/playlist end)")
        self.chk_toast.setChecked(ic.toast_notifications)

        data_row = QHBoxLayout()
        self.edit_data_dir = QLineEdit(str(self.store.data_dir_for(self.config)))
        self.edit_data_dir.setReadOnly(True)
        btn_relocate = QPushButton("Move Data Folder...")
        btn_relocate.setEnabled(not is_portable_mode())
        btn_relocate.clicked.connect(self._relocate_data_folder)
        data_row.addWidget(self.edit_data_dir, 1)
        data_row.addWidget(btn_relocate)

        f.addRow("App style:", self.cmb_app_style)
        f.addRow("Appearance Palette:", self.cmb_appearance)
        f.addRow("Theme Swatches:", swatch_row)
        f.addRow("", self.chk_reduce_transparency)
        f.addRow("", self.chk_reduce_motion)
        f.addRow("Windows 11 Look:", self.cmb_backdrop)
        f.addRow("", self.chk_touch)
        f.addRow("", self.chk_rem_win)
        f.addRow("Fullscreen Monitor:", self.cmb_fs_mon)
        f.addRow("Resume Playback:", self.cmb_resume)
        f.addRow("Fullscreen Hide Delay:", self.spn_hide_ms)
        f.addRow("", self.chk_osd)
        f.addRow("Window Instance Mode:", self.cmb_single)
        f.addRow("", self.chk_pause_others)
        f.addRow("", self.chk_mute_others)
        f.addRow("", self.chk_sleep)
        f.addRow("", self.chk_toast)
        f.addRow("Portable Mode:", QLabel("ACTIVE (./data)" if is_portable_mode() else "Standard (%APPDATA%)"))
        f.addRow("Data Folder (DB/Cache):", data_row)
        self.tabs.addTab(w, "Interface")

    # ---------------- TAB 2: VIDEO & GPU ----------------

    def _build_video_tab(self) -> None:
        w = QWidget()
        f = QFormLayout(w)
        v = self.config.video

        self.cmb_prof = QComboBox()
        for pid, prof in QUALITY_PROFILES.items():
            self.cmb_prof.addItem(prof.name, pid)
        self._set_data(self.cmb_prof, v.profile)

        self.cmb_gpu = QComboBox()
        self.cmb_gpu.addItem("Direct3D 11 (Recommended for Windows HDR)", "d3d11")
        self.cmb_gpu.addItem("Vulkan (Fallback)", "vulkan")
        self._set_data(self.cmb_gpu, v.gpu_api)

        gpu_row = QHBoxLayout()
        self.cmb_gpu_adapter = QComboBox()
        self.cmb_gpu_adapter.addItem("Auto (System Default)", "")
        for ad in enumerate_gpu_adapters():
            if not ad.is_software:
                self.cmb_gpu_adapter.addItem(f"{ad.description} ({ad.vram_mb} MB VRAM)", ad.description)
        self._set_data(self.cmb_gpu_adapter, v.gpu_adapter)
        btn_win_gpu = QPushButton("Set Win11 High-Perf GPU")
        btn_win_gpu.setEnabled(not is_portable_mode())
        btn_win_gpu.clicked.connect(self._write_windows_gpu_pref)
        gpu_row.addWidget(self.cmb_gpu_adapter, 1)
        gpu_row.addWidget(btn_win_gpu)

        self.cmb_hwdec = QComboBox()
        for h in ("auto-safe", "d3d11va", "nvdec", "auto-copy", "no"):
            self.cmb_hwdec.addItem(h, h)
        self._set_data(self.cmb_hwdec, v.hwdec)

        self.cmb_hdr = QComboBox()
        self.cmb_hdr.addItem("Auto (Passthrough if Windows HDR is ON)", "auto")
        self.cmb_hdr.addItem("Force HDR Passthrough", "passthrough")
        self.cmb_hdr.addItem("Force Tone-Map to SDR", "tonemap")
        self.cmb_hdr.addItem("SDR to HDR (Forced HDR)", "sdr_to_hdr")
        self._set_data(self.cmb_hdr, v.hdr_mode)

        self.cmb_tm = QComboBox()
        self.cmb_tm.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_tm.setMinimumContentsLength(16)
        self.cmb_tm.view().setMinimumWidth(480)
        for tm in VALID_TONE_MAPPINGS:
            self.cmb_tm.addItem(TONE_MAPPING_LABELS.get(tm, tm), tm)
        self._set_data(self.cmb_tm, v.tone_mapping)

        self.cmb_scale = QComboBox()
        self.cmb_cscale = QComboBox()
        self.cmb_dscale = QComboBox()
        for sc in VALID_SCALERS:
            self.cmb_scale.addItem(sc, sc)
            self.cmb_cscale.addItem(sc, sc)
            self.cmb_dscale.addItem(sc, sc)
        self._set_data(self.cmb_scale, v.scale)
        self._set_data(self.cmb_cscale, v.cscale)
        self._set_data(self.cmb_dscale, v.dscale)

        self.cmb_upscale_preset = QComboBox()
        for k, lbl in UPSCALE_PRESET_LABELS.items():
            self.cmb_upscale_preset.addItem(lbl, k)
        self._set_data(self.cmb_upscale_preset, v.upscale_preset)

        self.cmb_max_speed = QComboBox()
        self.cmb_max_speed.addItem("Up to 4.0x (Standard)", 4.0)
        self.cmb_max_speed.addItem("Up to 16.0x (Extended)", 16.0)
        self._set_data(self.cmb_max_speed, 16.0 if v.max_speed >= 15.0 else 4.0)

        self.chk_per_file = QCheckBox("Remember per-file settings (tracks, delays, zoom, aspect, speed)")
        self.chk_per_file.setChecked(v.per_file_settings_enabled)

        self.chk_auto_hz = QCheckBox("Match display refresh rate to video FPS (restores on stop/exit)")
        self.chk_auto_hz.setChecked(v.auto_refresh_rate)

        snap_row = QHBoxLayout()
        self.edit_snap_dir = QLineEdit(v.snapshot_dir)
        self.edit_snap_dir.setPlaceholderText("Default: Pictures\\RVL")
        btn_snap = QPushButton("Browse...")
        btn_snap.clicked.connect(self._browse_snap_dir)
        snap_row.addWidget(self.edit_snap_dir, 1)
        snap_row.addWidget(btn_snap)

        f.addRow("Quality Profile:", self.cmb_prof)
        f.addRow("GPU API (restart):", self.cmb_gpu)
        f.addRow("GPU Adapter (restart):", gpu_row)
        f.addRow("Hardware Decoding:", self.cmb_hwdec)
        f.addRow("HDR Mode:", self.cmb_hdr)
        f.addRow("Tone Mapping:", self.cmb_tm)
        f.addRow("Luma / Chroma / Down:", self._row3(self.cmb_scale, self.cmb_cscale, self.cmb_dscale))
        f.addRow("Shader Preset:", self.cmb_upscale_preset)
        f.addRow("Playback Speed Cap:", self.cmb_max_speed)
        f.addRow("", self.chk_per_file)
        f.addRow("", self.chk_auto_hz)
        f.addRow("Snapshot Folder:", snap_row)
        self.tabs.addTab(w, "Video")

    @staticmethod
    def _row3(a: QWidget, b: QWidget, c: QWidget) -> QWidget:
        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(a)
        hl.addWidget(b)
        hl.addWidget(c)
        return w

    # ---------------- TAB 3: AUDIO ----------------

    def _build_audio_tab(self) -> None:
        w = QWidget()
        f = QFormLayout(w)
        a = self.config.audio

        self.cmb_adev = QComboBox()
        for d in self.mpv_ctrl.get_audio_devices():
            self.cmb_adev.addItem(d["description"] or d["name"], d["name"])
        if self.cmb_adev.findData(a.device) < 0:
            self.cmb_adev.addItem(a.device, a.device)
        self._set_data(self.cmb_adev, a.device)

        self.chk_bp = QCheckBox("Bit-Perfect Audio (locks 100% vol, WASAPI exclusive, disables all DSP)")
        self.chk_bp.setChecked(a.bit_perfect)
        self.chk_wasapi_excl = QCheckBox("WASAPI Exclusive Mode")
        self.chk_wasapi_excl.setChecked(a.wasapi_exclusive)
        # Bit-Perfect always uses exclusive mode, so the box shows that instead of taking clicks it would ignore.
        self._excl_before_bp = a.wasapi_exclusive and not a.bit_perfect

        def _sync_excl(bp: bool) -> None:
            if bp:
                self._excl_before_bp = self.chk_wasapi_excl.isChecked()
            self.chk_wasapi_excl.setChecked(bp or self._excl_before_bp)
            self.chk_wasapi_excl.setEnabled(not bp)

        self.chk_wasapi_excl.setEnabled(not a.bit_perfect)
        self.chk_bp.toggled.connect(_sync_excl)
        self.chk_spdif = QCheckBox("HDMI Bitstream Passthrough (AC-3 / E-AC-3 / DTS / DTS-HD / TrueHD)")
        self.chk_spdif.setChecked(a.hdmi_passthrough)
        self.edit_spdif = QLineEdit(a.spdif_codecs)

        self.chk_link_win_vol = QCheckBox(
            "Link slider to Windows Volume Mixer session (Shared mode only; ignored in WASAPI Exclusive / Bit-Perfect)"
        )
        self.chk_link_win_vol.setChecked(a.link_windows_volume)

        self.cmb_ach = QComboBox()
        for ch, lbl in (("auto-safe", "Auto"), ("stereo", "Stereo (2.0)"), ("5.1", "5.1 Surround"), ("7.1", "7.1 Surround")):
            self.cmb_ach.addItem(lbl, ch)
        self._set_data(self.cmb_ach, a.audio_channels)
        self.chk_downmix = QCheckBox("Downmix multichannel to Stereo")
        self.chk_downmix.setChecked(a.downmix_to_stereo)

        self.edit_alang = QLineEdit(", ".join(a.preferred_audio_langs))
        self.edit_alang.setPlaceholderText("e.g. eng, en, jpn, hin")

        self.cmb_gapless = QComboBox()
        for g in ("weak", "yes", "no"):
            self.cmb_gapless.addItem(g, g)
        self._set_data(self.cmb_gapless, a.gapless)

        f.addRow("Audio Output Device:", self.cmb_adev)
        f.addRow("", self.chk_bp)
        f.addRow("", self.chk_wasapi_excl)
        f.addRow("", self.chk_spdif)
        f.addRow("Passthrough Codecs:", self.edit_spdif)
        f.addRow("", self.chk_link_win_vol)
        f.addRow("Speaker Layout:", self.cmb_ach)
        f.addRow("", self.chk_downmix)
        f.addRow("Preferred Audio Languages:", self.edit_alang)
        f.addRow("Gapless Audio:", self.cmb_gapless)
        self.tabs.addTab(w, "Audio")

    # ---------------- TAB 4: SUBTITLES ----------------

    def _build_subtitles_tab(self) -> None:
        w = QWidget()
        f = QFormLayout(w)
        s = self.config.subtitles

        self.cmb_sub_auto = QComboBox()
        for val, lbl in (("fuzzy", "Fuzzy (Recommended)"), ("exact", "Exact match only"), ("all", "All subtitles in folder"), ("no", "Disabled")):
            self.cmb_sub_auto.addItem(lbl, val)
        self._set_data(self.cmb_sub_auto, s.auto_load)

        self.chk_sub_vis = QCheckBox("Show subtitles by default")
        self.chk_sub_vis.setChecked(s.visibility)
        self.chk_sub_enc = QCheckBox("Auto-detect text encoding & convert SUB / SMI / TTML")
        self.chk_sub_enc.setChecked(s.auto_detect_encoding)

        self.edit_slang = QLineEdit(", ".join(s.preferred_sub_langs))
        self.edit_slang.setPlaceholderText("e.g. eng, en, spa")

        self.cmb_sub_font = QFontComboBox()
        self.cmb_sub_font.setCurrentText(s.font)
        self.spn_sub_size = QDoubleSpinBox()
        self.spn_sub_size.setRange(12.0, 120.0)
        self.spn_sub_size.setValue(s.font_size)

        self.edit_sub_color = QLineEdit(s.color)
        btn_sub_col = QPushButton("Pick...")
        btn_sub_col.clicked.connect(lambda: self._pick_color(self.edit_sub_color))
        sc_row = QHBoxLayout()
        sc_row.addWidget(self.edit_sub_color, 1)
        sc_row.addWidget(btn_sub_col)

        f.addRow("Auto-Load Subtitles:", self.cmb_sub_auto)
        f.addRow("", self.chk_sub_vis)
        f.addRow("", self.chk_sub_enc)
        f.addRow("Preferred Subtitle Languages:", self.edit_slang)
        f.addRow("Font:", self.cmb_sub_font)
        f.addRow("Font Size:", self.spn_sub_size)
        f.addRow("Text Color (#AARRGGBB):", sc_row)
        self.tabs.addTab(w, "Subtitles")

    # ---------------- TAB 5: HOTKEYS (CONFLICT DETECTION + IMPORT/EXPORT) ----------------

    def _build_hotkeys_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        self.lbl_hk_conflict = QLabel()
        self.lbl_hk_conflict.setObjectName("BannerWarn")
        self.lbl_hk_conflict.setVisible(False)
        layout.addWidget(self.lbl_hk_conflict)

        self.hk_table = QTableWidget(len(HOTKEY_DEFINITIONS), 3)
        self.hk_table.setHorizontalHeaderLabels(["Category", "Action", "Shortcut"])
        self.hk_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.hk_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.hk_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.hk_edits: dict[str, QKeySequenceEdit] = {}

        for row, hdef in enumerate(HOTKEY_DEFINITIONS):
            it_cat = QTableWidgetItem(hdef.category)
            it_cat.setFlags(Qt.ItemFlag.ItemIsEnabled)
            it_lbl = QTableWidgetItem(hdef.label)
            it_lbl.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.hk_table.setItem(row, 0, it_cat)
            self.hk_table.setItem(row, 1, it_lbl)

            key_str = self.config.hotkeys.get(hdef.action_id, hdef.default_key)
            kedit = QKeySequenceEdit(QKeySequence(key_str))
            kedit.keySequenceChanged.connect(self._check_hotkey_conflicts)
            self.hk_table.setCellWidget(row, 2, kedit)
            self.hk_edits[hdef.action_id] = kedit

        layout.addWidget(self.hk_table, 1)

        btn_row = QHBoxLayout()
        btn_imp = QPushButton("Import Bindings...")
        btn_exp = QPushButton("Export Bindings...")
        btn_reset = QPushButton("Reset Defaults")
        btn_imp.clicked.connect(self._import_bindings)
        btn_exp.clicked.connect(self._export_bindings)
        btn_reset.clicked.connect(self._reset_hotkeys)
        btn_row.addWidget(btn_imp)
        btn_row.addWidget(btn_exp)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_reset)
        layout.addLayout(btn_row)
        self.tabs.addTab(w, "Hotkeys")
        self._check_hotkey_conflicts()

    def _check_hotkey_conflicts(self) -> None:
        current = {
            aid: ed.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
            for aid, ed in self.hk_edits.items()
        }
        conflicts = find_hotkey_conflicts(current)
        conflicting_aids = {aid for aids in conflicts.values() for aid in aids}
        for row, hdef in enumerate(HOTKEY_DEFINITIONS):
            item = self.hk_table.item(row, 1)
            if item:
                item.setForeground(QColor("#F87171") if hdef.action_id in conflicting_aids else QColor())
        if conflicts:
            summary = "; ".join(f"{k}: {', '.join(v)}" for k, v in conflicts.items())
            self.lbl_hk_conflict.setText(f"Shortcut conflicts detected: {summary}")
            self.lbl_hk_conflict.setVisible(True)
        else:
            self.lbl_hk_conflict.setVisible(False)

    # ---------------- TAB 6: MOUSE MAP ----------------

    def _build_mouse_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel("Customize mouse buttons, wheel, and modifier actions over the video:"))

        self.mouse_table = QTableWidget(len(MOUSE_SLOTS), 2)
        self.mouse_table.setHorizontalHeaderLabels(["Mouse Event", "Action"])
        self.mouse_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.mouse_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.mouse_combos: dict[str, QComboBox] = {}

        for row, (slot, label, default_act) in enumerate(MOUSE_SLOTS):
            it = QTableWidgetItem(f"{label} ({slot})")
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.mouse_table.setItem(row, 0, it)
            cmb = QComboBox()
            for aid, albl in MOUSE_ACTION_CHOICES:
                cmb.addItem(albl, aid)
            cur = self.config.mouse_bindings.get(slot, default_act)
            self._set_data(cmb, cur)
            self.mouse_table.setCellWidget(row, 1, cmb)
            self.mouse_combos[slot] = cmb

        layout.addWidget(self.mouse_table, 1)
        btn_reset_m = QPushButton("Reset Mouse Map to Defaults")
        btn_reset_m.clicked.connect(self._reset_mouse_map)
        layout.addWidget(btn_reset_m, 0, Qt.AlignmentFlag.AlignRight)
        self.tabs.addTab(w, "Mouse Map")

    # ---------------- TAB 7: PLAYLIST, PRIVACY & LOCAL SYNC ----------------

    def _build_playlist_privacy_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        pl_box = QGroupBox("Playlist Behavior")
        f = QFormLayout(pl_box)
        pl = self.config.playlist
        self.cmb_repeat = QComboBox()
        self.cmb_repeat.addItem("Off", "off")
        self.cmb_repeat.addItem("Repeat One", "one")
        self.cmb_repeat.addItem("Repeat All", "all")
        self._set_data(self.cmb_repeat, pl.repeat_mode)
        self.chk_shuffle = QCheckBox("Shuffle playlist")
        self.chk_shuffle.setChecked(pl.shuffle)
        self.chk_auto_adv = QCheckBox("Auto-advance to next item")
        self.chk_auto_adv.setChecked(pl.auto_advance)
        self.chk_recursive = QCheckBox("Scan subfolders recursively")
        self.chk_recursive.setChecked(pl.recursive_folder)
        f.addRow("Default Repeat:", self.cmb_repeat)
        f.addRow("", self.chk_shuffle)
        f.addRow("", self.chk_auto_adv)
        f.addRow("", self.chk_recursive)
        self.chk_network = QCheckBox("Open files from network folders (a NAS or a shared PC)")
        self.chk_network.setToolTip("Windows signs in to that device for you, so only use this on a network you trust. Internet links stay off.")
        self.chk_network.setChecked(pl.network_folders)
        f.addRow("", self.chk_network)
        layout.addWidget(pl_box)

        priv_box = QGroupBox("Privacy & Local Data Cleanup")
        pf = QVBoxLayout(priv_box)
        self.chk_private = QCheckBox("Private Mode (do not record playback history, resume positions, or thumbnails/sprites)")
        self.chk_private.setChecked(self.config.interface.private_mode)
        pf.addWidget(self.chk_private)
        p_btns = QHBoxLayout()
        btn_clr_hist = QPushButton("Clear History")
        btn_clr_thumbs = QPushButton("Clear Thumbnails & Sprites")
        btn_clr_all = QPushButton("Clear All Local Data")
        p_btns.addWidget(btn_clr_hist)
        p_btns.addWidget(btn_clr_thumbs)
        p_btns.addWidget(btn_clr_all)
        pf.addLayout(p_btns)
        layout.addWidget(priv_box)

        sync_box = QGroupBox("Local Backup / Sync Bundle (.zip)")
        sf = QHBoxLayout(sync_box)
        btn_exp_zip = QPushButton("Export Settings + Playlists + History (.zip)...")
        btn_imp_zip = QPushButton("Import Backup (.zip)...")
        sf.addWidget(btn_exp_zip)
        sf.addWidget(btn_imp_zip)
        layout.addWidget(sync_box)
        layout.addStretch(1)

        btn_clr_hist.clicked.connect(self._clear_history)
        btn_clr_thumbs.clicked.connect(self._clear_thumbs)
        btn_clr_all.clicked.connect(self._clear_all)
        btn_exp_zip.clicked.connect(self._export_backup_zip)
        btn_imp_zip.clicked.connect(self._import_backup_zip)
        self.tabs.addTab(w, "Playlist & Privacy")

    # ---------------- TAB 8: OPTIONAL AI PACK & MODELS ----------------

    def _build_ai_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        ai = self.config.ai
        top_form = QFormLayout()
        self.chk_ai_enabled = QCheckBox("Enable AI Subtitles && Offline Translation Pack")
        self.chk_ai_enabled.setChecked(bool(getattr(ai, "enabled", True)))
        self.lbl_ai_pkgs = QLabel(
            f"faster-whisper installed: {'Yes' if is_whisper_pack_available() else 'No'} | "
            f"CTranslate2/SentencePiece installed: {'Yes' if is_nllb_pack_available() else 'No'}"
        )
        self.cmb_ai_whisper = QComboBox()
        for mid, spec in MODEL_CATALOG.items():
            if spec.kind == "whisper":
                self.cmb_ai_whisper.addItem(f"{spec.display_name} ({spec.total_size_label})", mid)
        self._set_data(self.cmb_ai_whisper, ai.whisper_model)

        self.cmb_ai_device = QComboBox()
        self.cmb_ai_device.addItem("CPU (Default)", "cpu")
        self.cmb_ai_device.addItem("CUDA GPU (Optional)", "cuda")
        self._set_data(self.cmb_ai_device, ai.device)

        perf_row = QHBoxLayout()
        self.spn_ai_threads = QSpinBox()
        self.spn_ai_threads.setRange(0, 64)
        self.spn_ai_threads.setSpecialValueText(f"Auto ({resolve_cpu_threads(0)})")
        self.spn_ai_threads.setValue(int(getattr(ai, "cpu_threads", 0)))
        self.spn_ai_beam = QSpinBox()
        self.spn_ai_beam.setRange(1, 10)
        self.spn_ai_beam.setValue(int(getattr(ai, "beam_size", 5)))
        perf_row.addWidget(QLabel("CPU Threads:"))
        perf_row.addWidget(self.spn_ai_threads)
        perf_row.addWidget(QLabel("Beam Size:"))
        perf_row.addWidget(self.spn_ai_beam)
        perf_row.addStretch(1)

        ai_opts_row = QHBoxLayout()
        self.chk_ai_auto_load = QCheckBox("Auto-load generated subtitles")
        self.chk_ai_auto_load.setChecked(bool(getattr(ai, "auto_load_generated_subs", True)))
        self.chk_ai_auto_tidy = QCheckBox("Auto-clean && smart-wrap cues")
        self.chk_ai_auto_tidy.setChecked(bool(getattr(ai, "auto_tidy_generated_subs", True)))
        self.chk_ai_auto_sync = QCheckBox("Auto-open Sync after online import")
        self.chk_ai_auto_sync.setChecked(bool(getattr(ai, "auto_sync_imported_subs", True)))
        ai_opts_row.addWidget(self.chk_ai_auto_load)
        ai_opts_row.addWidget(self.chk_ai_auto_tidy)
        ai_opts_row.addWidget(self.chk_ai_auto_sync)
        ai_opts_row.addStretch(1)

        self.cmb_online_sub_lang = QComboBox()
        for _iso2, iso3, label in SUBTITLE_LANGUAGES:
            self.cmb_online_sub_lang.addItem(label, iso3)
        self._set_data(self.cmb_online_sub_lang, getattr(ai, "preferred_online_lang", "eng"))

        self.edit_os_api_key = QLineEdit(str(getattr(ai, "opensubtitles_api_key", "")))
        self.edit_os_api_key.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.edit_os_api_key.setPlaceholderText("Optional free API key from opensubtitles.com (zero calls unless you click Search)")

        top_form.addRow("AI Subtitles:", self.chk_ai_enabled)
        top_form.addRow("AI Runtime Status:", self.lbl_ai_pkgs)
        top_form.addRow("Default Whisper Model:", self.cmb_ai_whisper)
        top_form.addRow("Compute Device:", self.cmb_ai_device)
        top_form.addRow("Performance:", perf_row)
        top_form.addRow("Subtitle Behavior:", ai_opts_row)
        top_form.addRow("Online Sub Language:", self.cmb_online_sub_lang)
        top_form.addRow("OpenSubtitles API Key:", self.edit_os_api_key)
        layout.addLayout(top_form)

        layout.addWidget(
            QLabel("Offline AI Models (No background network activity; user-initiated download with SHA-256 verification or disk import):")
        )
        self.ai_table = QTableWidget(len(MODEL_CATALOG), 5)
        self.ai_table.setHorizontalHeaderLabels(["Model", "Size", "Status", "SHA-256 (model.bin)", "Source"])
        self.ai_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.ai_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.ai_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.ai_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.ai_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.ai_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.ai_table, 1)

        self.ai_dl_prog = QProgressBar()
        self.ai_dl_lbl = QLabel("Ready")
        dl_row = QHBoxLayout()
        btn_dl = QPushButton("Download Selected Model (Verified)")
        btn_imp_disk = QPushButton("Import Model Folder from Disk...")
        btn_dl_cancel = QPushButton("Cancel Download")
        dl_row.addWidget(btn_dl)
        dl_row.addWidget(btn_imp_disk)
        dl_row.addWidget(btn_dl_cancel)
        dl_row.addStretch(1)
        layout.addLayout(dl_row)
        layout.addWidget(self.ai_dl_prog)
        layout.addWidget(self.ai_dl_lbl)

        btn_dl.clicked.connect(self._download_selected_model)
        btn_imp_disk.clicked.connect(self._import_selected_model)
        btn_dl_cancel.clicked.connect(self._cancel_model_download)
        self._refresh_ai_table()
        self.tabs.addTab(w, "AI Pack")

    def _models_dir(self) -> Path:
        if self.config.ai.model_dir.strip():
            return Path(self.config.ai.model_dir.strip())
        return self.store.data_dir_for(self.config) / "models"

    def _refresh_ai_table(self) -> None:
        mdir = self._models_dir()
        for row, (mid, spec) in enumerate(MODEL_CATALOG.items()):
            installed = is_model_installed(mdir, mid)
            it0 = QTableWidgetItem(spec.display_name)
            it0.setData(Qt.ItemDataRole.UserRole, mid)
            self.ai_table.setItem(row, 0, it0)
            self.ai_table.setItem(row, 1, QTableWidgetItem(spec.total_size_label))
            self.ai_table.setItem(row, 2, QTableWidgetItem("Installed" if installed else "Not Installed"))
            self.ai_table.setItem(row, 3, QTableWidgetItem(spec.model_bin_sha256))
            self.ai_table.setItem(row, 4, QTableWidgetItem(spec.source_url))
        self.ai_table.resizeColumnToContents(1)
        self.ai_table.resizeColumnToContents(2)

    def _selected_model_id(self) -> str | None:
        row = self.ai_table.currentRow()
        if row < 0:
            row = 0
        it = self.ai_table.item(row, 0)
        return str(it.data(Qt.ItemDataRole.UserRole)) if it else None

    def _download_selected_model(self) -> None:
        mid = self._selected_model_id()
        if self._dl_worker is not None:
            self.ai_dl_lbl.setText("Wait for the current download to finish, or cancel it.")
            return
        if not mid or mid not in MODEL_CATALOG:
            return
        spec = MODEL_CATALOG[mid]
        ans = QMessageBox.question(
            self,
            "Download AI Model",
            f"Download {spec.display_name} ({spec.total_size_label})?\nSource: {spec.source_url}\nSHA-256: {spec.model_bin_sha256}",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        worker = ModelDownloadWorker(spec, self._models_dir())
        self._dl_worker = worker
        worker.signals.progress.connect(lambda pct, msg: (self.ai_dl_prog.setValue(pct), self.ai_dl_lbl.setText(msg)))
        worker.signals.finished.connect(self._on_model_dl_done)
        QThreadPool.globalInstance().start(worker)

    def _on_model_dl_done(self, ok: bool, msg: str) -> None:
        self._dl_worker = None
        self._refresh_ai_table()
        self.ai_dl_lbl.setText(msg)
        if not ok and msg != "Cancelled":
            QMessageBox.warning(self, "Model Download", msg)

    def release(self) -> None:
        """Delete this closed dialog, waiting for a running model download that still reports to it."""
        if self._dl_worker is not None:
            self._dl_worker.signals.finished.connect(self.deleteLater)
        else:
            self.deleteLater()

    def _cancel_model_download(self) -> None:
        if self._dl_worker is not None:
            self._dl_worker.cancel_event.set()
        else:
            self.ai_dl_lbl.setText("Nothing is downloading.")

    def _import_selected_model(self) -> None:
        mid = self._selected_model_id()
        if not mid:
            return
        folder = QFileDialog.getExistingDirectory(self, f"Select Local Model Folder for {mid}")
        if not folder:
            return
        try:
            import_local_model_folder(folder, self._models_dir(), mid)
            self._refresh_ai_table()
            self.ai_dl_lbl.setText(f"Imported {mid} from disk")
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))

    # ---------------- TAB 9: ADVANCED ----------------

    def _build_advanced_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        info = QLabel(
            f"Raw libmpv options (one key=value per line).\n"
            f"Config: {self.store.config_path}\n"
            f"Data Dir: {self.store.data_dir_for(self.config)}\n"
            "Note: Network/script options remain locked off."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        self.txt_raw_mpv = QPlainTextEdit(self.config.advanced.raw_mpv_options)
        layout.addWidget(self.txt_raw_mpv, 1)
        self.tabs.addTab(w, "Advanced")

    # ---------------- ACTIONS ----------------

    def _relocate_data_folder(self) -> None:
        new_dir = QFileDialog.getExistingDirectory(self, "Select New Local / OneDrive Data Folder")
        if not new_dir:
            return
        old_dir = self.store.data_dir_for(self.config)
        try:
            relocate_data_folder(old_dir, Path(new_dir))
            self.config.interface.data_dir = new_dir
            self.edit_data_dir.setText(new_dir)
            QMessageBox.information(self, "Data Folder Moved", f"Copied library/history/thumbs to:\n{new_dir}\nRestart to reopen DB at the new location.")
        except Exception as exc:
            QMessageBox.warning(self, "Move Failed", str(exc))

    def _write_windows_gpu_pref(self) -> None:
        exe = sys.executable if getattr(sys, "frozen", False) else sys.executable
        if set_windows_gpu_preference(exe, 2):
            QMessageBox.information(self, "Windows GPU Preference", f"Set High-Performance GPU preference for:\n{exe}")
        else:
            QMessageBox.warning(self, "Windows GPU Preference", "Failed to write GPU preference (disabled in Portable Mode).")

    def _browse_snap_dir(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Select Snapshot Directory")
        if p:
            self.edit_snap_dir.setText(p)

    def _pick_color(self, line_edit: QLineEdit) -> None:
        col = QColorDialog.getColor(parent=self, options=QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if col.isValid():
            line_edit.setText(col.name(col.NameFormat.HexArgb).upper())

    def _reset_hotkeys(self) -> None:
        defaults = default_hotkey_bindings()
        for aid, edit in self.hk_edits.items():
            edit.setKeySequence(QKeySequence(defaults.get(aid, "")))
        self._check_hotkey_conflicts()

    def _reset_mouse_map(self) -> None:
        defaults = default_mouse_bindings()
        for slot, cmb in self.mouse_combos.items():
            self._set_data(cmb, defaults.get(slot, "none"))

    def _export_bindings(self) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "Export Input Bindings", "rvl_bindings.json", "JSON (*.json)")
        if not p:
            return
        hk = {aid: ed.keySequence().toString(QKeySequence.SequenceFormat.PortableText) for aid, ed in self.hk_edits.items()}
        mb = {slot: str(cmb.currentData()) for slot, cmb in self.mouse_combos.items()}
        export_input_bindings(p, hk, mb)

    def _import_bindings(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Import Input Bindings", "", "JSON (*.json)")
        if not p:
            return
        try:
            hk, mb = import_input_bindings(p)
            for aid, key_str in hk.items():
                if aid in self.hk_edits:
                    self.hk_edits[aid].setKeySequence(QKeySequence(key_str))
            for slot, act in mb.items():
                if slot in self.mouse_combos:
                    self._set_data(self.mouse_combos[slot], act)
            self._check_hotkey_conflicts()
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))

    def _clear_history(self) -> None:
        self.db.clear_history()
        self.store.save_resume_map({})
        self.config.interface.recent_files.clear()
        QMessageBox.information(self, "Privacy", "Playback history and recent files cleared.")

    def _clear_thumbs(self) -> None:
        data_dir = self.store.data_dir_for(self.config)
        for sub in ("thumbs", "sprites"):
            shutil.rmtree(data_dir / sub, ignore_errors=True)
        self.db.clear_thumbnails_metadata()
        QMessageBox.information(self, "Privacy", "Thumbnail and sprite cache cleared.")

    def _clear_all(self) -> None:
        ans = QMessageBox.question(self, "Clear All Data", "Delete all local library metadata, history, per-file settings, playlists, and cached thumbnails?")
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.db.clear_all_data()
        self.store.save_resume_map({})
        self.config.interface.recent_files.clear()
        data_dir = self.store.data_dir_for(self.config)
        for sub in ("thumbs", "sprites"):
            shutil.rmtree(data_dir / sub, ignore_errors=True)
        QMessageBox.information(self, "Privacy", "All local data cleared.")

    def _export_backup_zip(self) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "Export Local Backup", "rvl_backup.zip", "ZIP Archive (*.zip)")
        if p:
            self.store.save(self.config)
            export_local_backup_zip(p, self.store, self.config)
            QMessageBox.information(self, "Backup Exported", f"Saved backup to:\n{p}")

    def _import_backup_zip(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Import Local Backup", "", "ZIP Archive (*.zip)")
        if not p:
            return
        restored = import_local_backup_zip(p, self.store, self.config)
        QMessageBox.information(
            self,
            "Backup Restored",
            f"Restored: {', '.join(restored) or 'nothing'}.\nRestart RVL to load restored database & settings.",
        )

    def _select_appearance_swatch(self, preset_id: str) -> None:
        self._set_data(self.cmb_appearance, preset_id)
        self._sync_appearance_swatches(preset_id)

    def _sync_appearance_swatches(self, preset_id: str) -> None:
        for pid, btn in self._swatch_btns.items():
            btn.blockSignals(True)
            btn.setChecked(pid == preset_id)
            btn.blockSignals(False)

    def _save_and_accept(self) -> None:
        ic = self.config.interface
        ic.app_style = str(self.cmb_app_style.currentData())
        ic.theme = "dark"
        ic.appearance_preset = str(self.cmb_appearance.currentData())
        ic.reduce_transparency = self.chk_reduce_transparency.isChecked()
        ic.reduce_motion = self.chk_reduce_motion.isChecked()
        ic.win11_backdrop = str(self.cmb_backdrop.currentData())
        ic.touch_mode = self.chk_touch.isChecked()
        ic.remember_window = self.chk_rem_win.isChecked()
        ic.fullscreen_monitor = str(self.cmb_fs_mon.currentData())
        ic.resume_playback = str(self.cmb_resume.currentData())
        ic.auto_hide_cursor_ms = int(self.spn_hide_ms.value())
        ic.osd_enabled = self.chk_osd.isChecked()
        ic.single_instance_mode = str(self.cmb_single.currentData())
        ic.single_instance = ic.single_instance_mode == "reuse"
        ic.auto_pause_other_windows = self.chk_pause_others.isChecked()
        ic.auto_mute_other_windows = self.chk_mute_others.isChecked()
        ic.inhibit_sleep = self.chk_sleep.isChecked()
        ic.toast_notifications = self.chk_toast.isChecked()
        ic.private_mode = self.chk_private.isChecked()

        v = self.config.video
        chosen_prof = str(self.cmb_prof.currentData())
        if chosen_prof != v.profile:
            apply_quality_profile_to_config(self.config, chosen_prof)
        v.gpu_api = str(self.cmb_gpu.currentData())
        v.gpu_adapter = str(self.cmb_gpu_adapter.currentData())
        v.hwdec = str(self.cmb_hwdec.currentData())
        v.hdr_mode = str(self.cmb_hdr.currentData())
        v.tone_mapping = str(self.cmb_tm.currentData())
        v.scale = str(self.cmb_scale.currentData())
        v.cscale = str(self.cmb_cscale.currentData())
        v.dscale = str(self.cmb_dscale.currentData())
        v.upscale_preset = str(self.cmb_upscale_preset.currentData())
        v.max_speed = float(self.cmb_max_speed.currentData())
        v.per_file_settings_enabled = self.chk_per_file.isChecked()
        v.auto_refresh_rate = self.chk_auto_hz.isChecked()
        v.snapshot_dir = self.edit_snap_dir.text().strip()

        a = self.config.audio
        a.device = str(self.cmb_adev.currentData())
        a.bit_perfect = self.chk_bp.isChecked()
        if a.bit_perfect:
            a.audiophile_mode = False
        a.wasapi_exclusive = self.chk_wasapi_excl.isChecked() or a.bit_perfect
        a.hdmi_passthrough = self.chk_spdif.isChecked()
        a.spdif_codecs = self.edit_spdif.text().strip() or "ac3,eac3,dts,dts-hd,truehd"
        a.link_windows_volume = self.chk_link_win_vol.isChecked()
        a.audio_channels = str(self.cmb_ach.currentData())
        a.downmix_to_stereo = self.chk_downmix.isChecked()
        a.preferred_audio_langs = [x.strip() for x in self.edit_alang.text().split(",") if x.strip()]
        a.gapless = str(self.cmb_gapless.currentData())

        s = self.config.subtitles
        s.auto_load = str(self.cmb_sub_auto.currentData())
        s.visibility = self.chk_sub_vis.isChecked()
        s.auto_detect_encoding = self.chk_sub_enc.isChecked()
        s.preferred_sub_langs = [x.strip() for x in self.edit_slang.text().split(",") if x.strip()]
        s.font = self.cmb_sub_font.currentFont().family()
        s.font_size = float(self.spn_sub_size.value())
        s.color = self.edit_sub_color.text().strip() or "#FFFFF59D"

        for aid, edit in self.hk_edits.items():
            self.config.hotkeys[aid] = edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        for slot, cmb in self.mouse_combos.items():
            self.config.mouse_bindings[slot] = str(cmb.currentData())

        pl = self.config.playlist
        pl.repeat_mode = str(self.cmb_repeat.currentData())
        pl.shuffle = self.chk_shuffle.isChecked()
        pl.auto_advance = self.chk_auto_adv.isChecked()
        pl.recursive_folder = self.chk_recursive.isChecked()
        pl.network_folders = self.chk_network.isChecked()

        self.config.ai.enabled = self.chk_ai_enabled.isChecked()
        self.config.ai.whisper_model = str(self.cmb_ai_whisper.currentData())
        self.config.ai.device = str(self.cmb_ai_device.currentData())
        self.config.ai.cpu_threads = int(self.spn_ai_threads.value())
        self.config.ai.beam_size = int(self.spn_ai_beam.value())
        self.config.ai.auto_load_generated_subs = self.chk_ai_auto_load.isChecked()
        self.config.ai.auto_tidy_generated_subs = self.chk_ai_auto_tidy.isChecked()
        self.config.ai.auto_sync_imported_subs = self.chk_ai_auto_sync.isChecked()
        self.config.ai.preferred_online_lang = str(self.cmb_online_sub_lang.currentData())
        self.config.ai.opensubtitles_api_key = self.edit_os_api_key.text().strip()
        self.config.advanced.raw_mpv_options = self.txt_raw_mpv.toPlainText()
        self.accept()
