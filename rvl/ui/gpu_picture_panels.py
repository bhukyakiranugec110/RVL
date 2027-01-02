"""Graphics-card picture controls shared by the Windows and iOS Effects windows."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from rvl.config.settings import (
    HDR_GRADE_PRESETS,
    HDR_GRADE_RANGES,
    AppConfig,
    apply_hdr_grade_preset,
    hdr_grade_preset_name,
)
from rvl.engine.mpv_controller import MpvController

_NOTE = "font-size: 11px; color: rgba(255, 255, 255, 185); background: transparent;"
_CAPTION = "font-size: 11px; color: rgba(255, 255, 255, 195); font-weight: 500; background: transparent;"


class _GpuPanel(QWidget):
    changed = Signal()  # the user changed something: apply and save the config

    def __init__(self, config: AppConfig, ctrl: MpvController, toggle: Callable[[str], QAbstractButton]) -> None:
        super().__init__()
        self.config, self.ctrl = config, ctrl
        self._toggle = toggle
        self._loading = False
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet(_NOTE)
        for name in ("video_params_changed", "driver_upscale_changed"):
            sig = getattr(ctrl, name, None)
            if sig is not None:
                sig.connect(self._note_soon)  # a plain method: dropped by Qt together with the panel

    def _emit_changed(self) -> None:
        self.changed.emit()
        self._note_soon()

    def _note_soon(self) -> None:
        QTimer.singleShot(0, self, self._update_note)

    def _update_note(self) -> None:
        raise NotImplementedError


class DriverUpscalePanel(_GpuPanel):
    """NVIDIA RTX / Intel Video Super Resolution, plus RTX Video HDR on PCs that have it."""

    def __init__(self, config: AppConfig, ctrl: MpvController, toggle: Callable[[str], QAbstractButton]) -> None:
        super().__init__(config, ctrl, toggle)
        self.sw_upscale = toggle("AI upscaling by your graphics card (NVIDIA RTX / Intel)")
        self.sw_hdr = toggle("Use NVIDIA RTX Video HDR for \"SDR to HDR\" (experimental, needs Windows HDR on)")
        self.sw_smooth = toggle("Keep playback smooth on this PC")
        self.sw_smooth.setToolTip("When the graphics card can't draw every frame in time, RVL switches to a lighter upscaler for that video")
        self.smooth_note = QLabel("")
        self.smooth_note.setWordWrap(True)
        self.smooth_note.setStyleSheet(self.note.styleSheet())
        for w in (self.sw_upscale, self.note, self.sw_hdr, self.sw_smooth, self.smooth_note):
            self._lay.addWidget(w)
        self.sw_smooth.toggled.connect(self._apply)
        self.sw_upscale.toggled.connect(self._apply)
        self.sw_hdr.toggled.connect(self._apply)

    def refresh(self) -> None:
        self._loading = True
        self.sw_upscale.setChecked(self.config.video.driver_upscale)
        self.sw_hdr.setChecked(self.config.video.rtx_video_hdr)
        self.sw_smooth.setChecked(self.config.video.keep_smooth)
        self._loading = False
        self._update_note()

    def _apply(self, _on: bool = False) -> None:
        if self._loading:
            return
        self.config.video.driver_upscale = self.sw_upscale.isChecked()
        self.config.video.rtx_video_hdr = self.sw_hdr.isChecked()
        self.config.video.keep_smooth = self.sw_smooth.isChecked()
        self._emit_changed()

    def _update_note(self) -> None:
        self.sw_upscale.setEnabled(bool(self.ctrl.driver_upscaler_name()))
        self.sw_hdr.setVisible(self.ctrl.has_rtx() is True)
        self.note.setText(str(self.ctrl.driver_upscale_status()))
        level = self.ctrl.load_level()
        self.smooth_note.setText(
            "RVL uses a lighter upscaler when your chosen one would drop frames. Your own shader chain is never changed."
            if level == 0
            else f"Active now: this video is drawn {'with the light FSR upscaler' if level == 1 else 'without an extra upscaler'}, because your chosen preset is too heavy for it on this PC."
        )


def sync_hdr_only_controls(ctrl: MpvController, config: AppConfig, hdr_only: list[QWidget], ref_white: QWidget) -> None:
    """Grey out the settings that cannot change the video on screen, and say why."""
    playing = ctrl.is_video_loaded()
    hdr_video = ctrl.is_hdr_video()
    signal = bool(ctrl.get_stats_snapshot().get("windows_hdr_enabled")) and config.video.hdr_mode != "tonemap"
    usable = not playing or hdr_video or (signal and config.video.hdr_mode == "sdr_to_hdr")
    for w in hdr_only:
        w.setEnabled(usable)
        w.setToolTip("" if usable else "This fits HDR video to your screen. The video playing now is SDR.")
    ref_white.setEnabled(not playing or signal)
    ref_white.setToolTip("" if not playing or signal else "This needs a screen with Windows HDR turned on.")


class HdrGradePanel(_GpuPanel):
    """Exposure, contrast, shadows, midtones, highlights and saturation for HDR video."""

    _LABELS = {
        "exposure": "Exposure",
        "contrast": "Contrast",
        "shadows": "Shadows",
        "midtones": "Midtones",
        "highlights": "Highlights",
        "saturation": "Saturation",
    }

    def __init__(self, config: AppConfig, ctrl: MpvController, toggle: Callable[[str], QAbstractButton]) -> None:
        super().__init__(config, ctrl, toggle)
        self.sw_on = toggle("Grade HDR videos")
        self.cmb_preset = QComboBox()
        for name in HDR_GRADE_PRESETS:
            self.cmb_preset.addItem(name, name)
        self.cmb_preset.addItem("Custom", "")
        self.btn_reset = QPushButton("Reset")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.sw_on, 1)
        top.addWidget(self.cmb_preset)
        top.addWidget(self.btn_reset)
        self._lay.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        self.sliders: dict[str, QSlider] = {}
        self._values: dict[str, QLabel] = {}
        for i, (key, (lo, hi)) in enumerate(HDR_GRADE_RANGES.items()):
            cell, head = QVBoxLayout(), QHBoxLayout()
            cell.setSpacing(2)
            cap, val = QLabel(self._LABELS[key]), QLabel("0")
            cap.setStyleSheet(_CAPTION)
            val.setStyleSheet(_CAPTION)
            sld = QSlider(Qt.Orientation.Horizontal)
            sld.setRange(round(lo * 100), round(hi * 100))
            sld.valueChanged.connect(self._slider_moved)
            head.addWidget(cap, 1)
            head.addWidget(val)
            cell.addLayout(head)
            cell.addWidget(sld)
            grid.addLayout(cell, i // 3, i % 3)
            grid.setColumnStretch(i % 3, 1)
            self.sliders[key], self._values[key] = sld, val
        self._lay.addLayout(grid)
        self._lay.addWidget(self.note)
        self.sw_on.toggled.connect(self._switched)
        self.cmb_preset.activated.connect(self._preset_picked)
        self.btn_reset.clicked.connect(self._reset)

    def refresh(self) -> None:
        v = self.config.video
        self._loading = True
        self.sw_on.setChecked(v.hdr_grade)
        for key, sld in self.sliders.items():
            val = float(getattr(v, f"hdr_grade_{key}"))
            sld.setValue(round(val * 100))
            self._values[key].setText(f"{val:+.2f} EV" if key == "exposure" else f"{round(val * 100):+d}")
        self.cmb_preset.setCurrentIndex(self.cmb_preset.findData(hdr_grade_preset_name(v)))
        self._loading = False
        self._update_note()

    def _switched(self, on: bool) -> None:
        if not self._loading:
            self.config.video.hdr_grade = on
            self._emit_changed()

    def _slider_moved(self, _val: int) -> None:
        if self._loading:
            return
        v = self.config.video
        for key, sld in self.sliders.items():
            setattr(v, f"hdr_grade_{key}", sld.value() / 100.0)
        self._switch_on()

    def _preset_picked(self, _idx: int) -> None:
        if apply_hdr_grade_preset(self.config.video, str(self.cmb_preset.currentData())):
            self._switch_on()

    def _switch_on(self) -> None:
        """Touching a control turns grading on, so no slider ever looks dead."""
        self.config.video.hdr_grade = True
        self.refresh()
        self._emit_changed()

    def _reset(self) -> None:
        apply_hdr_grade_preset(self.config.video, "Neutral")
        self.config.video.hdr_grade = False
        self.refresh()
        self._emit_changed()

    def _update_note(self) -> None:
        if self.config.video.profile == "bit_perfect":
            text = "Waiting: the Bit-Perfect profile leaves the picture untouched."
        elif self.ctrl.is_hdr_video():
            text = "Works in real light levels on the graphics card, for both HDR screens and normal screens."
        else:
            text = "Only changes HDR videos. For normal videos use the colour controls."
        self.note.setText(text)
