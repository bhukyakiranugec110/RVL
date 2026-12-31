"""Jump to Time dialog (Ctrl+T)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)


def parse_time_input(text: str) -> float | None:
    """Parse HH:MM:SS, MM:SS, or raw seconds into float seconds."""
    s = text.strip()
    if not s:
        return None
    parts = s.split(":")
    try:
        if len(parts) == 1:
            return max(0.0, float(parts[0]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60 + float(parts[1]))
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2]))
    except ValueError:
        return None
    return None


class GoToDialog(QDialog):
    def __init__(self, current_pos: float = 0.0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Jump to Time")
        self.setFixedWidth(320)
        layout = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("Time (HH:MM:SS or sec):"))
        self.edit = QLineEdit()
        h, rem = divmod(int(max(0.0, current_pos)), 3600)
        m, s = divmod(rem, 60)
        self.edit.setText(f"{h:02d}:{m:02d}:{s:02d}")
        self.edit.selectAll()
        row.addWidget(self.edit)
        layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def target_seconds(self) -> float | None:
        return parse_time_input(self.edit.text())
