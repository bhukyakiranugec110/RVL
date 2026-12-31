"""Solid-opaque VLC-style dialog asking to set RVL as the default Video & Audio player."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.default_player import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    get_default_player_status,
    open_windows_default_apps_settings,
    register_as_default_player,
    summarize_registered_extensions,
)
from rvl.engine.dll_loader import get_resource_path
from rvl.ui.tokens import ui_font


class DefaultPlayerDialog(QDialog):
    """Prompts the user to register RVL for video & audio files and open Windows Default Apps."""

    def __init__(self, parent: QWidget | None = None, *, show_dont_ask: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("Set RVL as Default Media Player")
        self.setModal(True)
        self.resize(490, 290)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #141720;
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 34);
                border-radius: 12px;
            }
            QLabel { background: transparent; color: #FFFFFF; }
            QCheckBox { color: #E2E8F0; spacing: 8px; background: transparent; font-size: 12.5px; }
            QPushButton {
                background-color: rgba(255, 255, 255, 16);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 34);
                border-radius: 8px;
                padding: 7px 14px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: rgba(255, 255, 255, 28); }
            QPushButton#PrimaryBtn {
                background-color: #2563EB;
                border: 1px solid #60A5FA;
            }
            QPushButton#PrimaryBtn:hover { background-color: #3B82F6; }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        ico_lbl = QLabel()
        ico_path = get_resource_path("assets", "icons", "rvl.ico")
        if ico_path.is_file():
            ico_lbl.setPixmap(QIcon(str(ico_path)).pixmap(28, 28))
            head.addWidget(ico_lbl)
        title = QLabel("Make RVL your default media player?")
        title.setFont(ui_font(15, QFont.Weight.Bold))
        head.addWidget(title, 1)
        root.addLayout(head)

        status = get_default_player_status()
        if status["video_default"] and status["audio_default"]:
            status_txt = "RVL is currently set as default for both Video and Audio files."
        elif status["video_default"]:
            status_txt = "RVL is currently default for Video files. You can also assign Audio files below."
        elif status["audio_default"]:
            status_txt = "RVL is currently default for Audio files. You can also assign Video files below."
        else:
            status_txt = (
                "Register RVL in Windows Default Apps to open your video and music files directly "
                "from File Explorer (just like VLC)."
            )
        desc = QLabel(status_txt)
        desc.setWordWrap(True)
        desc.setStyleSheet("color: rgba(255,255,255,195); font-size: 12px;")
        root.addWidget(desc)

        self.chk_video = QCheckBox(
            f"Video files ({summarize_registered_extensions(VIDEO_EXTENSIONS)})"
        )
        self.chk_video.setChecked(True)
        self.chk_audio = QCheckBox(
            f"Audio files ({summarize_registered_extensions(AUDIO_EXTENSIONS)})"
        )
        self.chk_audio.setChecked(True)
        root.addWidget(self.chk_video)
        root.addWidget(self.chk_audio)

        self.lbl_note = QLabel(
            "Clicking 'Set as Default' registers RVL for your Windows account and opens "
            "Settings → Default apps → RVL so you can confirm in one click."
        )
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setStyleSheet("color: rgba(148,163,184,225); font-size: 11px;")
        root.addWidget(self.lbl_note)

        self._show_dont_ask = bool(show_dont_ask)
        self.chk_dont_ask = QCheckBox("Don't ask again on startup")
        self.chk_dont_ask.setVisible(self._show_dont_ask)
        root.addWidget(self.chk_dont_ask)

        root.addStretch(1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        self.btn_later = QPushButton("Not Now")
        self.btn_later.clicked.connect(self.reject)
        self.btn_apply = QPushButton("Set as Default")
        self.btn_apply.setObjectName("PrimaryBtn")
        self.btn_apply.clicked.connect(self._on_apply)
        btns.addWidget(self.btn_later)
        btns.addWidget(self.btn_apply)
        root.addLayout(btns)

        self.last_message = ""
        self.did_register = False

    def dont_ask_again(self) -> bool:
        return bool(self._show_dont_ask and self.chk_dont_ask.isChecked())

    def _on_apply(self) -> None:
        ok, msg = register_as_default_player(
            include_video=self.chk_video.isChecked(),
            include_audio=self.chk_audio.isChecked(),
        )
        self.last_message = msg
        self.did_register = ok
        if ok:
            open_windows_default_apps_settings()
            self.accept()
        else:
            self.lbl_note.setStyleSheet("color: #FCA5A5; font-size: 11.5px;")
            self.lbl_note.setText(msg)
