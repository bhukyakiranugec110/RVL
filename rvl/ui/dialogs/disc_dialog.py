"""Open Disc (DVD / Blu-ray ISO or VIDEO_TS / BDMV folder) dialog."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class OpenDiscDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open Disc (DVD / Blu-ray)")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        type_row = QHBoxLayout()
        type_row.addWidget(QLabel("Disc Type:"))
        self.type_combo = QComboBox()
        self.type_combo.addItem("Auto-detect (ISO / VIDEO_TS / BDMV)", "auto")
        self.type_combo.addItem("Blu-ray (BDMV / ISO)", "bluray")
        self.type_combo.addItem("DVD (VIDEO_TS / ISO)", "dvd")
        type_row.addWidget(self.type_combo, 1)
        layout.addLayout(type_row)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("ISO or Folder:"))
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Select a .iso file or disc folder...")
        btn_iso = QPushButton("Browse ISO...")
        btn_dir = QPushButton("Browse Folder...")
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(btn_iso)
        path_row.addWidget(btn_dir)
        layout.addLayout(path_row)

        note = QLabel("Local discs, ISO images, and VIDEO_TS / BDMV folders only (no network playback).")
        note.setProperty("quiet", True)
        note.setStyleSheet("font-size: 11px;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        btn_iso.clicked.connect(self._browse_iso)
        btn_dir.clicked.connect(self._browse_folder)

    def _browse_iso(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Disc Image (.iso)", "", "Disc Images (*.iso);;All Files (*.*)"
        )
        if path:
            self.path_edit.setText(path)

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select Disc Folder (VIDEO_TS / BDMV)")
        if path:
            self.path_edit.setText(path)

    def selection(self) -> tuple[str, str]:
        return (str(self.type_combo.currentData()), self.path_edit.text().strip())
