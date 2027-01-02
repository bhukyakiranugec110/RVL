"""Part B: iOS Liquid Glass centered Effects & Filters sheet (radius 34, max-width 1180)."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QLinearGradient, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.config.profiles import QUALITY_PROFILES
from rvl.config.settings import AppConfig, apply_hdr_grade_preset, pick_video_look, settle_video_look
from rvl.config.video_looks import REFERENCE
from rvl.engine.mpv_controller import MpvController
from rvl.engine.option_mapper import TONE_MAPPING_LABELS, VALID_GAMUT_MODES, VALID_SCALERS, VALID_TONE_MAPPINGS, apply_quality_profile_to_config
from rvl.engine.display_profiler import PANEL_CLASS_LABELS
from rvl.engine.win32_display import query_windows_hdr_info
from rvl.engine.win32_shell import apply_rounded_window_region
from rvl.ui.dialogs.effects_dialog import EffectsDialog
from rvl.ui.gpu_picture_panels import DriverUpscalePanel, HdrGradePanel, sync_hdr_only_controls
from rvl.ui.frost import mark_frosted
from rvl.ui.icons import line_icon
from rvl.ui.look_picker import choose_look, fill_look_combo
from rvl.ui.reveal_effect import OwnedGlassCard, apply_owned_overlay_chrome
from rvl.ui.tokens import (
    RVL_BLUE,
    VideoStyleTokens,
    accent_ink,
    color_palette,
    hint_text,
    main_button_color,
    resolve_video_style_tokens,
    small_text,
    surface,
    switch_colors,
    ui_font,
)
from rvl.ui.window_fit import fit_to_screen, make_tabs_scrollable


class _IosToggleSwitch(QPushButton):
    """Crisp animated iOS pill toggle switch replacing QCheckBox for ICC Profile Auto."""

    def __init__(self, label: str = "", parent: QWidget | None = None) -> None:
        super().__init__(label, parent)
        self.setCheckable(True)
        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._knob_pos = 0.0
        self._motion_enabled = True
        self._knob_anim = QPropertyAnimation(self, b"knobPos", self)
        self.toggled.connect(self._on_toggled_anim)

    def _get_knob_pos(self) -> float:
        return self._knob_pos

    def _set_knob_pos(self, val: float) -> None:
        v = max(0.0, min(1.0, float(val)))
        if abs(v - self._knob_pos) > 0.004:
            self._knob_pos = v
            self.update()

    knobPos = Property(float, _get_knob_pos, _set_knob_pos)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)

    def _on_toggled_anim(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        if not self._motion_enabled or not self.isVisible():
            self._knob_anim.stop()
            self._knob_pos = target
            self.update()
            return
        self._knob_anim.stop()
        self._knob_anim.setDuration(170)
        self._knob_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._knob_anim.setStartValue(self._knob_pos)
        self._knob_anim.setEndValue(target)
        self._knob_anim.start()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        t = self._knob_pos
        sw = QRectF(float(self.width()) - 46.0, (float(self.height()) - 24.0) * 0.5, 44.0, 24.0)
        # Smooth blend from translucent white (off) to the switch colour (on)
        on, knob = (QColor(c) for c in switch_colors())
        r, g, b = (int(round(255 + (v - 255) * t)) for v in on.getRgb()[:3])
        a = int(round(48 + (255 - 48) * t))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(r, g, b, a))
        p.drawRoundedRect(sw, 12.0, 12.0)
        tx = (sw.left() + 3.0) + (sw.width() - 24.0) * t
        p.setBrush(QColor(*(int(round(255 + (v - 255) * t)) for v in knob.getRgb()[:3])))
        p.drawEllipse(QRectF(tx, sw.top() + 3.0, 18.0, 18.0))
        p.setFont(ui_font(12, QFont.Weight.Medium))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(0.0, 0.0, sw.left() - 10.0, float(self.height())), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())
        p.end()


class _SegmentedPillRow(QWidget):
    """Glass segmented control for Quality Profile or HDR Mode."""

    changed = Signal(str)

    def __init__(self, items: tuple[tuple[str, str], ...], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items = items
        self._value = items[0][0] if items else ""
        self._btns: dict[str, QPushButton] = {}
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,34); border-radius: 12px; }")
        for key, lbl in items:
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(ui_font(11, QFont.Weight.DemiBold))
            b.setStyleSheet(
                "QPushButton { background: transparent; border: none; border-radius: 9px; color: rgba(255,255,255,195); padding: 0 10px; }"
                "QPushButton:checked { background: #FFFFFF; color: #111827; font-weight: 700; }"
                "QPushButton:hover:!checked { background: rgba(255,255,255,22); color: #FFFFFF; }"
            )
            b.clicked.connect(lambda _c=False, k=key: self._select(k, emit=True))
            lay.addWidget(b, 1)
            self._btns[key] = b
        self._select(self._value, emit=False)

    def set_value(self, key: str) -> None:
        if key in self._btns:
            self._select(key, emit=False)

    def value(self) -> str:
        return self._value

    def _select(self, key: str, *, emit: bool) -> None:
        self._value = key
        for k, b in self._btns.items():
            b.blockSignals(True)
            b.setChecked(k == key)
            b.blockSignals(False)
        if emit:
            self.changed.emit(key)


def _glass_card(parent: QWidget) -> QWidget:
    c = QWidget(parent)
    c.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    c.setStyleSheet(
        "QWidget#IosSectionCard { background: rgba(255,255,255,8); border: 1px solid rgba(255,255,255,26); border-radius: 22px; }"
    )
    c.setObjectName("IosSectionCard")
    return c


class IosEffectsSheet(QDialog):
    """Centered Liquid Glass Effects & Filters sheet (radius 34, max-width 1180) reusing EffectsDialog logic."""

    config_applied = Signal()
    compact_requested = Signal()

    def __init__(
        self,
        config: AppConfig,
        mpv_ctrl: MpvController,
        parent: QWidget | None = None,
        *,
        tokens: VideoStyleTokens | None = None,
        initial_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.mpv_ctrl = mpv_ctrl
        self._tokens = tokens or resolve_video_style_tokens("ios")
        self._loading = False
        self._drag_offset: QPoint | None = None
        self._saved_hdr_snapshot: dict[str, float] | None = None
        self._centered_once = False
        self._disposing = False
        self._nr_height = 0
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._nr_anim = QPropertyAnimation(self, b"nrHeight", self)

        self.setWindowTitle("Effects & Filters")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        mark_frosted(self)
        self.resize(1230, 620)  # wide enough for all 20 EQ bands; fit_to_screen() shrinks it on small screens
        self.setMaximumHeight(680)

        # Reuse real live Audio EQ, Track Sync, Subtitle Style widgets from EffectsDialog (no duplicated DSP code!)
        self._backing_dlg = EffectsDialog(config, mpv_ctrl, None, scroll_pages=False)
        self._backing_dlg.config_applied.connect(self.config_applied.emit)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.shell = OwnedGlassCard(material="dialog", parent=self)
        self.shell.set_video_tokens(self._tokens)
        shell_lay = QVBoxLayout(self.shell)
        shell_lay.setContentsMargins(16, 12, 16, 12)
        shell_lay.setSpacing(8)

        # Header
        hdr = QHBoxLayout()
        title = QLabel("Effects & Filters")
        title.setFont(ui_font(18, QFont.Weight.ExtraBold, tight_tracking=True))
        title.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")
        btn_x = QPushButton()
        btn_x.setIcon(line_icon("close", 15, "#FFFFFF"))
        btn_x.setFixedSize(30, 30)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setStyleSheet("QPushButton { background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,30); border-radius: 15px; } QPushButton:hover { background: rgba(255,255,255,34); }")
        btn_x.clicked.connect(self.hide)
        btn_compact = QPushButton("Compact")
        btn_compact.setToolTip("Minimise to Quick Effects (video & audio quick controls)")
        btn_compact.setFixedHeight(30)
        btn_compact.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_compact.setStyleSheet("QPushButton { color: #FFFFFF; background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,30); border-radius: 15px; padding: 0 14px; } QPushButton:hover { background: rgba(255,255,255,34); }")
        btn_compact.clicked.connect(self.compact_requested.emit)
        self.btn_compact = btn_compact
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(btn_compact)
        hdr.addWidget(btn_x)
        shell_lay.addLayout(hdr)

        body = QHBoxLayout()
        body.setSpacing(16)

        # Left rail: icon + name, or icons only when the window is narrow (see _fit_rail)
        rail = QVBoxLayout()
        rail.setSpacing(6)
        self._rail_btns: list[QPushButton] = []
        self._rail_slim = False
        tab_specs = (
            ("Video colour", "sun"),
            ("Audio EQ", "sliders"),
            ("Track sync", "clock"),
            ("Subtitle style", "subtitles"),
        )
        for idx, (lbl, ico) in enumerate(tab_specs):
            b = QPushButton(f"  {lbl}")
            b.setToolTip(lbl)
            b.setAccessibleName(lbl)
            b.setIcon(line_icon(ico, 15, "#FFFFFF"))
            b.setCheckable(True)
            b.setFixedHeight(38)
            b.setFixedWidth(200)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(ui_font(12, QFont.Weight.DemiBold))
            b.setStyleSheet(
                "QPushButton { text-align: left; padding-left: 12px; color: rgba(255,255,255,200); "
                "background: transparent; border: none; border-radius: 12px; }"
                "QPushButton:checked { background: rgba(255,255,255,34); color: #FFFFFF; font-weight: 700; }"
                "QPushButton:hover:!checked { background: rgba(255,255,255,18); }"
            )
            b.clicked.connect(lambda _c=False, i=idx: self._select_tab(i))
            rail.addWidget(b)
            self._rail_btns.append(b)
        rail.addStretch(1)
        body.addLayout(rail)

        # Content stack (wrap embedded legacy tabs in QScrollArea so minimumHeight stays compact for 720p/768p laptops!)
        self.stack = QStackedWidget(self.shell)
        self.stack.setMinimumHeight(400)
        self.stack.addWidget(self._build_ios_video_page())
        for _t_idx in (1, 2, 3):
            w = self._backing_dlg.tabs.widget(1)  # Qt removes widget from tabs when reparenting!
            if w is not None:
                sc = QScrollArea()
                sc.setWidgetResizable(True)
                sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
                sc.setWidget(w)
                self.stack.addWidget(sc)
        self._compact_ios_audio_tabs()
        make_tabs_scrollable(self._backing_dlg.audio_subtabs)  # the wide EQ must not stretch the other audio pages
        body.addWidget(self.stack, 1)
        shell_lay.addLayout(body, 1)

        # Footer: Reset to defaults | Hold to compare | Done (blue gradient)
        ftr = QHBoxLayout()
        ftr.setSpacing(10)
        self.btn_reset = QPushButton("Reset to defaults")
        self.btn_reset.setFixedHeight(36)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,12); border: 1px solid rgba(255,255,255,30); border-radius: 18px; color: #FFFFFF; padding: 0 16px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(255,255,255,28); }"
        )
        self.btn_reset.clicked.connect(self._reset_defaults)

        self.btn_compare = QPushButton("Hold to compare")
        self.btn_compare.setFixedHeight(36)
        self.btn_compare.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_compare.setStyleSheet(self.btn_reset.styleSheet())
        self.btn_compare.pressed.connect(self._begin_compare)
        self.btn_compare.released.connect(self._end_compare)

        self.btn_done = QPushButton("Done")
        self.btn_done.setFixedHeight(36)
        self.btn_done.setMinimumWidth(98)
        self.btn_done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_done.clicked.connect(self.hide)

        ftr.addWidget(self.btn_reset)
        ftr.addWidget(self.btn_compare)
        ftr.addStretch(1)
        ftr.addWidget(self.btn_done)
        shell_lay.addLayout(ftr)

        outer.addWidget(self.shell)
        self._apply_control_styles()
        self.refresh_from_config()
        self._select_tab(initial_tab)

    def _compact_ios_audio_tabs(self) -> None:
        """Keep compact 130px vertical sliders and tight 20-band spacing in iOS mode ONLY (leaves Windows EffectsDialog untouched)."""
        dlg = self._backing_dlg
        if dlg is None:
            return
        for sld in [
            dlg.sld_preamp,
            *dlg.eq_sliders,
            dlg.sld_comp_rms,
            dlg.sld_comp_attack,
            dlg.sld_comp_release,
            dlg.sld_comp_thresh,
            dlg.sld_comp_ratio,
            dlg.sld_comp_knee,
            dlg.sld_comp_makeup,
            dlg.sld_w_delay,
            dlg.sld_w_fb,
            dlg.sld_w_cf,
            dlg.sld_w_dry,
        ]:
            sld.setFixedHeight(130)
        # Tighten 20-band columns so all 20 bands (through 20.0 kHz) fit inside the iOS sheet without right-edge clipping.
        if hasattr(dlg, "eq_bands_host"):
            dlg.eq_bands_host.setSpacing(1)
        for col_w in getattr(dlg, "eq_cols", []):
            lay = col_w.layout()
            if lay is not None:
                lay.setContentsMargins(0, 0, 0, 0)
        for lbl in getattr(dlg, "eq_freq_labels", []):
            lbl.setStyleSheet("font-size: 8px;")
        for lbl in getattr(dlg, "eq_val_labels", []):
            lbl.setStyleSheet("font-size: 8.5px;")
        if hasattr(dlg, "audio_subtabs"):
            for i in range(min(3, dlg.audio_subtabs.count())):
                page = dlg.audio_subtabs.widget(i)
                if page is not None and isinstance(page.layout(), QVBoxLayout):
                    page.layout().addStretch(1)

    def _build_ios_video_page(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(8)

        # 1. Amber HDR Banner
        banner = QWidget()
        banner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        banner.setStyleSheet("QWidget { background: rgba(120, 53, 15, 108); border: 1px solid rgba(251, 191, 36, 98); border-radius: 16px; }")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(14, 10, 12, 10)
        self.lbl_hdr_banner = QLabel("Windows HDR status unavailable")
        self.lbl_hdr_banner.setWordWrap(True)
        self.lbl_hdr_banner.setStyleSheet("color: #FEF3C7; font-size: 12px; font-weight: 500; background: transparent; border: none;")
        btn_hdr = QPushButton("Open HDR settings")
        btn_hdr.setFixedHeight(28)
        btn_hdr.setStyleSheet("QPushButton { background: rgba(255,255,255,34); border: 1px solid rgba(255,255,255,70); border-radius: 14px; color: #FFFFFF; padding: 0 12px; font-size: 11px; font-weight: 700; }")
        btn_hdr.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:display")))
        bl.addWidget(self.lbl_hdr_banner, 1)
        bl.addWidget(btn_hdr)
        lay.addWidget(banner)

        # 2. Quality Profile segmented + Hardware Decoder card
        c_prof = _glass_card(page)
        pl = QHBoxLayout(c_prof)
        pl.setContentsMargins(16, 12, 16, 12)
        pl.setSpacing(16)
        p_col = QVBoxLayout()
        p_lbl = QLabel("Quality profile")
        p_lbl.setStyleSheet("color: rgba(255,255,255,175); font-size: 11px; font-weight: 600;")
        self.seg_profile = _SegmentedPillRow((("low_power", "Fast"), ("balanced", "Balanced"), ("high_quality", "High"), ("ultra", "Ultra")))
        self.seg_profile.changed.connect(self._on_profile_picked)
        p_col.addWidget(p_lbl)
        p_col.addWidget(self.seg_profile)
        hw_col = QVBoxLayout()
        hw_lbl = QLabel("Hardware decoder")
        hw_lbl.setStyleSheet("color: rgba(255,255,255,175); font-size: 11px; font-weight: 600;")
        self.cmb_hwdec = QComboBox()
        for hw in ("auto-safe", "d3d11va", "nvdec", "auto-copy", "no"):
            self.cmb_hwdec.addItem(hw, hw)
        self.cmb_hwdec.currentIndexChanged.connect(self._apply_video)
        hw_col.addWidget(hw_lbl)
        hw_col.addWidget(self.cmb_hwdec)
        pl.addLayout(p_col, 2)
        pl.addLayout(hw_col, 1)
        lay.addWidget(c_prof)

        c_look = _glass_card(page)
        kl = QHBoxLayout(c_look)
        kl.setContentsMargins(16, 10, 16, 10)
        kl.setSpacing(16)
        k_lbl = QLabel("Video profile")
        k_lbl.setStyleSheet(p_lbl.styleSheet())
        self.cmb_look = QComboBox()
        self.cmb_look.activated.connect(self._apply_look)
        kl.addWidget(k_lbl)
        kl.addWidget(self.cmb_look, 1)
        lay.addWidget(c_look)

        # 2b. Detected Display & Theatre Tuning card
        c_disp = _glass_card(page)
        dl = QVBoxLayout(c_disp)
        dl.setContentsMargins(14, 10, 14, 10)
        dl.setSpacing(8)
        self.lbl_disp_summary = QLabel("Detecting display...")
        self.lbl_disp_summary.setWordWrap(True)
        dl.addWidget(self.lbl_disp_summary)
        d_row = QHBoxLayout()
        d_row.setSpacing(10)
        self.seg_disp_mode = _SegmentedPillRow((("off", "Off"), ("accurate", "Accurate"), ("cinema", "Cinema")))
        self.seg_disp_mode.changed.connect(lambda _v: self._apply_video())
        self.cmb_disp_panel = self._make_combo(list(PANEL_CLASS_LABELS.items()))
        self.cmb_disp_room = self._make_combo([("dark", "Dark Room"), ("normal", "Normal"), ("bright", "Bright Room")])
        d_row.addWidget(self.seg_disp_mode, 2)
        d_row.addWidget(self.cmb_disp_panel, 2)
        d_row.addWidget(self.cmb_disp_room, 1)
        dl.addLayout(d_row)
        lay.addWidget(c_disp)

        # 3. HDR card with green LIVE badge
        c_hdr = _glass_card(page)
        hl = QVBoxLayout(c_hdr)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(8)
        hdr_top = QHBoxLayout()
        ht = QLabel("HDR & Color Management")
        ht.setFont(ui_font(14, QFont.Weight.Bold))
        live = QLabel("LIVE")
        live.setFixedHeight(20)
        live.setAlignment(Qt.AlignmentFlag.AlignCenter)
        live.setStyleSheet("background: rgba(34, 197, 94, 52); color: #86EFAC; border: 1px solid rgba(34, 197, 94, 140); border-radius: 10px; padding: 0 9px; font-size: 10px; font-weight: 800;")
        hdr_top.addWidget(ht)
        hdr_top.addWidget(live)
        hdr_top.addStretch(1)
        hl.addLayout(hdr_top)

        self.seg_hdr = _SegmentedPillRow((("auto", "Auto"), ("tonemap", "SDR"), ("passthrough", "HDR"), ("sdr_to_hdr", "SDR to HDR")))
        self.seg_hdr.changed.connect(lambda _v: self._apply_video())
        hl.addWidget(self.seg_hdr)
        self.lbl_picture_mode = QLabel("")
        self.lbl_picture_mode.setWordWrap(True)
        hl.addWidget(self.lbl_picture_mode)

        # 4-column grid of the 8 dropdowns with labels above
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self.cmb_tonemap = self._make_combo([(tm, TONE_MAPPING_LABELS.get(tm, tm)) for tm in VALID_TONE_MAPPINGS])
        self.cmb_tonemap.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_tonemap.setMinimumContentsLength(10)
        self.cmb_tonemap.view().setMinimumWidth(480)
        self.cmb_peak = self._make_combo(["auto", "yes", "no"])
        self.cmb_gamut = self._make_combo(list(VALID_GAMUT_MODES))
        self.cmb_target_peak = self._make_combo(["auto", "100", "200", "400", "600", "800", "1000", "1400"], editable=True)
        self.cmb_ref_white = self._make_combo(["auto", "80", "100", "120", "160", "203", "250"], editable=True)
        self.cmb_trc = self._make_combo(["gamma2.2", "gamma2.4", "srgb", "bt.1886", "auto"])
        self.cmb_range = self._make_combo([("auto", "Auto"), ("limited", "Limited 16-235"), ("full", "Full 0-255")])
        self.cmb_dither = self._make_combo([("error-diffusion", "Error Diffusion"), ("fruit", "Fruit"), ("ordered", "Ordered"), ("no", "Off")])
        dropdown_specs = (
            ("Tone mapping", self.cmb_tonemap),
            ("Dynamic peak", self.cmb_peak),
            ("Gamut mapping", self.cmb_gamut),
            ("Target peak (nits)", self.cmb_target_peak),
            ("Ref white (nits)", self.cmb_ref_white),
            ("Output gamma", self.cmb_trc),
            ("Color range", self.cmb_range),
            ("Dithering", self.cmb_dither),
        )
        for i, (lbl_txt, cmb) in enumerate(dropdown_specs):
            cell = QVBoxLayout()
            cell.setSpacing(3)
            lb = QLabel(lbl_txt)
            lb.setStyleSheet("color: rgba(255,255,255,165); font-size: 10.5px; font-weight: 600;")
            cell.addWidget(lb)
            cell.addWidget(cmb)
            grid.addLayout(cell, i // 4, i % 4)
        hl.addLayout(grid)

        # 3 sliders showing numeric values
        self.sld_contrast, self.lbl_contrast = self._make_val_slider("Contrast recovery", 0, 100, 55, hl)
        self.sld_shadow, self.lbl_shadow = self._make_val_slider("Dark-scene lift", 0, 200, 75, hl)
        self.sld_bright, self.lbl_bright = self._make_val_slider("Highlight boost", 0, 200, 75, hl)

        # ICC iOS pill toggle
        self.tgl_icc = _IosToggleSwitch("Use Windows Display ICC Profile (icc-profile-auto)")
        self.tgl_icc.toggled.connect(lambda _c: self._apply_video())
        hl.addWidget(self.tgl_icc)
        lay.addWidget(c_hdr)

        self.hdr_grade_panel = HdrGradePanel(self.config, self.mpv_ctrl, _IosToggleSwitch)
        self.driver_upscale_panel = DriverUpscalePanel(self.config, self.mpv_ctrl, _IosToggleSwitch)
        for title, panel in (("HDR grading", self.hdr_grade_panel), ("Graphics card upscaling", self.driver_upscale_panel)):
            card = _glass_card(page)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            cl.setSpacing(8)
            head = QLabel(title)
            head.setFont(ui_font(14, QFont.Weight.Bold))
            cl.addWidget(head)
            cl.addWidget(panel)
            lay.addWidget(card)
            panel.changed.connect(self._gpu_panel_changed)

        # 4. Collapsible Noise Reduction & Upscaling card showing current values as chips
        c_nr = _glass_card(page)
        nl = QVBoxLayout(c_nr)
        nl.setContentsMargins(16, 12, 16, 12)
        nl.setSpacing(10)
        nr_hdr = QHBoxLayout()
        self.btn_nr_toggle = QPushButton("▸  Noise reduction && upscaling")
        self.btn_nr_toggle.setCheckable(True)
        self.btn_nr_toggle.setChecked(False)
        self.btn_nr_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_nr_toggle.setFont(ui_font(13, QFont.Weight.Bold))
        self.btn_nr_toggle.setStyleSheet("QPushButton { background: transparent; border: none; color: #FFFFFF; text-align: left; }")
        self.lbl_nr_chips = QLabel("")
        self.lbl_nr_chips.setStyleSheet("background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,28); border-radius: 10px; padding: 3px 9px; font-size: 11px; color: rgba(255,255,255,220);")
        nr_hdr.addWidget(self.btn_nr_toggle)
        nr_hdr.addStretch(1)
        nr_hdr.addWidget(self.lbl_nr_chips)
        nl.addLayout(nr_hdr)

        self.nr_body = QWidget()
        ng = QGridLayout(self.nr_body)
        ng.setContentsMargins(0, 0, 0, 0)
        ng.setSpacing(10)
        self.cmb_nr = self._make_combo([("off", "Off"), ("low", "Low"), ("medium", "Medium"), ("high", "High")])
        self.cmb_scale = self._make_combo(list(VALID_SCALERS))
        self.cmb_cscale = self._make_combo(list(VALID_SCALERS))
        self.cmb_dscale = self._make_combo(list(VALID_SCALERS))
        for i, (lt, cm) in enumerate((("Noise reduction", self.cmb_nr), ("Luma upscaler", self.cmb_scale), ("Chroma scaler", self.cmb_cscale), ("Downscaler", self.cmb_dscale))):
            col = QVBoxLayout()
            lb = QLabel(lt)
            lb.setStyleSheet("color: rgba(255,255,255,165); font-size: 10.5px; font-weight: 600;")
            col.addWidget(lb)
            col.addWidget(cm)
            ng.addLayout(col, 0, i)
        self.nr_body.setMaximumHeight(0)
        self.nr_body.hide()
        self.btn_nr_toggle.toggled.connect(self._toggle_nr_accordion)
        nl.addWidget(self.nr_body)
        lay.addWidget(c_nr)

        lay.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _make_combo(self, items: list, *, editable: bool = False) -> QComboBox:
        c = QComboBox()
        c.setEditable(editable)
        for it in items:
            if isinstance(it, tuple):
                c.addItem(it[1], it[0])
            else:
                c.addItem(str(it), str(it))
        c.currentIndexChanged.connect(lambda _i: self._apply_video())
        if editable:
            c.editTextChanged.connect(lambda _t: self._apply_video())
        return c

    def _make_val_slider(self, label: str, lo: int, hi: int, val: int, parent_lay: QVBoxLayout) -> tuple[QSlider, QLabel]:
        row = QHBoxLayout()
        lb = QLabel(label)
        lb.setMinimumWidth(160)
        lb.setStyleSheet("color: rgba(255,255,255,205); font-size: 12px;")
        sld = QSlider(Qt.Orientation.Horizontal)
        sld.setRange(lo, hi)
        sld.setValue(val)
        v_lbl = QLabel(str(val))
        v_lbl.setFixedWidth(36)
        v_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        v_lbl.setFont(ui_font(12, QFont.Weight.Bold, tabular=True))
        v_lbl.setStyleSheet("color: #FFFFFF;")
        sld.valueChanged.connect(lambda v, vl=v_lbl: (vl.setText(str(v)), self._apply_video()))
        row.addWidget(lb)
        row.addWidget(sld, 1)
        row.addWidget(v_lbl)
        parent_lay.addLayout(row)
        return sld, v_lbl

    def _apply_control_styles(self) -> None:
        acc, ink = self._tokens.accent, accent_ink(self._tokens.accent)
        self._styled_for = (acc, color_palette().id)
        for lbl in (self.lbl_disp_summary, self.lbl_picture_mode):
            lbl.setStyleSheet(f"color: {small_text('#7DD3FC')}; font-size: 11px; font-weight: 600;")
        if main_button_color("ios") != acc:
            end = main_button_color("ios")
        elif color_palette().id != RVL_BLUE and ink != "#FFFFFF":
            end = self._tokens.accent_secondary  # dark text needs the lighter end
        else:
            end = QColor(acc).darker(135).name()
        self.btn_done.setStyleSheet(
            f"QPushButton {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {acc},stop:1 {end}); "
            f"border: 1px solid rgba(255,255,255,95); border-radius: 18px; color: {ink}; padding: 0 22px; font-weight: 700; }}"
            f"QPushButton:hover {{ background: {QColor(acc).lighter(112).name()}; }}"
        )
        self.setStyleSheet(
            """
            QComboBox {
                background: rgba(255, 255, 255, 12);
                border: 1px solid rgba(255, 255, 255, 28);
                border-radius: 10px;
                color: #FFFFFF;
                padding: 5px 9px;
                font-size: 12px;
            }
            QComboBox QAbstractItemView {
                background-color: @LIST@;
                border: 1px solid rgba(255, 255, 255, 36);
                border-radius: 10px;
                padding: 3px;
                outline: 0;
                color: #FFFFFF;
                selection-background-color: @ACCENT@;
                selection-color: @INK@;
            }
            QSlider::groove:horizontal { background: rgba(255, 255, 255, 58); height: 5px; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: @ACCENT@; border-radius: 2px; }
            QSlider::handle:horizontal { background: #FFFFFF; border: none; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }
            QLabel { color: #FFFFFF; background: transparent; border: none; }
            QLabel[quiet="true"] { color: @HINT@; }
            """.replace("@ACCENT@", acc).replace("@INK@", ink).replace("@LIST@", surface("#181B24")).replace("@HINT@", hint_text())
        )

    def _select_tab(self, idx: int) -> None:
        idx = max(0, min(self.stack.count() - 1, int(idx)))
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self._rail_btns):
            b.blockSignals(True)
            b.setChecked(i == idx)
            b.blockSignals(False)

    def _set_combo(self, cmb: QComboBox, val: str) -> None:
        idx = cmb.findData(val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)
        elif cmb.isEditable():
            cmb.setEditText(str(val))

    def _get_nr_height(self) -> int:
        return self._nr_height

    def _set_nr_height(self, h: int) -> None:
        self._nr_height = max(0, int(h))
        self.nr_body.setMaximumHeight(self._nr_height)
        if self._nr_height == 0 and not self.btn_nr_toggle.isChecked():
            self.nr_body.hide()

    nrHeight = Property(int, _get_nr_height, _set_nr_height)

    def _toggle_nr_accordion(self, expanded: bool) -> None:
        self.btn_nr_toggle.setText(("▾  " if expanded else "▸  ") + "Noise reduction && upscaling")
        target = max(64, self.nr_body.sizeHint().height()) if expanded else 0
        if expanded:
            self.nr_body.show()
        if not self._tokens.effective_motion:
            self._nr_anim.stop()
            self._set_nr_height(target if expanded else 0)
            self.nr_body.setVisible(expanded)
            return
        self._nr_anim.stop()
        self._nr_anim.setDuration(200)
        self._nr_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._nr_anim.setStartValue(self._nr_height)
        self._nr_anim.setEndValue(target)
        self._nr_anim.start()
        if expanded:
            self.nr_body.setVisible(True)

    def sync_hdr_controls(self) -> None:
        self.lbl_picture_mode.setText(self.mpv_ctrl.picture_mode_text())
        hdr_only = [self.cmb_tonemap, self.cmb_peak, self.cmb_gamut, self.cmb_target_peak, self.cmb_trc, self.hdr_grade_panel]
        sync_hdr_only_controls(self.mpv_ctrl, self.config, hdr_only, self.cmb_ref_white)

    def refresh_from_config(self, tab_index: int | None = None) -> None:
        self._loading = True
        try:
            v = self.config.video
            info = query_windows_hdr_info(int(self.winId()))
            dc = self.mpv_ctrl.get_display_capabilities() if hasattr(self.mpv_ctrl, "get_display_capabilities") else None
            hdr_on = bool(getattr(info, "enabled", False))
            hdr_cap = bool(dc.hdr_capable) if dc is not None else bool(getattr(info, "supported", False))
            if hdr_on:
                self.lbl_hdr_banner.setText("Windows HDR is ON. HDR movies pass through natively.")
            elif hdr_cap:
                self.lbl_hdr_banner.setText("Windows HDR is OFF on this HDR display. HDR movies are tone-mapped to SDR.")
            else:
                self.lbl_hdr_banner.setText("SDR display detected — HDR movies are tone-mapped accurately to SDR.")
            if dc is not None:
                self.lbl_disp_summary.setText(dc.summary_line())
            self.seg_disp_mode.set_value(str(getattr(v, "display_tuning_mode", "accurate") or "accurate"))
            self._set_combo(self.cmb_disp_panel, str(getattr(v, "display_panel_override", "auto") or "auto"))
            self._set_combo(self.cmb_disp_room, str(getattr(v, "viewing_room", "normal") or "normal"))
            self.seg_profile.set_value(v.profile if v.profile in ("low_power", "balanced", "high_quality", "ultra") else "high_quality")
            fill_look_combo(self.cmb_look, v, getattr(self.mpv_ctrl, "video_kind", ""))
            self._set_combo(self.cmb_hwdec, v.hwdec)
            self.seg_hdr.set_value(v.hdr_mode)
            self._set_combo(self.cmb_tonemap, v.tone_mapping)
            self._set_combo(self.cmb_peak, v.hdr_compute_peak)
            self._set_combo(self.cmb_gamut, v.gamut_mapping_mode)
            self._set_combo(self.cmb_target_peak, str(v.target_peak))
            self._set_combo(self.cmb_ref_white, str(v.hdr_reference_white))
            self._set_combo(self.cmb_trc, v.hdr_tone_trc or "gamma2.2")
            self._set_combo(self.cmb_range, v.color_range_mode or "auto")
            self._set_combo(self.cmb_dither, v.dither_algo or "error-diffusion")
            self.sld_contrast.setValue(int(round(v.hdr_contrast_recovery * 100.0)))
            self.sld_shadow.setValue(int(round(v.hdr_shadow_lift * 100.0)))
            self.sld_bright.setValue(int(round(v.hdr_bright_boost * 100.0)))
            self.tgl_icc.setChecked(bool(v.icc_profile_auto))
            self.hdr_grade_panel.refresh()
            self.driver_upscale_panel.refresh()
            self._set_combo(self.cmb_nr, v.noise_reduction)
            self._set_combo(self.cmb_scale, v.scale)
            self._set_combo(self.cmb_cscale, v.cscale)
            self._set_combo(self.cmb_dscale, v.dscale)
            self.lbl_nr_chips.setText(f"NR: {v.noise_reduction.title()}  ·  Scale: {v.scale}")
            if self._backing_dlg is not None:
                self._backing_dlg.refresh_from_config()
            self.sync_hdr_controls()
            if tab_index is not None:
                self._select_tab(tab_index)
        finally:
            self._loading = False

    def _on_profile_picked(self, prof_id: str) -> None:
        if self._loading:
            return
        if prof_id in QUALITY_PROFILES:
            apply_quality_profile_to_config(self.config, prof_id)
            self.refresh_from_config()
            self.mpv_ctrl.apply_config(self.config)
            self.config_applied.emit()

    def _apply_look(self) -> None:
        if not self._loading and choose_look(self.config.video, self.cmb_look.currentData()):
            self.config_applied.emit()
            self.refresh_from_config()

    def _apply_video(self) -> None:
        if self._loading:
            return
        v = self.config.video
        v.hwdec = str(self.cmb_hwdec.currentData() or "auto-safe")
        v.display_tuning_mode = self.seg_disp_mode.value()
        v.display_panel_override = str(self.cmb_disp_panel.currentData() or "auto")
        v.viewing_room = str(self.cmb_disp_room.currentData() or "normal")
        if hasattr(self.mpv_ctrl, "get_display_capabilities"):
            dc_cur = self.mpv_ctrl.get_display_capabilities()
            if dc_cur.pnp_id:
                v.per_monitor_display_overrides[dc_cur.pnp_id] = {
                    "panel_override": v.display_panel_override,
                    "peak_nits_override": int(getattr(v, "display_peak_nits_override", 0) or 0),
                    "contrast_override": int(getattr(v, "display_contrast_override", 0) or 0),
                    "viewing_room": v.viewing_room,
                }
            if hasattr(self.mpv_ctrl, "refresh_display_telemetry"):
                self.mpv_ctrl.refresh_display_telemetry()
                self.lbl_disp_summary.setText(self.mpv_ctrl.get_display_capabilities().summary_line())
        v.hdr_mode = self.seg_hdr.value()
        v.tone_mapping = str(self.cmb_tonemap.currentData() or "bt.2390")
        v.hdr_compute_peak = str(self.cmb_peak.currentData() or "auto")
        v.gamut_mapping_mode = str(self.cmb_gamut.currentData() or "auto")
        v.target_peak = (self.cmb_target_peak.currentText() or "auto").strip()
        v.hdr_reference_white = (self.cmb_ref_white.currentText() or "auto").strip()
        v.hdr_tone_trc = str(self.cmb_trc.currentData() or "gamma2.2")
        v.color_range_mode = str(self.cmb_range.currentData() or "auto")
        v.dither_algo = str(self.cmb_dither.currentData() or "error-diffusion")
        v.hdr_contrast_recovery = self.sld_contrast.value() / 100.0
        v.hdr_shadow_lift = self.sld_shadow.value() / 100.0
        v.hdr_bright_boost = self.sld_bright.value() / 100.0
        v.icc_profile_auto = self.tgl_icc.isChecked()
        v.noise_reduction = str(self.cmb_nr.currentData() or "off")
        v.scale = str(self.cmb_scale.currentData() or "spline36")
        v.cscale = str(self.cmb_cscale.currentData() or "spline36")
        v.dscale = str(self.cmb_dscale.currentData() or "mitchell")
        self.lbl_nr_chips.setText(f"NR: {v.noise_reduction.title()}  ·  Scale: {v.scale}")
        settle_video_look(v)
        fill_look_combo(self.cmb_look, v, getattr(self.mpv_ctrl, "video_kind", ""))
        self.mpv_ctrl.apply_config(self.config)
        self.sync_hdr_controls()
        self.config_applied.emit()

    def _gpu_panel_changed(self) -> None:
        self.mpv_ctrl.apply_config(self.config)
        self.config_applied.emit()

    def _begin_compare(self) -> None:
        v = self.config.video
        keys = (
            "hdr_mode",
            "display_tuning_mode",
            "hdr_contrast_recovery",
            "hdr_shadow_lift",
            "hdr_bright_boost",
            "hdr_grade",
            "shadows",
            "highlights",
            "color_temp",
            "color_tint",
            "exposure_boost",
            "filmic_contrast",
            "vibrance",
            "adaptive_dr",
            "sharpen",
            "brightness",
            "contrast",
            "saturation",
            "gamma",
        )
        self._saved_hdr_snapshot = {k: getattr(v, k) for k in keys}
        for k in keys:
            setattr(v, k, {"hdr_grade": False, "hdr_mode": "auto", "display_tuning_mode": "accurate"}.get(k, 0.0))
        self.mpv_ctrl.apply_config(self.config)

    def _end_compare(self) -> None:
        if self._saved_hdr_snapshot is None:
            return
        v = self.config.video
        for k, val in self._saved_hdr_snapshot.items():
            setattr(v, k, val)
        self._saved_hdr_snapshot = None
        self.mpv_ctrl.apply_config(self.config)

    def _reset_defaults(self) -> None:
        apply_quality_profile_to_config(self.config, "high_quality")
        v = self.config.video
        v.hdr_mode = "auto"
        v.hdr_contrast_recovery = 0.0
        v.hdr_shadow_lift = 0.0
        v.hdr_bright_boost = 0.0
        v.hdr_grade = False
        apply_hdr_grade_preset(v, "Neutral")
        v.hdr_tone_trc = "auto"
        v.target_peak = "auto"
        v.hdr_reference_white = "auto"
        v.exposure_boost = 0.0
        v.filmic_contrast = 0.0
        v.vibrance = 0.0
        v.adaptive_dr = 0.0
        v.sharpen = 0.0
        v.deband = False
        pick_video_look(v, REFERENCE)
        v.icc_profile_auto = False
        self.refresh_from_config()
        self.mpv_ctrl.apply_config(self.config)
        self.config_applied.emit()

    def _center_over_parent(self) -> None:
        parent = self.parentWidget()
        scr = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if parent is not None and parent.isVisible():
            pg = parent.frameGeometry()
            x = pg.center().x() - self.width() // 2
            y = pg.center().y() - self.height() // 2
        elif scr is not None:
            b = scr.availableGeometry()
            x = b.center().x() - self.width() // 2
            y = b.center().y() - self.height() // 2
        else:
            return
        if scr is not None:
            b = scr.availableGeometry()
            x = max(b.x() + 12, min(x, b.right() - self.width() - 12))
            y = max(b.y() + 12, min(y, b.bottom() - self.height() - 12))
        self.move(x, y)

    def _sync_region(self) -> None:
        if self.isVisible():
            rad = float(self._tokens.dialog_radius) if (self._tokens.dialog_radius > 9 or self._tokens.dwm_dialog_mode == "clear") else 0.0
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), rad, self.devicePixelRatioF())

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._tokens = tokens
        self.shell.set_video_tokens(tokens)
        if (tokens.accent, color_palette().id) != self._styled_for:
            self._apply_control_styles()
        self.tgl_icc.set_motion_enabled(tokens.effective_motion)
        if hasattr(self._backing_dlg, "apply_video_tokens"):
            self._backing_dlg.apply_video_tokens(tokens)
        if self.isVisible():
            apply_owned_overlay_chrome(self, self.parentWidget(), tokens=tokens, mode=tokens.dwm_dialog_mode, corner="none")
            self._sync_region()

    def showEvent(self, event) -> None:
        if not self._centered_once:
            self._centered_once = True
            fit_to_screen(self)
            self._center_over_parent()
        super().showEvent(event)
        apply_owned_overlay_chrome(self, self.parentWidget(), tokens=self._tokens, mode=self._tokens.dwm_dialog_mode, corner="none")
        self._sync_region()
        if self._tokens.effective_motion:
            self._fade_anim.stop()
            self.setWindowOpacity(0.0)
            self._fade_anim.setDuration(160)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()
        else:
            self.setWindowOpacity(1.0)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 56:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        self.shell.set_cursor_local(event.position())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_rail()
        self._sync_region()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self.shell.update()  # the glass shows whatever is behind the new place

    def _fit_rail(self) -> None:
        """Give the pages the rail's room on small windows: icons only, names as tooltips."""
        slim = self.width() < 1120
        if slim == self._rail_slim:
            return
        self._rail_slim = slim
        for b in self._rail_btns:
            b.setText("" if slim else f"  {b.toolTip()}")
            b.setFixedWidth(40 if slim else 200)

    def hideEvent(self, event) -> None:
        self._end_compare()
        super().hideEvent(event)

    def dispose(self) -> None:
        """Explicitly tear down the sheet and its hidden EffectsDialog backing instance."""
        if self._disposing:
            return
        self._disposing = True
        self._end_compare()
        if getattr(self, "_backing_dlg", None) is not None:
            dlg = self._backing_dlg
            self._backing_dlg = None
            try:
                dlg.close()
                dlg.deleteLater()
            except RuntimeError:
                pass
        super().close()

    def reject(self) -> None:
        self._end_compare()
        self.hide()

    def closeEvent(self, event) -> None:
        self._end_compare()
        if not self._disposing:
            # Keep _backing_dlg alive so reopening Effects & Filters works every time!
            self.hide()
            event.ignore()
            return
        if getattr(self, "_backing_dlg", None) is not None:
            dlg = self._backing_dlg
            self._backing_dlg = None
            try:
                dlg.close()
                dlg.deleteLater()
            except RuntimeError:
                pass
        super().closeEvent(event)
