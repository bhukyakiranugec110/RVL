"""Media Tools Dialog: Trim, Conversion Queue, Audio Extract, Frame Compare, Screen Record & Capture."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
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
    list_dshow_devices,
)
from rvl.engine.mpv_controller import MpvController
from rvl.storage.thumbnails import probe_media_file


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
        self._cmp_a_path = self._pinned_frame_path
        self._cmp_b_path = str(Path(tempfile.gettempdir()) / "rvl_cur_frame.png")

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

        btn_close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_close.rejected.connect(self.close)
        btn_close.accepted.connect(self.close)
        root.addWidget(btn_close)

    def select_tab(self, idx: int) -> None:
        self.tabs.setCurrentIndex(idx)

    def set_trim_bounds(self, mark_in: float | None, mark_out: float | None, current_path: str) -> None:
        if current_path:
            self.current_path = current_path
            self.trim_src.setText(current_path)
            self.ext_src.setText(current_path)
            self._refresh_extract_streams()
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
        btn_src.clicked.connect(lambda: self._browse_file(self.trim_src))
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

        self.chk_trim_copy = QCheckBox("Fast Stream Copy (-c copy, keyframe accurate)")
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

    def _run_trim(self) -> None:
        src = self.trim_src.text().strip()
        if not src or not Path(src).is_file():
            return
        start = self.spn_in.value()
        end = self.spn_out.value()
        if end <= start:
            QMessageBox.warning(self, "Trim", "Out time must be greater than In time.")
            return
        p = Path(src)
        out, _ = QFileDialog.getSaveFileName(self, "Save Trimmed Video", str(p.with_stem(p.stem + "_trim")))
        if not out:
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

        avail = detect_available_hw_encoders()
        hw_summary = ", ".join(sorted({enc for lst in avail.values() for enc in lst if "_" in enc})) or "None (CPU only)"
        self.cmb_conv_enc = QComboBox()
        self.cmb_conv_enc.addItem(f"Auto (HW if available: {hw_summary})", "auto")
        self.cmb_conv_enc.addItem("Software CPU (libx264/libx265/libsvtav1)", "software")
        for hw in ("nvenc", "qsv", "amf"):
            self.cmb_conv_enc.addItem(f"Force {hw.upper()}", hw)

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

        btn_add_cur.clicked.connect(lambda: self._enqueue_paths([self.current_path] if self.current_path else []))
        btn_add_files.clicked.connect(self._browse_conv_files)
        btn_clr.clicked.connect(self._clear_conv_queue)
        btn_start_q.clicked.connect(self._start_convert_queue)
        btn_cancel_q.clicked.connect(self._cancel_active_job)
        self.tabs.addTab(w, "Convert")

    def _browse_conv_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add Files to Conversion Queue")
        if paths:
            self._enqueue_paths(paths)

    def _enqueue_paths(self, paths: list[str]) -> None:
        for p in paths:
            if p and Path(p).is_file():
                it = QListWidgetItem(p)
                self.conv_queue_list.addItem(it)

    def _clear_conv_queue(self) -> None:
        self.conv_queue_list.clear()
        self._convert_queue.clear()

    def _start_convert_queue(self) -> None:
        if self.conv_queue_list.count() == 0:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Select Output Folder for Converted Files")
        if not out_dir:
            return
        preset = str(self.cmb_conv_preset.currentData())
        ext = ".mkv" if preset == "mkv_h265" else (".webm" if preset == "webm_vp9" else ".mp4")
        self._convert_queue.clear()
        for i in range(self.conv_queue_list.count()):
            src = self.conv_queue_list.item(i).text()
            out = str(Path(out_dir) / f"{Path(src).stem}_converted{ext}")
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
        self._run_next_in_convert_queue()

    def _run_next_in_convert_queue(self) -> None:
        if not self._convert_queue:
            return
        spec, dur = self._convert_queue.pop(0)
        cmd = build_convert_command(spec)
        self._start_ffmpeg_job(
            cmd,
            dur,
            spec.output_path,
            self.conv_prog,
            "Convert",
            on_done=lambda ok, out: self._after_convert_item(ok, out),
        )

    def _after_convert_item(self, ok: bool, out: str) -> None:
        if ok and self._convert_queue:
            self._run_next_in_convert_queue()
        elif ok and self.chk_open_dir.isChecked() and Path(out).exists():
            subprocess.Popen(["explorer", "/select,", str(Path(out))])

    # ---------------- EXTRACT AUDIO ----------------

    def _build_extract_tab(self) -> None:
        w = QWidget()
        f = QFormLayout(w)

        self.ext_src = QLineEdit(self.current_path)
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
        tracks = [t for t in (self.mpv_ctrl.get_prop("track-list", []) or []) if t.get("type") == "audio"]
        if tracks:
            for idx, t in enumerate(tracks):
                self.cmb_ext_track.addItem(
                    f"Track #{t.get('id')} ({t.get('codec', '-')}) [{t.get('lang', '-')}] {t.get('title', '')}",
                    idx,
                )
        else:
            self.cmb_ext_track.addItem("First Audio Stream (0:a:0)", 0)

    def _run_extract(self) -> None:
        src = self.ext_src.text().strip()
        if not src or not Path(src).is_file():
            return
        fmt = str(self.cmb_ext_fmt.currentData())
        ext_map = {"flac": ".flac", "wav": ".wav", "mp3": ".mp3", "aac": ".m4a", "opus": ".opus", "copy": ".mka"}
        default_out = str(Path(src).with_suffix(ext_map.get(fmt, ".flac")))
        out, _ = QFileDialog.getSaveFileName(self, "Save Extracted Audio", default_out)
        if not out:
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
            self.cmp_canvas.set_images(self._cmp_a_path, self._cmp_b_path)

    def _capture_cur_b(self) -> None:
        if self.mpv_ctrl.capture_frame_to_file(self._cmp_b_path):
            self.cmp_canvas.set_images(self._cmp_a_path, self._cmp_b_path)

    def _load_cmp_source(self, side: str) -> None:
        p, _ = QFileDialog.getOpenFileName(self, f"Select Image or Video ({side.upper()})")
        if not p:
            return
        if side == "a":
            self._cmp_src_video_a = p
            if Path(p).suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
                self._cmp_a_path = p
            else:
                self._extract_frame_at(p, self.spn_cmp_time.value(), self._pinned_frame_path)
                self._cmp_a_path = self._pinned_frame_path
        else:
            self._cmp_src_video_b = p
            if Path(p).suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
                self._cmp_b_path = p
            else:
                self._extract_frame_at(p, self.spn_cmp_time.value(), self._cmp_b_path)
        self.cmp_canvas.set_images(self._cmp_a_path, self._cmp_b_path)

    def _grab_synced_frames(self) -> None:
        va = getattr(self, "_cmp_src_video_a", "")
        vb = getattr(self, "_cmp_src_video_b", "")
        t = self.spn_cmp_time.value()
        if va and Path(va).is_file():
            self._extract_frame_at(va, t, self._pinned_frame_path)
            self._cmp_a_path = self._pinned_frame_path
        if vb and Path(vb).is_file():
            self._extract_frame_at(vb, t, self._cmp_b_path)
        self.cmp_canvas.set_images(self._cmp_a_path, self._cmp_b_path)

    @staticmethod
    def _extract_frame_at(video_path: str, ts: float, out_png: str) -> None:
        ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
        subprocess.run(
            [ffmpeg, "-y", "-ss", f"{ts:.3f}", "-i", video_path, "-frames:v", "1", out_png],
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _on_cmp_mode_changed(self) -> None:
        mode = str(self.cmb_cmp_mode.currentData())
        self.cmp_canvas.set_mode(mode)
        if mode == "blink":
            self._blink_timer.start()
        else:
            self._blink_timer.stop()

    def _run_psnr_ssim(self) -> None:
        if not (Path(self._cmp_a_path).is_file() and Path(self._cmp_b_path).is_file()):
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
        self.edit_rec_win.setPlaceholderText("Window title substring (for Window mode)")
        self.edit_rec_reg = QLineEdit("0,0,1280,720")
        self.spn_rec_fps = QSpinBox()
        self.spn_rec_fps.setRange(10, 120)
        self.spn_rec_fps.setValue(30)
        self.cmb_rec_audio = QComboBox()
        self.cmb_rec_audio.addItem("No Audio", "")

        btn_rec_start = QPushButton("Start Recording...")
        btn_rec_stop = QPushButton("Stop Recording")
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
        self._refresh_dshow_devices()
        self.tabs.addTab(w, "Record / Capture")

    def _refresh_dshow_devices(self) -> None:
        v_devs, a_devs = list_dshow_devices()
        self.cmb_dshow_vid.clear()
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
            return
        self.play_capture_requested.emit(f"av://dshow:video={dev}")

    def _start_recording(self) -> None:
        if self._rec_proc is not None and self._rec_proc.poll() is None:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Save Screen Recording", "recording.mp4", "MP4 (*.mp4);;MKV (*.mkv)")
        if not out:
            return
        mode, backend = self.cmb_rec_mode.currentData()
        region = None
        if mode == "region":
            try:
                parts = [int(x.strip()) for x in self.edit_rec_reg.text().split(",")]
                if len(parts) == 4:
                    region = (parts[0], parts[1], parts[2], parts[3])
            except ValueError:
                pass
        cmd = build_screen_record_command(
            output_path=out,
            mode=mode,
            backend=backend,
            window_title=self.edit_rec_win.text().strip(),
            region=region,
            fps=int(self.spn_rec_fps.value()),
            audio_device=str(self.cmb_rec_audio.currentData() or ""),
        )
        self._rec_out_path = out
        self._rec_proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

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
        self._rec_proc = None
        out = getattr(self, "_rec_out_path", "")
        if out and Path(out).is_file():
            self.job_completed.emit("Screen Recording", out)

    # ---------------- SHARED RUNNER ----------------

    @staticmethod
    def _browse_file(edit: QLineEdit) -> None:
        p, _ = QFileDialog.getOpenFileName(None, "Select Media File")
        if p:
            edit.setText(p)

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
            QMessageBox.information(self, "Busy", "Another FFmpeg job is currently running.")
            return
        bar.setRange(0, 100)
        bar.setValue(0)
        runner = FFmpegJobRunner(cmd, dur, out_path)
        self._active_runner = runner
        runner.signals.progress.connect(lambda pct, txt: bar.setValue(int(round(pct))))

        def _done(ok: bool, msg: str) -> None:
            self._active_runner = None
            if ok:
                bar.setValue(100)
                self.job_completed.emit(title, msg)
            else:
                QMessageBox.warning(self, f"{title} Failed", msg)
            if on_done:
                on_done(ok, msg)

        runner.signals.finished.connect(_done)
        QThreadPool.globalInstance().start(runner)

    def _cancel_active_job(self) -> None:
        if self._active_runner is not None:
            self._active_runner.cancel()
