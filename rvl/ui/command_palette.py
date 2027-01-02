"""Quick Ctrl+K Command Palette for jumping to queued tracks, presets, and player actions."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rvl.ui.tokens import surface


class CommandPaletteDialog(QDialog):
    """Lightweight searchable translucent command palette (Ctrl+K) for RVL."""

    command_selected = Signal(str, object)

    def __init__(self, entries: list[tuple[str, str, str, object]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Command Palette")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(520, 410)
        self._entries = entries  # [(category, label, action_id, payload)]

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        card = QFrame()
        card.setObjectName("PaletteGlassCard")
        card.setStyleSheet(
            f"QFrame#PaletteGlassCard {{ background-color: {surface('rgba(16, 18, 26, 222)')}; }}"
            "QFrame#PaletteGlassCard { border: 1px solid rgba(255, 255, 255, 44); border-radius: 18px; color: #FFFFFF; }"
            "QLineEdit { background-color: rgba(255, 255, 255, 20); border: 1px solid rgba(255, 255, 255, 36); border-radius: 12px; "
            "color: #FFFFFF; font-size: 13px; padding: 9px 12px; }"
            "QListWidget { background: transparent; border: none; color: rgba(255, 255, 255, 232); font-size: 12px; outline: none; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 10px; margin: 1px 0; }"
            "QListWidget::item:selected { background-color: rgba(255, 255, 255, 40); color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 58); }"
            "QScrollBar:vertical { background: transparent; width: 6px; margin: 4px 0; }"
            "QScrollBar::handle:vertical { background: rgba(255, 255, 255, 64); border-radius: 3px; min-height: 20px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Type a track name, EQ preset, or action...")
        self.search.textChanged.connect(self._populate)
        lay.addWidget(self.search)

        self.list_w = QListWidget()
        self.list_w.itemActivated.connect(self._trigger_item)
        self.list_w.itemClicked.connect(self._trigger_item)
        lay.addWidget(self.list_w, 1)

        self._populate("")
        self.search.setFocus()

    def _populate(self, query: str) -> None:
        q = query.strip().lower()
        self.list_w.clear()
        for cat, label, act_id, payload in self._entries:
            if not q or q in label.lower() or q in cat.lower():
                item = QListWidgetItem(f"[{cat}]  {label}")
                item.setData(Qt.ItemDataRole.UserRole, (act_id, payload))
                self.list_w.addItem(item)
        if self.list_w.count() > 0:
            self.list_w.setCurrentRow(0)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            cur = self.list_w.currentItem()
            if cur is not None:
                self._trigger_item(cur)
                return
        elif event.key() == Qt.Key.Key_Down and self.search.hasFocus():
            row = min(self.list_w.count() - 1, max(0, self.list_w.currentRow() + 1))
            self.list_w.setCurrentRow(row)
            return
        elif event.key() == Qt.Key.Key_Up and self.search.hasFocus():
            row = max(0, self.list_w.currentRow() - 1)
            self.list_w.setCurrentRow(row)
            return
        super().keyPressEvent(event)

    def _trigger_item(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            self.command_selected.emit(str(data[0]), data[1])
        self.accept()
