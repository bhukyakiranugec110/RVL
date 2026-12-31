"""About RVL and License / Third-Party Notices dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl import __app_name__, __version__
from rvl.engine.dll_loader import get_resource_path


class AboutDialog(QDialog):
    def __init__(self, mpv_version: str = "", ffmpeg_version: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"About {__app_name__}")
        self.resize(620, 460)
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        icon_lbl = QLabel()
        logo = get_resource_path("assets", "icons", "rvl_256.png")
        if logo.is_file():
            icon_lbl.setPixmap(
                QPixmap(str(logo)).scaled(
                    64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
        header.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        t = QLabel(f"<h2>{__app_name__} v{__version__}</h2>")
        sub = QLabel(
            f"Offline high-fidelity Windows media player (GPLv3)<br>"
            f"Engine: {mpv_version or 'libmpv'} | {ffmpeg_version or 'FFmpeg'} | libplacebo gpu-next<br>"
            f'Download: <a href="https://github.com/bhukyakiranugec110/RVL/releases/latest">GitHub Releases</a>'
            f' &nbsp;|&nbsp; Feedback: <a href="mailto:rvlmediaplayer@gmail.com">rvlmediaplayer@gmail.com</a>'
        )
        sub.setTextFormat(Qt.TextFormat.RichText)
        sub.setOpenExternalLinks(True)
        title_col.addWidget(t)
        title_col.addWidget(sub)
        header.addLayout(title_col, 1)
        layout.addLayout(header)

        tabs = QTabWidget()
        lic_edit = QPlainTextEdit()
        lic_edit.setReadOnly(True)
        lic_path = get_resource_path("LICENSE")
        lic_edit.setPlainText(
            lic_path.read_text(encoding="utf-8", errors="replace")
            if lic_path.is_file()
            else "Licensed under GNU General Public License v3 (GPLv3)."
        )
        tabs.addTab(lic_edit, "License (GPLv3)")

        notices_edit = QPlainTextEdit()
        notices_edit.setReadOnly(True)
        notices_path = get_resource_path("THIRD_PARTY_NOTICES.md")
        notices_edit.setPlainText(
            notices_path.read_text(encoding="utf-8", errors="replace")
            if notices_path.is_file()
            else "Uses libmpv, FFmpeg, libplacebo, libass, libbluray, libdvdnav, Qt/PySide6, and bundled GLSL shaders."
        )
        tabs.addTab(notices_edit, "Third-Party Notices")
        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
