"""AI Subtitles, Live Transcription, Offline Translation & Light Subtitle Editor dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rvl.ai.transcriber import LiveAheadTranscriber, WhisperTranscribeWorker, is_whisper_pack_available
from rvl.ai.translator import NLLB_LANGUAGES, OfflineTranslateWorker, is_nllb_pack_available
from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.mpv_controller import MpvController
from rvl.engine.subtitle_utils import (
    SubtitleSegment,
    format_srt_timestamp,
    parse_srt_segments,
    read_text_auto_encoding,
    segments_to_srt,
    segments_to_vtt,
)


class AISubtitleDialog(QDialog):
    """Offline Whisper STT, live chunked subtitling, NLLB translation (dual subs), and light cue editor."""

    subtitle_generated = Signal(str, bool)  # path, as_secondary
    job_completed = Signal(str, str)

    def __init__(
        self,
        config: AppConfig,
        store: ConfigStore,
        mpv_ctrl: MpvController,
        media_path: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.store = store
        self.mpv_ctrl = mpv_ctrl
        self.media_path = media_path
        self._segments: list[SubtitleSegment] = []
        self._active_worker = None
        self._live_worker: LiveAheadTranscriber | None = None
        self._last_sub_path = ""

        self.setWindowTitle("AI Subtitles & Offline Translation")
        self.resize(840, 640)
        layout = QVBoxLayout(self)

        # Status
        pack_msg = (
            f"AI Pack Ready | Whisper={is_whisper_pack_available()} | CTranslate2/NLLB={is_nllb_pack_available()} | Device={self.config.ai.device}"
        )
        self.lbl_status = QLabel(pack_msg)
        self.lbl_status.setObjectName("BannerInfo")
        layout.addWidget(self.lbl_status)

        # Whisper Speech-to-Text
        stt_box = QGroupBox("Speech-to-Text (faster-whisper, 100% Offline)")
        sf = QFormLayout(stt_box)

        src_row = QHBoxLayout()
        self.edit_media = QLineEdit(media_path)
        btn_m = QPushButton("Browse...")
        btn_m.clicked.connect(self._browse_media)
        src_row.addWidget(self.edit_media, 1)
        src_row.addWidget(btn_m)

        opt_row = QHBoxLayout()
        self.cmb_model = QComboBox()
        for m in ("tiny", "base", "small", "medium", "large-v3"):
            self.cmb_model.addItem(m, m)
        idx = self.cmb_model.findData(self.config.ai.whisper_model)
        if idx >= 0:
            self.cmb_model.setCurrentIndex(idx)

        self.cmb_device = QComboBox()
        self.cmb_device.addItem("CPU (Default)", "cpu")
        self.cmb_device.addItem("CUDA GPU", "cuda")
        didx = self.cmb_device.findData(self.config.ai.device)
        if didx >= 0:
            self.cmb_device.setCurrentIndex(didx)

        self.edit_lang = QLineEdit()
        self.edit_lang.setPlaceholderText("Auto (or e.g. en, ja, es)")
        self.cmb_fmt = QComboBox()
        self.cmb_fmt.addItem("SRT (.srt)", "srt")
        self.cmb_fmt.addItem("WebVTT (.vtt)", "vtt")
        opt_row.addWidget(QLabel("Model:"))
        opt_row.addWidget(self.cmb_model)
        opt_row.addWidget(QLabel("Device:"))
        opt_row.addWidget(self.cmb_device)
        opt_row.addWidget(QLabel("Lang:"))
        opt_row.addWidget(self.edit_lang)
        opt_row.addWidget(QLabel("Format:"))
        opt_row.addWidget(self.cmb_fmt)

        btn_row = QHBoxLayout()
        self.btn_transcribe = QPushButton("Generate Subtitles")
        self.btn_whisper_en = QPushButton("Whisper Translate to English")
        self.btn_live = QPushButton("Start Live Ahead-of-Playhead")
        self.btn_cancel = QPushButton("Cancel")
        btn_row.addWidget(self.btn_transcribe)
        btn_row.addWidget(self.btn_whisper_en)
        btn_row.addWidget(self.btn_live)
        btn_row.addWidget(self.btn_cancel)

        self.prog = QProgressBar()
        self.lbl_prog = QLabel("Idle")

        sf.addRow("Media File:", src_row)
        sf.addRow("Options:", opt_row)
        sf.addRow("Actions:", btn_row)
        sf.addRow("Progress:", self.prog)
        sf.addRow("Status:", self.lbl_prog)
        layout.addWidget(stt_box)

        # Offline Translation (NLLB via CTranslate2 -> Dual Subtitles)
        tr_box = QGroupBox("Offline Subtitle Translation (CTranslate2 NLLB-200 -> Dual Subtitles)")
        tf = QHBoxLayout(tr_box)
        self.cmb_src_lang = QComboBox()
        self.cmb_tgt_lang = QComboBox()
        for code, label in NLLB_LANGUAGES:
            self.cmb_src_lang.addItem(label, code)
            self.cmb_tgt_lang.addItem(label, code)
        self.cmb_tgt_lang.setCurrentIndex(1)
        self.chk_load_dual = QCheckBox("Load as Dual Subtitles")
        self.chk_load_dual.setChecked(True)
        btn_translate = QPushButton("Translate Loaded Cues...")
        tf.addWidget(QLabel("From:"))
        tf.addWidget(self.cmb_src_lang)
        tf.addWidget(QLabel("To:"))
        tf.addWidget(self.cmb_tgt_lang)
        tf.addWidget(self.chk_load_dual)
        tf.addWidget(btn_translate)
        layout.addWidget(tr_box)

        # Light Subtitle Editor
        ed_box = QGroupBox("Light Subtitle Editor (Fix Text / Timing & Export)")
        el = QVBoxLayout(ed_box)
        ed_top = QHBoxLayout()
        btn_load_srt = QPushButton("Open .srt / .vtt...")
        btn_apply_ed = QPushButton("Apply & Reload in Player")
        btn_export_ed = QPushButton("Export As...")
        ed_top.addWidget(btn_load_srt)
        ed_top.addWidget(btn_apply_ed)
        ed_top.addWidget(btn_export_ed)
        ed_top.addStretch(1)
        el.addLayout(ed_top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "Start (s)", "End (s)", "Text"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        el.addWidget(self.table, 1)
        layout.addWidget(ed_box, 1)

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.close)
        layout.addWidget(close_box)

        self.btn_transcribe.clicked.connect(lambda: self._start_whisper("transcribe"))
        self.btn_whisper_en.clicked.connect(lambda: self._start_whisper("translate"))
        self.btn_live.clicked.connect(self._toggle_live)
        self.btn_cancel.clicked.connect(self._cancel_jobs)
        btn_translate.clicked.connect(self._start_translate)
        btn_load_srt.clicked.connect(self._load_subtitle_into_editor)
        btn_apply_ed.clicked.connect(self._apply_editor_changes)
        btn_export_ed.clicked.connect(self._export_editor_subtitles)

    def _models_dir(self) -> Path:
        if self.config.ai.model_dir.strip():
            return Path(self.config.ai.model_dir.strip())
        return self.store.data_dir_for(self.config) / "models"

    def _browse_media(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Video / Audio File")
        if p:
            self.edit_media.setText(p)

    def _start_whisper(self, task: str) -> None:
        media = self.edit_media.text().strip()
        if not media or not Path(media).is_file():
            QMessageBox.warning(self, "AI Subtitles", "Select a valid local video or audio file first.")
            return
        dur = float(self.mpv_ctrl.get_prop("duration", 0.0) or 0.0)
        self._segments.clear()
        self.table.setRowCount(0)
        worker = WhisperTranscribeWorker(
            media_path=media,
            models_dir=self._models_dir(),
            model_id=str(self.cmb_model.currentData()),
            device=str(self.cmb_device.currentData()),
            task=task,
            language=self.edit_lang.text().strip(),
            out_format=str(self.cmb_fmt.currentData()),
            total_duration=dur,
        )
        self._active_worker = worker
        worker.signals.progress.connect(self._on_prog)
        worker.signals.segment_added.connect(self._append_segment_row)
        worker.signals.subtitle_saved.connect(self._on_sub_saved)
        worker.signals.finished.connect(self._on_whisper_done)
        QThreadPool.globalInstance().start(worker)

    def _toggle_live(self) -> None:
        if self._live_worker is not None:
            self._live_worker.cancel_event.set()
            self._live_worker = None
            self.btn_live.setText("Start Live Ahead-of-Playhead")
            return
        media = self.edit_media.text().strip()
        if not media or not Path(media).is_file():
            return
        dur = float(self.mpv_ctrl.get_prop("duration", 60.0) or 60.0)
        worker = LiveAheadTranscriber(
            media_path=media,
            models_dir=self._models_dir(),
            model_id=str(self.cmb_model.currentData()),
            device=str(self.cmb_device.currentData()),
            get_playhead_fn=lambda: float(self.mpv_ctrl.get_prop("time-pos", 0.0) or 0.0),
            total_duration=dur,
            language=self.edit_lang.text().strip(),
        )
        self._live_worker = worker
        self.btn_live.setText("Stop Live Transcription")
        worker.signals.progress.connect(self._on_prog)
        worker.signals.segment_added.connect(self._append_segment_row)
        worker.signals.subtitle_saved.connect(self._on_sub_saved)
        worker.signals.finished.connect(self._on_live_done)
        QThreadPool.globalInstance().start(worker)

    def _cancel_jobs(self) -> None:
        if self._active_worker is not None:
            self._active_worker.cancel_event.set()
        if self._live_worker is not None:
            self._live_worker.cancel_event.set()

    def _on_prog(self, pct: int, msg: str) -> None:
        self.prog.setValue(pct)
        self.lbl_prog.setText(msg)

    def _append_segment_row(self, seg: SubtitleSegment) -> None:
        self._segments.append(seg)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(str(seg.index)))
        self.table.setItem(row, 1, QTableWidgetItem(f"{seg.start:.2f}"))
        self.table.setItem(row, 2, QTableWidgetItem(f"{seg.end:.2f}"))
        self.table.setItem(row, 3, QTableWidgetItem(seg.text))

    def _on_sub_saved(self, path: str) -> None:
        self._last_sub_path = path
        self.subtitle_generated.emit(path, False)

    def _on_whisper_done(self, ok: bool, msg: str) -> None:
        self._active_worker = None
        if ok:
            self.lbl_prog.setText(f"Saved: {msg}")
            self.job_completed.emit("AI Subtitles", msg)
        else:
            self.lbl_prog.setText(f"Error: {msg}")
            QMessageBox.warning(self, "AI Subtitles", msg)

    def _on_live_done(self, ok: bool, msg: str) -> None:
        self._live_worker = None
        self.btn_live.setText("Start Live Ahead-of-Playhead")
        self.lbl_prog.setText(msg)

    def _collect_segments_from_table(self) -> list[SubtitleSegment]:
        out: list[SubtitleSegment] = []
        for r in range(self.table.rowCount()):
            try:
                start = float(self.table.item(r, 1).text())
                end = float(self.table.item(r, 2).text())
            except Exception:
                continue
            txt = self.table.item(r, 3).text() if self.table.item(r, 3) else ""
            out.append(SubtitleSegment(r + 1, max(0.0, start), max(start + 0.1, end), txt))
        return out

    def _start_translate(self) -> None:
        segs = self._collect_segments_from_table()
        if not segs:
            QMessageBox.information(self, "Translate", "Generate or open a subtitle file in the editor first.")
            return
        media = self.edit_media.text().strip() or self._last_sub_path or "subtitle.srt"
        tgt = str(self.cmb_tgt_lang.currentData())
        out_srt = str(Path(media).with_suffix(f".{tgt}.srt"))
        worker = OfflineTranslateWorker(
            segments=segs,
            out_srt_path=out_srt,
            models_dir=self._models_dir(),
            nllb_model_id=self.config.ai.nllb_model,
            src_lang=str(self.cmb_src_lang.currentData()),
            tgt_lang=tgt,
            device=str(self.cmb_device.currentData()),
        )
        self._active_worker = worker
        worker.signals.progress.connect(self._on_prog)
        worker.signals.finished.connect(self._on_translate_done)
        QThreadPool.globalInstance().start(worker)

    def _on_translate_done(self, ok: bool, msg: str) -> None:
        self._active_worker = None
        if ok:
            self.lbl_prog.setText(f"Translated: {msg}")
            self.subtitle_generated.emit(msg, self.chk_load_dual.isChecked())
            self.job_completed.emit("Subtitle Translation", msg)
        else:
            QMessageBox.warning(self, "Offline Translation", msg)

    def _load_subtitle_into_editor(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Open Subtitle", "", "Subtitles (*.srt *.vtt);;All Files (*.*)")
        if not p:
            return
        self._last_sub_path = p
        txt, _enc = read_text_auto_encoding(p)
        segs = parse_srt_segments(txt)
        self._segments = segs
        self.table.setRowCount(0)
        for s in segs:
            self._append_segment_row(s)
        self.lbl_prog.setText(f"Loaded {len(segs)} cues from {Path(p).name}")

    def _apply_editor_changes(self) -> None:
        segs = self._collect_segments_from_table()
        if not segs:
            return
        target = self._last_sub_path or str(Path(self.edit_media.text().strip() or "edited").with_suffix(".edited.srt"))
        Path(target).write_text(segments_to_srt(segs), encoding="utf-8")
        self._last_sub_path = target
        self.subtitle_generated.emit(target, False)
        self.lbl_prog.setText(f"Applied {len(segs)} cues to player")

    def _export_editor_subtitles(self) -> None:
        segs = self._collect_segments_from_table()
        if not segs:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Export Subtitles", "subtitles.srt", "SRT (*.srt);;WebVTT (*.vtt)")
        if not out:
            return
        txt = segments_to_vtt(segs) if out.lower().endswith(".vtt") else segments_to_srt(segs)
        Path(out).write_text(txt, encoding="utf-8")
        self.lbl_prog.setText(f"Exported: {out}")
