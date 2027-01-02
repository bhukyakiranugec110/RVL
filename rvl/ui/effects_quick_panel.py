"""Compact Quick Effects panel: the most-used video/audio/sync controls in one small glass card.

The full Effects & Filters window (every control) stays one click away via "All Controls…".
Both Windows and iOS styles use this panel; it follows the active light/dark glass tokens.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from rvl.config.profiles import QUALITY_PROFILES
from rvl.config.settings import AppConfig, settle_video_look
from rvl.engine.mpv_controller import MpvController
from rvl.engine.option_mapper import apply_quality_profile_to_config
from rvl.engine.win32_shell import apply_rounded_window_region
from rvl.ui.frost import mark_frosted
from rvl.ui.look_picker import choose_look, fill_look_combo
from rvl.ui.reveal_effect import OwnedGlassCard, apply_owned_overlay_chrome, forward_key_to_owner
from rvl.ui.tokens import VideoStyleTokens, resolve_video_style_tokens, surface, ui_font

_HDR_MODES = (
    ("auto", "Auto"),
    ("passthrough", "HDR Passthrough"),
    ("tonemap", "Tone-Map to SDR"),
    ("sdr_to_hdr", "SDR → HDR"),
)


class EffectsQuickPanel(QWidget):
    """Small floating glass card with quick access to the everyday effects."""

    config_applied = Signal()
    open_all_requested = Signal(int)

    PANEL_W = 400

    def __init__(
        self,
        config: AppConfig,
        mpv_ctrl: MpvController,
        owner: QWidget | None,
        *,
        tokens: VideoStyleTokens | None = None,
        eq_backend: Callable[[], object] | None = None,
    ) -> None:
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        mark_frosted(self)
        self.setWindowTitle("Quick Effects")
        self.config = config
        self.mpv_ctrl = mpv_ctrl
        self._owner = owner
        self._eq_backend = eq_backend
        self._loading = False
        self._drag_offset: QPoint | None = None
        self._tokens = tokens or resolve_video_style_tokens("windows")
        self._save_debounce = QTimer(self)
        self._save_debounce.setSingleShot(True)
        self._save_debounce.setInterval(150)
        self._save_debounce.timeout.connect(self.config_applied.emit)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = OwnedGlassCard(material="dialog", parent=self)
        outer.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(10)

        # Header: title (drag handle) + All Controls + close
        head = QHBoxLayout()
        self.lbl_title = QLabel("Quick Effects")
        self.lbl_title.setObjectName("QuickTitle")
        self.lbl_title.setFont(ui_font(14, QFont.Weight.DemiBold))
        head.addWidget(self.lbl_title, 1)
        self.btn_all = QPushButton("Expand  \u2922")
        self.btn_all.setObjectName("QuickAccent")
        self.btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all.setToolTip("Maximise to the full Effects & Filters window with every control")
        self.btn_all.clicked.connect(self._open_all)
        head.addWidget(self.btn_all)
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("QuickClose")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.hide)
        head.addWidget(self.btn_close)
        lay.addLayout(head)

        # Video section
        lay.addWidget(self._section_label("VIDEO"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.cmb_profile = QComboBox()
        for pid, prof in QUALITY_PROFILES.items():
            self.cmb_profile.addItem(prof.name, pid)
        self.cmb_hdr = QComboBox()
        for val, lbl in _HDR_MODES:
            self.cmb_hdr.addItem(lbl, val)
        self.cmb_look = QComboBox()
        grid.addWidget(QLabel("Profile"), 0, 0)
        grid.addWidget(self.cmb_look, 0, 1, 1, 2)
        grid.addWidget(QLabel("Quality"), 1, 0)
        grid.addWidget(self.cmb_profile, 1, 1, 1, 2)
        grid.addWidget(QLabel("HDR"), 2, 0)
        grid.addWidget(self.cmb_hdr, 2, 1, 1, 2)

        self._sliders: dict[str, tuple[QSlider, QLabel]] = {}
        for row, (key, label) in enumerate(
            (("brightness", "Brightness"), ("contrast", "Contrast"), ("saturation", "Saturation"), ("gamma", "Gamma")),
            start=3,
        ):
            sld = QSlider(Qt.Orientation.Horizontal)
            sld.setRange(-100, 100)
            sld.setPageStep(10)
            val = QLabel("0")
            val.setMinimumWidth(32)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            sld.valueChanged.connect(lambda v, lab=val: lab.setText(f"{v:+d}" if v else "0"))
            sld.valueChanged.connect(self._apply_video)
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(sld, row, 1)
            grid.addWidget(val, row, 2)
            self._sliders[key] = (sld, val)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        self.btn_reset_video = QPushButton("Reset picture")
        self.btn_reset_video.clicked.connect(self._reset_picture)
        rrow = QHBoxLayout()
        rrow.addStretch(1)
        rrow.addWidget(self.btn_reset_video)
        lay.addLayout(rrow)

        # Audio section
        lay.addWidget(self._section_label("AUDIO"))
        arow = QHBoxLayout()
        arow.addWidget(QLabel("Equalizer"))
        self.cmb_eq = QComboBox()
        self.cmb_eq.setMinimumWidth(180)
        arow.addWidget(self.cmb_eq, 1)
        self.chk_eq = QCheckBox("On")
        self.chk_eq.setToolTip("Equalizer on/off")
        arow.addWidget(self.chk_eq)
        lay.addLayout(arow)

        # Sync section
        lay.addWidget(self._section_label("SYNC"))
        srow = QGridLayout()
        srow.setHorizontalSpacing(10)
        self.spn_audio_delay = self._delay_spin(30.0)
        self.spn_sub_delay = self._delay_spin(60.0)
        srow.addWidget(QLabel("Audio delay"), 0, 0)
        srow.addWidget(self.spn_audio_delay, 0, 1)
        srow.addWidget(QLabel("Subtitle delay"), 1, 0)
        srow.addWidget(self.spn_sub_delay, 1, 1)
        srow.setColumnStretch(1, 1)
        lay.addLayout(srow)

        self.cmb_look.activated.connect(self._apply_look)
        self.cmb_profile.activated.connect(self._apply_profile)
        self.cmb_hdr.activated.connect(self._apply_video)
        self.cmb_eq.activated.connect(self._apply_eq_preset)
        self.chk_eq.toggled.connect(self._apply_eq_enabled)
        self.spn_audio_delay.valueChanged.connect(self._apply_sync)
        self.spn_sub_delay.valueChanged.connect(self._apply_sync)

        self.setFixedWidth(self.PANEL_W)
        self.apply_video_tokens(self._tokens)
        self.refresh_from_config()

    # ---------------- building helpers ----------------

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("QuickSection")
        return lbl

    @staticmethod
    def _delay_spin(limit: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(-limit, limit)
        sp.setSingleStep(0.05)
        sp.setDecimals(2)
        sp.setSuffix(" s")
        sp.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        sp.setToolTip("Type a value or scroll the mouse wheel (0.05 s steps)")
        return sp

    # ---------------- theming ----------------

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._tokens = tokens
        self.card.set_video_tokens(tokens)
        rad = 8 if tokens.app_style == "windows" else 12
        self.card.setStyleSheet(
            f"""
            QLabel {{ color: {tokens.text_secondary}; background: transparent; font-size: 12px; }}
            QCheckBox {{ color: {tokens.text_primary}; background: transparent; spacing: 6px; }}
            QLabel#QuickTitle {{ color: {tokens.text_primary}; font-size: 14px; font-weight: 600; }}
            QLabel#QuickSection {{ color: {tokens.text_muted}; font-size: 10px; font-weight: 700; letter-spacing: 1px; padding-top: 2px; }}
            QComboBox, QDoubleSpinBox {{
                background-color: {tokens.input_bg}; border: 1px solid {tokens.input_border};
                border-radius: {rad - 2}px; color: {tokens.text_primary}; padding: 4px 8px; min-height: 20px;
            }}
            QComboBox::drop-down {{ border: none; width: 22px; background: transparent; }}
            QComboBox QAbstractItemView {{
                background-color: {surface("#181B24")}; color: {tokens.text_primary}; outline: 0;
                selection-background-color: {tokens.accent}; selection-color: {tokens.accent_ink};
                border: 1px solid rgba(255, 255, 255, 36); border-radius: 6px; padding: 3px;
            }}
            QPushButton {{
                background-color: {tokens.btn_bg}; border: 1px solid {tokens.btn_border};
                border-radius: {rad - 2}px; color: {tokens.text_primary}; padding: 4px 12px;
            }}
            QPushButton:hover {{ background-color: {tokens.btn_hover_bg}; }}
            QPushButton:pressed {{ background-color: {tokens.btn_press_bg}; }}
            QPushButton#QuickAccent {{ background-color: {tokens.accent}; border-color: {tokens.accent}; color: {tokens.accent_ink}; font-weight: 600; }}
            QPushButton#QuickAccent:hover {{ background-color: {tokens.accent_secondary}; }}
            QPushButton#QuickClose {{ padding: 0; border-radius: 13px; background: transparent; border: none; color: {tokens.text_secondary}; }}
            QPushButton#QuickClose:hover {{ background-color: {tokens.btn_hover_bg}; color: {tokens.text_primary}; }}
            QSlider::groove:horizontal {{ background: {tokens.slider_track}; height: 4px; border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: {tokens.slider_fill}; border-radius: 2px; }}
            QSlider::handle:horizontal {{
                background: #FFFFFF; border: 1px solid {"rgba(15, 17, 21, 70)" if tokens.is_light else "rgba(255, 255, 255, 210)"};
                width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
            }}
            """
        )
        if self.isVisible():
            self._sync_chrome()

    def _sync_chrome(self) -> None:
        apply_owned_overlay_chrome(self, self._owner, tokens=self._tokens, mode=self._tokens.dwm_dialog_mode, corner="none")
        try:
            dpr = float(self.devicePixelRatioF())
            rad = float(self._tokens.dialog_radius)  # the same corner the card paints
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), rad, dpr)
        except Exception:
            pass

    # ---------------- config sync ----------------

    def _refresh_eq_combo(self) -> None:
        backing = self._eq_backend() if self._eq_backend else None
        self.cmb_eq.clear()
        src = getattr(backing, "cmb_eq_preset", None)
        if src is None:
            return
        try:
            backing._refresh_eq_preset_combo()
        except Exception:
            pass
        for i in range(src.count()):
            self.cmb_eq.addItem(src.itemText(i), src.itemData(i))
        self.cmb_eq.setCurrentIndex(src.currentIndex())

    def refresh_from_config(self) -> None:
        self._loading = True
        try:
            v = self.config.video
            fill_look_combo(self.cmb_look, v, getattr(self.mpv_ctrl, "video_kind", ""))
            self._select_data(self.cmb_profile, getattr(v, "profile", ""))
            self._select_data(self.cmb_hdr, getattr(v, "hdr_mode", "auto"))
            for key, (sld, lab) in self._sliders.items():
                val = int(round(float(getattr(v, key, 0.0))))
                sld.setValue(val)
                lab.setText(f"{val:+d}" if val else "0")
            self.spn_audio_delay.setValue(float(self.config.audio.audio_delay))
            self.spn_sub_delay.setValue(float(self.config.subtitles.delay))
            self.chk_eq.setChecked(bool(getattr(self.config.audio, "eq_enabled", False)))
            self._refresh_eq_combo()
        finally:
            self._loading = False

    @staticmethod
    def _select_data(cmb: QComboBox, data: object) -> None:
        idx = cmb.findData(data)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def _apply_look(self) -> None:
        if not self._loading and choose_look(self.config.video, self.cmb_look.currentData()):
            self.config_applied.emit()
            self.refresh_from_config()

    def _apply_profile(self) -> None:
        if self._loading:
            return
        apply_quality_profile_to_config(self.config, str(self.cmb_profile.currentData()))
        self.config_applied.emit()
        self.refresh_from_config()

    def _apply_video(self) -> None:
        if self._loading:
            return
        v = self.config.video
        v.hdr_mode = str(self.cmb_hdr.currentData())
        for key, (sld, _lab) in self._sliders.items():
            setattr(v, key, float(sld.value()))
        settle_video_look(v)
        fill_look_combo(self.cmb_look, v, getattr(self.mpv_ctrl, "video_kind", ""))
        self.mpv_ctrl.apply_config(self.config)
        self._save_debounce.start()

    def _reset_picture(self) -> None:
        self._loading = True
        for sld, lab in self._sliders.values():
            sld.setValue(0)
            lab.setText("0")
        self._loading = False
        self._apply_video()

    def _apply_eq_preset(self) -> None:
        if self._loading:
            return
        # Read the choice first: asking for the backend refreshes its presets (and may refresh ours).
        want = tuple(self.cmb_eq.currentData() or ())
        backing = self._eq_backend() if self._eq_backend else None
        if backing is None or not want:
            return
        src = backing.cmb_eq_preset
        # findData() compares Python tuples by identity, so match (kind, name) by value.
        idx = next((i for i in range(src.count()) if tuple(src.itemData(i) or ()) == want), -1)
        if idx < 0:
            return
        src.setCurrentIndex(idx)
        backing._on_eq_preset_selected()  # emits backing.config_applied -> live apply

    def _apply_eq_enabled(self, on: bool) -> None:
        if self._loading:
            return
        self.config.audio.eq_enabled = bool(on)
        self.config.audio.user_tuned = True
        self.config.audio.content_auto_mode = False
        self.config_applied.emit()

    def _apply_sync(self) -> None:
        if self._loading:
            return
        self.config.audio.audio_delay = float(self.spn_audio_delay.value())
        self.config.subtitles.delay = float(self.spn_sub_delay.value())
        self.mpv_ctrl.apply_config(self.config)
        self._save_debounce.start()

    def _open_all(self) -> None:
        self.hide()
        self.open_all_requested.emit(0)

    # ---------------- placement / window behaviour ----------------

    def show_near(self, area: QRect) -> None:
        """Show anchored to the bottom-right of *area* (global coords), above the control bar."""
        self.refresh_from_config()
        self.adjustSize()
        w, h = self.width(), self.sizeHint().height()
        x = area.right() - w - 24
        y = area.bottom() - h - 150
        x = max(area.left() + 12, x)
        y = max(area.top() + 12, y)
        self.setGeometry(x, y, w, h)
        self.show()
        self.raise_()
        self._sync_chrome()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_chrome()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._sync_chrome()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        if not forward_key_to_owner(self._owner, event):
            super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 44:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)
