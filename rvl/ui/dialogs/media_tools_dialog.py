"""Media Tools Dialog: Trim, Conversion Queue, Audio Extract, Frame Compare, Screen Record & Capture."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import numpy as np
from PIL import Image

from PySide6.QtCore import Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.engine.ffmpeg_tools import (
    ConvertSpec,
    FFmpegJobRunner,
    build_convert_command,
    build_extract_audio_command,
    build_screen_record_command,
    build_trim_command,
    compute_psnr_ssim,
    detect_available_hw_encoders,
    explain_ffmpeg_error,
    list_dshow_devices,
)
from rvl.engine.mpv_controller import MpvController
from rvl.playlist.item import AUDIO_EXTENSIONS
from rvl.storage.thumbnails import probe_media_file

_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
_CODEC_NAMES = {"h264": "H.264", "hevc": "H.265", "av1": "AV1"}
_HW_NAMES = {"nvenc": "NVIDIA", "qsv": "Intel", "amf": "AMD"}


def audio_tracks_of(path: str) -> list[str]:
    """One label per sound track inside *path*, in file order."""
    try:
        import av

        with av.open(path) as container:
            out = []
            for i, st in enumerate(container.streams.audio):
                meta = {k.lower(): v for k, v in (st.metadata or {}).items()}
                parts = [str(st.codec_context.name or "").upper(), f"{st.codec_context.channels} ch", meta.get("language", ""), meta.get("title", "")]
                out.append(f"Track {i + 1}: " + " · ".join(p for p in parts if p and p != "und"))
            return out
    except Exception:
        return []


def find_window_title(text: str) -> str:
    """The full title of a visible window containing *text*. FFmpeg only accepts the exact title."""
    want, found = text.strip().lower(), []
    u = ctypes.windll.user32
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        if u.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(512)
            u.GetWindowTextW(hwnd, buf, 512)
            if want and want in buf.value.lower():
                found.append(buf.value)
        return True

    u.EnumWindows(proto(visit), 0)
    exact = [t for t in found if t.lower() == want]
    return (exact or found or [""])[0]


class _CompareCanvas(QLabel):
    """Renders Wipe, Difference, Heatmap, or Blink comparison of two images."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(560, 315)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background-color: #0B1120; border: 1px solid #334155;")
        self._img_a: QImage | None = None
        self._img_b: QImage | None = None
        self._mode = "wipe"  # wipe | difference | heatmap | blink
        self._wipe_ratio = 0.5
        self._blink_show_b = False

    def set_images(self, path_a: str, path_b: str) -> None:
        self._img_a = QImage(path_a) if path_a and Path(path_a).is_file() else None
        self._img_b = QImage(path_b) if path_b and Path(path_b).is_file() else None
        self._render()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._render()

    def set_wipe_ratio(self, ratio: float) -> None:
        self._wipe_ratio = max(0.0, min(1.0, ratio))
        self._render()

    def toggle_blink(self) -> None:
        self._blink_show_b = not self._blink_show_b
        if self._mode == "blink":
            self._render()

    def _render(self) -> None:
        if self._img_a is None or self._img_a.isNull():
            self.setText("Load or pin Frame A and Frame B to compare")
            return
        if self._img_b is None or self._img_b.isNull():
            pm = QPixmap.fromImage(self._img_a).scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            self.setPixmap(pm)
            return

        w = min(960, max(self._img_a.width(), 320))
        h = int(w * (self._img_a.height() / max(1, self._img_a.width())))
        a = self._img_a.convertToFormat(QImage.Format.Format_RGBA8888).scaled(w, h)
        b = self._img_b.convertToFormat(QImage.Format.Format_RGBA8888).scaled(w, h)

        if self._mode == "blink":
            chosen = b if self._blink_show_b else a
            pm = QPixmap.fromImage(chosen).scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            self.setPixmap(pm)
            return

        if self._mode in ("difference", "heatmap"):
            arr_a = np.frombuffer(a.bits(), dtype=np.uint8).reshape((h, w, 4))[:, :, :3].astype(np.int16)
            arr_b = np.frombuffer(b.bits(), dtype=np.uint8).reshape((h, w, 4))[:, :, :3].astype(np.int16)
            diff = np.abs(arr_a - arr_b)
            if self._mode == "difference":
                vis = np.clip(diff * 3, 0, 255).astype(np.uint8)
            else:
                mag = np.clip(diff.mean(axis=2) * 3.5, 0, 255).astype(np.uint8)
                vis = np.zeros((h, w, 3), dtype=np.uint8)
                vis[:, :, 0] = mag
                vis[:, :, 1] = np.clip(255 - np.abs(mag.astype(np.int16) - 128) * 2, 0, 255).astype(np.uint8)
                vis[:, :, 2] = 255 - mag
            pil_out = Image.fromarray(vis, mode="RGB")
            qout = QImage(pil_out.tobytes(), w, h, w * 3, QImage.Format.Format_RGB888)
            self.setPixmap(
                QPixmap.fromImage(qout).scaled(
                    self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
            return

        # Wipe mode
        canvas = QImage(a)
        split_x = int(round(w * self._wipe_ratio))
        painter = QPainter(canvas)
        if split_x < w:
            painter.drawImage(split_x, 0, b, split_x, 0, w - split_x, h)
        painter.setPen(Qt.GlobalColor.cyan)
        painter.drawLine(split_x, 0, split_x, h)
        painter.end()
        self.setPixmap(
            QPixmap.fromImage(canvas).scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        )


class MediaToolsDialog(QDialog):
    """Unified tools dialog: Trim, Convert Queue, Extract Audio, Frame Compare, Screen Record & Capture."""

    job_completed = Signal(str, str)  # tool_title, output_path
    play_capture_requested = Signal(str)  # av://dshow:...
    _hardware_ready = Signal(dict)
    _devices_ready = Signal(list, list)

    def __init__(
        self,
        mpv_ctrl: MpvController,
        current_path: str = "",
        mark_in: float | None = None,
        mark_out: float | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.mpv_ctrl = mpv_ctrl
        self.current_path = current_path
        self._active_runner: FFmpegJobRunner | None = None
        self._convert_queue: list[tuple[ConvertSpec, float]] = []
        self._rec_proc: subprocess.Popen | None = None
        self._pinned_frame_path = str(Path(tempfile.gettempdir()) / "rvl_pinned_frame.png")
        self._captured_frame_path = str(Path(tempfile.gettempdir()) / "rvl_cur_frame.png")
        for old in (self._pinned_frame_path, self._captured_frame_path):  # pictures from an earlier session
            try:
                Path(old).unlink(missing_ok=True)
            except OSError:
                pass
        # These two may point at the user's own pictures, so RVL never writes to them.
        self._cmp_a_path = self._pinned_frame_path
        self._cmp_b_path = self._captured_frame_path
        self._convert_total = 0
        self._convert_failed: list[str] = []
        self._rec_started = 0.0
        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(500)
        self._rec_timer.timeout.connect(self._watch_recording)
        self._hardware_ready.connect(self._show_hardware)
        self._devices_ready.connect(self._show_devices)

        self.setWindowTitle("RVL Media Tools")
        self.resize(840, 620)
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_trim_tab(mark_in, mark_out)
        self._build_convert_tab()
        self._build_extract_tab()
        self._build_compare_tab()
        self._build_record_capture_tab()

        bottom = QHBoxLayout()
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        btn_close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_close.rejected.connect(self.close)
        bottom.addWidget(self.lbl_status, 1)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)
        self.tabs.currentChanged.connect(lambda _i: self._say("") if self._active_runner is None else None)
        # Both take a second or two, so the window opens first.
        self._in_background(lambda: self._hardware_ready.emit(detect_available_hw_encoders()))
        self._refresh_dshow_devices()

    @staticmethod
    def _in_background(work) -> None:
        def run() -> None:
            try:
                work()
            except RuntimeError:
                pass  # the window was closed meanwhile

        threading.Thread(target=run, daemon=True).start()

    def _say(self, text: str) -> None:
        """Answer in the window itself, so no button ever seems to do nothing."""
        self.lbl_status.setText(text)

    def busy_text(self) -> str:
        """What would be lost by closing RVL now, or an empty string."""
        if self._rec_proc is not None:
            return "a screen recording"
        return "a conversion or export" if self._active_runner is not None else ""

    def dispose(self) -> None:
        self._rec_timer.stop()
        self._blink_timer.stop()
        self._convert_queue.clear()
        self._cancel_active_job()
        self._stop_recording()
        self.close()

    def select_tab(self, idx: int) -> None:
        self.tabs.setCurrentIndex(idx)

    def set_trim_bounds(self, mark_in: float | None, mark_out: float | None, current_path: str) -> None:
        if current_path and current_path != self.current_path:
            self.current_path = current_path
            self.trim_src.setText(current_path)
            self.ext_src.setText(current_path)
            self._refresh_extract_streams()
            self._reset_trim_range()
        if mark_in is not None:
            self.spn_in.setValue(mark_in)
        if mark_out is not None:
            self.spn_out.setValue(mark_out)

    # ---------------- TRIM ----------------

    def _build_trim_tab(self, mark_in: float | None, mark_out: float | None) -> None:
        w = QWidget()
        f = QFormLayout(w)

        self.trim_src = QLineEdit(self.current_path)
        btn_src = QPushButton("Browse...")
        btn_src.clicked.connect(lambda: self._browse_file(self.trim_src) and self._reset_trim_range())
        r1 = QHBoxLayout()
        r1.addWidget(self.trim_src, 1)
        r1.addWidget(btn_src)

        self.spn_in = QDoubleSpinBox()
        self.spn_in.setRange(0.0, 86400.0)
        self.spn_in.setDecimals(2)
        self.spn_in.setValue(mark_in or 0.0)
        btn_in_now = QPushButton("Set In = Playhead")
        btn_in_now.clicked.connect(lambda: self.spn_in.setValue(float(self.mpv_ctrl.get_prop("time-pos", 0.0) or 0.0)))

        self.spn_out = QDoubleSpinBox()
        self.spn_out.setRange(0.0, 86400.0)
        self.spn_out.setDecimals(2)
        dur = float(self.mpv_ctrl.get_prop("duration", 10.0) or 10.0)
        self.spn_out.setValue(mark_out if mark_out is not None else dur)
        btn_out_now = QPushButton("Set Out = Playhead")
        btn_out_now.clicked.connect(lambda: self.spn_out.setValue(float(self.mpv_ctrl.get_prop("time-pos", dur) or dur)))

        r_in = QHBoxLayout()
        r_in.addWidget(self.spn_in, 1)
        r_in.addWidget(btn_in_now)
        r_out = QHBoxLayout()
        r_out.addWidget(self.spn_out, 1)
        r_out.addWidget(btn_out_now)

        self.chk_trim_copy = QCheckBox("Fast copy without quality loss (may start a moment early)")
        self.chk_trim_copy.setChecked(True)

        self.trim_prog = QProgressBar()
        btn_trim_go = QPushButton("Export Trimmed Clip...")
        btn_trim_go.clicked.connect(self._run_trim)

        f.addRow("Source File:", r1)
        f.addRow("Start (In sec):", r_in)
        f.addRow("End (Out sec):", r_out)
        f.addRow("", self.chk_trim_copy)
        f.addRow("Progress:", self.trim_prog)
        f.addRow("", btn_trim_go)
        self.tabs.addTab(w, "Trim / Cut")

    def _reset_trim_range(self) -> None:
        """A new file starts with its full length selected."""
        self.spn_in.setValue(0.0)
        self.spn_out.setValue(float(probe_media_file(self.trim_src.text().strip()).get("duration") or 0.0))

    def _ready_source(self, edit: QLineEdit) -> str:
        src = edit.text().strip().strip('"')
        if not src:
            self._say("Choose a source file first.")
            return ""
        if not Path(src).is_file():
            self._say("RVL can't find that source file. Check the path or use Browse.")
            return ""
        return src

    def _is_source(self, src: str, out: str) -> bool:
        if os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(out)):
            return False
        self._say("Save under a different name, so your original file stays safe.")
        return True

    def _run_trim(self) -> None:
        src = self._ready_source(self.trim_src)
        if not src:
            return
        start = self.spn_in.value()
        end = self.spn_out.value()
        if end <= start:
            self._say("The end time must be later than the start time.")
            return
        p = Path(src)
        name = p.with_stem(p.stem + "_trim")
        if not self.chk_trim_copy.isChecked() and p.suffix.lower() not in AUDIO_EXTENSIONS | {".mp4", ".mkv", ".mov", ".m4v"}:
            name = name.with_suffix(".mp4")
        out, _ = QFileDialog.getSaveFileName(self, "Save Trimmed Clip", str(name))
        if not out:
            return
        out = out if Path(out).suffix else out + name.suffix
        if self._is_source(src, out):
            return
        cmd = build_trim_command(src, out, start, end, stream_copy=self.chk_trim_copy.isChecked())
        self._start_ffmpeg_job(cmd, end - start, out, self.trim_prog, "Trim")

    # ---------------- CONVERT QUEUE ----------------

    def _build_convert_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        form = QFormLayout()
        self.conv_queue_list = QListWidget()
        self.conv_queue_list.setMaximumHeight(120)

        q_btns = QHBoxLayout()
        btn_add_cur = QPushButton("Add Current File")
        btn_add_files = QPushButton("Add Files...")
        btn_clr = QPushButton("Clear Queue")
        q_btns.addWidget(btn_add_cur)
        q_btns.addWidget(btn_add_files)
        q_btns.addWidget(btn_clr)
        q_btns.addStretch(1)

        self.cmb_conv_preset = QComboBox()
        for val, lbl in (
            ("mp4_h264", "MP4 — H.264"),
            ("mp4_h265", "MP4 — H.265 / HEVC"),
            ("mp4_av1", "MP4 — AV1"),
            ("mkv_h265", "MKV — H.265 / HEVC"),
            ("webm_vp9", "WebM — VP9"),
        ):
            self.cmb_conv_preset.addItem(lbl, val)

        self.cmb_conv_enc = QComboBox()
        self.cmb_conv_enc.addItem("Auto (graphics card when it can, otherwise the processor)", "auto")
        self.cmb_conv_enc.addItem("Processor only (slower, best quality)", "software")
        for hw, maker in _HW_NAMES.items():
            self.cmb_conv_enc.addItem(f"{maker} graphics", hw)

        self.spn_crf = QSpinBox()
        self.spn_crf.setRange(0, 51)
        self.spn_crf.setValue(20)
        self.edit_bitrate = QLineEdit()
        self.edit_bitrate.setPlaceholderText("Optional e.g. 6M (overrides CRF)")

        self.cmb_res = QComboBox()
        for r in ("original", "2160p", "1080p", "720p", "480p"):
            self.cmb_res.addItem(r, r)

        self.cmb_conv_acodec = QComboBox()
        for ac in ("aac", "copy", "opus", "flac", "mp3"):
            self.cmb_conv_acodec.addItem(ac.upper(), ac)

        self.chk_open_dir = QCheckBox("Open output folder when finished")
        self.chk_open_dir.setChecked(True)

        form.addRow("Preset:", self.cmb_conv_preset)
        form.addRow("Encoder:", self.cmb_conv_enc)
        form.addRow("Quality (CRF/CQ):", self.spn_crf)
        form.addRow("Target Bitrate:", self.edit_bitrate)
        form.addRow("Resolution:", self.cmb_res)
        form.addRow("Audio Codec:", self.cmb_conv_acodec)
        form.addRow("", self.chk_open_dir)

        self.conv_prog = QProgressBar()
        run_row = QHBoxLayout()
        btn_start_q = QPushButton("Start Conversion Queue")
        btn_cancel_q = QPushButton("Cancel")
        run_row.addWidget(btn_start_q)
        run_row.addWidget(btn_cancel_q)
        run_row.addStretch(1)

        layout.addLayout(q_btns)
        layout.addWidget(self.conv_queue_list)
        layout.addLayout(form)
        layout.addWidget(self.conv_prog)
        layout.addLayout(run_row)

        btn_add_cur.clicked.connect(self._enqueue_current)
        self.cmb_conv_preset.currentIndexChanged.connect(self._sync_convert_choices)
        btn_add_files.clicked.connect(self._browse_conv_files)
        btn_clr.clicked.connect(self._clear_conv_queue)
        btn_start_q.clicked.connect(self._start_convert_queue)
        btn_cancel_q.clicked.connect(self._cancel_convert)
        self.tabs.addTab(w, "Convert")

    def _browse_conv_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add Files to Conversion Queue")
        if paths:
            self._enqueue_paths(paths)

    def _show_hardware(self, avail: dict[str, list[str]]) -> None:
        self._encoders = avail
        self._sync_convert_choices()

    def _sync_convert_choices(self, *_args) -> None:
        """Grey out what this PC or the chosen format cannot do."""
        preset = str(self.cmb_conv_preset.currentData())
        family = {"mp4_h264": "h264", "mp4_av1": "av1", "webm_vp9": "vp9"}.get(preset, "hevc")
        usable = getattr(self, "_encoders", {}).get(family, [])
        for i in range(self.cmb_conv_enc.count()):
            hw = str(self.cmb_conv_enc.itemData(i))
            if hw in _HW_NAMES:
                ok = f"{family}_{hw}" in usable
                note = "" if ok else f" (no {_CODEC_NAMES.get(family, 'VP9')} on this PC)"
                self.cmb_conv_enc.setItemText(i, f"{_HW_NAMES[hw]} graphics{note}")
                self.cmb_conv_enc.model().item(i).setEnabled(ok)
                if not ok and i == self.cmb_conv_enc.currentIndex():
                    self.cmb_conv_enc.setCurrentIndex(0)
        webm = preset == "webm_vp9"
        if webm:
            self.cmb_conv_acodec.setCurrentIndex(self.cmb_conv_acodec.findData("opus"))
        self.cmb_conv_acodec.setEnabled(not webm)
        self.cmb_conv_acodec.setToolTip("WebM files use Opus sound" if webm else "")

    def _enqueue_current(self) -> None:
        if self.current_path:
            self._enqueue_paths([self.current_path])
        else:
            self._say("Nothing is playing. Use Add Files instead.")

    def _enqueue_paths(self, paths: list[str]) -> None:
        have = {self.conv_queue_list.item(i).text() for i in range(self.conv_queue_list.count())}
        new = [p for p in dict.fromkeys(paths) if p not in have and Path(p).is_file()]
        for p in new:
            self.conv_queue_list.addItem(QListWidgetItem(p))
        self._say(f"{len(new)} added to the queue." if new else "Already in the queue.")

    def _clear_conv_queue(self) -> None:
        self.conv_queue_list.clear()
        self._convert_queue.clear()
        self._say("Queue cleared." if self._active_runner is None else "Queue cleared. The file being converted now will still finish.")

    def _cancel_convert(self) -> None:
        if self._active_runner is None:
            self._say("Nothing is running.")
            return
        self._convert_queue.clear()
        self._cancel_active_job()

    def _start_convert_queue(self) -> None:
        if self._active_runner is not None:
            self._say("Wait for the current job to finish, or cancel it.")
            return
        if self.conv_queue_list.count() == 0:
            self._say("Add a file to the queue first.")
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Select Output Folder for Converted Files")
        if not out_dir:
            return
        preset = str(self.cmb_conv_preset.currentData())
        ext = ".mkv" if preset == "mkv_h265" else (".webm" if preset == "webm_vp9" else ".mp4")
        self._convert_queue.clear()
        self._convert_failed.clear()
        taken: set[str] = set()
        for i in range(self.conv_queue_list.count()):
            src = self.conv_queue_list.item(i).text()
            stem, n = f"{Path(src).stem}_converted", 1
            dest = Path(out_dir) / f"{stem}{ext}"
            while dest.exists() or str(dest).lower() in taken:  # never replace an earlier result
                n += 1
                dest = Path(out_dir) / f"{stem} ({n}){ext}"
            taken.add(str(dest).lower())
            out = str(dest)
            spec = ConvertSpec(
                input_path=src,
                output_path=out,
                preset=preset,
                encoder_mode=str(self.cmb_conv_enc.currentData()),
                crf=int(self.spn_crf.value()),
                bitrate=self.edit_bitrate.text().strip(),
                resolution=str(self.cmb_res.currentData()),
                audio_codec=str(self.cmb_conv_acodec.currentData()),
            )
            dur = float(probe_media_file(src).get("duration") or 1.0)
            self._convert_queue.append((spec, dur))
        self._convert_total = len(self._convert_queue)
        self._run_next_in_convert_queue()

    def _run_next_in_convert_queue(self) -> None:
        if not self._convert_queue:
            return
        spec, dur = self._convert_queue.pop(0)
        self._say(f"Converting {self._convert_total - len(self._convert_queue)} of {self._convert_total}: {Path(spec.input_path).name}")
        cmd = build_convert_command(spec)
        self._start_ffmpeg_job(
            cmd,
            dur,
            spec.output_path,
            self.conv_prog,
            "Convert",
            on_done=lambda ok, msg, name=Path(spec.input_path).name: self._after_convert_item(ok, msg, name),
        )

    def _after_convert_item(self, ok: bool, msg: str, name: str) -> None:
        if not ok and msg != "Cancelled":
            self._convert_failed.append(f"{name}: {msg}")
        if self._convert_queue:  # one bad file must not stop the rest
            self._run_next_in_convert_queue()
            return
        if msg == "Cancelled":
            self._say("Conversion cancelled.")
            return
        done = self._convert_total - len(self._convert_failed)
        self._say(f"{done} of {self._convert_total} converted.")
        if ok and self.chk_open_dir.isChecked() and Path(msg).exists():
            subprocess.Popen(["explorer", "/select,", str(Path(msg))])
        if self._convert_failed:
            QMessageBox.warning(self, "Convert", "Could not convert:\n\n" + "\n\n".join(self._convert_failed[:5]))

    # ---------------- EXTRACT AUDIO ----------------

    def _build_extract_tab(self) -> None:
        w = QWidget()
        f = QFormLayout(w)

        self.ext_src = QLineEdit(self.current_path)
        self.ext_src.editingFinished.connect(self._refresh_extract_streams)
        btn_b = QPushButton("Browse...")
        btn_b.clicked.connect(lambda: (self._browse_file(self.ext_src), self._refresh_extract_streams()))
        r1 = QHBoxLayout()
        r1.addWidget(self.ext_src, 1)
        r1.addWidget(btn_b)

        self.cmb_ext_track = QComboBox()
        self.cmb_ext_fmt = QComboBox()
        for val, lbl in (
            ("flac", "FLAC (Lossless)"),
            ("wav", "WAV (24-bit PCM)"),
            ("mp3", "MP3 (V0)"),
            ("aac", "AAC (.m4a)"),
            ("opus", "Opus (.opus)"),
            ("copy", "Stream Copy (Original codec)"),
        ):
            self.cmb_ext_fmt.addItem(lbl, val)

        self.ext_prog = QProgressBar()
        btn_ext = QPushButton("Extract Audio...")
        btn_ext.clicked.connect(self._run_extract)

        f.addRow("Source File:", r1)
        f.addRow("Audio Track:", self.cmb_ext_track)
        f.addRow("Output Format:", self.cmb_ext_fmt)
        f.addRow("Progress:", self.ext_prog)
        f.addRow("", btn_ext)
        self.tabs.addTab(w, "Extract Audio")
        self._refresh_extract_streams()

    def _refresh_extract_streams(self) -> None:
        self.cmb_ext_track.clear()
        src = self.ext_src.text().strip()
        tracks = audio_tracks_of(src) if src and Path(src).is_file() else []
        for idx, label in enumerate(tracks):
            self.cmb_ext_track.addItem(label, idx)
        if not tracks:
            self.cmb_ext_track.addItem("No sound tracks found" if src else "Choose a source file first", None)

    def _run_extract(self) -> None:
        src = self._ready_source(self.ext_src)
        if not src:
            return
        if self.cmb_ext_track.currentData() is None:
            self._refresh_extract_streams()
        if self.cmb_ext_track.currentData() is None:
            self._say("This file has no sound to extract.")
            return
        fmt = str(self.cmb_ext_fmt.currentData())
        ext_map = {"flac": ".flac", "wav": ".wav", "mp3": ".mp3", "aac": ".m4a", "opus": ".opus", "copy": ".mka"}
        default_out = str(Path(src).with_suffix(ext_map.get(fmt, ".flac")))
        out, _ = QFileDialog.getSaveFileName(self, "Save Extracted Audio", default_out)
        if not out:
            return
        out = out if Path(out).suffix else out + ext_map.get(fmt, ".flac")
        if self._is_source(src, out):
            return
        idx = int(self.cmb_ext_track.currentData() or 0)
        dur = float(probe_media_file(src).get("duration") or 1.0)
        cmd = build_extract_audio_command(src, out, idx, fmt)
        self._start_ffmpeg_job(cmd, dur, out, self.ext_prog, "Audio Extraction")

    # ---------------- FRAME COMPARE ----------------

    def _build_compare_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        top_btns = QHBoxLayout()
        btn_pin = QPushButton("Pin Current Frame (A)")
        btn_cap_b = QPushButton("Capture Current Frame (B)")
        btn_file_a = QPushButton("Load File/Image A...")
        btn_file_b = QPushButton("Load File/Image B...")
        btn_psnr = QPushButton("Compute PSNR / SSIM")
        for b in (btn_pin, btn_cap_b, btn_file_a, btn_file_b, btn_psnr):
            top_btns.addWidget(b)
        layout.addLayout(top_btns)

        mode_row = QHBoxLayout()
        self.cmb_cmp_mode = QComboBox()
        for val, lbl in (("wipe", "Split Wipe Slider"), ("difference", "Difference (x3)"), ("heatmap", "Heatmap"), ("blink", "Blink Toggle")):
            self.cmb_cmp_mode.addItem(lbl, val)
        self.sld_wipe = QSlider(Qt.Orientation.Horizontal)
        self.sld_wipe.setRange(0, 100)
        self.sld_wipe.setValue(50)
        self.lbl_metrics = QLabel("PSNR: - | SSIM: -")
        mode_row.addWidget(QLabel("Mode:"))
        mode_row.addWidget(self.cmb_cmp_mode)
        mode_row.addWidget(QLabel("Wipe:"))
        mode_row.addWidget(self.sld_wipe, 1)
        mode_row.addWidget(self.lbl_metrics)
        layout.addLayout(mode_row)

        self.cmp_canvas = _CompareCanvas()
        layout.addWidget(self.cmp_canvas, 1)

        # Synced dual-file jump helper
        sync_row = QHBoxLayout()
        self.spn_cmp_time = QDoubleSpinBox()
        self.spn_cmp_time.setRange(0.0, 86400.0)
        self.spn_cmp_time.setSuffix(" s")
        btn_sync_grab = QPushButton("Extract Synced Frames from Video A & B at Timestamp")
        sync_row.addWidget(QLabel("Synced Timestamp:"))
        sync_row.addWidget(self.spn_cmp_time)
        sync_row.addWidget(btn_sync_grab)
        layout.addLayout(sync_row)

        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(450)
        self._blink_timer.timeout.connect(self.cmp_canvas.toggle_blink)

        btn_pin.clicked.connect(self._pin_current_frame)
        btn_cap_b.clicked.connect(self._capture_cur_b)
        btn_file_a.clicked.connect(lambda: self._load_cmp_source("a"))
        btn_file_b.clicked.connect(lambda: self._load_cmp_source("b"))
        btn_sync_grab.clicked.connect(self._grab_synced_frames)
        btn_psnr.clicked.connect(self._run_psnr_ssim)
        self.cmb_cmp_mode.currentIndexChanged.connect(self._on_cmp_mode_changed)
        self.sld_wipe.valueChanged.connect(lambda v: self.cmp_canvas.set_wipe_ratio(v / 100.0))

        self.tabs.addTab(w, "Frame Compare")

    def _pin_current_frame(self) -> None:
        if self.mpv_ctrl.capture_frame_to_file(self._pinned_frame_path):
            self._cmp_a_path = self._pinned_frame_path
            self._show_compare("Frame A is ready. Now load or capture B.")
        else:
            self._say("Play or pause a video first, then pin its frame.")

    def _capture_cur_b(self) -> None:
        if self.mpv_ctrl.capture_frame_to_file(self._captured_frame_path):
            self._cmp_b_path = self._captured_frame_path
            self._show_compare("Frame B is ready. Now load or pin A.")
        else:
            self._say("Play or pause a video first, then capture its frame.")

    def _show_compare(self, missing: str) -> None:
        self.cmp_canvas.set_images(self._cmp_a_path, self._cmp_b_path)
        both = Path(self._cmp_a_path).is_file() and Path(self._cmp_b_path).is_file()
        self._say("Showing A and B." if both else missing)

    def _load_cmp_source(self, side: str) -> None:
        p, _ = QFileDialog.getOpenFileName(self, f"Select Image or Video ({side.upper()})")
        if not p:
            return
        is_image = Path(p).suffix.lower() in _IMAGE_SUFFIXES
        own = self._pinned_frame_path if side == "a" else self._captured_frame_path
        setattr(self, f"_cmp_src_video_{side}", "" if is_image else p)
        if not is_image and not self._extract_frame_at(p, self.spn_cmp_time.value(), own):
            self._say("RVL could not read a picture from that file at this time. Try another timestamp.")
            return
        setattr(self, f"_cmp_{side}_path", p if is_image else own)
        self._show_compare(f"{side.upper()} is ready. Now load the other one.")

    def _grab_synced_frames(self) -> None:
        va = getattr(self, "_cmp_src_video_a", "")
        vb = getattr(self, "_cmp_src_video_b", "")
        t = self.spn_cmp_time.value()
        if not (va and vb and Path(va).is_file() and Path(vb).is_file()):
            self._say("Load a video as A and another as B first.")
            return
        if not (self._extract_frame_at(va, t, self._pinned_frame_path) and self._extract_frame_at(vb, t, self._captured_frame_path)):
            self._say("One of the videos has no picture at this time. Try an earlier timestamp.")
            return
        self._cmp_a_path, self._cmp_b_path = self._pinned_frame_path, self._captured_frame_path
        self._show_compare("")

    @staticmethod
    def _extract_frame_at(video_path: str, ts: float, out_png: str) -> bool:
        ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
        try:
            Path(out_png).unlink(missing_ok=True)
            subprocess.run(
                [ffmpeg, "-y", "-ss", f"{ts:.3f}", "-i", video_path, "-frames:v", "1", out_png],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return Path(out_png).is_file()

    def _on_cmp_mode_changed(self) -> None:
        mode = str(self.cmb_cmp_mode.currentData())
        self.cmp_canvas.set_mode(mode)
        if mode == "blink":
            self._blink_timer.start()
        else:
            self._blink_timer.stop()

    def _run_psnr_ssim(self) -> None:
        if not (Path(self._cmp_a_path).is_file() and Path(self._cmp_b_path).is_file()):
            self._say("Load both A and B first.")
            return
        res = compute_psnr_ssim(self._cmp_a_path, self._cmp_b_path)
        self.lbl_metrics.setText(f"PSNR: {res['psnr']} dB | SSIM: {res['ssim']}")

    # ---------------- SCREEN RECORDING & CAPTURE DEVICES (STRETCH) ----------------

    def _build_record_capture_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        rec_box = QGroupBox("Screen Recording (Local Desktop / Window / Region)")
        rf = QFormLayout(rec_box)
        self.cmb_rec_mode = QComboBox()
        self.cmb_rec_mode.addItem("Full Screen (gdigrab)", ("desktop", "gdigrab"))
        self.cmb_rec_mode.addItem("Full Screen (DXGI ddagrab)", ("desktop", "ddagrab"))
        self.cmb_rec_mode.addItem("Specific Window Title", ("window", "gdigrab"))
        self.cmb_rec_mode.addItem("Screen Region (X, Y, W, H)", ("region", "gdigrab"))
        self.edit_rec_win = QLineEdit()
        self.edit_rec_win.setPlaceholderText("Part of the window's title (for Window mode)")
        self.edit_rec_reg = QLineEdit("0,0,1280,720")
        self.spn_rec_fps = QSpinBox()
        self.spn_rec_fps.setRange(10, 120)
        self.spn_rec_fps.setValue(30)
        self.cmb_rec_audio = QComboBox()
        self.cmb_rec_audio.addItem("No Audio", "")

        btn_rec_start = QPushButton("Start Recording...")
        self.btn_rec_start = btn_rec_start
        btn_rec_stop = QPushButton("Stop Recording")
        btn_rec_stop.setEnabled(False)
        self.btn_rec_stop = btn_rec_stop
        rec_btns = QHBoxLayout()
        rec_btns.addWidget(btn_rec_start)
        rec_btns.addWidget(btn_rec_stop)
        rec_btns.addStretch(1)

        rf.addRow("Capture Mode:", self.cmb_rec_mode)
        rf.addRow("Window Title:", self.edit_rec_win)
        rf.addRow("Region (x,y,w,h):", self.edit_rec_reg)
        rf.addRow("Frame Rate (FPS):", self.spn_rec_fps)
        rf.addRow("Audio Device:", self.cmb_rec_audio)
        rf.addRow("", rec_btns)
        layout.addWidget(rec_box)

        cap_box = QGroupBox("Webcam & DirectShow Local Capture Devices")
        cf = QFormLayout(cap_box)
        self.cmb_dshow_vid = QComboBox()
        btn_refresh_dev = QPushButton("Refresh Devices")
        btn_play_dev = QPushButton("Play Live in RVL")
        dev_row = QHBoxLayout()
        dev_row.addWidget(self.cmb_dshow_vid, 1)
        dev_row.addWidget(btn_refresh_dev)
        dev_row.addWidget(btn_play_dev)
        cf.addRow("Video Capture Device:", dev_row)
        layout.addWidget(cap_box)
        layout.addStretch(1)

        btn_refresh_dev.clicked.connect(self._refresh_dshow_devices)
        btn_play_dev.clicked.connect(self._play_selected_dshow)
        btn_rec_start.clicked.connect(self._start_recording)
        btn_rec_stop.clicked.connect(self._stop_recording)
        self.cmb_rec_mode.currentIndexChanged.connect(self._sync_rec_fields)
        self._sync_rec_fields()
        self.tabs.addTab(w, "Record / Capture")

    def _sync_rec_fields(self, *_args) -> None:
        mode = self.cmb_rec_mode.currentData()[0]
        self.edit_rec_win.setEnabled(mode == "window")
        self.edit_rec_reg.setEnabled(mode == "region")

    def _refresh_dshow_devices(self) -> None:
        self._in_background(lambda: self._devices_ready.emit(*list_dshow_devices()))

    def _show_devices(self, v_devs: list[str], a_devs: list[str]) -> None:
        self.cmb_dshow_vid.clear()
        if not v_devs:
            self.cmb_dshow_vid.addItem("No cameras or capture cards found", "")
        for vd in v_devs:
            self.cmb_dshow_vid.addItem(vd, vd)
        cur_a = self.cmb_rec_audio.currentData()
        self.cmb_rec_audio.clear()
        self.cmb_rec_audio.addItem("No Audio", "")
        for ad in a_devs:
            self.cmb_rec_audio.addItem(ad, ad)
        if cur_a:
            idx = self.cmb_rec_audio.findData(cur_a)
            if idx >= 0:
                self.cmb_rec_audio.setCurrentIndex(idx)

    def _play_selected_dshow(self) -> None:
        dev = self.cmb_dshow_vid.currentData()
        if not dev:
            self._say("No camera or capture card is connected. Plug one in and press Refresh Devices.")
            return
        self.play_capture_requested.emit(f"av://dshow:video={dev}")

    def _start_recording(self) -> None:
        if self._rec_proc is not None:
            return
        # Check the settings first: recording the whole screen by mistake could capture something private.
        mode, backend = self.cmb_rec_mode.currentData()
        region, title = None, ""
        if mode == "region":
            try:
                x, y, w, h = (int(n.strip()) for n in self.edit_rec_reg.text().split(","))
                region = (x, y, w, h)
            except ValueError:
                pass
            if region is None or region[2] < 16 or region[3] < 16:
                self._say("Enter the region as four numbers: x, y, width, height. For example 0,0,1280,720.")
                return
        elif mode == "window":
            title = find_window_title(self.edit_rec_win.text())
            if not title:
                self._say("No open window has that text in its title.")
                return
        out, _ = QFileDialog.getSaveFileName(self, "Save Screen Recording", "recording.mp4", "MP4 (*.mp4);;MKV (*.mkv)")
        if not out:
            return
        cmd = build_screen_record_command(
            output_path=out,
            mode=mode,
            backend=backend,
            window_title=title,
            region=region,
            fps=int(self.spn_rec_fps.value()),
            audio_device=str(self.cmb_rec_audio.currentData() or ""),
        )
        self._rec_out_path = out
        self._rec_proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._rec_started = time.monotonic()
        self.btn_rec_start.setEnabled(False)
        self.btn_rec_stop.setEnabled(True)
        self._rec_timer.start()
        self._watch_recording()

    def _watch_recording(self) -> None:
        """Show that it is recording, and say so if it stops by itself."""
        proc = self._rec_proc
        if proc is None:
            self._rec_timer.stop()
            return
        if proc.poll() is None:
            secs = int(time.monotonic() - self._rec_started)
            self._say(f"Recording {secs // 60}:{secs % 60:02d}. Press Stop Recording to finish.")
            return
        why = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        self._end_recording()
        self._say("Recording stopped: " + explain_ffmpeg_error(why).splitlines()[0])

    def _end_recording(self) -> None:
        self._rec_proc = None
        self._rec_timer.stop()
        self.btn_rec_start.setEnabled(True)
        self.btn_rec_stop.setEnabled(False)

    def _stop_recording(self) -> None:
        if self._rec_proc is None:
            return
        try:
            if self._rec_proc.stdin:
                self._rec_proc.stdin.write(b"q")
                self._rec_proc.stdin.flush()
            self._rec_proc.wait(timeout=5)
        except Exception:
            self._rec_proc.terminate()
        self._end_recording()
        out = getattr(self, "_rec_out_path", "")
        if out and Path(out).is_file():
            self._say(f"Saved {out}")
            self.job_completed.emit("Screen Recording", out)
        else:
            self._say("The recording could not be saved.")

    # ---------------- SHARED RUNNER ----------------

    @staticmethod
    def _browse_file(edit: QLineEdit) -> bool:
        p, _ = QFileDialog.getOpenFileName(edit.window(), "Select Media File", str(Path(edit.text()).parent) if edit.text() else "")
        if p:
            edit.setText(os.path.normpath(p))
        return bool(p)

    def _start_ffmpeg_job(
        self,
        cmd: list[str],
        dur: float,
        out_path: str,
        bar: QProgressBar,
        title: str,
        on_done=None,
    ) -> None:
        if self._active_runner is not None:
            self._say("Wait for the current job to finish, or cancel it in the Convert tab.")
            return
        bar.setRange(0, 100)
        bar.setValue(0)
        runner = FFmpegJobRunner(cmd, dur, out_path)
        self._active_runner = runner
        runner.signals.progress.connect(lambda pct, txt: bar.setValue(int(round(pct))))

        def _done(ok: bool, msg: str) -> None:
            self._active_runner = None
            bar.setValue(100 if ok else 0)
            if ok:
                self.job_completed.emit(title, msg)
            if on_done:
                on_done(ok, msg)
            elif ok:
                self._say(f"Saved {msg}")
            elif msg == "Cancelled":
                self._say("Cancelled.")
            else:
                QMessageBox.warning(self, title, f"This did not work:\n\n{msg}")

        runner.signals.finished.connect(_done)
        if on_done is None:
            self._say(f"{title} is running...")
        QThreadPool.globalInstance().start(runner)

    def _cancel_active_job(self) -> None:
        if self._active_runner is not None:
            self._active_runner.cancel()
