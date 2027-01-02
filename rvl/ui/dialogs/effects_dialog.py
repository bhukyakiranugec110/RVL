"""Live Effects & Filters dialog: Video/HDR/NR/Looks/Shaders, 10/20-band Audio EQ, Track Sync, Subtitle Style."""

from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter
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
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizeGrip,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.config.profiles import QUALITY_PROFILES, UPSCALE_PRESET_LABELS
from rvl.config.settings import (
    BUILTIN_VIDEO_COLOR_PROFILES,
    HDR_GRADE_RANGES,
    AppConfig,
    SubtitleConfig,
    apply_audio_profile_to_config,
    apply_hdr_grade_preset,
    apply_output_profile_to_audio,
    hdr_grade_values,
    pick_video_look,
    save_current_to_output_profile,
    settle_video_look,
)
from rvl.config.video_looks import OWN_LOOK, REFERENCE
from rvl.engine.audiophile import set_audiophile_mode
from rvl.engine.dll_loader import get_resource_path
from rvl.engine.mpv_controller import MpvController
from rvl.engine.option_mapper import (
    BUILTIN_EQ_PRESETS_10,
    BUILTIN_EQ_PRESETS_20,
    EQ_BAND_FREQUENCIES,
    EQ_BAND_FREQUENCIES_20,
    HDR_MODE_LABELS,
    VALID_GAMUT_MODES,
    VALID_SCALERS,
    TONE_MAPPING_LABELS,
    VALID_TONE_MAPPINGS,
    VLC_EQ_BAND_FREQUENCIES,
    apply_quality_profile_to_config,
    discover_available_shaders,
    eq_frequencies_for_mode,
    interpolate_eq_bands_log,
    parse_autoeq_txt,
    recommended_preamp_for_preset,
)
from rvl.engine.display_profiler import PANEL_CLASS_LABELS
from rvl.engine.win32_display import query_windows_hdr_info
from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.ui.audiophile_page import AudiophilePage
from rvl.ui.gpu_picture_panels import DriverUpscalePanel, HdrGradePanel, sync_hdr_only_controls
from rvl.ui.frost import mark_frosted, paint_frosted_window
from rvl.ui.look_picker import choose_look, fill_look_combo
from rvl.ui.tokens import VideoStyleTokens, main_button_qss, resolve_video_style_tokens, small_text, surface
from rvl.ui.window_fit import fit_to_screen, make_tabs_scrollable


_BIT_PERFECT_BANNER = (
    "Bit-Perfect Mode is active: Equalizer, Preamp, Compressor, Stereo Widener, Bass/Treble, Balance, "
    "Normalizer, ReplayGain, and Visualizations are bypassed."
)


