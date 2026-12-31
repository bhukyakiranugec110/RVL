"""Media Information dialog showing container, streams, decoder, and HDR metadata."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.ui.seek_slider import format_timestamp


class MediaInfoDialog(QDialog):
    def __init__(self, snapshot: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Media Information")
        self.resize(620, 480)
        layout = QVBoxLayout(self)

        tabs = QTabWidget()

        # General & Metadata tab
        gen_tab = QWidget()
        gen_layout = QVBoxLayout(gen_tab)
        form = QFormLayout()
        path = str(snapshot.get("path") or "")
        fmt = str(snapshot.get("file_format") or "-")
        dur = float(snapshot.get("duration") or 0.0)
        size_bytes = int(snapshot.get("file_size") or 0)
        size_mb = f"{size_bytes / (1024 * 1024):.2f} MB" if size_bytes else "-"
        form.addRow("Path:", QLabel(path or "-"))
        form.addRow("Container:", QLabel(fmt))
        form.addRow("Duration:", QLabel(format_timestamp(dur) if dur else "-"))
        form.addRow("File Size:", QLabel(size_mb))
        gen_layout.addLayout(form)

        meta_box = QGroupBox("Tags / Metadata")
        meta_layout = QVBoxLayout(meta_box)
        meta_edit = QPlainTextEdit()
        meta_edit.setReadOnly(True)
        meta_dict = snapshot.get("metadata") or {}
        if meta_dict:
            meta_edit.setPlainText("\n".join(f"{k}: {v}" for k, v in meta_dict.items()))
        else:
            meta_edit.setPlainText("No metadata tags reported.")
        meta_layout.addWidget(meta_edit)
        gen_layout.addWidget(meta_box, 1)
        tabs.addTab(gen_tab, "General & Tags")

        # Codec & HDR tab
        codec_tab = QWidget()
        codec_layout = QVBoxLayout(codec_tab)
        codec_edit = QPlainTextEdit()
        codec_edit.setReadOnly(True)
        vp = snapshot.get("video_params") or {}
        ap = snapshot.get("audio_params") or {}
        aop = snapshot.get("audio_out_params") or {}
        lines = [
            "=== Video Stream ===",
            f"Codec: {snapshot.get('video_codec') or 'None'}",
            f"Active Decoder: {snapshot.get('hwdec_current') or 'sw'}",
            f"Resolution: {vp.get('w', 0)} x {vp.get('h', 0)} (Display: {vp.get('dw', 0)} x {vp.get('dh', 0)})",
            f"FPS: {float(snapshot.get('fps') or 0.0):.3f} | Dropped Frames: {snapshot.get('drops', 0)}",
            f"Pixel Format: {vp.get('pixelformat', '-')} (hw: {vp.get('hw-pixelformat', '-')})",
            f"Color Primaries: {vp.get('primaries', '-')} | Transfer (TRC): {vp.get('gamma', '-')} | Matrix: {vp.get('colormatrix', '-')}",
            f"Range: {vp.get('colorlevels', '-')} | Chroma Location: {vp.get('chroma-location', '-')}",
            f"HDR Peak (MaxCLL / MaxFALL): {vp.get('max-cll', 0)} / {vp.get('max-fall', 0)} nits",
            f"Mastering Min/Max Luminance: {vp.get('min-luma', '-')} / {vp.get('max-luma', '-')} nits",
            "",
            "=== Audio Stream ===",
            f"Codec: {snapshot.get('audio_codec') or 'None'}",
            f"Source: {ap.get('samplerate', '-')} Hz | {ap.get('channels', '-')} | {ap.get('format', '-')}",
            f"Output: {aop.get('samplerate', '-')} Hz | {aop.get('channels', '-')} | {aop.get('format', '-')}",
            "",
            "=== All Tracks ===",
        ]
        for tr in snapshot.get("tracks") or []:
            lines.append(
                f"  [{tr.get('type')}] #{tr.get('id')} "
                f"codec={tr.get('codec', '-')} lang={tr.get('lang', '-')} "
                f"title={tr.get('title', '-')!r} selected={tr.get('selected', False)}"
            )
        codec_edit.setPlainText("\n".join(lines))
        codec_layout.addWidget(codec_edit)
        tabs.addTab(codec_tab, "Codec & HDR Details")

        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
