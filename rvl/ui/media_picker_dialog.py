"""Checkable multi-folder & multi-track media browser dialog."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QDir, QModelIndex, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileSystemModel,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from rvl.playlist.item import AUDIO_EXTENSIONS, MEDIA_EXTENSIONS
from rvl.ui.icons import line_icon
from rvl.ui.tokens import accent_css, small_text, surface


def _norm_path(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


class CheckableFileSystemModel(QFileSystemModel):
    """QFileSystemModel storing checked folder/file paths independently of tree expansion state."""

    checks_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked_raw: dict[str, str] = {}  # norm_path -> canonical raw path
        self._allowed_exts: frozenset[str] = MEDIA_EXTENSIONS

    def set_allowed_extensions(self, exts: Iterable[str]) -> None:
        self._allowed_exts = frozenset(e.lower() for e in exts)
        # Purge checked files that no longer match filter
        to_del = [
            k for k, raw in self._checked_raw.items()
            if os.path.isfile(raw) and Path(raw).suffix.lower() not in self._allowed_exts
        ]
        for k in to_del:
            self._checked_raw.pop(k, None)
        self.layoutChanged.emit()
        self.checks_changed.emit()

    def clear_checks(self) -> None:
        self._checked_raw.clear()
        self.layoutChanged.emit()
        self.checks_changed.emit()

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base = super().flags(index)
        if not index.isValid() or index.column() != 0:
            return base
        path = self.filePath(index)
        if self.isDir(index) or Path(path).suffix.lower() in self._allowed_exts:
            return base | Qt.ItemFlag.ItemIsUserCheckable
        return base

    def _find_checked_ancestor(self, norm: str) -> str | None:
        cur = os.path.dirname(norm)
        while cur and cur != norm:
            if cur in self._checked_raw:
                return cur
            nxt = os.path.dirname(cur)
            if nxt == cur:
                break
            cur = nxt
        return None

    def _has_checked_descendant(self, dir_norm: str) -> bool:
        prefix = dir_norm.rstrip("\\/") + os.sep
        return any(k.startswith(prefix) for k in self._checked_raw)

    def check_state_for_path(self, path: str, *, is_dir: bool) -> Qt.CheckState:
        norm = _norm_path(path)
        if norm in self._checked_raw or self._find_checked_ancestor(norm) is not None:
            return Qt.CheckState.Checked
        if is_dir and self._has_checked_descendant(norm):
            return Qt.CheckState.PartiallyChecked
        return Qt.CheckState.Unchecked

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.CheckStateRole and index.isValid() and index.column() == 0:
            path = self.filePath(index)
            if self.isDir(index) or Path(path).suffix.lower() in self._allowed_exts:
                return self.check_state_for_path(path, is_dir=self.isDir(index)).value
        return super().data(index, role)

    def setData(self, index: QModelIndex, value, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role == Qt.ItemDataRole.CheckStateRole and index.isValid() and index.column() == 0:
            raw_path = os.path.abspath(self.filePath(index))
            norm = _norm_path(raw_path)
            is_dir = self.isDir(index)
            if not is_dir and Path(raw_path).suffix.lower() not in self._allowed_exts:
                return False

            checked = value == Qt.CheckState.Checked or value == Qt.CheckState.Checked.value
            self._apply_check(norm, raw_path, is_dir=is_dir, checked=checked)
            self.checks_changed.emit()
            # Refresh whole tree view cleanly for partial parent states
            self.layoutChanged.emit()
            return True
        return super().setData(index, value, role)

    def _apply_check(self, norm: str, raw_path: str, *, is_dir: bool, checked: bool) -> None:
        prefix = norm.rstrip("\\/") + os.sep
        # Remove any existing descendants regardless
        for k in [k for k in self._checked_raw if k.startswith(prefix)]:
            self._checked_raw.pop(k, None)

        if checked:
            self._checked_raw[norm] = raw_path
            return

        self._checked_raw.pop(norm, None)
        ancestor = self._find_checked_ancestor(norm)
        if ancestor is None:
            return
        # Expand ancestor into explicit siblings excluding deselected branch
        anc_raw = self._checked_raw.pop(ancestor, ancestor)
        target_parts = Path(norm).parts
        anc_parts = Path(ancestor).parts
        cur_dir = anc_raw
        for depth in range(len(anc_parts), len(target_parts)):
            cur_norm_part = _norm_path(os.path.join(*target_parts[: depth + 1]))
            try:
                with os.scandir(cur_dir) as it:
                    for entry in it:
                        enorm = _norm_path(entry.path)
                        if enorm == cur_norm_part:
                            continue
                        if entry.is_dir(follow_symlinks=False) or Path(entry.name).suffix.lower() in self._allowed_exts:
                            self._checked_raw[enorm] = os.path.abspath(entry.path)
            except OSError:
                break
            cur_dir = os.path.join(*target_parts[: depth + 1])

    def checked_entries_summary(self) -> tuple[int, int]:
        folders = sum(1 for raw in self._checked_raw.values() if os.path.isdir(raw))
        files = sum(1 for raw in self._checked_raw.values() if os.path.isfile(raw))
        return folders, files

    def collect_media_files(self, *, include_subfolders: bool = True) -> list[str]:
        """Collect all checked files and media files inside checked folders in natural sorted order."""
        seen: set[str] = set()
        out: list[str] = []

        def _add(p: str) -> None:
            np = _norm_path(p)
            if np not in seen and Path(p).suffix.lower() in self._allowed_exts:
                seen.add(np)
                out.append(os.path.abspath(p))

        for _norm, raw in sorted(self._checked_raw.items(), key=lambda kv: kv[1].lower()):
            if os.path.isfile(raw):
                _add(raw)
            elif os.path.isdir(raw):
                if include_subfolders:
                    for root, dirnames, filenames in os.walk(raw):
                        dirnames.sort(key=str.lower)
                        for fn in sorted(filenames, key=str.lower):
                            _add(os.path.join(root, fn))
                else:
                    try:
                        with os.scandir(raw) as it:
                            files = sorted((e.path for e in it if e.is_file()), key=str.lower)
                        for fp in files:
                            _add(fp)
                    except OSError:
                        pass
        return out


class MediaPickerDialog(QDialog):
    """Multi-folder & multi-track picker allowing simultaneous selection across folders/drives."""

    def __init__(self, initial_dir: str = "", *, audio_only_default: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Browse Multiple Folders & Tracks — RVL")
        self.resize(880, 580)
        self.selected_paths: list[str] = []
        self.selected_action: str = "enqueue"  # "play_now" | "play_next" | "enqueue"

        self.setStyleSheet(
            f"QDialog {{ background-color: {surface('rgba(12, 14, 22, 236)', 0.5)}; color: #FFFFFF; }}"
            "QLabel { color: rgba(255, 255, 255, 224); }"
            "QLineEdit, QComboBox { background-color: rgba(255, 255, 255, 16); border: 1px solid rgba(255, 255, 255, 36); border-radius: 10px; padding: 6px 10px; color: #FFFFFF; }"
            "QTreeView, QListWidget { background-color: rgba(255, 255, 255, 12); border: 1px solid rgba(255, 255, 255, 30); border-radius: 14px; color: #FFFFFF; }"
            "QPushButton { background-color: rgba(255, 255, 255, 20); border: 1px solid rgba(255, 255, 255, 36); border-radius: 12px; color: #FFFFFF; padding: 7px 14px; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(255, 255, 255, 38); }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Top Bar: Quick Path Jump + Filter
        top = QHBoxLayout()
        top.setSpacing(8)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Enter folder path (e.g. D:\\Music) and press Enter...")
        self.path_edit.returnPressed.connect(self._jump_to_typed_path)

        self.cmb_filter = QComboBox()
        self.cmb_filter.addItems(["Audio Files Only", "All Media (Audio + Video)"])
        self.cmb_filter.setCurrentIndex(0 if audio_only_default else 1)
        self.cmb_filter.currentIndexChanged.connect(self._on_filter_changed)

        self.chk_subfolders = QCheckBox("Include Subfolders")
        self.chk_subfolders.setChecked(True)

        self.btn_clear = QPushButton("Clear Checks")
        self.btn_clear.clicked.connect(lambda: self.model.clear_checks())

        top.addWidget(QLabel("Path:"))
        top.addWidget(self.path_edit, 1)
        top.addWidget(self.cmb_filter)
        top.addWidget(self.chk_subfolders)
        top.addWidget(self.btn_clear)
        root.addLayout(top)

        # Body: Quick Places Sidebar + Checkable Tree
        body = QHBoxLayout()
        body.setSpacing(10)

        self.places_list = QListWidget()
        self.places_list.setFixedWidth(180)
        self._populate_places()
        self.places_list.itemClicked.connect(self._on_place_clicked)
        body.addWidget(self.places_list)

        self.model = CheckableFileSystemModel(self)
        self.model.setRootPath("")
        self.model.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives)
        self.model.set_allowed_extensions(AUDIO_EXTENSIONS if audio_only_default else MEDIA_EXTENSIONS)
        self.model.checks_changed.connect(self._update_summary)

        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.tree.setColumnWidth(0, 380)
        self.tree.setColumnWidth(1, 80)
        self.tree.setColumnWidth(2, 90)
        body.addWidget(self.tree, 1)
        root.addLayout(body, 1)

        # Navigate initially
        start_dir = initial_dir if (initial_dir and Path(initial_dir).is_dir()) else str(Path.home() / "Music")
        if not Path(start_dir).is_dir():
            start_dir = str(Path.home())
        self._focus_path(start_dir)

        # Bottom summary & actions
        bot = QHBoxLayout()
        bot.setSpacing(8)
        self.lbl_summary = QLabel("Check multiple folders or individual tracks above")
        self.lbl_summary.setStyleSheet(f"color: {small_text('#7DD3FC')}; font-weight: 600;")

        self.btn_play_now = QPushButton("Play Now (Replace Queue)")
        self.btn_play_now.setIcon(line_icon("play", 15, "#FFFFFF"))
        self.btn_play_now.setIconSize(QSize(15, 15))
        self.btn_play_now.setStyleSheet(
            f"QPushButton {{ background-color: {accent_css(82)}; "
            "border-color: rgba(255,255,255,95); color: #FFFFFF; border-radius: 14px; }"
            f"QPushButton:hover {{ background-color: {accent_css(130)}; }}"
        )
        self.btn_play_next = QPushButton("Play Next")
        self.btn_play_next.setIcon(line_icon("next", 14, "#FFFFFF"))
        self.btn_play_next.setIconSize(QSize(14, 14))
        self.btn_enqueue = QPushButton("+ Add to Queue")
        self.btn_cancel = QPushButton("Cancel")

        self.btn_play_now.clicked.connect(lambda: self._finish("play_now"))
        self.btn_play_next.clicked.connect(lambda: self._finish("play_next"))
        self.btn_enqueue.clicked.connect(lambda: self._finish("enqueue"))
        self.btn_cancel.clicked.connect(self.reject)

        bot.addWidget(self.lbl_summary, 1)
        bot.addWidget(self.btn_enqueue)
        bot.addWidget(self.btn_play_next)
        bot.addWidget(self.btn_play_now)
        bot.addWidget(self.btn_cancel)
        root.addLayout(bot)
        self._update_summary()

    def _populate_places(self) -> None:
        home = Path.home()
        candidates = [
            ("Music", str(home / "Music"), "songs"),
            ("Downloads", str(home / "Downloads"), "folder"),
            ("Videos", str(home / "Videos"), "video"),
            ("Desktop", str(home / "Desktop"), "albums"),
        ]
        for label, path, ico_name in candidates:
            if Path(path).is_dir():
                it = QListWidgetItem(label)
                it.setIcon(line_icon(ico_name, 15, "#FFFFFF"))
                it.setData(Qt.ItemDataRole.UserRole, path)
                self.places_list.addItem(it)
        for drive in QDir.drives():
            dp = drive.absoluteFilePath()
            it = QListWidgetItem(dp)
            it.setIcon(line_icon("folder", 15, "#FFFFFF"))
            it.setData(Qt.ItemDataRole.UserRole, dp)
            self.places_list.addItem(it)

    def _on_place_clicked(self, item: QListWidgetItem) -> None:
        path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if path:
            self._focus_path(path)

    def _focus_path(self, path: str) -> None:
        p = os.path.abspath(path)
        self.path_edit.setText(p)
        idx = self.model.index(p)
        if idx.isValid():
            self.tree.scrollTo(idx)
            self.tree.expand(idx)
            self.tree.setCurrentIndex(idx)

    def _jump_to_typed_path(self) -> None:
        raw = self.path_edit.text().strip().strip('"')
        if raw and Path(raw).exists():
            self._focus_path(raw)

    def _on_filter_changed(self, index: int) -> None:
        exts = AUDIO_EXTENSIONS if index == 0 else MEDIA_EXTENSIONS
        self.model.set_allowed_extensions(exts)

    def _update_summary(self) -> None:
        folders, files = self.model.checked_entries_summary()
        has_any = (folders + files) > 0
        if has_any:
            self.lbl_summary.setText(f"Checked: {folders} folder(s), {files} individual track(s)")
        else:
            self.lbl_summary.setText("Check one or more folders or individual tracks above")
        for b in (self.btn_play_now, self.btn_play_next, self.btn_enqueue):
            b.setEnabled(has_any)

    def _finish(self, action: str) -> None:
        self.selected_paths = self.model.collect_media_files(include_subfolders=self.chk_subfolders.isChecked())
        self.selected_action = action
        if self.selected_paths:
            self.accept()
        else:
            self.lbl_summary.setText("No playable media files found inside the checked selection.")