class EffectsDialog(QDialog):
    """Non-modal live Effects & Filters + Track Sync + Subtitle Designer dialog."""

    config_applied = Signal()
    compact_requested = Signal()

    def __init__(
        self,
        config: AppConfig,
        mpv_ctrl: MpvController,
        parent: QWidget | None = None,
        *,
        scroll_pages: bool = True,
    ) -> None:
        super().__init__(parent)
        # Frameless see-through panel with our own title bar (DWM glass would render the video black).
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        mark_frosted(self)
        self._drag_offset = None
        self.config = config
        self.mpv_ctrl = mpv_ctrl
        self._loading = False
        self._audio_apply_ready_at = 0.0
        self._audio_apply_timer = QTimer(self)
        self._audio_apply_timer.setSingleShot(True)
        self._audio_apply_timer.timeout.connect(self._flush_audio_apply)
        self._video_tokens: VideoStyleTokens = resolve_video_style_tokens(
            getattr(config.interface, "app_style", "windows"),
            reduce_transparency=bool(getattr(config.interface, "reduce_transparency", False)),
            reduce_motion=bool(getattr(config.interface, "reduce_motion", False)),
            backdrop=getattr(config.interface, "win11_backdrop", "acrylic"),
        )
        self.setWindowTitle("Effects & Filters")
        self.resize(1020, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 8, 14, 10)

        # Title bar: drag handle + Compact (quick controls) + Close
        head = QHBoxLayout()
        head.setSpacing(6)
        self.lbl_title = QLabel("Effects & Filters")
        self.lbl_title.setObjectName("EffTitle")
        head.addWidget(self.lbl_title, 1)
        self.btn_compact = QPushButton("Compact")
        self.btn_compact.setObjectName("EffHeadBtn")
        self.btn_compact.setToolTip("Minimise to Quick Effects (video & audio quick controls)")
        self.btn_compact.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_compact.clicked.connect(self.compact_requested.emit)
        head.addWidget(self.btn_compact)
        self.btn_close_x = QPushButton("\u2715")
        self.btn_close_x.setObjectName("EffHeadClose")
        self.btn_close_x.setFixedSize(30, 26)
        self.btn_close_x.setToolTip("Close")
        self.btn_close_x.clicked.connect(self.close)
        head.addWidget(self.btn_close_x)
        root.addLayout(head)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_video_tab()
        self._build_audio_tab()
        self._build_sync_tab()
        self._build_subtitle_style_tab()
        if scroll_pages:  # the iOS sheet borrows these pages and scrolls them itself
            make_tabs_scrollable(self.audio_subtabs)  # each audio page on its own, so the EQ keeps its size
            make_tabs_scrollable(self.tabs)
        self._opened_once = False

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.close)
        btn_box.accepted.connect(self.close)
        foot = QHBoxLayout()
        foot.addWidget(btn_box, 1)
        self._size_grip = QSizeGrip(self)
        foot.addWidget(self._size_grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addLayout(foot)
        self.apply_video_tokens(self._video_tokens)
        self.refresh_from_config()

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        """Apply Part A Windows Acrylic/Mica glass materials without changing dialog layout."""
        self._style_save_button()
        blue = small_text("#7DD3FC")
        self.lbl_display_summary.setStyleSheet(f"font-size: 11px; color: {blue}; font-weight: 600; background: transparent;")
        self.lbl_picture_mode.setStyleSheet(f"font-size: 11px; color: {blue}; background: transparent;")
        self._video_tokens = tokens
        self.setStyleSheet(
            f"""
            QDialog {{
                background: transparent;
                color: {tokens.text_primary};
            }}
            QLabel {{ background: transparent; }}
            QLabel#EffTitle {{ color: {tokens.text_primary}; font-size: 14px; font-weight: 600; padding: 4px 2px; }}
            QPushButton#EffHeadBtn {{ padding: 3px 12px; }}
            QPushButton#EffHeadClose {{ background: transparent; border: none; padding: 0; color: {tokens.text_secondary}; }}
            QPushButton#EffHeadClose:hover {{ background-color: rgba(232, 17, 35, 200); color: #FFFFFF; }}
            QScrollArea, QScrollArea > QWidget > QWidget {{
                background: transparent;
                border: none;
            }}
            QTabWidget::pane {{
                background-color: rgba(255, 255, 255, 6);
                border: 1px solid {tokens.section_border};
                border-radius: 6px;
            }}
            QTabBar::tab {{
                background: transparent;
                color: {tokens.text_secondary};
                padding: 7px 14px;
                border: none;
                border-bottom: 2px solid transparent;
                margin-right: 4px;
            }}
            QTabBar::tab:selected {{
                background-color: {tokens.tab_active_bg};
                color: {tokens.text_primary};
                font-weight: 600;
                border-bottom: 2px solid {tokens.accent};
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
            }}
            QGroupBox {{
                background-color: {tokens.section_bg};
                border: 1px solid {tokens.section_border};
                border-radius: 8px;
                margin-top: 10px;
                padding: 8px 10px 8px 10px;
                font-weight: 600;
                color: {tokens.text_primary};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
                color: {tokens.text_secondary};
            }}
            QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QListWidget {{
                background-color: {tokens.input_bg};
                border: 1px solid {tokens.input_border};
                border-radius: 5px;
                color: {tokens.text_primary};
                padding: 4px 8px;
            }}
            QPushButton {{
                background-color: {tokens.btn_bg};
                border: 1px solid {tokens.btn_border};
                border-radius: 5px;
                color: {tokens.text_primary};
                padding: 5px 12px;
            }}
            QPushButton:hover {{
                background-color: {tokens.btn_hover_bg};
            }}
            QPushButton:pressed {{
                background-color: {tokens.btn_press_bg};
            }}
            QSlider::groove:horizontal {{
                background: {tokens.slider_track};
                height: 4px;
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                background: {tokens.slider_fill};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: #FFFFFF;
                border: 1px solid {"rgba(15, 17, 21, 70)" if tokens.is_light else "rgba(255, 255, 255, 210)"};
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {surface("#181B24")};
                color: {tokens.text_primary};
                border: 1px solid rgba(255, 255, 255, 36);
                border-radius: 6px;
                padding: 3px;
                outline: 0;
                selection-background-color: {tokens.accent};
                selection-color: {tokens.accent_ink};
            }}
            """
        )
        # Real translucency (DWM backdrop behind a per-pixel-alpha client area) instead of fading the
        # whole window with setWindowOpacity, which also washed out every label and control.
        self.setWindowOpacity(1.0)
        self.audiophile_page.set_tokens(tokens)
        self.update()
        if self.isVisible():
            self._sync_chrome()

    def _sync_chrome(self) -> None:
        # No Windows material (it would sample the video as black): paint_frosted_window draws the glass.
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
        paint_frosted_window(p, self, self._video_tokens, 10.0 if self._video_tokens.app_style == "windows" else 22.0)
        p.end()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self.update()  # the glass shows whatever is behind the new place

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # First open: tall enough to show everything where the screen allows it, scrolling where it does not.
        fit_to_screen(self, None if self._opened_once else QSize(1020, 960))
        self._opened_once = True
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

    # ---------------- TAB 0: VIDEO, HDR, NR, COLOR LOOKS, SHADER CHAIN ----------------

    def _build_video_tab(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        def _labeled_cell(label_text: str, widget: QWidget, *, caption_w: int = 0) -> QWidget:
            cell = QWidget()
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(2)
            lbl = QLabel(label_text)
            lbl.setStyleSheet("font-size: 11px; color: rgba(255, 255, 255, 195); font-weight: 500; background: transparent;")
            if caption_w > 0:
                lbl.setMinimumWidth(caption_w)
            cl.addWidget(lbl)
            cl.addWidget(widget)
            return cell

        def _slider_cell(label_text: str, sld: QSlider, val_lbl: QLabel | None = None) -> QWidget:
            cell = QWidget()
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(2)
            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(4)
            lbl = QLabel(label_text)
            lbl.setStyleSheet("font-size: 11px; color: rgba(255, 255, 255, 195); font-weight: 500; background: transparent;")
            top.addWidget(lbl, 1)
            if val_lbl is not None:
                val_lbl.setStyleSheet("font-size: 10.5px; color: rgba(255, 255, 255, 175); font-weight: 600; background: transparent;")
                top.addWidget(val_lbl)
            cl.addLayout(top)
            cl.addWidget(sld)
            return cell

        hdr_banner_row = QHBoxLayout()
        hdr_banner_row.setContentsMargins(2, 0, 2, 0)
        self.hdr_status_lbl = QLabel()
        self.hdr_status_lbl.setWordWrap(True)
        btn_win_hdr = QPushButton("Open Windows HDR Settings")
        btn_win_hdr.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:display")))
        hdr_banner_row.addWidget(self.hdr_status_lbl, 1)
        hdr_banner_row.addWidget(btn_win_hdr)
        layout.addLayout(hdr_banner_row)

        # Profile & Decoder (compact 2-column row)
        prof_box = QGroupBox("Profile && Decoder")
        pg = QGridLayout(prof_box)
        pg.setContentsMargins(8, 6, 8, 6)
        pg.setHorizontalSpacing(10)
        pg.setVerticalSpacing(4)
        self.cmb_profile = QComboBox()
        for pid, prof in QUALITY_PROFILES.items():
            self.cmb_profile.addItem(prof.name, pid)
        self.cmb_hwdec = QComboBox()
        for hw in ("auto-safe", "d3d11va", "nvdec", "auto-copy", "no"):
            self.cmb_hwdec.addItem(hw, hw)
        pg.addWidget(_labeled_cell("Quality Profile", self.cmb_profile), 0, 0)
        pg.addWidget(_labeled_cell("Hardware Decoder", self.cmb_hwdec), 0, 1)
        pg.setColumnStretch(0, 1)
        pg.setColumnStretch(1, 1)
        layout.addWidget(prof_box)

        # Detected Display & Theatre Tuning (per-monitor EDID/ACI2/DXGI profiler)
        disp_box = QGroupBox("Detected Display && Theatre Tuning (Per-Monitor)")
        dg = QGridLayout(disp_box)
        dg.setContentsMargins(8, 6, 8, 6)
        dg.setHorizontalSpacing(10)
        dg.setVerticalSpacing(6)
        self.lbl_display_summary = QLabel("Detecting display capabilities...")
        self.lbl_display_summary.setWordWrap(True)
        self.cmb_display_tuning = QComboBox()
        self.cmb_display_tuning.addItem("Off (Manual Only)", "off")
        self.cmb_display_tuning.addItem("Accurate (Reference Hardware Match)", "accurate")
        self.cmb_display_tuning.addItem("Cinema (Panel-Tuned Enhancement)", "cinema")
        self.cmb_display_panel = QComboBox()
        for pk_id, pk_lbl in PANEL_CLASS_LABELS.items():
            self.cmb_display_panel.addItem(pk_lbl, pk_id)
        self.cmb_viewing_room = QComboBox()
        self.cmb_viewing_room.addItem("Dark Room", "dark")
        self.cmb_viewing_room.addItem("Normal Room", "normal")
        self.cmb_viewing_room.addItem("Bright Room", "bright")
        self.spn_display_peak = QSpinBox()
        self.spn_display_peak.setRange(0, 4000)
        self.spn_display_peak.setSingleStep(10)
        self.spn_display_peak.setSpecialValueText("Auto")
        self.spn_display_peak.setSuffix(" nits")
        self.spn_display_peak.setToolTip("0 = Auto from EDID/HDR/Panel DB. Otherwise manual peak nits (80–4000).")
        self.spn_display_contrast = QSpinBox()
        self.spn_display_contrast.setRange(-1, 1000000)
        self.spn_display_contrast.setSingleStep(100)
        self.spn_display_contrast.setSpecialValueText("Infinite (OLED)")
        self.spn_display_contrast.setToolTip("0 = Auto, -1 = Infinite (OLED), or static ratio (e.g. 800 IPS, 3000 VA).")
        self.cmb_cinema_motion = QComboBox()
        self.cmb_cinema_motion.addItem("Off (Native Cadence)", "off")
        self.cmb_cinema_motion.addItem("Smooth 24p on Non-Int Hz (60/165/180 Hz)", "smooth_24p")
        tlut_cell = QWidget()
        tlut_row = QHBoxLayout(tlut_cell)
        tlut_row.setContentsMargins(0, 0, 0, 0)
        tlut_row.setSpacing(6)
        self.edit_target_lut = QLineEdit()
        self.edit_target_lut.setPlaceholderText("Optional display calibration 3D LUT (.cube)...")
        btn_tlut = QPushButton("Browse...")
        btn_tlut_clr = self.btn_tlut_clr = QPushButton("Clear")
        btn_tlut.clicked.connect(self._browse_target_lut)
        btn_tlut_clr.clicked.connect(lambda: self._set_target_lut(""))
        tlut_row.addWidget(self.edit_target_lut, 1)
        tlut_row.addWidget(btn_tlut)
        tlut_row.addWidget(btn_tlut_clr)
        self.chk_grain_safe_deband = QCheckBox("Film-Grain Safe Deband (preserves 35mm grain)")

        dg.addWidget(self.lbl_display_summary, 0, 0, 1, 3)
        scan_row = QHBoxLayout()
        scan_row.setContentsMargins(0, 0, 0, 0)
        scan_row.setSpacing(6)
        self.btn_scan_panel = QPushButton("Scan && Download Panel Profile")
        self.btn_scan_panel.setToolTip(
            "Reads your monitor's EDID ID, downloads only the single matching profile (~1 KB) from RVL GitHub, and applies tuning + tone-map live."
        )
        self.btn_clear_panel_cache = QPushButton("Clear Cache")
        self.btn_clear_panel_cache.setToolTip("Delete cached downloaded panel profiles")
        self.lbl_panel_scan_status = QLabel("On-demand cloud profiles: offline until clicked.")
        self.lbl_panel_scan_status.setProperty("quiet", True)
        self.lbl_panel_scan_status.setStyleSheet("font-size: 11px; background: transparent;")
        self.lbl_panel_scan_status.setWordWrap(True)
        self.btn_scan_panel.clicked.connect(self._scan_and_download_panel_profile)
        self.btn_clear_panel_cache.clicked.connect(self._clear_panel_profile_cache)
        scan_row.addWidget(self.btn_scan_panel)
        scan_row.addWidget(self.btn_clear_panel_cache)
        scan_row.addWidget(self.lbl_panel_scan_status, 1)
        dg.addLayout(scan_row, 4, 0, 1, 3)
        dg.addWidget(_labeled_cell("Display Tuning", self.cmb_display_tuning), 1, 0)
        dg.addWidget(_labeled_cell("Panel Type", self.cmb_display_panel), 1, 1)
        dg.addWidget(_labeled_cell("Viewing Room", self.cmb_viewing_room), 1, 2)
        dg.addWidget(_labeled_cell("Peak Luminance Override", self.spn_display_peak), 2, 0)
        dg.addWidget(_labeled_cell("Contrast (-1=inf, 0=Auto)", self.spn_display_contrast), 2, 1)
        dg.addWidget(_labeled_cell("Cinema Motion", self.cmb_cinema_motion), 2, 2)
        dg.addWidget(_labeled_cell("Target Calibration LUT (target-lut)", tlut_cell), 3, 0, 1, 2)
        dg.addWidget(self.chk_grain_safe_deband, 3, 2, Qt.AlignmentFlag.AlignBottom)
        for col in range(3):
            dg.setColumnStretch(col, 1)
        layout.addWidget(disp_box)

        # HDR controls (compact 3x3 grid + 3-col slider row)
        hdr_box = QGroupBox("HDR && Color Management (Live)")
        hg = QGridLayout(hdr_box)
        hg.setContentsMargins(8, 6, 8, 6)
        hg.setHorizontalSpacing(10)
        hg.setVerticalSpacing(6)
        self.cmb_hdr_mode = QComboBox()
        for mode_id, mode_lbl in HDR_MODE_LABELS:
            self.cmb_hdr_mode.addItem(mode_lbl, mode_id)
        self.cmb_tonemap = QComboBox()
        self.cmb_tonemap.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_tonemap.setMinimumContentsLength(12)
        self.cmb_tonemap.view().setMinimumWidth(480)
        for tm in VALID_TONE_MAPPINGS:
            self.cmb_tonemap.addItem(TONE_MAPPING_LABELS.get(tm, tm), tm)
        self.cmb_peak = QComboBox()
        for val in ("auto", "yes", "no"):
            self.cmb_peak.addItem(val, val)
        self.cmb_gamut = QComboBox()
        for g in VALID_GAMUT_MODES:
            self.cmb_gamut.addItem(g, g)
        self.cmb_target_peak = QComboBox()
        self.cmb_target_peak.setEditable(True)
        for p in ("auto", "100", "200", "400", "600", "800", "1000", "1400"):
            self.cmb_target_peak.addItem(p)
        self.cmb_ref_white = QComboBox()
        self.cmb_ref_white.setEditable(True)
        for rw in ("auto", "80", "100", "120", "160", "203", "250"):
            self.cmb_ref_white.addItem(rw)
        self.chk_icc_auto = QCheckBox("Use Windows Display ICC Profile (icc-profile-auto)")
        self.cmb_hdr_trc = QComboBox()
        for trc in ("gamma2.2", "gamma2.4", "srgb", "bt.1886", "auto"):
            self.cmb_hdr_trc.addItem(trc, trc)
        self.sld_hdr_contrast = self._make_slider(0, 100, 55)
        self.lbl_hdr_contrast = QLabel("0.55")
        self.sld_hdr_shadow = self._make_slider(0, 200, 75)
        self.lbl_hdr_shadow = QLabel("0.75")
        self.sld_hdr_bright = self._make_slider(0, 200, 75)
        self.lbl_hdr_bright = QLabel("0.75")
        self.sld_hdr_contrast.valueChanged.connect(lambda val: self.lbl_hdr_contrast.setText(f"{val / 100.0:.2f}"))
        self.sld_hdr_shadow.valueChanged.connect(lambda val: self.lbl_hdr_shadow.setText(f"{val / 100.0:.2f}"))
        self.sld_hdr_bright.valueChanged.connect(lambda val: self.lbl_hdr_bright.setText(f"{val / 100.0:.2f}"))
        self.cmb_color_range = QComboBox()
        for val, lbl in (("auto", "Auto (Recommended)"), ("limited", "Limited (16-235 TV)"), ("full", "Full (0-255 PC / OLED)")):
            self.cmb_color_range.addItem(lbl, val)
        self.cmb_dither = QComboBox()
        for val, lbl in (
            ("error-diffusion", "Error Diffusion (Anti-Banding Gradient)"),
            ("fruit", "Fruit (Blue Noise)"),
            ("ordered", "Ordered (Fast)"),
            ("no", "Off"),
        ):
            self.cmb_dither.addItem(lbl, val)

        hg.addWidget(_labeled_cell("HDR Mode", self.cmb_hdr_mode), 0, 0)
        hg.addWidget(_labeled_cell("Tone Mapping", self.cmb_tonemap), 0, 1)
        hg.addWidget(_labeled_cell("Dynamic Peak Detection", self.cmb_peak), 0, 2)
        hg.addWidget(_labeled_cell("Gamut Mapping", self.cmb_gamut), 1, 0)
        hg.addWidget(_labeled_cell("Target Peak (nits)", self.cmb_target_peak), 1, 1)
        hg.addWidget(_labeled_cell("HDR Reference White (nits)", self.cmb_ref_white), 1, 2)
        hg.addWidget(_labeled_cell("Tone-Map Output Gamma", self.cmb_hdr_trc), 2, 0)
        hg.addWidget(_labeled_cell("Color Output Range", self.cmb_color_range), 2, 1)
        hg.addWidget(_labeled_cell("Gradient Dithering", self.cmb_dither), 2, 2)
        hg.addWidget(_slider_cell("Contrast Recovery", self.sld_hdr_contrast, self.lbl_hdr_contrast), 3, 0)
        hg.addWidget(_slider_cell("Dark-Scene Lift", self.sld_hdr_shadow, self.lbl_hdr_shadow), 3, 1)
        hg.addWidget(_slider_cell("Highlight Boost", self.sld_hdr_bright, self.lbl_hdr_bright), 3, 2)
        self.sld_hdr_contrast.setToolTip("Brings out texture and detail that looks flat. Works on every video.")
        self.sld_hdr_shadow.setToolTip("Shows more in dark scenes. Black stays black. Works on every video.")
        self.sld_hdr_bright.setToolTip("Makes bright parts shine more without bleaching them. Works on every video.")
        self.lbl_picture_mode = QLabel("")
        self.lbl_picture_mode.setWordWrap(True)
        hg.addWidget(self.lbl_picture_mode, 4, 0, 1, 3)
        hg.addWidget(self.chk_icc_auto, 5, 0, 1, 3)
        for col in range(3):
            hg.setColumnStretch(col, 1)
        layout.addWidget(hdr_box)

        self.hdr_grade_panel = HdrGradePanel(self.config, self.mpv_ctrl, QCheckBox)
        self.driver_upscale_panel = DriverUpscalePanel(self.config, self.mpv_ctrl, QCheckBox)
        for title, panel in (("HDR Grading (GPU)", self.hdr_grade_panel), ("Graphics Card Upscaling", self.driver_upscale_panel)):
            gpu_box = QGroupBox(title)
            gpu_lay = QVBoxLayout(gpu_box)
            gpu_lay.setContentsMargins(8, 6, 8, 6)
            gpu_lay.addWidget(panel)
            layout.addWidget(gpu_box)
            panel.changed.connect(self.config_applied)

        # Noise Reduction + Upscaling + Custom Shader Chain Editor (compact grid)
        up_box = QGroupBox("Noise Reduction, Upscaling && Custom Shader Chain")
        ug = QGridLayout(up_box)
        ug.setContentsMargins(8, 6, 8, 6)
        ug.setHorizontalSpacing(10)
        ug.setVerticalSpacing(6)

        nr_cell = QWidget()
        nr_row = QHBoxLayout(nr_cell)
        nr_row.setContentsMargins(0, 0, 0, 0)
        nr_row.setSpacing(6)
        self.cmb_nr = QComboBox()
        for val, lbl in (("off", "Off"), ("low", "Low"), ("medium", "Medium"), ("high", "High")):
            self.cmb_nr.addItem(lbl, val)
        self.cmb_nr_mode = QComboBox()
        self.cmb_nr_mode.addItem("GPU NLMeans Shader (keeps HW decode)", "gpu_shader")
        self.cmb_nr_mode.addItem("hqdn3d Filter (auto-copy hwdec)", "hqdn3d_cpu")
        nr_row.addWidget(self.cmb_nr)
        nr_row.addWidget(self.cmb_nr_mode, 1)

        self.cmb_scale = QComboBox()
        self.cmb_cscale = QComboBox()
        self.cmb_dscale = QComboBox()
        for sc in VALID_SCALERS:
            self.cmb_scale.addItem(sc, sc)
            self.cmb_cscale.addItem(sc, sc)
            self.cmb_dscale.addItem(sc, sc)

        self.cmb_shader_preset = QComboBox()
        for k, lbl in UPSCALE_PRESET_LABELS.items():
            self.cmb_shader_preset.addItem(lbl, k)

        folder_cell = QWidget()
        folder_row = QHBoxLayout(folder_cell)
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(6)
        self.edit_shader_folder = QLineEdit()
        self.edit_shader_folder.setPlaceholderText("Optional user GLSL shader folder...")
        btn_shader_dir = QPushButton("Browse...")
        btn_shader_dir.clicked.connect(self._browse_shader_folder)
        folder_row.addWidget(self.edit_shader_folder, 1)
        folder_row.addWidget(btn_shader_dir)

        chain_widget = QWidget()
        chain_layout = QHBoxLayout(chain_widget)
        chain_layout.setContentsMargins(0, 0, 0, 0)
        chain_layout.setSpacing(6)
        self.avail_shaders_list = QListWidget()
        self.avail_shaders_list.setMaximumHeight(96)
        self.active_shaders_list = QListWidget()
        self.active_shaders_list.setMaximumHeight(96)
        chain_btns = QVBoxLayout()
        chain_btns.setSpacing(3)
        btn_sh_add = self.btn_sh_add = QPushButton("Add ->")
        btn_sh_rem = self.btn_sh_rem = QPushButton("<- Remove")
        btn_sh_up = self.btn_sh_up = QPushButton("Move Up")
        btn_sh_dn = self.btn_sh_dn = QPushButton("Move Down")
        for b in (btn_sh_add, btn_sh_rem, btn_sh_up, btn_sh_dn):
            b.setStyleSheet("padding: 3px 10px;")
            chain_btns.addWidget(b)
        chain_layout.addWidget(self.avail_shaders_list, 1)
        chain_layout.addLayout(chain_btns)
        chain_layout.addWidget(self.active_shaders_list, 1)

        btn_sh_add.clicked.connect(self._shader_add)
        btn_sh_rem.clicked.connect(self._shader_remove)
        btn_sh_up.clicked.connect(lambda: self._shader_move(-1))
        btn_sh_dn.clicked.connect(lambda: self._shader_move(1))
        self.avail_shaders_list.currentRowChanged.connect(lambda _r: self._sync_button_states())
        self.active_shaders_list.currentRowChanged.connect(lambda _r: self._sync_button_states())

        ug.addWidget(_labeled_cell("Noise Reduction", nr_cell), 0, 0, 1, 2)
        ug.addWidget(_labeled_cell("Shader Preset", self.cmb_shader_preset), 0, 2)
        ug.addWidget(_labeled_cell("Luma Upscaler (scale)", self.cmb_scale), 1, 0)
        ug.addWidget(_labeled_cell("Chroma Scaler (cscale)", self.cmb_cscale), 1, 1)
        ug.addWidget(_labeled_cell("Downscaler (dscale)", self.cmb_dscale), 1, 2)
        ug.addWidget(_labeled_cell("User Shader Folder", folder_cell), 2, 0, 1, 3)
        ug.addWidget(_labeled_cell("Shader Chain Editor", chain_widget), 3, 0, 1, 3)
        self.lbl_igpu_fast_note = QLabel("")
        self.lbl_igpu_fast_note.setWordWrap(True)
        self.lbl_igpu_fast_note.setStyleSheet("font-size: 11px; color: #FBBF24; background: transparent;")
        self.lbl_igpu_fast_note.setVisible(False)
        ug.addWidget(self.lbl_igpu_fast_note, 4, 0, 1, 3)
        for col in range(3):
            ug.setColumnStretch(col, 1)
        layout.addWidget(up_box)

        # Color Correction, 3D LUT, Looks & Picture (compact multi-column grid)
        pic_box = QGroupBox("Color Correction, 3D LUT (.cube) && Color Profiles")
        pg2 = QGridLayout(pic_box)
        pg2.setContentsMargins(8, 6, 8, 6)
        pg2.setHorizontalSpacing(10)
        pg2.setVerticalSpacing(6)

        look_row = QHBoxLayout()
        look_row.setSpacing(6)
        self.cmb_looks = QComboBox()
        btn_save_look = QPushButton("Save Profile...")
        look_row.addWidget(QLabel("Video profile:"))
        look_row.addWidget(self.cmb_looks, 1)
        look_row.addWidget(btn_save_look)

        look_actions = QHBoxLayout()
        look_actions.setSpacing(6)
        self.lbl_color_startup_default = QLabel("Startup default: (None — Remember Last)")
        self.lbl_color_startup_default.setProperty("quiet", True)
        self.lbl_color_startup_default.setStyleSheet("font-size: 11px;")
        btn_color_default = QPushButton("Set Startup Default")
        btn_del_look = self.btn_del_look = QPushButton("Delete")
        btn_imp_look = QPushButton("Import...")
        btn_exp_look = QPushButton("Export...")
        look_actions.addWidget(self.lbl_color_startup_default)
        look_actions.addStretch(1)
        look_actions.addWidget(btn_color_default)
        look_actions.addWidget(btn_del_look)
        look_actions.addWidget(btn_imp_look)
        look_actions.addWidget(btn_exp_look)

        btn_save_look.clicked.connect(self._save_named_look)
        btn_color_default.clicked.connect(self._set_color_startup_default)
        btn_del_look.clicked.connect(self._delete_named_look)
        btn_imp_look.clicked.connect(self._import_color_profiles)
        btn_exp_look.clicked.connect(self._export_color_profiles)
        self.cmb_looks.activated.connect(self._apply_selected_look)

        lut_cell = QWidget()
        lut_row = QHBoxLayout(lut_cell)
        lut_row.setContentsMargins(0, 0, 0, 0)
        lut_row.setSpacing(6)
        self.edit_lut = QLineEdit()
        self.edit_lut.setPlaceholderText("Select a .cube 3D LUT file...")
        btn_lut = QPushButton("Browse .cube...")
        btn_lut_clr = self.btn_lut_clr = QPushButton("Clear")
        btn_lut.clicked.connect(self._browse_lut)
        btn_lut_clr.clicked.connect(lambda: self._set_lut(""))
        lut_row.addWidget(self.edit_lut, 1)
        lut_row.addWidget(btn_lut)
        lut_row.addWidget(btn_lut_clr)

        self.chk_deband = QCheckBox("Enable Debanding")
        self.chk_interp = QCheckBox("Frame Interpolation (display-resample)")
        self.chk_refresh = QCheckBox("Auto Display Refresh-Rate Matching")
        self.chk_unscaled = QCheckBox("1:1 Original Pixel Mode")

        self.sld_temp = self._make_slider(-100, 100, 0)
        self.sld_tint = self._make_slider(-100, 100, 0)
        self.sld_gain_r = self._make_slider(20, 200, 100)
        self.sld_gain_g = self._make_slider(20, 200, 100)
        self.sld_gain_b = self._make_slider(20, 200, 100)
        self.sld_shadows = self._make_slider(-100, 100, 0)
        self.sld_highlights = self._make_slider(-100, 100, 0)
        self.sld_exposure = self._make_slider(-50, 80, 0)
        self.lbl_exposure = QLabel("+0.00 EV")
        self.sld_filmic = self._make_slider(0, 100, 15)
        self.lbl_filmic = QLabel("0.15")
        self.sld_vibrance = self._make_slider(-50, 100, 10)
        self.lbl_vibrance = QLabel("+0.10")
        self.sld_adaptive_dr = self._make_slider(0, 100, 20)
        self.lbl_adaptive_dr = QLabel("0.20")
        self.chk_hw_bright = QCheckBox("Override Backlight:")
        self.sld_hw_bright = self._make_slider(5, 100, 80)
        self.lbl_hw_bright = QLabel("OS Default")
        btn_hw_restore = QPushButton("Restore OS")
        btn_hw_restore.clicked.connect(lambda: self.chk_hw_bright.setChecked(False))
        self.sld_sharpen = self._make_slider(0, 200, 0)
        self.sld_bright = self._make_slider(-100, 100, 0)
        self.sld_contrast = self._make_slider(-100, 100, 0)
        self.sld_sat = self._make_slider(-100, 100, 0)
        self.sld_gamma = self._make_slider(-100, 100, 0)
        self.sld_hue = self._make_slider(-100, 100, 0)
        btn_reset_pic = QPushButton("Reset All Picture && Color Controls")
        btn_reset_pic.clicked.connect(self._reset_picture)

        hw_b_cell = QWidget()
        hw_b_row = QHBoxLayout(hw_b_cell)
        hw_b_row.setContentsMargins(0, 0, 0, 0)
        hw_b_row.setSpacing(6)
        hw_b_row.addWidget(self.chk_hw_bright)
        hw_b_row.addWidget(self.sld_hw_bright, 1)
        hw_b_row.addWidget(self.lbl_hw_bright)
        hw_b_row.addWidget(btn_hw_restore)

        look_host = QWidget()
        look_v = QVBoxLayout(look_host)
        look_v.setContentsMargins(0, 0, 0, 0)
        look_v.setSpacing(4)
        look_v.addLayout(look_row)
        look_v.addLayout(look_actions)

        pg2.addWidget(_labeled_cell("Color Profile", look_host), 0, 0, 1, 3)
        pg2.addWidget(_labeled_cell("3D LUT (.cube)", lut_cell), 1, 0, 1, 3)
        pg2.addWidget(_labeled_cell("Screen Hardware Brightness", hw_b_cell), 2, 0, 1, 3)

        dr_grid_host = QWidget()
        dr_grid = QGridLayout(dr_grid_host)
        dr_grid.setContentsMargins(0, 0, 0, 0)
        dr_grid.setHorizontalSpacing(12)
        dr_grid.setVerticalSpacing(6)
        dr_grid.addWidget(_slider_cell("Exposure Boost (Black-Anchored)", self.sld_exposure, self.lbl_exposure), 0, 0)
        dr_grid.addWidget(_slider_cell("Filmic S-Curve Contrast", self.sld_filmic, self.lbl_filmic), 0, 1)
        dr_grid.addWidget(_slider_cell("Adaptive Dynamic Range (SDR+HDR)", self.sld_adaptive_dr, self.lbl_adaptive_dr), 1, 0)
        dr_grid.addWidget(_slider_cell("Skin-Safe Vibrance", self.sld_vibrance, self.lbl_vibrance), 1, 1)
        dr_grid.setColumnStretch(0, 1)
        dr_grid.setColumnStretch(1, 1)
        pg2.addWidget(dr_grid_host, 3, 0, 1, 3)

        pg2.addWidget(_slider_cell("Temperature", self.sld_temp), 4, 0)
        pg2.addWidget(_slider_cell("Tint", self.sld_tint), 4, 1)
        pg2.addWidget(_slider_cell("Sharpen", self.sld_sharpen), 4, 2)
        pg2.addWidget(_slider_cell("Red Gain", self.sld_gain_r), 5, 0)
        pg2.addWidget(_slider_cell("Green Gain", self.sld_gain_g), 5, 1)
        pg2.addWidget(_slider_cell("Blue Gain", self.sld_gain_b), 5, 2)
        pg2.addWidget(_slider_cell("Shadows", self.sld_shadows), 6, 0)
        pg2.addWidget(_slider_cell("Highlights", self.sld_highlights), 6, 1)
        pg2.addWidget(_slider_cell("Brightness", self.sld_bright), 6, 2)
        pg2.addWidget(_slider_cell("Contrast", self.sld_contrast), 7, 0)
        pg2.addWidget(_slider_cell("Saturation", self.sld_sat), 7, 1)
        pg2.addWidget(_slider_cell("Gamma", self.sld_gamma), 7, 2)
        pg2.addWidget(_slider_cell("Hue", self.sld_hue), 8, 0)

        chk_host = QWidget()
        chk_grid = QGridLayout(chk_host)
        chk_grid.setContentsMargins(0, 2, 0, 0)
        chk_grid.setHorizontalSpacing(10)
        chk_grid.setVerticalSpacing(3)
        chk_grid.addWidget(self.chk_deband, 0, 0)
        chk_grid.addWidget(self.chk_interp, 0, 1)
        chk_grid.addWidget(self.chk_refresh, 1, 0)
        chk_grid.addWidget(self.chk_unscaled, 1, 1)
        pg2.addWidget(chk_host, 8, 1, 1, 2)

        rst_row = QHBoxLayout()
        rst_row.addStretch(1)
        rst_row.addWidget(btn_reset_pic)
        pg2.addLayout(rst_row, 9, 0, 1, 3)

        for col in range(3):
            pg2.setColumnStretch(col, 1)
        layout.addWidget(pic_box)

        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Video && Color")

        self.cmb_profile.currentIndexChanged.connect(self._on_profile_changed)
        for w in (
            self.cmb_display_tuning,
            self.cmb_display_panel,
            self.cmb_viewing_room,
            self.cmb_cinema_motion,
            self.cmb_hwdec,
            self.cmb_hdr_mode,
            self.cmb_tonemap,
            self.cmb_peak,
            self.cmb_gamut,
            self.cmb_hdr_trc,
            self.cmb_color_range,
            self.cmb_dither,
            self.cmb_nr,
            self.cmb_nr_mode,
            self.cmb_scale,
            self.cmb_cscale,
            self.cmb_dscale,
            self.cmb_shader_preset,
        ):
            w.currentIndexChanged.connect(self._apply_video_from_ui)
        self.spn_display_peak.valueChanged.connect(self._apply_video_from_ui)
        self.spn_display_contrast.valueChanged.connect(self._apply_video_from_ui)
        self.edit_target_lut.editingFinished.connect(lambda: self._set_target_lut(self.edit_target_lut.text().strip()))
        self.chk_grain_safe_deband.toggled.connect(self._apply_video_from_ui)
        self.cmb_target_peak.activated.connect(self._apply_video_from_ui)
        self.cmb_ref_white.activated.connect(self._apply_video_from_ui)
        if self.cmb_target_peak.lineEdit() is not None:
            self.cmb_target_peak.lineEdit().editingFinished.connect(self._apply_video_from_ui)
        if self.cmb_ref_white.lineEdit() is not None:
            self.cmb_ref_white.lineEdit().editingFinished.connect(self._apply_video_from_ui)
        self.edit_shader_folder.editingFinished.connect(self._on_shader_folder_edited)
        self.edit_lut.editingFinished.connect(lambda: self._set_lut(self.edit_lut.text().strip()))
        self.avail_shaders_list.itemDoubleClicked.connect(lambda _it: self._shader_add())
        self.active_shaders_list.itemDoubleClicked.connect(lambda _it: self._shader_remove())
        self.chk_icc_auto.toggled.connect(self._apply_video_from_ui)
        self.chk_hw_bright.toggled.connect(self._apply_video_from_ui)
        self.chk_deband.toggled.connect(self._apply_video_from_ui)
        self.chk_interp.toggled.connect(self._apply_video_from_ui)
        self.chk_refresh.toggled.connect(self._apply_video_from_ui)
        self.chk_unscaled.toggled.connect(self._apply_video_from_ui)
        for sld in (
            self.sld_hdr_contrast,
            self.sld_hdr_shadow,
            self.sld_hdr_bright,
            self.sld_exposure,
            self.sld_filmic,
            self.sld_vibrance,
            self.sld_adaptive_dr,
            self.sld_hw_bright,
            self.sld_temp,
            self.sld_tint,
            self.sld_gain_r,
            self.sld_gain_g,
            self.sld_gain_b,
            self.sld_shadows,
            self.sld_highlights,
            self.sld_sharpen,
            self.sld_bright,
            self.sld_contrast,
            self.sld_sat,
            self.sld_gamma,
            self.sld_hue,
        ):
            sld.valueChanged.connect(self._apply_video_from_ui)

    # ---------------- TAB 1: AUDIO EFFECTS (EQUALIZER, COMPRESSOR, STEREO WIDENER, OUTPUT) ----------------

    def _build_audio_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(6)

        self.audio_bp_banner_box = QWidget()
        bp_row = QHBoxLayout(self.audio_bp_banner_box)
        bp_row.setContentsMargins(0, 0, 0, 0)
        self.audio_bp_banner = QLabel(_BIT_PERFECT_BANNER)
        self.audio_bp_banner.setObjectName("BannerInfo")
        self.audio_bp_banner.setWordWrap(True)
        self.btn_disable_bp = btn_disable_bp = QPushButton("Disable Bit-Perfect Mode")
        btn_disable_bp.clicked.connect(self._on_audio_banner_button)
        bp_row.addWidget(self.audio_bp_banner, 1)
        bp_row.addWidget(btn_disable_bp)
        self.audio_bp_banner_box.setVisible(False)
        layout.addWidget(self.audio_bp_banner_box)

        self.audio_subtabs = QTabWidget()

        # --- Subtab A: Equalizer (with Preamp, 2-Pass, VLC/ISO/20-band, & Profile RVK) ---
        eq_page = QWidget()
        eq_layout = QVBoxLayout(eq_page)
        eq_layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.chk_eq = QCheckBox("Enable")
        self.chk_2pass = QCheckBox("2 Pass")
        self.chk_2pass.setToolTip("Cascade two biquad filter passes per band (IIR) or steeper FIR curve")
        self.cmb_eq_count = QComboBox()
        self.cmb_eq_count.addItem("10-Band (VLC)", "10_vlc")
        self.cmb_eq_count.addItem("10-Band (ISO)", "10_iso")
        self.cmb_eq_count.addItem("20-Band", "20_iso")
        self.cmb_eq_engine = QComboBox()
        self.cmb_eq_engine.addItem("Auto (FIR Music / IIR Video)", "auto")
        self.cmb_eq_engine.addItem("FIR (Linear-Phase)", "fir")
        self.cmb_eq_engine.addItem("IIR (Zero-Latency)", "iir")
        self.cmb_eq_preset = QComboBox()
        self.cmb_eq_preset.setMinimumWidth(145)
        top_row.addWidget(self.chk_eq)
        top_row.addWidget(self.chk_2pass)
        top_row.addWidget(self.cmb_eq_count)
        top_row.addWidget(self.cmb_eq_engine)
        top_row.addStretch(1)
        top_row.addWidget(QLabel("Preset:"))
        top_row.addWidget(self.cmb_eq_preset)
        eq_layout.addLayout(top_row)

        prof_row = QHBoxLayout()
        self.lbl_startup_default = QLabel("Startup default: RVK")
        self.lbl_startup_default.setProperty("quiet", True)
        self.lbl_startup_default.setStyleSheet("font-size: 11px;")
        self.chk_headroom_guard = QCheckBox("Auto-Headroom Guard")
        self.chk_headroom_guard.setToolTip("Optional gentle trim only when combined boost exceeds +8 dB (final 32-bit float limiter already prevents clipping)")
        self.chk_content_auto = QCheckBox("Smart Auto EQ")
        self.chk_content_auto.setToolTip("Automatically apply Music EQ for songs & music videos, Cinema RVK for movies, and Vocal Clarity for regular videos")
        btn_autoeq = QPushButton("AutoEq (.txt)...")
        btn_autoeq.setToolTip("Import an AutoEq / Equalizer APO Parametric or GraphicEQ .txt preset")
        btn_save_eq = QPushButton("Save Profile...")
        btn_set_default = QPushButton("Set Startup Default")
        btn_del_eq = self.btn_del_eq = QPushButton("Delete")
        btn_imp_eq = QPushButton("Import...")
        btn_exp_eq = QPushButton("Export...")
        prof_row.addWidget(self.lbl_startup_default)
        prof_row.addWidget(self.chk_headroom_guard)
        prof_row.addWidget(self.chk_content_auto)
        prof_row.addStretch(1)
        prof_row.addWidget(btn_autoeq)
        prof_row.addWidget(btn_save_eq)
        prof_row.addWidget(btn_set_default)
        prof_row.addWidget(btn_del_eq)
        prof_row.addWidget(btn_imp_eq)
        prof_row.addWidget(btn_exp_eq)
        eq_layout.addLayout(prof_row)

        self.eq_bands_host = QHBoxLayout()
        # Preamp column
        pre_w = QWidget()
        pre_col = QVBoxLayout(pre_w)
        pre_col.setContentsMargins(2, 0, 8, 0)
        self.sld_preamp = QSlider(Qt.Orientation.Vertical)
        self.sld_preamp.setRange(-200, 200)
        self.sld_preamp.setValue(0)
        self.sld_preamp.setMinimumHeight(150)
        self.sld_preamp.setToolTip("Master audio preamp (-20.0 to +20.0 dB) — works whether EQ is ON or OFF")
        self.lbl_preamp_name = QLabel("Preamp")
        self.lbl_preamp_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preamp_name.setStyleSheet("font-size: 10px; font-weight: 600;")
        self.lbl_preamp_val = QLabel("0.0 dB")
        self.lbl_preamp_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preamp_val.setStyleSheet("font-size: 10px;")
        self.sld_preamp.valueChanged.connect(self._apply_audio_from_ui)
        pre_col.addWidget(self.sld_preamp, 1, Qt.AlignmentFlag.AlignHCenter)
        pre_col.addWidget(self.lbl_preamp_name)
        pre_col.addWidget(self.lbl_preamp_val)
        self.eq_bands_host.addWidget(pre_w)

        self.eq_sliders: list[QSlider] = []
        self.eq_val_labels: list[QLabel] = []
        self.eq_freq_labels: list[QLabel] = []
        self.eq_cols: list[QWidget] = []
        for idx, freq in enumerate(EQ_BAND_FREQUENCIES_20):
            col_w = QWidget()
            col = QVBoxLayout(col_w)
            col.setContentsMargins(1, 0, 1, 0)
            sld = QSlider(Qt.Orientation.Vertical)
            sld.setRange(-120, 120)
            sld.setValue(0)
            sld.setMinimumHeight(150)
            freq_lbl = QLabel("")
            freq_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            freq_lbl.setStyleSheet("font-size: 9px;")
            val_lbl = QLabel("0.0 dB")
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val_lbl.setStyleSheet("font-size: 10px;")
            sld.valueChanged.connect(self._apply_audio_from_ui)
            col.addWidget(sld, 1, Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(freq_lbl)
            col.addWidget(val_lbl)
            self.eq_bands_host.addWidget(col_w)
            self.eq_cols.append(col_w)
            self.eq_sliders.append(sld)
            self.eq_val_labels.append(val_lbl)
            self.eq_freq_labels.append(freq_lbl)
        eq_layout.addLayout(self.eq_bands_host)
        self.audio_subtabs.addTab(eq_page, "Equalizer")

        # --- Subtab B: Compressor ---
        comp_page = QWidget()
        comp_layout = QVBoxLayout(comp_page)
        self.chk_comp = QCheckBox("Enable Compressor")
        self.lbl_comp_drc_note = QLabel("Note: Dialogue Clarity & Night DRC is ON in Tone, Output & Visuals (adds gentle compression even if this is OFF).")
        self.lbl_comp_drc_note.setStyleSheet("font-size: 11px; color: #FBBF24; background: transparent;")
        self.lbl_comp_drc_note.setWordWrap(True)
        self.btn_comp_disable_drc = QPushButton("Turn Off DRC")
        self.btn_comp_disable_drc.clicked.connect(lambda: self.chk_drc_voice.setChecked(False))
        self.comp_drc_row = QWidget()
        cdr_l = QHBoxLayout(self.comp_drc_row)
        cdr_l.setContentsMargins(0, 0, 0, 0)
        cdr_l.setSpacing(8)
        cdr_l.addWidget(self.lbl_comp_drc_note, 1)
        cdr_l.addWidget(self.btn_comp_disable_drc)
        self.comp_drc_row.setVisible(False)
        comp_layout.addWidget(self.chk_comp)
        comp_layout.addWidget(self.comp_drc_row)
        comp_cols = QHBoxLayout()

        def _make_vslider_col(name: str, lo: int, hi: int, val: int) -> tuple[QSlider, QLabel]:
            cw = QWidget()
            cl = QVBoxLayout(cw)
            s = QSlider(Qt.Orientation.Vertical)
            s.setRange(lo, hi)
            s.setValue(val)
            s.setMinimumHeight(170)
            vl = QLabel("")
            vl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.setStyleSheet("font-size: 10px; font-weight: 600;")
            nl = QLabel(name)
            nl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            nl.setStyleSheet("font-size: 10px;")
            cl.addWidget(s, 1, Qt.AlignmentFlag.AlignHCenter)
            cl.addWidget(vl)
            cl.addWidget(nl)
            comp_cols.addWidget(cw)
            s.valueChanged.connect(self._apply_audio_from_ui)
            return s, vl

        self.sld_comp_rms, self.lbl_comp_rms = _make_vslider_col("RMS/peak", 0, 100, 20)
        self.sld_comp_attack, self.lbl_comp_attack = _make_vslider_col("Attack", 10, 5000, 250)
        self.sld_comp_release, self.lbl_comp_release = _make_vslider_col("Release", 50, 10000, 1000)
        self.sld_comp_thresh, self.lbl_comp_thresh = _make_vslider_col("Threshold", -400, 0, -110)
        self.sld_comp_ratio, self.lbl_comp_ratio = _make_vslider_col("Ratio", 10, 200, 40)
        self.sld_comp_knee, self.lbl_comp_knee = _make_vslider_col("Knee radius", 10, 80, 50)
        self.sld_comp_makeup, self.lbl_comp_makeup = _make_vslider_col("Makeup gain", 0, 240, 70)
        comp_layout.addLayout(comp_cols)
        self.audio_subtabs.addTab(comp_page, "Compressor")

        # --- Subtab C: Stereo Widener ---
        wide_page = QWidget()
        wide_layout = QVBoxLayout(wide_page)
        self.chk_widener = QCheckBox("Enable Stereo Widener")
        self.cmb_widener_mode = QComboBox()
        self.cmb_widener_mode.addItem("Symmetric Mid/Side Stage (Zero Soft-Clip)", "ms")
        self.cmb_widener_mode.addItem("BS2B Headphone Crossfeed (Jan Meier)", "bs2b")
        wide_top = QHBoxLayout()
        wide_top.addWidget(self.chk_widener)
        wide_top.addWidget(self.cmb_widener_mode)
        wide_top.addStretch(1)
        wide_note = QLabel("Tip: 'Symmetric Mid/Side Stage' clearly widens stereo using M/S width (0–200%). 'BS2B' is subtle headphone crossfeed that blends L↔R.")
        wide_note.setProperty("quiet", True)
        wide_note.setStyleSheet("font-size: 11px;")
        wide_note.setWordWrap(True)
        wide_layout.addLayout(wide_top)
        wide_layout.addWidget(wide_note)
        self.lbl_widener_paused = QLabel("")
        self.lbl_widener_paused.setStyleSheet("font-size: 11px; color: #FBBF24; background: transparent;")
        self.lbl_widener_paused.setWordWrap(True)
        self.lbl_widener_paused.hide()
        wide_layout.addWidget(self.lbl_widener_paused)
        wide_cols = QHBoxLayout()

        def _make_wcol(name: str, lo: int, hi: int, val: int) -> tuple[QSlider, QLabel]:
            cw = QWidget()
            cl = QVBoxLayout(cw)
            s = QSlider(Qt.Orientation.Vertical)
            s.setRange(lo, hi)
            s.setValue(val)
            s.setMinimumHeight(170)
            vl = QLabel("")
            vl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.setStyleSheet("font-size: 10px; font-weight: 600;")
            nl = QLabel(name)
            nl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            nl.setStyleSheet("font-size: 10px;")
            cl.addWidget(s, 1, Qt.AlignmentFlag.AlignHCenter)
            cl.addWidget(vl)
            cl.addWidget(nl)
            wide_cols.addWidget(cw)
            s.valueChanged.connect(self._apply_audio_from_ui)
            return s, vl

        self.sld_w_delay, self.lbl_w_delay = _make_wcol("M/S width", 1, 200, 140)
        self.sld_w_fb, self.lbl_w_fb = _make_wcol("Feedback gain", 0, 100, 20)
        self.sld_w_cf, self.lbl_w_cf = _make_wcol("Crossfeed", 0, 100, 30)
        self.sld_w_dry, self.lbl_w_dry = _make_wcol("Dry mix", 0, 100, 80)
        wide_layout.addLayout(wide_cols)
        self.audio_subtabs.addTab(wide_page, "Stereo Widener")

        # --- Subtab D: Spatializer, Tone, Output & Visuals ---
        misc_page = QWidget()
        misc_layout = QVBoxLayout(misc_page)

        spatial_box = QGroupBox("Binaural Virtual Surround, Clean Sub-Bass && Resampler (32-Bit Float)")
        sp_form = QFormLayout(spatial_box)

        self.lbl_endpoint_info = QLabel("Output Endpoint: Detecting...")
        self.lbl_endpoint_info.setObjectName("BannerInfo")
        self.lbl_endpoint_info.setWordWrap(True)
        sp_form.addRow(self.lbl_endpoint_info)

        out_prof_row = QHBoxLayout()
        self.cmb_out_profile = QComboBox()
        self.cmb_out_profile.addItem("Headphones (Bluetooth / 3.5mm AUX)", "headphones")
        self.cmb_out_profile.addItem("External / Laptop Speakers", "speakers")
        self.chk_auto_out_profile = QCheckBox("Auto-Switch on Headphone/BT Connect")
        out_prof_row.addWidget(self.cmb_out_profile, 1)
        out_prof_row.addWidget(self.chk_auto_out_profile)
        sp_form.addRow("Output Profile:", out_prof_row)

        self.chk_force_hp = QCheckBox("Force Headphones Mode (Override 3.5mm AUX / Speaker Jack Detection)")
        sp_form.addRow("", self.chk_force_hp)

        self.cmb_out_mode = QComboBox()
        self.cmb_out_mode.addItem("Virtual 5.1/7.1 Cinema (Binaural KEMAR / Custom SOFA)", "hrtf_51")
        self.cmb_out_mode.addItem("Pure Stereo (Normalized ITU Downmix)", "normalized_stereo")
        self.cmb_out_mode.addItem("Direct / Multichannel Passthrough", "passthrough")
        sp_form.addRow("Spatializer Mode:", self.cmb_out_mode)

        sofa_row = QHBoxLayout()
        self.edit_custom_sofa = QLineEdit()
        self.edit_custom_sofa.setPlaceholderText("Default: Bundled MIT KEMAR (pick custom .sofa e.g. KU100 / BRIR)...")
        btn_sofa = QPushButton("Browse...")
        btn_sofa_clr = self.btn_sofa_clr = QPushButton("Default")
        btn_sofa.clicked.connect(self._browse_custom_sofa)
        btn_sofa_clr.clicked.connect(lambda: self._set_custom_sofa(""))
        sofa_row.addWidget(self.edit_custom_sofa, 1)
        sofa_row.addWidget(btn_sofa)
        sofa_row.addWidget(btn_sofa_clr)
        sp_form.addRow("HRTF / BRIR (.sofa):", sofa_row)

        cin_row = QHBoxLayout()
        self.cmb_cinema_dyn = QComboBox()
        self.cmb_cinema_dyn.addItem("Theatrical (Full Dynamic Range)", "theatrical")
        self.cmb_cinema_dyn.addItem("Laptop Cinema (Gentle Leveler)", "laptop_cinema")
        self.cmb_cinema_dyn.addItem("Night Whisper (Firm Tame + Lift)", "night_whisper")
        self.cmb_vbass = QComboBox()
        self.cmb_vbass.addItem("Off", "off")
        self.cmb_vbass.addItem("Headphones (Missing Fundamental)", "headphones")
        self.cmb_vbass.addItem("Laptop Speakers (85 Hz Prot.)", "laptop_speakers")
        cin_row.addWidget(self.cmb_cinema_dyn, 1)
        cin_row.addSpacing(8)
        cin_row.addWidget(QLabel("Virtual Bass:"))
        cin_row.addWidget(self.cmb_vbass, 1)
        sp_form.addRow("Cinema Dynamics:", cin_row)

        dlg_room_row = QHBoxLayout()
        self.sld_dlg_boost = self._make_slider(0, 60, 0)
        self.lbl_dlg_boost = QLabel("0.0 dB")
        self.sld_room_ext = self._make_slider(0, 100, 0)
        self.lbl_room_ext = QLabel("0%")
        dlg_room_row.addWidget(QLabel("Dialogue:"))
        dlg_room_row.addWidget(self.sld_dlg_boost, 1)
        dlg_room_row.addWidget(self.lbl_dlg_boost)
        dlg_room_row.addSpacing(8)
        dlg_room_row.addWidget(QLabel("Room Ext:"))
        dlg_room_row.addWidget(self.sld_room_ext, 1)
        dlg_room_row.addWidget(self.lbl_room_ext)
        sp_form.addRow("Cinema Speech & Room:", dlg_room_row)

        lfe_row = QHBoxLayout()
        self.sld_lfe_mix = self._make_slider(0, 100, 45)
        self.lbl_lfe_mix = QLabel("0.45")
        lfe_row.addWidget(self.sld_lfe_mix, 1)
        lfe_row.addWidget(self.lbl_lfe_mix)
        sp_form.addRow("LFE (.1 110Hz LPF) Mix:", lfe_row)

        hpf_gain_row = QHBoxLayout()
        self.cmb_hpf = QComboBox()
        for val, lbl in (
            (0.0, "Off (Full Infrasonic)"),
            (24.0, "24 Hz Subsonic Cut"),
            (28.0, "28 Hz Clean Cinema (Recommended)"),
            (35.0, "35 Hz Tight Headphones"),
            (40.0, "40 Hz Laptop / Desktop Speakers"),
            (45.0, "45 Hz Small Speakers"),
        ):
            self.cmb_hpf.addItem(lbl, val)
        self.sld_hrtf_gain = self._make_slider(0, 200, 135)
        self.lbl_hrtf_gain = QLabel("13.5 dB")
        hpf_gain_row.addWidget(self.cmb_hpf, 1)
        hpf_gain_row.addSpacing(8)
        hpf_gain_row.addWidget(QLabel("HRTF Gain:"))
        hpf_gain_row.addWidget(self.sld_hrtf_gain, 1)
        hpf_gain_row.addWidget(self.lbl_hrtf_gain)
        sp_form.addRow("Subsonic High-Pass:", hpf_gain_row)

        self.chk_drc_voice = QCheckBox("Dialogue Clarity && Night DRC (2.4 kHz Vocal Presence + Gentle RMS Compression)")
        sp_form.addRow("", self.chk_drc_voice)

        lim_res_row = QHBoxLayout()
        self.sld_limiter_ceil = self._make_slider(-60, -1, -8)
        self.lbl_limiter_ceil = QLabel("-0.8 dBTP")
        self.cmb_resampler = QComboBox()
        self.cmb_resampler.addItem("SoX 28-bit VHQ (Match WASAPI Mix Rate)", "soxr")
        self.cmb_resampler.addItem("Standard", "auto")
        lim_res_row.addWidget(self.sld_limiter_ceil, 1)
        lim_res_row.addWidget(self.lbl_limiter_ceil)
        lim_res_row.addSpacing(8)
        lim_res_row.addWidget(QLabel("Resampler:"))
        lim_res_row.addWidget(self.cmb_resampler)
        sp_form.addRow("True-Peak Limiter:", lim_res_row)
        misc_layout.addWidget(spatial_box)

        tone_box = QGroupBox("Tone, L/R Balance, Speaker Output && Audio Visualization")
        tf = QFormLayout(tone_box)

        tb_row = QHBoxLayout()
        self.sld_bass = self._make_slider(-150, 150, 0)
        self.lbl_bass = QLabel("0.0 dB")
        self.sld_treble = self._make_slider(-150, 150, 0)
        self.lbl_treble = QLabel("0.0 dB")
        tb_row.addWidget(QLabel("Bass:"))
        tb_row.addWidget(self.sld_bass, 1)
        tb_row.addWidget(self.lbl_bass)
        tb_row.addSpacing(12)
        tb_row.addWidget(QLabel("Treble:"))
        tb_row.addWidget(self.sld_treble, 1)
        tb_row.addWidget(self.lbl_treble)
        tf.addRow("Tone Controls:", tb_row)

        bal_row = QHBoxLayout()
        self.sld_balance = self._make_slider(-100, 100, 0)
        self.lbl_balance = QLabel("Center")
        btn_bal_c = QPushButton("Center")
        btn_bal_c.clicked.connect(lambda: self.sld_balance.setValue(0))
        bal_row.addWidget(QLabel("L"))
        bal_row.addWidget(self.sld_balance, 1)
        bal_row.addWidget(QLabel("R"))
        bal_row.addWidget(self.lbl_balance)
        bal_row.addWidget(btn_bal_c)
        tf.addRow("L/R Balance:", bal_row)

        sp_row = QHBoxLayout()
        self.cmb_stereo_mode = QComboBox()
        for val, lbl in (
            ("auto", "Original / Auto"),
            ("stereo", "Stereo"),
            ("mono", "Mono"),
            ("left", "Left Channel Only"),
            ("right", "Right Channel Only"),
            ("reverse", "Reverse Stereo (Swap L/R)"),
        ):
            self.cmb_stereo_mode.addItem(lbl, val)
        tf.addRow("Stereo / Channel Mode:", self.cmb_stereo_mode)

        self.cmb_speaker = QComboBox()
        for val, lbl in (("auto-safe", "Auto"), ("stereo", "Stereo (2.0)"), ("5.1", "5.1 Surround"), ("7.1", "7.1 Surround")):
            self.cmb_speaker.addItem(lbl, val)
        self.chk_downmix = QCheckBox("Downmix multichannel to Stereo")
        self.cmb_vis = QComboBox()
        for val, lbl in (
            ("none", "None (Cover Art)"),
            ("spectrum", "Spectrum Analyzer"),
            ("waveform", "Waveform"),
            ("vectorscope", "Vectorscope"),
            ("cqt", "Musical CQT"),
        ):
            self.cmb_vis.addItem(lbl, val)
        sp_row.addWidget(self.cmb_speaker)
        sp_row.addWidget(self.chk_downmix)
        sp_row.addWidget(QLabel("Audio Visuals:"))
        sp_row.addWidget(self.cmb_vis)
        tf.addRow("Speaker Layout:", sp_row)
        misc_layout.addWidget(tone_box)

        dsp_box = QGroupBox("Normalizer, Loudness Contour && ReplayGain")
        df = QFormLayout(dsp_box)
        self.chk_norm = QCheckBox("Dynamic Volume Normalizer (dynaudnorm — movies only)")
        self.chk_fletcher_munson = QCheckBox("Quiet Listening Contour (Fletcher-Munson bass/treble warmth below 50% volume)")
        self.cmb_rg = QComboBox()
        self.cmb_rg.addItem("Off", "no")
        self.cmb_rg.addItem("Track Gain", "track")
        self.cmb_rg.addItem("Album Gain", "album")
        self.spn_rg_preamp = QDoubleSpinBox()
        self.spn_rg_preamp.setRange(-15.0, 15.0)
        self.spn_rg_preamp.setSingleStep(0.5)
        self.spn_rg_preamp.setSuffix(" dB")
        df.addRow("", self.chk_norm)
        df.addRow("", self.chk_fletcher_munson)
        df.addRow("ReplayGain:", self.cmb_rg)
        df.addRow("ReplayGain Preamp:", self.spn_rg_preamp)
        misc_layout.addWidget(dsp_box)
        misc_layout.addStretch(1)
        self.audio_subtabs.addTab(misc_page, "Tone, Output && Visuals")

        # --- Subtab E: Audiophile Mode (neutral chain, sound path, parametric EQ, DAC formats) ---
        self.audiophile_page = AudiophilePage(self.config, self.mpv_ctrl)
        self.audiophile_page.changed.connect(self._on_audiophile_changed)
        self.audio_subtabs.addTab(self.audiophile_page, "Audiophile")
        self.audio_subtabs.currentChanged.connect(lambda _i: self._update_audio_banner())

        layout.addWidget(self.audio_subtabs)

        # Shared Save & Live DSP verification bar across all Audio Effects subtabs
        audio_save_row = QHBoxLayout()
        audio_save_row.setContentsMargins(2, 2, 2, 0)
        audio_save_row.setSpacing(8)
        self.lbl_audio_live_status = QLabel("")
        self.lbl_audio_live_status.setProperty("quiet", True)
        self.lbl_audio_live_status.setStyleSheet("font-size: 11px; background: transparent;")
        self.btn_reset_audio = QPushButton("Reset Audio")
        self.btn_reset_audio.setToolTip("Reset Preamp, EQ bands, Bass/Treble, Balance, Compressor & Widener to neutral defaults")
        self.btn_reset_audio.clicked.connect(self._reset_audio_effects)
        self.btn_save_audio = QPushButton("Save Audio Effects")
        self.btn_save_audio.setToolTip("Persist Equalizer, Compressor, Stereo Widener & Output settings and force-reload audio DSP live")
        self._style_save_button()
        self.btn_save_audio.clicked.connect(self._save_and_apply_audio_effects)
        audio_save_row.addWidget(self.lbl_audio_live_status, 1)
        audio_save_row.addWidget(self.btn_reset_audio)
        audio_save_row.addWidget(self.btn_save_audio)
        layout.addLayout(audio_save_row)

        self.tabs.addTab(page, "Audio Effects && EQ")

        self.sld_bass.valueChanged.connect(self._apply_audio_from_ui)
        self.sld_treble.valueChanged.connect(self._apply_audio_from_ui)
        self.sld_balance.valueChanged.connect(self._apply_audio_from_ui)
        self.cmb_out_profile.activated.connect(self._on_output_profile_selected)
        self.chk_auto_out_profile.toggled.connect(self._apply_audio_from_ui)
        self.chk_force_hp.toggled.connect(self._on_force_headphones_toggled)
        self.cmb_out_mode.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.cmb_cinema_dyn.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.cmb_vbass.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.sld_dlg_boost.valueChanged.connect(self._apply_audio_from_ui)
        self.sld_room_ext.valueChanged.connect(self._apply_audio_from_ui)
        self.edit_custom_sofa.editingFinished.connect(lambda: self._set_custom_sofa(self.edit_custom_sofa.text().strip()))
        self.sld_lfe_mix.valueChanged.connect(self._apply_audio_from_ui)
        self.cmb_hpf.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.sld_hrtf_gain.valueChanged.connect(self._apply_audio_from_ui)
        self.chk_drc_voice.toggled.connect(self._apply_audio_from_ui)
        self.sld_limiter_ceil.valueChanged.connect(self._apply_audio_from_ui)
        self.cmb_resampler.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.cmb_stereo_mode.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.cmb_speaker.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.chk_downmix.toggled.connect(self._apply_audio_from_ui)
        self.cmb_vis.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.chk_eq.toggled.connect(self._apply_audio_from_ui)
        self.chk_2pass.toggled.connect(self._apply_audio_from_ui)
        self.chk_headroom_guard.toggled.connect(self._apply_audio_from_ui)
        self.chk_content_auto.toggled.connect(self._apply_audio_from_ui)
        self.cmb_eq_engine.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.chk_comp.toggled.connect(self._apply_audio_from_ui)
        self.chk_widener.toggled.connect(self._apply_audio_from_ui)
        self.cmb_widener_mode.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.cmb_eq_count.currentIndexChanged.connect(self._on_eq_band_count_changed)
        self.cmb_eq_preset.activated.connect(self._on_eq_preset_selected)
        for changed in (self.config_applied, self.cmb_eq_preset.currentIndexChanged, self.cmb_looks.currentIndexChanged):
            changed.connect(lambda *_: self._sync_button_states())
        self.config_applied.connect(self._update_widener_note)
        btn_autoeq.clicked.connect(self._import_autoeq_txt)
        btn_save_eq.clicked.connect(self._save_custom_eq_preset)
        btn_set_default.clicked.connect(self._set_startup_default_profile)
        btn_del_eq.clicked.connect(self._delete_custom_eq_preset)
        btn_imp_eq.clicked.connect(self._import_eq_presets)
        btn_exp_eq.clicked.connect(self._export_eq_presets)
        self.chk_norm.toggled.connect(self._apply_audio_from_ui)
        self.chk_fletcher_munson.toggled.connect(self._apply_audio_from_ui)
        self.cmb_rg.currentIndexChanged.connect(self._apply_audio_from_ui)
        self.spn_rg_preamp.valueChanged.connect(self._apply_audio_from_ui)

    # ---------------- TAB 2: TRACK SYNC (±10 ms FINE STEP) ----------------

    def _build_sync_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        box = QGroupBox("Audio && Subtitle Synchronization (±10 ms Fine Adjustment)")
        form = QFormLayout(box)

        a_row = QHBoxLayout()
        self.spn_audio_delay = QDoubleSpinBox()
        self.spn_audio_delay.setRange(-30.0, 30.0)
        self.spn_audio_delay.setSingleStep(0.01)
        self.spn_audio_delay.setDecimals(3)
        self.spn_audio_delay.setSuffix(" s")
        btn_am50 = QPushButton("-50 ms")
        btn_am = QPushButton("-10 ms (J)")
        btn_ap = QPushButton("+10 ms (K)")
        btn_ap50 = QPushButton("+50 ms")
        btn_ar = QPushButton("Reset")
        self.btn_bt_sync = QPushButton("BT Sync Offset (-220 ms)")
        self.btn_bt_sync.setCheckable(True)
        a_row.addWidget(self.spn_audio_delay, 1)
        a_row.addWidget(btn_am50)
        a_row.addWidget(btn_am)
        a_row.addWidget(btn_ap)
        a_row.addWidget(btn_ap50)
        a_row.addWidget(btn_ar)
        a_row.addWidget(self.btn_bt_sync)
        form.addRow("Audio Track Delay:", a_row)

        s_row = QHBoxLayout()
        self.spn_sub_delay = QDoubleSpinBox()
        self.spn_sub_delay.setRange(-60.0, 60.0)
        self.spn_sub_delay.setSingleStep(0.01)
        self.spn_sub_delay.setDecimals(3)
        self.spn_sub_delay.setSuffix(" s")
        btn_sm50 = QPushButton("-50 ms")
        btn_sm = QPushButton("-10 ms (G)")
        btn_sp = QPushButton("+10 ms (H)")
        btn_sp50 = QPushButton("+50 ms")
        btn_sr = QPushButton("Reset")
        s_row.addWidget(self.spn_sub_delay, 1)
        s_row.addWidget(btn_sm50)
        s_row.addWidget(btn_sm)
        s_row.addWidget(btn_sp)
        s_row.addWidget(btn_sp50)
        s_row.addWidget(btn_sr)
        form.addRow("Primary Subtitle Delay:", s_row)

        s2_row = QHBoxLayout()
        self.spn_sub2_delay = QDoubleSpinBox()
        self.spn_sub2_delay.setRange(-60.0, 60.0)
        self.spn_sub2_delay.setSingleStep(0.01)
        self.spn_sub2_delay.setDecimals(3)
        self.spn_sub2_delay.setSuffix(" s")
        btn_s2r = QPushButton("Reset")
        s2_row.addWidget(self.spn_sub2_delay, 1)
        s2_row.addWidget(btn_s2r)
        form.addRow("Secondary Subtitle Delay:", s2_row)

        layout.addWidget(box)
        layout.addStretch(1)
        self.tabs.addTab(page, "Track Sync")

        btn_am50.clicked.connect(lambda: self.spn_audio_delay.setValue(self.spn_audio_delay.value() - 0.05))
        btn_am.clicked.connect(lambda: self.spn_audio_delay.setValue(self.spn_audio_delay.value() - 0.01))
        btn_ap.clicked.connect(lambda: self.spn_audio_delay.setValue(self.spn_audio_delay.value() + 0.01))
        btn_ap50.clicked.connect(lambda: self.spn_audio_delay.setValue(self.spn_audio_delay.value() + 0.05))
        btn_ar.clicked.connect(lambda: self.spn_audio_delay.setValue(0.0))
        btn_bt_sync_sig = self.btn_bt_sync.clicked
        btn_bt_sync_sig.connect(self._auto_sync_bluetooth_delay)
        btn_sm50.clicked.connect(lambda: self.spn_sub_delay.setValue(self.spn_sub_delay.value() - 0.05))
        btn_sm.clicked.connect(lambda: self.spn_sub_delay.setValue(self.spn_sub_delay.value() - 0.01))
        btn_sp.clicked.connect(lambda: self.spn_sub_delay.setValue(self.spn_sub_delay.value() + 0.01))
        btn_sp50.clicked.connect(lambda: self.spn_sub_delay.setValue(self.spn_sub_delay.value() + 0.05))
        btn_sr.clicked.connect(lambda: self.spn_sub_delay.setValue(0.0))
        btn_s2r.clicked.connect(lambda: self.spn_sub2_delay.setValue(0.0))
        self.spn_audio_delay.valueChanged.connect(self._apply_sync_from_ui)
        self.spn_sub_delay.valueChanged.connect(self._apply_sync_from_ui)
        self.spn_sub2_delay.valueChanged.connect(self._apply_sync_from_ui)

    # ---------------- TAB 3: SUBTITLE DESIGNER & DUAL SUBS ----------------

    def _build_subtitle_style_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)

        style_box = QGroupBox("Subtitle Position, Box, Shadow && Live Preview")
        sf = QFormLayout(style_box)

        self.cmb_sub_font = QFontComboBox()
        self.spn_sub_size = QDoubleSpinBox()
        self.spn_sub_size.setRange(12.0, 120.0)
        self.spn_sub_pos = QSlider(Qt.Orientation.Horizontal)
        self.spn_sub_pos.setRange(0, 150)
        self.spn_sub_mx = QSpinBox()
        self.spn_sub_mx.setRange(0, 400)
        self.spn_sub_my = QSpinBox()
        self.spn_sub_my.setRange(0, 400)
        self.spn_sub_border = QDoubleSpinBox()
        self.spn_sub_border.setRange(0.0, 10.0)
        self.spn_sub_border.setSingleStep(0.5)
        self.spn_sub_shadow = QDoubleSpinBox()
        self.spn_sub_shadow.setRange(0.0, 10.0)
        self.spn_sub_shadow.setSingleStep(0.5)

        self.edit_sub_col = QLineEdit()
        btn_col = QPushButton("Pick...")
        btn_col.clicked.connect(lambda: self._pick_argb_color(self.edit_sub_col))
        c_row = QHBoxLayout()
        c_row.addWidget(self.edit_sub_col, 1)
        c_row.addWidget(btn_col)

        self.edit_sub_bcol = QLineEdit()
        btn_bcol = QPushButton("Pick...")
        btn_bcol.clicked.connect(lambda: self._pick_argb_color(self.edit_sub_bcol))
        bc_row = QHBoxLayout()
        bc_row.addWidget(self.edit_sub_bcol, 1)
        bc_row.addWidget(btn_bcol)

        self.edit_sub_box = QLineEdit()
        self.sld_box_alpha = QSlider(Qt.Orientation.Horizontal)
        self.sld_box_alpha.setRange(0, 255)
        btn_box_col = QPushButton("Box Color...")
        btn_box_col.clicked.connect(lambda: self._pick_argb_color(self.edit_sub_box))
        box_row = QHBoxLayout()
        box_row.addWidget(self.edit_sub_box, 1)
        box_row.addWidget(QLabel("Opacity:"))
        box_row.addWidget(self.sld_box_alpha, 1)
        box_row.addWidget(btn_box_col)

        self.sub_preview_lbl = QLabel("RVL Subtitle Preview — Live Style")
        self.sub_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_preview_lbl.setMinimumHeight(76)

        btn_reset_sub = QPushButton("Reset Subtitle Style to Default")
        btn_reset_sub.clicked.connect(self._reset_subtitle_style)

        sf.addRow("Font:", self.cmb_sub_font)
        sf.addRow("Font Size:", self.spn_sub_size)
        sf.addRow("Vertical Position (0=top, 100=bottom):", self.spn_sub_pos)
        sf.addRow("Horizontal Margin:", self.spn_sub_mx)
        sf.addRow("Vertical Margin:", self.spn_sub_my)
        sf.addRow("Text Color (#AARRGGBB):", c_row)
        sf.addRow("Outline Color (#AARRGGBB):", bc_row)
        sf.addRow("Outline Size:", self.spn_sub_border)
        sf.addRow("Shadow Offset:", self.spn_sub_shadow)
        self.spn_sub_hdr_peak = QSpinBox()
        self.spn_sub_hdr_peak.setRange(100, 400)
        self.spn_sub_hdr_peak.setSingleStep(10)
        self.spn_sub_hdr_peak.setSuffix(" nits")
        self.spn_sub_hdr_peak.setToolTip("Caps subtitle luminance in HDR (prevents OLED flashbangs & Mini-LED blooming).")
        self.chk_sub_black_bars = QCheckBox("Place subtitles inside 2.39:1 black bars (sub-use-margins)")
        sf.addRow("Background Box:", box_row)
        sf.addRow("HDR Subtitle Peak:", self.spn_sub_hdr_peak)
        sf.addRow("", self.chk_sub_black_bars)
        sf.addRow("Live Preview:", self.sub_preview_lbl)
        sf.addRow("", btn_reset_sub)
        layout.addWidget(style_box)

        dual_box = QGroupBox("Dual Subtitles (Primary + Secondary Track)")
        df = QFormLayout(dual_box)
        self.chk_dual = QCheckBox("Enable Dual Subtitles (secondary-sid)")
        self.sld_dual_pos = QSlider(Qt.Orientation.Horizontal)
        self.sld_dual_pos.setRange(0, 150)
        self.spn_dual_scale = QDoubleSpinBox()
        self.spn_dual_scale.setRange(0.4, 2.0)
        self.spn_dual_scale.setSingleStep(0.05)
        df.addRow("", self.chk_dual)
        df.addRow("Secondary Vertical Position:", self.sld_dual_pos)
        df.addRow("Secondary Scale:", self.spn_dual_scale)
        layout.addWidget(dual_box)

        self.tabs.addTab(page, "Subtitle Style")

        self.cmb_sub_font.currentFontChanged.connect(self._apply_sub_style_from_ui)
        self.spn_sub_size.valueChanged.connect(self._apply_sub_style_from_ui)
        self.spn_sub_pos.valueChanged.connect(self._apply_sub_style_from_ui)
        self.spn_sub_mx.valueChanged.connect(self._apply_sub_style_from_ui)
        self.spn_sub_my.valueChanged.connect(self._apply_sub_style_from_ui)
        self.spn_sub_border.valueChanged.connect(self._apply_sub_style_from_ui)
        self.spn_sub_shadow.valueChanged.connect(self._apply_sub_style_from_ui)
        self.edit_sub_col.textChanged.connect(self._apply_sub_style_from_ui)
        self.edit_sub_bcol.textChanged.connect(self._apply_sub_style_from_ui)
        self.edit_sub_box.textChanged.connect(self._apply_sub_style_from_ui)
        self.sld_box_alpha.valueChanged.connect(self._on_box_alpha_changed)
        self.spn_sub_hdr_peak.valueChanged.connect(self._apply_sub_style_from_ui)
        self.chk_sub_black_bars.toggled.connect(self._apply_sub_style_from_ui)
        self.chk_dual.toggled.connect(self._apply_sub_style_from_ui)
        self.sld_dual_pos.valueChanged.connect(self._apply_sub_style_from_ui)
        self.spn_dual_scale.valueChanged.connect(self._apply_sub_style_from_ui)

    @staticmethod
    def _make_slider(lo: int, hi: int, val: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        return s

    @staticmethod
    def _set_combo_data(cmb: QComboBox, data_val: object) -> None:
        idx = cmb.findData(data_val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def _style_save_button(self) -> None:
        qss = main_button_qss("QPushButton", self.config.interface.app_style, "padding: 5px 16px; border-radius: 6px;")
        if qss != self.btn_save_audio.styleSheet():
            self.btn_save_audio.setStyleSheet(qss)

    def refresh_from_config(self, tab_index: int | None = None) -> None:
        self._style_save_button()
        if tab_index is not None:
            self.tabs.setCurrentIndex(tab_index)
        self._loading = True
        try:
            v = self.config.video
            a = self.config.audio
            s = self.config.subtitles

            self._update_hdr_status_banner()
            self._update_igpu_fast_banner()

            self._set_combo_data(self.cmb_profile, v.profile)
            self._set_combo_data(self.cmb_hwdec, v.hwdec)
            dc = self.mpv_ctrl.get_display_capabilities() if hasattr(self.mpv_ctrl, "get_display_capabilities") else None
            if dc is not None:
                self.lbl_display_summary.setText(f"Active Display: {dc.summary_line()}")
            self._set_combo_data(self.cmb_display_tuning, getattr(v, "display_tuning_mode", "accurate"))
            self._set_combo_data(self.cmb_display_panel, getattr(v, "display_panel_override", "auto"))
            self._set_combo_data(self.cmb_viewing_room, getattr(v, "viewing_room", "normal"))
            self.spn_display_peak.setValue(int(getattr(v, "display_peak_nits_override", 0) or 0))
            self.spn_display_contrast.setValue(int(getattr(v, "display_contrast_override", 0) or 0))
            self._set_combo_data(self.cmb_cinema_motion, getattr(v, "cinema_motion_mode", "off"))
            self.edit_target_lut.setText(str(getattr(v, "target_lut_path", "") or ""))
            self.chk_grain_safe_deband.setChecked(bool(getattr(v, "film_grain_safe_deband", False)))
            self._set_combo_data(self.cmb_hdr_mode, v.hdr_mode)
            self._set_combo_data(self.cmb_tonemap, v.tone_mapping)
            self._set_combo_data(self.cmb_peak, v.hdr_compute_peak)
            self._set_combo_data(self.cmb_gamut, v.gamut_mapping_mode)
            self.cmb_target_peak.setCurrentText(v.target_peak or "auto")
            self.cmb_ref_white.setCurrentText(v.hdr_reference_white or "auto")
            self._set_combo_data(self.cmb_hdr_trc, v.hdr_tone_trc or "gamma2.2")
            self._set_combo_data(self.cmb_color_range, v.color_range_mode or "auto")
            self._set_combo_data(self.cmb_dither, v.dither_algo or "error-diffusion")
            self.sld_hdr_contrast.setValue(int(round(v.hdr_contrast_recovery * 100)))
            self.lbl_hdr_contrast.setText(f"{v.hdr_contrast_recovery:.2f}")
            self.sld_hdr_shadow.setValue(int(round(v.hdr_shadow_lift * 100)))
            self.lbl_hdr_shadow.setText(f"{v.hdr_shadow_lift:.2f}")
            self.sld_hdr_bright.setValue(int(round(v.hdr_bright_boost * 100)))
            self.lbl_hdr_bright.setText(f"{v.hdr_bright_boost:.2f}")
            self.chk_icc_auto.setChecked(v.icc_profile_auto)
            self.hdr_grade_panel.refresh()
            self.driver_upscale_panel.refresh()
            self._set_combo_data(self.cmb_nr, v.noise_reduction)
            self._set_combo_data(self.cmb_nr_mode, v.noise_reduction_mode)
            self._set_combo_data(self.cmb_scale, v.scale)
            self._set_combo_data(self.cmb_cscale, v.cscale)
            self._set_combo_data(self.cmb_dscale, v.dscale)
            self._set_combo_data(self.cmb_shader_preset, v.upscale_preset)
            self.edit_shader_folder.setText(v.custom_shader_folder)
            self._refresh_shader_lists()

            self._refresh_color_profile_combo()
            self.lbl_color_startup_default.setText(
                f"Startup default: {v.default_color_profile or '(None — Remember Last)'}"
            )
            self.edit_lut.setText(v.lut_path)

            self.sld_exposure.setValue(int(round(v.exposure_boost * 100)))
            self.lbl_exposure.setText(f"{v.exposure_boost:+.2f} EV")
            self.sld_filmic.setValue(int(round(v.filmic_contrast * 100)))
            self.lbl_filmic.setText(f"{v.filmic_contrast:.2f}")
            self.sld_vibrance.setValue(int(round(v.vibrance * 100)))
            self.lbl_vibrance.setText(f"{v.vibrance:+.2f}")
            self.sld_adaptive_dr.setValue(int(round(v.adaptive_dr * 100)))
            self.lbl_adaptive_dr.setText(f"{v.adaptive_dr:.2f}")
            hb = int(v.hw_screen_brightness)
            self.chk_hw_bright.setChecked(hb >= 0)
            self.sld_hw_bright.setEnabled(hb >= 0)
            if hb >= 0:
                self.sld_hw_bright.setValue(max(5, min(100, hb)))
                self.lbl_hw_bright.setText(f"{hb}%")
            else:
                cur_hw, bk = self.mpv_ctrl.query_hardware_brightness()
                self.lbl_hw_bright.setText(f"OS Default ({cur_hw}% {bk})" if cur_hw >= 0 else "OS Default")
            self.sld_temp.setValue(int(round(v.color_temp * 100)))
            self.sld_tint.setValue(int(round(v.color_tint * 100)))
            self.sld_gain_r.setValue(int(round(v.gain_r * 100)))
            self.sld_gain_g.setValue(int(round(v.gain_g * 100)))
            self.sld_gain_b.setValue(int(round(v.gain_b * 100)))
            self.sld_shadows.setValue(int(round(v.shadows * 100)))
            self.sld_highlights.setValue(int(round(v.highlights * 100)))
            self.chk_deband.setChecked(v.deband)
            self.chk_interp.setChecked(v.interpolation)
            self.chk_refresh.setChecked(v.auto_refresh_rate)
            self.chk_unscaled.setChecked(v.unscaled)
            self.sld_sharpen.setValue(int(round(v.sharpen * 100)))
            self.sld_bright.setValue(int(round(v.brightness)))
            self.sld_contrast.setValue(int(round(v.contrast)))
            self.sld_sat.setValue(int(round(v.saturation)))
            self.sld_gamma.setValue(int(round(v.gamma)))
            self.sld_hue.setValue(int(round(v.hue)))

            # Audio tab
            is_bp = a.bit_perfect or v.profile == "bit_perfect"
            self._update_audio_banner()
            self.audiophile_page.refresh()
            ep = self.mpv_ctrl.get_audio_endpoint_info()
            ep_kind = "Bluetooth A2DP" if ep.is_bluetooth else ("Headphones / AUX" if ep.is_headphones else "Speakers")
            self.lbl_endpoint_info.setText(
                f"Active Audio Output: {ep.friendly_name or 'Default'} [{ep_kind}] • "
                f"{ep.sample_rate} Hz {ep.bits_per_sample}-bit Float Mix • WASAPI Period: {ep.period_ms:.1f} ms"
            )
            self._set_combo_data(self.cmb_out_profile, a.active_output_profile)
            self.chk_auto_out_profile.setChecked(a.auto_switch_output_profile)
            self.chk_force_hp.setChecked(a.force_headphones_override)
            self.btn_bt_sync.setChecked(abs(float(a.audio_delay) + 0.22) < 0.02)
            self._set_combo_data(self.cmb_out_mode, a.audio_output_mode)
            self.edit_custom_sofa.setText(str(getattr(a, "hrtf_sofa_path", "") or ""))
            self._set_combo_data(self.cmb_cinema_dyn, getattr(a, "cinema_dynamic_mode", "theatrical"))
            self._set_combo_data(self.cmb_vbass, getattr(a, "virtual_bass_mode", "off"))
            dlg_val = float(getattr(a, "dialogue_boost_db", 0.0) or 0.0)
            self.sld_dlg_boost.setValue(int(round(dlg_val * 10)))
            self.lbl_dlg_boost.setText(f"+{dlg_val:.1f} dB" if dlg_val >= 0.1 else "0.0 dB")
            ext_val = float(getattr(a, "cinema_room_ext", 0.0) or 0.0)
            self.sld_room_ext.setValue(int(round(ext_val * 100)))
            self.lbl_room_ext.setText(f"{int(round(ext_val * 100))}%")
            self.sld_lfe_mix.setValue(int(round(a.lfe_mix * 100)))
            self.lbl_lfe_mix.setText(f"{a.lfe_mix:.2f}")
            hpf_target = 0.0 if float(a.subsonic_hpf_hz) <= 0.0 else min((24.0, 28.0, 35.0, 40.0, 45.0), key=lambda x: abs(x - float(a.subsonic_hpf_hz)))
            self._set_combo_data(self.cmb_hpf, hpf_target)
            self.sld_hrtf_gain.setValue(int(round(a.hrtf_gain_db * 10)))
            self.lbl_hrtf_gain.setText(f"{a.hrtf_gain_db:.1f} dB")
            self.chk_drc_voice.setChecked(a.drc_dialogue_clarity)
            self.sld_limiter_ceil.setValue(int(round(a.limiter_ceiling_db * 10)))
            self.lbl_limiter_ceil.setText(f"{a.limiter_ceiling_db:.1f} dBTP")
            self._set_combo_data(self.cmb_resampler, a.resample_quality)
            self.sld_bass.setValue(int(round(a.bass_db * 10)))
            self.lbl_bass.setText(f"{a.bass_db:+.1f} dB")
            self.sld_treble.setValue(int(round(a.treble_db * 10)))
            self.lbl_treble.setText(f"{a.treble_db:+.1f} dB")
            self.sld_balance.setValue(int(round(a.balance * 100)))
            self.lbl_balance.setText(self._format_balance_text(a.balance))
            self._set_combo_data(self.cmb_stereo_mode, a.stereo_mode)
            self._set_combo_data(self.cmb_speaker, a.audio_channels)
            self.chk_downmix.setChecked(a.downmix_to_stereo)
            self._set_combo_data(self.cmb_vis, a.visualization)

            self.chk_eq.setChecked(a.eq_enabled)
            self.chk_2pass.setChecked(a.eq_2pass)
            self.chk_headroom_guard.setChecked(getattr(a, "auto_headroom_guard", True))
            self.chk_content_auto.setChecked(getattr(a, "content_auto_mode", True))
            self._set_combo_data(self.cmb_eq_engine, getattr(a, "eq_engine", "auto"))
            self.sld_preamp.setValue(int(round(a.preamp_db * 10)))
            self.lbl_preamp_val.setText(f"{a.preamp_db:+.1f} dB")
            eq_key = "20_iso" if int(a.eq_bands_count) == 20 else ("10_vlc" if a.eq_freq_mode == "vlc" else "10_iso")
            self._set_combo_data(self.cmb_eq_count, eq_key)
            self._refresh_eq_band_visibility()
            self._refresh_eq_preset_combo()
            self.lbl_startup_default.setText(
                f"Startup default: {a.default_audio_profile or '(None — Remember Last)'}"
            )

            self.chk_comp.setChecked(a.compressor_enabled)
            self.sld_comp_rms.setValue(int(round(a.comp_rms_peak * 100)))
            self.lbl_comp_rms.setText(self._format_rms_peak_text(a.comp_rms_peak))
            self.sld_comp_attack.setValue(int(round(a.comp_attack_ms * 10)))
            self.lbl_comp_attack.setText(f"{a.comp_attack_ms:.1f} ms")
            self.sld_comp_release.setValue(int(round(a.comp_release_ms * 10)))
            self.lbl_comp_release.setText(f"{a.comp_release_ms:.1f} ms")
            self.sld_comp_thresh.setValue(int(round(a.comp_threshold_db * 10)))
            self.lbl_comp_thresh.setText(f"{a.comp_threshold_db:.1f} dB")
            self.sld_comp_ratio.setValue(int(round(a.comp_ratio * 10)))
            self.lbl_comp_ratio.setText(f"{a.comp_ratio:.1f} :1")
            self.sld_comp_knee.setValue(int(round(a.comp_knee_db * 10)))
            self.lbl_comp_knee.setText(f"{a.comp_knee_db:.1f} dB")
            self.sld_comp_makeup.setValue(int(round(a.comp_makeup_db * 10)))
            self.lbl_comp_makeup.setText(f"{a.comp_makeup_db:.1f} dB")

            self.chk_widener.setChecked(a.stereo_widener_enabled)
            self._set_combo_data(self.cmb_widener_mode, getattr(a, "widener_mode", "ms"))
            # Old profiles store width 0 = "built-in widening"; show the width it really produces (~120 %)
            width = a.widener_delay_ms
            if width <= 0.05:
                width = 10.8 + 3.0 * a.widener_feedback + 3.5 * a.widener_crossfeed
            self.sld_w_delay.setValue(int(round(width * 10)))
            self.lbl_w_delay.setText(f"{int(round(width * 10.0))} %")
            self._sync_widener_slider_state()
            self.sld_w_fb.setValue(int(round(a.widener_feedback * 100)))
            self.lbl_w_fb.setText(f"{int(round(a.widener_feedback * 100.0))} %")
            self.sld_w_cf.setValue(int(round(a.widener_crossfeed * 100)))
            self.lbl_w_cf.setText(f"{int(round(a.widener_crossfeed * 100.0))} %")
            self.sld_w_dry.setValue(int(round(a.widener_dry_mix * 100)))
            self.lbl_w_dry.setText(f"{int(round(a.widener_dry_mix * 100.0))} %")

            self.chk_norm.setChecked(a.normalizer_enabled)
            self.chk_fletcher_munson.setChecked(getattr(a, "fletcher_munson_contour", False))
            self._set_combo_data(self.cmb_rg, a.replaygain)
            self.spn_rg_preamp.setValue(a.replaygain_preamp)
            self._update_audio_live_status()

            # Sync tab
            self.spn_audio_delay.setValue(a.audio_delay)
            self.spn_sub_delay.setValue(s.delay)
            self.spn_sub2_delay.setValue(s.secondary_delay)

            # Subtitle designer tab
            self.cmb_sub_font.setCurrentFont(QFont(s.font))
            self.spn_sub_size.setValue(s.font_size)
            self.spn_sub_pos.setValue(int(round(s.pos_y)))
            self.spn_sub_mx.setValue(s.margin_x)
            self.spn_sub_my.setValue(s.margin_y)
            self.spn_sub_border.setValue(s.border_size)
            self.spn_sub_shadow.setValue(s.shadow_offset)
            self.edit_sub_col.setText(s.color)
            self.edit_sub_bcol.setText(s.border_color)
            self.edit_sub_box.setText(s.back_color)
            try:
                alpha = int(s.back_color.lstrip("#")[:2], 16) if len(s.back_color.lstrip("#")) == 8 else 0
            except ValueError:
                alpha = 0
            self.sld_box_alpha.setValue(alpha)
            self.spn_sub_hdr_peak.setValue(int(getattr(s, "hdr_peak_nits", 203) or 203))
            self.chk_sub_black_bars.setChecked(bool(getattr(s, "place_in_black_bars", False)))
            self.chk_dual.setChecked(s.dual_enabled)
            self.sld_dual_pos.setValue(int(round(s.secondary_pos_y)))
            self.spn_dual_scale.setValue(s.secondary_scale)
            self._update_sub_preview()
        finally:
            self._loading = False
        self._sync_button_states()
        self._update_widener_note()

    def _refresh_shader_lists(self) -> None:
        self.avail_shaders_list.clear()
        shaders_dir = get_resource_path("shaders")
        for fp in discover_available_shaders(shaders_dir, self.config.video.custom_shader_folder):
            item = QListWidgetItem(fp.name)
            item.setData(Qt.ItemDataRole.UserRole, str(fp))
            self.avail_shaders_list.addItem(item)

        self.active_shaders_list.clear()
        for entry in self.config.video.custom_shaders:
            p = Path(entry)
            item = QListWidgetItem(p.name)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.active_shaders_list.addItem(item)

    def sync_hdr_controls(self) -> None:
        self.lbl_picture_mode.setText(self.mpv_ctrl.picture_mode_text())
        hdr_only = [self.cmb_tonemap, self.cmb_peak, self.cmb_gamut, self.cmb_target_peak, self.cmb_hdr_trc, self.hdr_grade_panel]
        sync_hdr_only_controls(self.mpv_ctrl, self.config, hdr_only, self.cmb_ref_white)

    def _update_hdr_status_banner(self) -> None:
        self.sync_hdr_controls()
        hdr = query_windows_hdr_info(int(self.mpv_ctrl.wid))
        dc = self.mpv_ctrl.get_display_capabilities() if hasattr(self.mpv_ctrl, "get_display_capabilities") else None
        hdr_cap = bool(dc.hdr_capable) if dc is not None else bool(hdr.supported)
        v = self.config.video
        if v.hdr_mode == "sdr_to_hdr":
            if hdr.enabled:
                peak_txt = (v.target_peak or "auto").strip().lower()
                own = peak_txt.replace(".", "", 1).isdigit() and float(peak_txt) >= 250.0
                extra = f", up to {float(peak_txt):.0f} nits" if own else ", up to 400-600 nits depending on your screen"
                self.hdr_status_lbl.setObjectName("BannerInfo")
                self.hdr_status_lbl.setText(
                    f"SDR to HDR is on: highlights are expanded to real HDR{extra}."
                )
            elif hdr_cap:
                self.hdr_status_lbl.setObjectName("BannerWarn")
                self.hdr_status_lbl.setText(
                    "SDR to HDR: turn on 'Use HDR' in Windows for real HDR. Until then RVL uses an HDR look made for your panel."
                )
            else:
                self.hdr_status_lbl.setObjectName("BannerInfo")
                self.hdr_status_lbl.setText(
                    "SDR to HDR: this screen cannot show real HDR, so RVL uses an HDR look made for your panel."
                )
        elif hdr.enabled:
            self.hdr_status_lbl.setObjectName("BannerInfo")
            self.hdr_status_lbl.setText(
                f"Windows 'Use HDR' is ON ({hdr.sdr_white_nits:.0f} nits SDR white). Native HDR passthrough active."
            )
        elif hdr_cap:
            self.hdr_status_lbl.setObjectName("BannerWarn")
            self.hdr_status_lbl.setText(
                "Windows 'Use HDR' is OFF on this HDR display. HDR content will tone-map to SDR unless Windows HDR is turned ON."
            )
        else:
            disp_lbl = f"{dc.pnp_id} ({dc.peak_nits} nits, {dc.target_contrast_option}:1)" if (dc and dc.pnp_id) else "SDR panel"
            self.hdr_status_lbl.setObjectName("BannerInfo")
            self.hdr_status_lbl.setText(f"SDR display detected ({disp_lbl}) — HDR videos are tone-mapped accurately to SDR.")

    def _update_igpu_fast_banner(self) -> None:
        if not hasattr(self, "lbl_igpu_fast_note"):
            return
        active = bool(hasattr(self.mpv_ctrl, "is_uhd_igpu_fast_active") and self.mpv_ctrl.is_uhd_igpu_fast_active())
        self.lbl_igpu_fast_note.setVisible(active)
        if active:
            self.lbl_igpu_fast_note.setText(
                "4K iGPU fast path active: heavy presets, debanding, error-diffusion, and dynamic peak are auto-bypassed to prevent frame drops (Custom Shader Chain and hqdn3d still run)."
            )

    def _on_shader_folder_edited(self) -> None:
        if self._loading:
            return
        folder = self.edit_shader_folder.text().strip()
        if folder != self.config.video.custom_shader_folder:
            self.config.video.custom_shader_folder = folder
            self._refresh_shader_lists()
            self.config_applied.emit()

    def _browse_shader_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Custom GLSL Shader Folder")
        if d:
            self.config.video.custom_shader_folder = d
            self.edit_shader_folder.setText(d)
            self._refresh_shader_lists()
            self.config_applied.emit()

    def _sync_custom_shader_chain(self) -> None:
        chain = [str(self.active_shaders_list.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.active_shaders_list.count())]
        self.config.video.custom_shaders = chain
        self.config.video.upscale_preset = "custom"
        self._loading = True
        self._set_combo_data(self.cmb_shader_preset, "custom")
        self._loading = False
        self.config_applied.emit()

    def _shader_add(self) -> None:
        it = self.avail_shaders_list.currentItem()
        if not it:
            return
        full_or_name = str(it.data(Qt.ItemDataRole.UserRole))
        out_it = QListWidgetItem(it.text())
        out_it.setData(Qt.ItemDataRole.UserRole, full_or_name)
        self.active_shaders_list.addItem(out_it)
        self._sync_custom_shader_chain()

    def _shader_remove(self) -> None:
        row = self.active_shaders_list.currentRow()
        if row >= 0:
            self.active_shaders_list.takeItem(row)
            self._sync_custom_shader_chain()

    def _shader_move(self, delta: int) -> None:
        row = self.active_shaders_list.currentRow()
        nxt = row + delta
        if row < 0 or not (0 <= nxt < self.active_shaders_list.count()):
            return
        it = self.active_shaders_list.takeItem(row)
        self.active_shaders_list.insertItem(nxt, it)
        self.active_shaders_list.setCurrentRow(nxt)
        self._sync_custom_shader_chain()

    def _browse_lut(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select 3D LUT (.cube)", "", "3D LUT (*.cube);;All Files (*.*)")
        if p:
            self._set_lut(p)

    def _set_lut(self, path: str) -> None:
        self.config.video.lut_path = path
        self.edit_lut.setText(path)
        settle_video_look(self.config.video)
        self._refresh_color_profile_combo()
        self.config_applied.emit()

    def _browse_target_lut(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Display Calibration 3D LUT (.cube)", "", "3D LUT (*.cube);;All Files (*.*)")
        if p:
            self._set_target_lut(p)

    def _set_target_lut(self, path: str) -> None:
        self.config.video.target_lut_path = path
        self.edit_target_lut.setText(path)
        self.config_applied.emit()

    def _panel_data_dir(self) -> Path:
        import os

        appdata = os.environ.get("APPDATA", "")
        if appdata:
            return Path(appdata) / "RVL"
        return Path.home() / ".rvl"

    def _scan_and_download_panel_profile(self) -> None:
        from PySide6.QtCore import QThreadPool
        from rvl.engine.dll_loader import get_resource_path
        from rvl.engine.panel_catalog import PanelScanWorker

        parent_win = self.parentWidget()
        hwnd = int(parent_win.winId()) if parent_win is not None else int(self.winId())
        local_panels = get_resource_path("panels")
        self.btn_scan_panel.setEnabled(False)
        self.lbl_panel_scan_status.setText("Scanning EDID & fetching single matching profile from RVL GitHub...")
        worker = PanelScanWorker(
            hwnd=hwnd,
            data_dir=self._panel_data_dir(),
            room_lighting=str(self.config.video.viewing_room or "normal"),
            local_panels_dir=local_panels if local_panels.is_dir() else None,
        )
        self._panel_scan_worker = worker
        worker.signals.finished.connect(self._on_panel_scan_done)
        QThreadPool.globalInstance().start(worker)

    def _on_panel_scan_done(self, ok: bool, payload: object) -> None:
        from rvl.engine.panel_catalog import apply_panel_profile_to_config

        self._panel_scan_worker = None
        self.btn_scan_panel.setEnabled(True)
        if not ok:
            self.lbl_panel_scan_status.setText(f"Panel scan failed: {payload}")
            return
        res = payload
        apply_panel_profile_to_config(self.config, res)
        if hasattr(self.mpv_ctrl, "refresh_display_telemetry"):
            self.mpv_ctrl.refresh_display_telemetry()
        self.refresh_from_config()
        self.lbl_panel_scan_status.setText(
            f"{res.message} Applied: {res.panel_class} · {res.peak_nits} nits · {res.tone_mapping} · {res.target_trc} · {res.refresh_hz:.0f} Hz."
        )
        self.config_applied.emit()

    def _clear_panel_profile_cache(self) -> None:
        from rvl.engine.panel_catalog import clear_panel_cache

        removed = clear_panel_cache(self._panel_data_dir())
        if hasattr(self.mpv_ctrl, "refresh_display_telemetry"):
            self.mpv_ctrl.refresh_display_telemetry()
        self.lbl_panel_scan_status.setText(f"Cleared {removed} cached panel profile(s).")

    def _browse_custom_sofa(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Custom HRTF / BRIR SOFA File", "", "SOFA Audio (*.sofa);;All Files (*.*)")
        if p:
            self._set_custom_sofa(p)

    def _set_custom_sofa(self, path: str) -> None:
        self.config.audio.hrtf_sofa_path = path
        self.edit_custom_sofa.setText(path)
        self._mark_user_tuned()
        self.config_applied.emit()

    def _refresh_color_profile_combo(self) -> None:
        fill_look_combo(self.cmb_looks, self.config.video, getattr(self.mpv_ctrl, "video_kind", ""))

    def _capture_current_color_profile(self) -> dict[str, object]:
        v = self.config.video
        return {
            "color_temp": float(v.color_temp),
            "color_tint": float(v.color_tint),
            "gain_r": float(v.gain_r),
            "gain_g": float(v.gain_g),
            "gain_b": float(v.gain_b),
            "shadows": float(v.shadows),
            "highlights": float(v.highlights),
            "brightness": float(v.brightness),
            "contrast": float(v.contrast),
            "saturation": float(v.saturation),
            "gamma": float(v.gamma),
            "hue": float(v.hue),
            "sharpen": float(v.sharpen),
            "deband": bool(v.deband),
            "hdr_contrast_recovery": float(v.hdr_contrast_recovery),
            "hdr_shadow_lift": float(v.hdr_shadow_lift),
            "hdr_bright_boost": float(v.hdr_bright_boost),
            "hdr_tone_trc": str(v.hdr_tone_trc),
            "target_peak": str(v.target_peak),
            "exposure_boost": float(v.exposure_boost),
            "filmic_contrast": float(v.filmic_contrast),
            "vibrance": float(v.vibrance),
            "adaptive_dr": float(v.adaptive_dr),
            "lut_path": str(v.lut_path),
            "hdr_grade": bool(v.hdr_grade),
            **{f"hdr_grade_{k}": x for k, x in zip(HDR_GRADE_RANGES, hdr_grade_values(v))},
        }

    def _save_named_look(self) -> None:
        cur = self.config.video.color_profile_name or ""
        default_txt = "" if cur in BUILTIN_VIDEO_COLOR_PROFILES else cur
        name, ok = QInputDialog.getText(
            self,
            "Save Video Color Profile",
            "Profile name (saves Color Correction, Picture sliders, Sharpen, HDR Boost & 3D LUT):",
            text=default_txt,
        )
        if not ok or not name.strip():
            return
        clean = name.strip()
        self.config.video.saved_looks[clean] = self._capture_current_color_profile()
        self.config.video.color_profile_name = clean
        self.config.video.auto_look = False
        self.refresh_from_config()
        self.config_applied.emit()

    def _apply_selected_look(self) -> None:
        if choose_look(self.config.video, self.cmb_looks.currentData()):
            self.refresh_from_config()
            self.config_applied.emit()

    def _set_color_startup_default(self) -> None:
        data = self.cmb_looks.currentData()
        target_name = str(data[1]) if isinstance(data, tuple) else (self.config.video.color_profile_name or "")
        if target_name == OWN_LOOK:
            self._save_named_look()  # it needs a name before RVL can open with it
            if self.config.video.color_profile_name == OWN_LOOK:
                return
            target_name = self.config.video.color_profile_name
        if not target_name or target_name == "Default":
            self.config.video.default_color_profile = ""
        else:
            if target_name not in self.config.video.saved_looks and target_name not in BUILTIN_VIDEO_COLOR_PROFILES:
                self.config.video.saved_looks[target_name] = self._capture_current_color_profile()
            self.config.video.default_color_profile = target_name
        self.lbl_color_startup_default.setText(
            f"Startup default: {self.config.video.default_color_profile or '(None — Remember Last)'}"
        )
        self.config_applied.emit()

    def _delete_named_look(self) -> None:
        data = self.cmb_looks.currentData()
        if not isinstance(data, tuple) or data[0] != "custom":
            return
        name = str(data[1])
        if name in self.config.video.saved_looks:
            del self.config.video.saved_looks[name]
            if self.config.video.default_color_profile == name:
                self.config.video.default_color_profile = ""
            if self.config.video.color_profile_name == name:
                self.config.video.color_profile_name = "Default"
            self.refresh_from_config()
            self.config_applied.emit()

    def _export_color_profiles(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Video Color Profiles", "rvl_color_profiles.json", "JSON (*.json)")
        if path:
            Path(path).write_text(json.dumps({"color_profiles": self.config.video.saved_looks}, indent=2), encoding="utf-8")

    def _import_color_profiles(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Video Color Profiles", "", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                profs = data.get("color_profiles", data)
                if isinstance(profs, dict):
                    for k, v in profs.items():
                        if isinstance(v, dict):
                            self.config.video.saved_looks[str(k)] = dict(v)
                    self.refresh_from_config()
                    self.config_applied.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))

    def _update_audio_banner(self) -> None:
        """Say why the ordinary effects are silent while Bit-Perfect or Audiophile Mode is on."""
        a = self.config.audio
        is_bp = a.bit_perfect or self.config.video.profile == "bit_perfect"
        on_page = self.audio_subtabs.currentIndex() == self.audio_subtabs.count() - 1
        if is_bp:
            self.audio_bp_banner.setText(_BIT_PERFECT_BANNER)
            self.btn_disable_bp.setText("Disable Bit-Perfect Mode")
        else:
            what = "music and video" if a.audiophile_scope == "all" else "music"
            self.audio_bp_banner.setText(f"Audiophile Mode is on, so the effects on this page are paused for {what}.")
            self.btn_disable_bp.setText("Turn Off Audiophile Mode")
        self.audio_bp_banner_box.setVisible(is_bp or (a.audiophile_mode and not on_page))

    def _on_audio_banner_button(self) -> None:
        if self.config.audio.bit_perfect or self.config.video.profile == "bit_perfect":
            self._disable_bit_perfect_mode()
            return
        set_audiophile_mode(self.config, False)
        self.refresh_from_config()
        self.config_applied.emit()

    def _on_audiophile_changed(self) -> None:
        self._update_audio_banner()
        self._emit_audio_applied()

    def show_audiophile_page(self) -> None:
        self.audio_subtabs.setCurrentIndex(self.audio_subtabs.count() - 1)

    def _disable_bit_perfect_mode(self) -> None:
        self.config.audio.bit_perfect = False
        if not self.config.audio.hdmi_passthrough:
            self.config.audio.wasapi_exclusive = False
        if self.config.video.profile == "bit_perfect":
            apply_quality_profile_to_config(self.config, "high_quality")
        self.refresh_from_config()
        self.config_applied.emit()

    def _on_profile_changed(self) -> None:
        if self._loading:
            return
        pid = str(self.cmb_profile.currentData())
        apply_quality_profile_to_config(self.config, pid)
        self.refresh_from_config()
        self.config_applied.emit()

    def _apply_video_from_ui(self) -> None:
        if self._loading:
            return
        v = self.config.video
        v.hwdec = str(self.cmb_hwdec.currentData())
        v.display_tuning_mode = str(self.cmb_display_tuning.currentData() or "accurate")
        v.display_panel_override = str(self.cmb_display_panel.currentData() or "auto")
        v.viewing_room = str(self.cmb_viewing_room.currentData() or "normal")
        v.display_peak_nits_override = int(self.spn_display_peak.value())
        v.display_contrast_override = int(self.spn_display_contrast.value())
        v.cinema_motion_mode = str(self.cmb_cinema_motion.currentData() or "off")
        v.film_grain_safe_deband = self.chk_grain_safe_deband.isChecked()
        if hasattr(self.mpv_ctrl, "get_display_capabilities"):
            cur_dc = self.mpv_ctrl.get_display_capabilities()
            if cur_dc.pnp_id:
                v.per_monitor_display_overrides[cur_dc.pnp_id] = {
                    "panel_override": v.display_panel_override,
                    "peak_nits_override": v.display_peak_nits_override,
                    "contrast_override": v.display_contrast_override,
                    "viewing_room": v.viewing_room,
                }
            if hasattr(self.mpv_ctrl, "refresh_display_telemetry"):
                self.mpv_ctrl.refresh_display_telemetry()
                self.lbl_display_summary.setText(f"Active Display: {self.mpv_ctrl.get_display_capabilities().summary_line()}")
        v.hdr_mode = str(self.cmb_hdr_mode.currentData())
        v.tone_mapping = str(self.cmb_tonemap.currentData())
        v.hdr_compute_peak = str(self.cmb_peak.currentData())
        v.gamut_mapping_mode = str(self.cmb_gamut.currentData())
        v.target_peak = self.cmb_target_peak.currentText().strip() or "auto"
        v.hdr_reference_white = self.cmb_ref_white.currentText().strip() or "auto"
        v.hdr_tone_trc = str(self.cmb_hdr_trc.currentData() or "gamma2.2")
        v.color_range_mode = str(self.cmb_color_range.currentData() or "auto")
        v.dither_algo = str(self.cmb_dither.currentData() or "error-diffusion")
        v.hdr_contrast_recovery = self.sld_hdr_contrast.value() / 100.0
        v.hdr_shadow_lift = self.sld_hdr_shadow.value() / 100.0
        v.hdr_bright_boost = self.sld_hdr_bright.value() / 100.0
        v.icc_profile_auto = self.chk_icc_auto.isChecked()
        v.noise_reduction = str(self.cmb_nr.currentData())
        v.noise_reduction_mode = str(self.cmb_nr_mode.currentData())
        v.scale = str(self.cmb_scale.currentData())
        v.cscale = str(self.cmb_cscale.currentData())
        v.dscale = str(self.cmb_dscale.currentData())
        v.upscale_preset = str(self.cmb_shader_preset.currentData())
        v.exposure_boost = self.sld_exposure.value() / 100.0
        self.lbl_exposure.setText(f"{v.exposure_boost:+.2f} EV")
        v.filmic_contrast = self.sld_filmic.value() / 100.0
        self.lbl_filmic.setText(f"{v.filmic_contrast:.2f}")
        v.vibrance = self.sld_vibrance.value() / 100.0
        self.lbl_vibrance.setText(f"{v.vibrance:+.2f}")
        v.adaptive_dr = self.sld_adaptive_dr.value() / 100.0
        self.lbl_adaptive_dr.setText(f"{v.adaptive_dr:.2f}")
        if self.chk_hw_bright.isChecked():
            self.sld_hw_bright.setEnabled(True)
            v.hw_screen_brightness = int(self.sld_hw_bright.value())
            self.lbl_hw_bright.setText(f"{v.hw_screen_brightness}%")
        else:
            self.sld_hw_bright.setEnabled(False)
            v.hw_screen_brightness = -1
            self.lbl_hw_bright.setText("OS Default")
        v.color_temp = self.sld_temp.value() / 100.0
        v.color_tint = self.sld_tint.value() / 100.0
        v.gain_r = self.sld_gain_r.value() / 100.0
        v.gain_g = self.sld_gain_g.value() / 100.0
        v.gain_b = self.sld_gain_b.value() / 100.0
        v.shadows = self.sld_shadows.value() / 100.0
        v.highlights = self.sld_highlights.value() / 100.0
        v.deband = self.chk_deband.isChecked()
        v.interpolation = self.chk_interp.isChecked()
        v.auto_refresh_rate = self.chk_refresh.isChecked()
        v.unscaled = self.chk_unscaled.isChecked()
        v.sharpen = self.sld_sharpen.value() / 100.0
        v.brightness = float(self.sld_bright.value())
        v.contrast = float(self.sld_contrast.value())
        v.saturation = float(self.sld_sat.value())
        v.gamma = float(self.sld_gamma.value())
        v.hue = float(self.sld_hue.value())
        look = (v.color_profile_name, v.auto_look)
        settle_video_look(v)
        if look != (v.color_profile_name, v.auto_look):
            self._refresh_color_profile_combo()
        self._update_hdr_status_banner()
        self._update_igpu_fast_banner()
        self.config_applied.emit()

    def _reset_picture(self) -> None:
        self._loading = True
        for sld in (
            self.sld_hdr_contrast,
            self.sld_hdr_shadow,
            self.sld_hdr_bright,
            self.sld_exposure,
            self.sld_filmic,
            self.sld_vibrance,
            self.sld_adaptive_dr,
            self.sld_temp,
            self.sld_tint,
            self.sld_shadows,
            self.sld_highlights,
            self.sld_sharpen,
            self.sld_bright,
            self.sld_contrast,
            self.sld_sat,
            self.sld_gamma,
            self.sld_hue,
        ):
            sld.setValue(0)
        self.chk_hw_bright.setChecked(False)
        for sld in (self.sld_gain_r, self.sld_gain_g, self.sld_gain_b):
            sld.setValue(100)
        self._set_combo_data(self.cmb_nr, "off")
        self._set_combo_data(self.cmb_hdr_trc, "auto")
        self.cmb_target_peak.setCurrentText("auto")
        self.cmb_ref_white.setCurrentText("auto")
        self.chk_deband.setChecked(False)
        self.edit_lut.setText("")
        self.config.video.lut_path = ""
        apply_hdr_grade_preset(self.config.video, "Neutral")
        self.config.video.hdr_grade = False
        self.hdr_grade_panel.refresh()
        self.config.video.hdr_tone_trc = "auto"
        self.config.video.target_peak = "auto"
        self.config.video.hdr_reference_white = "auto"
        self.config.video.deband = False
        pick_video_look(self.config.video, REFERENCE)
        self._refresh_color_profile_combo()
        self._loading = False
        self._apply_video_from_ui()

    # ---------------- AUDIO HELPERS ----------------

    @staticmethod
    def _format_balance_text(bal: float) -> str:
        if abs(bal) < 0.02:
            return "Center"
        pct = int(round(abs(bal) * 100))
        return f"L {pct}%" if bal < 0 else f"R {pct}%"

    @staticmethod
    def _format_eq_freq_label(freq: int, count: int) -> str:
        if freq < 1000:
            return f"{freq} Hz"
        if count == 20 or freq % 1000 != 0:
            return f"{freq / 1000.0:.1f} kHz"
        return f"{freq // 1000} kHz"

    def _refresh_eq_band_visibility(self) -> None:
        a = self.config.audio
        count = 20 if int(a.eq_bands_count) == 20 else 10
        freqs = eq_frequencies_for_mode(count, a.eq_freq_mode)
        for i in range(20):
            vis = i < count
            self.eq_cols[i].setVisible(vis)
            if vis:
                f = freqs[i]
                lbl = self._format_eq_freq_label(f, count)
                g = a.eq_bands[i] if i < len(a.eq_bands) else 0.0
                self.eq_freq_labels[i].setText(lbl)
                self.eq_freq_labels[i].setToolTip(f"{f} Hz")
                self.eq_sliders[i].setValue(int(round(g * 10)))
                self.eq_val_labels[i].setText(f"{g:.1f} dB")

    def _refresh_eq_preset_combo(self) -> None:
        self.cmb_eq_preset.clear()
        seen: set[str] = set()
        for name in sorted(self.config.audio.custom_audio_profiles.keys(), key=lambda x: (0 if x == "RVK" else 1, x.lower())):
            self.cmb_eq_preset.addItem(f"[Profile] {name}", ("profile", name))
            seen.add(name)
        for name in BUILTIN_EQ_PRESETS_20:
            if name not in seen:
                self.cmb_eq_preset.addItem(name, ("builtin", name))
                seen.add(name)
        for name in sorted(self.config.audio.custom_eq_presets.keys(), key=str.lower):
            if name not in seen:
                self.cmb_eq_preset.addItem(f"* {name}", ("custom_eq", name))
                seen.add(name)
        for idx in range(self.cmb_eq_preset.count()):
            data = self.cmb_eq_preset.itemData(idx)
            if isinstance(data, tuple) and data[1] == self.config.audio.eq_preset_name:
                self.cmb_eq_preset.setCurrentIndex(idx)
                break

    def _on_eq_band_count_changed(self) -> None:
        if self._loading:
            return
        a = self.config.audio
        prev_count = 20 if int(a.eq_bands_count) == 20 else 10
        prev_freqs = eq_frequencies_for_mode(prev_count, a.eq_freq_mode)
        prev_gains = list(a.eq_bands[:len(prev_freqs)])

        key = str(self.cmb_eq_count.currentData() or "10_vlc")
        if key == "20_iso":
            new_count, new_mode = 20, "iso"
        elif key == "10_iso":
            new_count, new_mode = 10, "iso"
        else:
            new_count, new_mode = 10, "vlc"

        dst_freqs = eq_frequencies_for_mode(new_count, new_mode)
        interp = interpolate_eq_bands_log(prev_freqs, prev_gains, dst_freqs)
        a.eq_bands_count = new_count
        a.eq_freq_mode = new_mode
        a.eq_bands = (interp + [0.0] * 20)[:20]
        self._mark_user_tuned()
        self._loading = True
        self._refresh_eq_band_visibility()
        self._loading = False
        self.config_applied.emit()

    def _on_eq_preset_selected(self) -> None:
        data = self.cmb_eq_preset.currentData()
        if not isinstance(data, tuple):
            return
        kind, name = data
        is_audio = bool(getattr(self.mpv_ctrl, "_is_audio_only", False))
        if kind == "profile" and apply_audio_profile_to_config(self.config.audio, name, is_audio_only=is_audio):
            self._mark_user_tuned()
            self.refresh_from_config()
            self.config_applied.emit()
            return
        a = self.config.audio
        count = 20 if int(a.eq_bands_count) == 20 else 10
        dst_freqs = eq_frequencies_for_mode(count, a.eq_freq_mode)
        if kind == "custom_eq" and name in a.custom_eq_presets:
            raw_vals = list(a.custom_eq_presets[name])
            if count == 20 and len(raw_vals) >= 20 and any(abs(v) > 0.01 for v in raw_vals[10:]):
                vals = raw_vals[:20]
            elif count == 20:
                vals = interpolate_eq_bands_log(EQ_BAND_FREQUENCIES, raw_vals[:10], dst_freqs)
            else:
                vals = raw_vals[:count]
        elif count == 20:
            vals = list(BUILTIN_EQ_PRESETS_20.get(name, [0.0] * 20))
        elif a.eq_freq_mode == "vlc":
            if name in ("RVK", "RVK Cinema"):
                vals = list(BUILTIN_EQ_PRESETS_10["RVK"])
            else:
                base_20 = BUILTIN_EQ_PRESETS_20.get(name, [0.0] * 20)
                vals = interpolate_eq_bands_log(EQ_BAND_FREQUENCIES_20, base_20, dst_freqs)
        else:
            vals = list(BUILTIN_EQ_PRESETS_10.get(name, [0.0] * 10))
        a.eq_preset_name = name
        while len(vals) < 20:
            vals.append(0.0)
        a.eq_bands = vals[:20]
        eff_eng = a.eq_engine if a.eq_engine in ("fir", "iir") else ("fir" if is_audio else "iir")
        a.preamp_db = recommended_preamp_for_preset(name, eq_engine=eff_eng, eq_bands=a.eq_bands[:count])
        a.eq_enabled = (name != "Flat")
        if name == "Flat":
            a.eq_2pass = False
        self._mark_user_tuned()
        self._loading = True
        self.chk_eq.setChecked(a.eq_enabled)
        self.chk_2pass.setChecked(a.eq_2pass)
        self.sld_preamp.setValue(int(round(a.preamp_db * 10)))
        self.lbl_preamp_val.setText(f"{a.preamp_db:+.1f} dB")
        self._refresh_eq_band_visibility()
        self._loading = False
        self.config_applied.emit()

    def _import_autoeq_txt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import AutoEq / Equalizer APO (.txt)", "", "AutoEq Text (*.txt);;All Files (*.*)")
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            preamp_db, mapped_20 = parse_autoeq_txt(text)
            clean_name = Path(path).stem[:40] or "AutoEq"
            a = self.config.audio
            a.eq_enabled = True
            a.eq_2pass = False
            a.eq_bands_count = 20
            a.eq_freq_mode = "iso"
            a.eq_bands = list(mapped_20)
            a.preamp_db = float(preamp_db)
            a.eq_preset_name = clean_name
            a.custom_eq_presets[clean_name] = list(mapped_20)
            self._mark_user_tuned()
            self.refresh_from_config()
            self.config_applied.emit()
        except Exception as exc:
            QMessageBox.warning(self, "AutoEq Import Failed", str(exc))

    def _capture_current_audio_profile(self, name: str) -> dict[str, object]:
        a = self.config.audio
        return {
            "eq_enabled": bool(a.eq_enabled),
            "eq_2pass": bool(a.eq_2pass),
            "eq_freq_mode": str(a.eq_freq_mode),
            "eq_bands_count": int(a.eq_bands_count),
            "eq_engine": str(a.eq_engine),
            "preamp_db": float(a.preamp_db),
            "eq_bands": list(a.eq_bands),
            "eq_preset_name": name,
            "compressor_enabled": bool(a.compressor_enabled),
            "comp_rms_peak": float(a.comp_rms_peak),
            "comp_attack_ms": float(a.comp_attack_ms),
            "comp_release_ms": float(a.comp_release_ms),
            "comp_threshold_db": float(a.comp_threshold_db),
            "comp_ratio": float(a.comp_ratio),
            "comp_knee_db": float(a.comp_knee_db),
            "comp_makeup_db": float(a.comp_makeup_db),
            "stereo_widener_enabled": bool(a.stereo_widener_enabled),
            "widener_mode": str(a.widener_mode),
            "widener_delay_ms": float(a.widener_delay_ms),
            "widener_feedback": float(a.widener_feedback),
            "widener_crossfeed": float(a.widener_crossfeed),
            "widener_dry_mix": float(a.widener_dry_mix),
        }

    def _save_custom_eq_preset(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "Save Audio Effects Profile",
            "Profile name (saves Equalizer + Preamp + Compressor + Stereo Widener):",
            text=self.config.audio.eq_preset_name or "RVK",
        )
        if not ok or not name.strip():
            return
        clean = name.strip()
        self.config.audio.custom_audio_profiles[clean] = self._capture_current_audio_profile(clean)
        self.config.audio.custom_eq_presets[clean] = list(self.config.audio.eq_bands)
        self.config.audio.eq_preset_name = clean
        self._refresh_eq_preset_combo()
        self.config_applied.emit()

    def _set_startup_default_profile(self) -> None:
        data = self.cmb_eq_preset.currentData()
        target_name = str(data[1]) if isinstance(data, tuple) else self.config.audio.eq_preset_name
        if not target_name:
            target_name = "RVK"
        if target_name not in self.config.audio.custom_audio_profiles:
            self.config.audio.custom_audio_profiles[target_name] = self._capture_current_audio_profile(target_name)
        self.config.audio.default_audio_profile = target_name
        self.config.audio.user_tuned = False
        self.lbl_startup_default.setText(f"Startup default: {target_name}")
        self.config_applied.emit()

    def _delete_custom_eq_preset(self) -> None:
        data = self.cmb_eq_preset.currentData()
        if not isinstance(data, tuple):
            return
        kind, name = data
        if kind == "profile" and name != "RVK" and name in self.config.audio.custom_audio_profiles:
            del self.config.audio.custom_audio_profiles[name]
        if name in self.config.audio.custom_eq_presets and name != "RVK":
            del self.config.audio.custom_eq_presets[name]
        if self.config.audio.default_audio_profile == name and name != "RVK":
            self.config.audio.default_audio_profile = "RVK"
        self._refresh_eq_preset_combo()

    def _export_eq_presets(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export EQ Presets", "rvl_eq_presets.json", "JSON (*.json)")
        if path:
            payload = {
                "profiles": self.config.audio.custom_audio_profiles,
                "eq_presets": self.config.audio.custom_eq_presets,
            }
            Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _import_eq_presets(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import EQ Presets", "", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if "profiles" in data and isinstance(data["profiles"], dict):
                    for k, v in data["profiles"].items():
                        if isinstance(v, dict):
                            self.config.audio.custom_audio_profiles[str(k)] = v
                eq_src = data.get("eq_presets") if "eq_presets" in data else data
                if isinstance(eq_src, dict):
                    for k, vals in eq_src.items():
                        if isinstance(vals, list):
                            padded = [float(x) for x in vals[:20]] + [0.0] * max(0, 20 - len(vals))
                            self.config.audio.custom_eq_presets[str(k)] = padded
                self._refresh_eq_preset_combo()
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))

    def _on_output_profile_selected(self) -> None:
        if self._loading:
            return
        key = str(self.cmb_out_profile.currentData() or "headphones")
        apply_output_profile_to_audio(self.config.audio, key)
        self.refresh_from_config()
        self.config_applied.emit()

    def _on_force_headphones_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self.config.audio.force_headphones_override = bool(checked)
        if checked:
            apply_output_profile_to_audio(self.config.audio, "headphones")
        self.refresh_from_config()
        self.config_applied.emit()

    def _auto_sync_bluetooth_delay(self) -> None:
        delay, _ep = self.mpv_ctrl.sync_bluetooth_av_delay(enable=self.btn_bt_sync.isChecked())
        self._loading = True
        self.spn_audio_delay.setValue(delay)
        self.btn_bt_sync.setChecked(abs(delay + 0.22) < 0.02)
        self._loading = False
        self.config_applied.emit()

    @staticmethod
    def _format_rms_peak_text(val: float) -> str:
        # The compressor detects either RMS or peak level; the switch-over is at 0.50
        return f"{val:.2f} {'RMS' if val >= 0.5 else 'Peak'}"

    def _sync_button_states(self) -> None:
        """Grey out buttons that have nothing to act on, so no button ever does nothing."""
        v, a = self.config.video, self.config.audio
        self.btn_tlut_clr.setEnabled(bool(v.target_lut_path))
        self.btn_lut_clr.setEnabled(bool(v.lut_path))
        self.btn_sofa_clr.setEnabled(bool(a.hrtf_sofa_path))
        row, count = self.active_shaders_list.currentRow(), self.active_shaders_list.count()
        self.btn_sh_add.setEnabled(self.avail_shaders_list.currentItem() is not None)
        self.btn_sh_rem.setEnabled(row >= 0)
        self.btn_sh_up.setEnabled(row > 0)
        self.btn_sh_dn.setEnabled(0 <= row < count - 1)
        look = self.cmb_looks.currentData()
        own_look = isinstance(look, tuple) and look[0] == "custom"
        self.btn_del_look.setEnabled(own_look)
        self.btn_del_look.setToolTip("" if own_look else "Pick one of your own saved looks to delete it")
        eq = self.cmb_eq_preset.currentData()
        name = str(eq[1]) if isinstance(eq, tuple) else ""
        own_eq = name != "RVK" and (name in a.custom_audio_profiles or name in a.custom_eq_presets)
        self.btn_del_eq.setEnabled(own_eq)
        self.btn_del_eq.setToolTip("" if own_eq else "Pick one of your own saved profiles to delete it")

    def _update_widener_note(self) -> None:
        """Say why the widener is silent instead of leaving its sliders moving nothing."""
        a = self.config.audio
        why = ""
        if a.stereo_mode in ("mono", "left", "right"):
            why = "Paused: the Stereo Mode below plays one channel, so there is no width to change."
        elif a.audio_channels in ("5.1", "7.1") and not a.downmix_to_stereo:
            why = "Paused: sound is going to surround speakers. The widener works on stereo."
        elif a.audio_output_mode == "hrtf_51" and int(getattr(self.mpv_ctrl, "_input_audio_channels", 0) or 0) >= 3:
            why = "Paused for this file: headphone surround already places every channel around you, and widening would blur it."
        self.lbl_widener_paused.setText(why)
        self.lbl_widener_paused.setVisible(bool(why))

    def _sync_widener_slider_state(self) -> None:
        """BS2B only uses 'Crossfeed'; grey out the sliders that belong to Mid/Side mode."""
        ms = str(self.cmb_widener_mode.currentData() or "ms") == "ms"
        for sld in (self.sld_w_delay, self.sld_w_fb, self.sld_w_dry):
            sld.setEnabled(ms)
            sld.setToolTip("" if ms else "Used by Symmetric Mid/Side Stage. BS2B uses the Crossfeed slider.")

    def _mark_user_tuned(self) -> None:
        """Hand-made audio changes win: stop Smart Auto EQ / startup profile from overwriting them."""
        a = self.config.audio
        a.user_tuned = True
        if a.content_auto_mode:
            a.content_auto_mode = False
            was = self._loading
            self._loading = True
            self.chk_content_auto.setChecked(False)
            self._loading = was

    def _emit_audio_applied(self) -> None:
        """Apply audio now, or coalesce a slider drag so each filter rebuild can finish first."""
        now = time.monotonic()
        wait = self._audio_apply_ready_at - now
        if wait > 0:
            if not self._audio_apply_timer.isActive():
                self._audio_apply_timer.start(max(1, int(wait * 1000)))
            return
        self._flush_audio_apply()

    def _flush_audio_apply(self) -> None:
        self._audio_apply_timer.stop()
        t0 = time.monotonic()
        self.config_applied.emit()
        self._update_audio_live_status()
        t1 = time.monotonic()
        self._audio_apply_ready_at = t1 + max(0.12, 2.0 * (t1 - t0))

    def _apply_audio_from_ui(self) -> None:
        if self._loading:
            return
        a = self.config.audio
        auto_was = bool(a.content_auto_mode)
        before = self._capture_current_audio_profile("")
        a.auto_switch_output_profile = self.chk_auto_out_profile.isChecked()
        a.audio_output_mode = str(self.cmb_out_mode.currentData() or "hrtf_51")
        a.cinema_dynamic_mode = str(self.cmb_cinema_dyn.currentData() or "theatrical")
        a.virtual_bass_mode = str(self.cmb_vbass.currentData() or "off")
        a.dialogue_boost_db = self.sld_dlg_boost.value() / 10.0
        self.lbl_dlg_boost.setText(f"+{a.dialogue_boost_db:.1f} dB" if a.dialogue_boost_db >= 0.1 else "0.0 dB")
        a.cinema_room_ext = self.sld_room_ext.value() / 100.0
        self.lbl_room_ext.setText(f"{int(round(a.cinema_room_ext * 100))}%")
        a.lfe_mix = self.sld_lfe_mix.value() / 100.0
        self.lbl_lfe_mix.setText(f"{a.lfe_mix:.2f}")
        hpf_d = self.cmb_hpf.currentData()
        a.subsonic_hpf_hz = float(hpf_d) if hpf_d is not None else 28.0
        a.hrtf_gain_db = self.sld_hrtf_gain.value() / 10.0
        self.lbl_hrtf_gain.setText(f"{a.hrtf_gain_db:.1f} dB")
        a.drc_dialogue_clarity = self.chk_drc_voice.isChecked()
        a.limiter_ceiling_db = self.sld_limiter_ceil.value() / 10.0
        self.lbl_limiter_ceil.setText(f"{a.limiter_ceiling_db:.1f} dBTP")
        a.resample_quality = str(self.cmb_resampler.currentData() or "soxr")
        save_current_to_output_profile(a)
        a.bass_db = self.sld_bass.value() / 10.0
        self.lbl_bass.setText(f"{a.bass_db:+.1f} dB")
        a.treble_db = self.sld_treble.value() / 10.0
        self.lbl_treble.setText(f"{a.treble_db:+.1f} dB")
        a.balance = self.sld_balance.value() / 100.0
        self.lbl_balance.setText(self._format_balance_text(a.balance))
        a.stereo_mode = str(self.cmb_stereo_mode.currentData() or "auto")
        a.audio_channels = str(self.cmb_speaker.currentData())
        a.downmix_to_stereo = self.chk_downmix.isChecked()
        a.visualization = str(self.cmb_vis.currentData())

        a.eq_enabled = self.chk_eq.isChecked()
        a.eq_2pass = self.chk_2pass.isChecked()
        a.auto_headroom_guard = self.chk_headroom_guard.isChecked()
        a.content_auto_mode = self.chk_content_auto.isChecked()
        a.eq_engine = str(self.cmb_eq_engine.currentData() or "auto")
        a.preamp_db = self.sld_preamp.value() / 10.0
        self.lbl_preamp_val.setText(f"{a.preamp_db:+.1f} dB")
        count = 20 if int(a.eq_bands_count) == 20 else 10
        bands = list(a.eq_bands)
        for i in range(count):
            g = self.eq_sliders[i].value() / 10.0
            self.eq_val_labels[i].setText(f"{g:.1f} dB")
            bands[i] = g
        a.eq_bands = bands

        a.compressor_enabled = self.chk_comp.isChecked()
        a.comp_rms_peak = self.sld_comp_rms.value() / 100.0
        self.lbl_comp_rms.setText(self._format_rms_peak_text(a.comp_rms_peak))
        a.comp_attack_ms = self.sld_comp_attack.value() / 10.0
        self.lbl_comp_attack.setText(f"{a.comp_attack_ms:.1f} ms")
        a.comp_release_ms = self.sld_comp_release.value() / 10.0
        self.lbl_comp_release.setText(f"{a.comp_release_ms:.1f} ms")
        a.comp_threshold_db = self.sld_comp_thresh.value() / 10.0
        self.lbl_comp_thresh.setText(f"{a.comp_threshold_db:.1f} dB")
        a.comp_ratio = self.sld_comp_ratio.value() / 10.0
        self.lbl_comp_ratio.setText(f"{a.comp_ratio:.1f} :1")
        a.comp_knee_db = self.sld_comp_knee.value() / 10.0
        self.lbl_comp_knee.setText(f"{a.comp_knee_db:.1f} dB")
        a.comp_makeup_db = self.sld_comp_makeup.value() / 10.0
        self.lbl_comp_makeup.setText(f"{a.comp_makeup_db:.1f} dB")

        a.stereo_widener_enabled = self.chk_widener.isChecked()
        a.widener_mode = str(self.cmb_widener_mode.currentData() or "ms")
        self._sync_widener_slider_state()
        a.widener_delay_ms = self.sld_w_delay.value() / 10.0
        self.lbl_w_delay.setText(f"{int(round(a.widener_delay_ms * 10.0))} %")
        a.widener_feedback = self.sld_w_fb.value() / 100.0
        self.lbl_w_fb.setText(f"{int(round(a.widener_feedback * 100.0))} %")
        a.widener_crossfeed = self.sld_w_cf.value() / 100.0
        self.lbl_w_cf.setText(f"{int(round(a.widener_crossfeed * 100.0))} %")
        a.widener_dry_mix = self.sld_w_dry.value() / 100.0
        self.lbl_w_dry.setText(f"{int(round(a.widener_dry_mix * 100.0))} %")

        a.normalizer_enabled = self.chk_norm.isChecked()
        a.fletcher_munson_contour = self.chk_fletcher_munson.isChecked()
        a.replaygain = str(self.cmb_rg.currentData())
        a.replaygain_preamp = float(self.spn_rg_preamp.value())
        if a.content_auto_mode and not auto_was:
            a.user_tuned = False  # user handed control back to Smart Auto EQ
        elif self._capture_current_audio_profile("") != before:
            self._mark_user_tuned()
        self._emit_audio_applied()

    def _update_audio_live_status(self, *, saved: bool = False) -> None:
        if not hasattr(self, "lbl_audio_live_status"):
            return
        a = self.config.audio
        if a.bit_perfect or self.config.video.profile == "bit_perfect":
            self.lbl_audio_live_status.setText("Bypassed: Bit-Perfect Mode is ON")
            return
        if hasattr(self.mpv_ctrl, "is_audiophile_active") and self.mpv_ctrl.is_audiophile_active() is True:
            self.lbl_audio_live_status.setText(f"Audiophile Mode: {self.mpv_ctrl.get_sound_path().label}")
            return
        if a.hdmi_passthrough:
            self.lbl_audio_live_status.setText("Bypassed: HDMI Passthrough is ON")
            return
        parts: list[str] = []
        if a.eq_enabled:
            parts.append(f"EQ({a.eq_bands_count}B{' 2-Pass' if a.eq_2pass else ''})")
        if a.compressor_enabled:
            parts.append("Comp")
        if a.stereo_widener_enabled:
            parts.append("BS2B" if str(getattr(a, "widener_mode", "ms")) == "bs2b" else "M/S Wide")
        if a.drc_dialogue_clarity:
            parts.append("DRC")
        if a.normalizer_enabled:
            parts.append("Norm")
        if hasattr(self, "comp_drc_row"):
            self.comp_drc_row.setVisible(bool(a.drc_dialogue_clarity))
        af_n = self.mpv_ctrl.get_active_af_count() if hasattr(self.mpv_ctrl, "get_active_af_count") else 0
        summary = " + ".join(parts) if parts else "No effects active"
        prefix = "Saved & applied" if saved else "Live"
        auto_note = "  •  Smart Auto EQ ON" if getattr(a, "content_auto_mode", False) else ""
        col = "color: #4ADE80; " if saved else ""
        self.lbl_audio_live_status.setStyleSheet(f"font-size: 11px; {col}background: transparent;")
        self.lbl_audio_live_status.setText(f"{prefix} ({af_n} filters): {summary}{auto_note}")

    def _save_and_apply_audio_effects(self) -> None:
        self._apply_audio_from_ui()
        a = self.config.audio
        save_current_to_output_profile(a)
        cur_name = (a.eq_preset_name or "").strip()
        if cur_name:
            a.custom_audio_profiles[cur_name] = self._capture_current_audio_profile(cur_name)
        if hasattr(self.mpv_ctrl, "apply_config"):
            self.mpv_ctrl.apply_config(self.config, force=True)
        self.config_applied.emit()
        self._update_audio_live_status(saved=True)

    def _reset_audio_effects(self) -> None:
        self._loading = True
        a = self.config.audio
        a.preamp_db = 0.0
        a.eq_enabled = False
        a.eq_2pass = False
        a.eq_preset_name = "Flat"
        a.eq_bands = [0.0] * 20
        a.bass_db = 0.0
        a.treble_db = 0.0
        a.balance = 0.0
        a.compressor_enabled = False
        a.stereo_widener_enabled = False
        a.widener_delay_ms = 10.0
        a.widener_feedback = 0.12
        a.widener_crossfeed = 0.25
        a.widener_dry_mix = 1.0
        a.drc_dialogue_clarity = False
        a.cinema_dynamic_mode = "theatrical"
        a.dialogue_boost_db = 0.0
        a.virtual_bass_mode = "off"
        a.cinema_room_ext = 0.0
        a.hrtf_sofa_path = ""
        a.normalizer_enabled = False
        a.fletcher_munson_contour = False
        self._mark_user_tuned()
        self._loading = False
        self.refresh_from_config()
        if hasattr(self.mpv_ctrl, "apply_config"):
            self.mpv_ctrl.apply_config(self.config, force=True)
        self.config_applied.emit()
        self._update_audio_live_status(saved=True)

    # ---------------- SYNC & SUBTITLE DESIGNER ----------------

    def _apply_sync_from_ui(self) -> None:
        if self._loading:
            return
        self.config.audio.audio_delay = float(self.spn_audio_delay.value())
        self.config.subtitles.delay = float(self.spn_sub_delay.value())
        self.config.subtitles.secondary_delay = float(self.spn_sub2_delay.value())
        self.config_applied.emit()

    def _pick_argb_color(self, edit: QLineEdit) -> None:
        col = QColorDialog.getColor(parent=self, options=QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if col.isValid():
            edit.setText(col.name(QColor.NameFormat.HexArgb).upper())

    def _on_box_alpha_changed(self, alpha: int) -> None:
        if self._loading:
            return
        raw = self.edit_sub_box.text().strip().lstrip("#")
        rgb = raw[-6:] if len(raw) >= 6 else "000000"
        self.edit_sub_box.setText(f"#{alpha:02X}{rgb}")

    def _apply_sub_style_from_ui(self) -> None:
        if self._loading:
            return
        s = self.config.subtitles
        s.font = self.cmb_sub_font.currentFont().family()
        s.font_size = float(self.spn_sub_size.value())
        s.pos_y = float(self.spn_sub_pos.value())
        s.margin_x = int(self.spn_sub_mx.value())
        s.margin_y = int(self.spn_sub_my.value())
        s.border_size = float(self.spn_sub_border.value())
        s.shadow_offset = float(self.spn_sub_shadow.value())
        s.color = self.edit_sub_col.text().strip() or "#FFFFF59D"
        s.border_color = self.edit_sub_bcol.text().strip() or "#FF000000"
        s.back_color = self.edit_sub_box.text().strip() or "#00000000"
        s.hdr_peak_nits = int(self.spn_sub_hdr_peak.value())
        s.place_in_black_bars = self.chk_sub_black_bars.isChecked()
        s.dual_enabled = self.chk_dual.isChecked()
        s.secondary_pos_y = float(self.sld_dual_pos.value())
        s.secondary_scale = float(self.spn_dual_scale.value())
        self._update_sub_preview()
        self.config_applied.emit()

    def _update_sub_preview(self) -> None:
        s = self.config.subtitles
        fg = QColor(s.color)
        bg = QColor(s.back_color)
        fg_css = fg.name(QColor.NameFormat.HexRgb) if fg.isValid() else "#FFF59D"
        bg_css = (
            f"rgba({bg.red()}, {bg.green()}, {bg.blue()}, {bg.alpha()})"
            if bg.isValid() and bg.alpha() > 0
            else "#0B1120"
        )
        px_size = max(11, min(28, int(round(s.font_size * 0.45))))
        self.sub_preview_lbl.setStyleSheet(
            f"background-color: {bg_css}; color: {fg_css}; "
            f"font-family: '{s.font}'; font-size: {px_size}px; "
            f"border: 1px solid #334155; border-radius: 6px; padding: 8px;"
        )

    def _reset_subtitle_style(self) -> None:
        d = SubtitleConfig()
        s = self.config.subtitles
        s.font = d.font
        s.font_size = d.font_size
        s.color = d.color
        s.border_color = d.border_color
        s.border_size = d.border_size
        s.back_color = d.back_color
        s.shadow_offset = d.shadow_offset
        s.shadow_color = d.shadow_color
        s.pos_y = d.pos_y
        s.margin_x = d.margin_x
        s.margin_y = d.margin_y
        self.refresh_from_config()
        self.config_applied.emit()
