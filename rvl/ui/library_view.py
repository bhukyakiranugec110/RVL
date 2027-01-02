"""Local Media Library view: watched folders, folder browser, search/sort/filters, cards, Continue Watching, Favourites, History."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime

import os

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap, QPixmapCache
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from rvl.config.settings import AppConfig, ConfigStore
from rvl.storage.database import RvlDatabase
from rvl.storage.thumbnails import LibraryScanWorker
from rvl.ui.icons import line_icon
from rvl.ui.liquid_glass import ElidedLabel
from rvl.ui.seek_slider import format_timestamp


class LibraryView(QWidget):
    """Local-only media library with background thumbnailing, history, continue watching, and favourites."""

    play_requested = Signal(str, float)  # path, resume_pos
    add_to_playlist_requested = Signal(str)
    play_batch_requested = Signal(list)
    play_next_batch_requested = Signal(list)
    enqueue_batch_requested = Signal(list)
    browse_folders_requested = Signal()
    now_playing_requested = Signal()
    scan_updated = Signal(int, int)  # files done, files in total; (0, 0) when finished
    reset_file_settings_requested = Signal(str)

    def __init__(self, db: RvlDatabase, store: ConfigStore, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.store = store
        self.config = config
        self._scan_worker: LibraryScanWorker | None = None
        self._active_section = "all"  # all | continue | favorites | history

        layout = QVBoxLayout(self)
        self._root_layout = layout
        layout.setContentsMargins(10, 10, 10, 78)
        layout.setSpacing(8)

        # Top toolbar: search, media filter, sort, filters, scan, multi-picker
        top_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search local library by title, artist, album, or path...")
        self.search_edit.setClearButtonEnabled(True)

        self.cmb_media_type = QComboBox()
        for val, lbl in (
            ("", "Type: All Media"),
            ("audio", "Type: Music / Audio"),
            ("video", "Type: Videos"),
            ("lyrics", "Type: With Lyrics"),
        ):
            self.cmb_media_type.addItem(lbl, val)

        self.cmb_sort = QComboBox()
        for val, lbl in (
            ("name", "Sort: Name"),
            ("artist", "Sort: Artist"),
            ("album", "Sort: Album"),
            ("date_added", "Sort: Date Added"),
            ("date_modified", "Sort: Date Modified"),
            ("duration", "Sort: Duration"),
            ("size", "Sort: Size"),
            ("resolution", "Sort: Resolution"),
        ):
            self.cmb_sort.addItem(lbl, val)
        self.chk_desc = QCheckBox("Desc")
        self.chk_fav_only = QCheckBox("Favourites")
        self.chk_unwatched = QCheckBox("Unwatched")
        self.btn_scan = QPushButton("Scan Folders")
        self.btn_cancel_scan = QPushButton("Cancel")
        self.btn_cancel_scan.setVisible(False)
        self.btn_browse_multi = QPushButton("Folders / Tracks...")
        self.btn_browse_multi.setIcon(line_icon("folder", 14, "#FFFFFF"))
        self.btn_browse_multi.setToolTip("Browse and check multiple folders or individual tracks to queue")

        top_row.addWidget(self.search_edit, 2)
        top_row.addWidget(self.cmb_media_type)
        top_row.addWidget(self.cmb_sort)
        top_row.addWidget(self.btn_browse_multi)
        top_row.addWidget(self.btn_scan)
        top_row.addWidget(self.btn_cancel_scan)
        layout.addLayout(top_row)

        batch_row = QHBoxLayout()
        self.lbl_sel_count = ElidedLabel("Tip: Ctrl/Shift-click multiple tracks or folders to queue together")
        self.lbl_sel_count.setProperty("quiet", True)
        self.lbl_sel_count.setStyleSheet("font-size: 11px;")
        self.btn_batch_play = QPushButton("Play Selected")
        self.btn_batch_play.setIcon(line_icon("play", 14, "#FFFFFF"))
        self.btn_batch_next = QPushButton("Play Next")
        self.btn_batch_next.setIcon(line_icon("next", 14, "#FFFFFF"))
        self.btn_batch_queue = QPushButton("+ Add Selected to Queue")
        for b in (self.btn_batch_play, self.btn_batch_next, self.btn_batch_queue):
            b.setEnabled(False)
        batch_row.addWidget(self.lbl_sel_count, 1)
        batch_row.addWidget(self.chk_desc)
        batch_row.addWidget(self.chk_fav_only)
        batch_row.addWidget(self.chk_unwatched)
        batch_row.addWidget(self.btn_batch_play)
        batch_row.addWidget(self.btn_batch_next)
        batch_row.addWidget(self.btn_batch_queue)
        layout.addLayout(batch_row)

        self.scan_progress = QProgressBar()
        self.scan_progress.setVisible(False)
        self.scan_progress.setTextVisible(True)
        layout.addWidget(self.scan_progress)

        # Main split: left sidebar (sections + watched folders), right grid/cards
        split = QSplitter(Qt.Orientation.Horizontal)
        left_w = QWidget()
        left_w.setMaximumWidth(260)
        ll = QVBoxLayout(left_w)
        ll.setContentsMargins(0, 0, 0, 0)

        self.section_list = QListWidget()
        self.section_list.setMaximumHeight(130)
        for sec_id, sec_lbl, ico_name in (
            ("all", "All Library Media", "albums"),
            ("continue", "Continue Watching (5%–95%)", "play_circle"),
            ("favorites", "Favourites", "heart"),
            ("history", "Recently Played / History", "songs"),
        ):
            it = QListWidgetItem(sec_lbl)
            it.setIcon(line_icon(ico_name, 14, "#FFFFFF"))
            it.setData(Qt.ItemDataRole.UserRole, sec_id)
            self.section_list.addItem(it)
        self.section_list.setCurrentRow(0)
        self.btn_now_playing = QPushButton("Back to Now Playing")
        self.btn_now_playing.setIcon(line_icon("back", 14, "#FFFFFF"))
        self.btn_now_playing.clicked.connect(self.now_playing_requested.emit)
        self.btn_now_playing.hide()
        ll.addWidget(self.btn_now_playing)
        ll.addWidget(QLabel("Views:"))
        ll.addWidget(self.section_list)

        ll.addWidget(QLabel("Watched Folders:"))
        f_hdr = QHBoxLayout()
        btn_add_f = QPushButton("Add")
        btn_add_f.setToolTip("Watch another folder")
        btn_rem_f = QPushButton("Remove")
        btn_rem_f.setToolTip("Stop watching the selected folder")
        f_hdr.addWidget(btn_add_f)
        f_hdr.addWidget(btn_rem_f)
        ll.addLayout(f_hdr)

        self.folder_list = QListWidget()
        self.folder_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        ll.addWidget(self.folder_list, 1)
        split.addWidget(left_w)

        # Right side: cards list (IconMode)
        self.cards_list = QListWidget()
        self.cards_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.cards_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.cards_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cards_list.setIconSize(QSize(220, 124))
        self.cards_list.setGridSize(QSize(244, 194))
        self.cards_list.setWordWrap(True)
        self.cards_list.setStyleSheet(
            "QListWidget { border-radius: 18px; padding: 8px; }"
            "QListWidget::item { border-radius: 16px; padding: 6px; margin: 4px; }"
        )
        self.cards_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        split.addWidget(self.cards_list)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)

        # Coalesces bursts of refresh requests (search keystrokes, per-file scan
        # results) into a single DB query + card rebuild.
        self._refresh_debounce = QTimer(self)
        self._refresh_debounce.setSingleShot(True)
        self._refresh_debounce.timeout.connect(self.refresh_cards)
        # Default QPixmapCache is ~10 MB (≈40 card thumbs); give the library room.
        if QPixmapCache.cacheLimit() < 64 * 1024:
            QPixmapCache.setCacheLimit(64 * 1024)

        # Signals
        self.search_edit.textChanged.connect(lambda _t: self.schedule_refresh(180))
        self.cmb_media_type.currentIndexChanged.connect(self.refresh_cards)
        self.cmb_sort.currentIndexChanged.connect(self.refresh_cards)
        self.chk_desc.toggled.connect(self.refresh_cards)
        self.chk_fav_only.toggled.connect(self.refresh_cards)
        self.chk_unwatched.toggled.connect(self.refresh_cards)
        self.section_list.currentItemChanged.connect(self._on_section_changed)
        self.folder_list.itemSelectionChanged.connect(self.refresh_cards)
        self.cards_list.itemSelectionChanged.connect(self._update_batch_bar)
        self.btn_browse_multi.clicked.connect(self.browse_folders_requested.emit)
        self.btn_batch_play.clicked.connect(lambda: self._emit_selected_batch("play"))
        self.btn_batch_next.clicked.connect(lambda: self._emit_selected_batch("next"))
        self.btn_batch_queue.clicked.connect(lambda: self._emit_selected_batch("queue"))
        btn_add_f.clicked.connect(self._add_watched_folder)
        btn_rem_f.clicked.connect(self._remove_watched_folder)
        self.btn_rem_f = btn_rem_f
        self.folder_list.itemSelectionChanged.connect(self._sync_folder_buttons)
        self.btn_scan.clicked.connect(self.start_scan)
        self.btn_cancel_scan.clicked.connect(self.cancel_scan)
        self.cards_list.itemDoubleClicked.connect(self._on_card_double_clicked)
        self.cards_list.customContextMenuRequested.connect(self._show_card_context_menu)

        self.refresh_folders()
        self.refresh_cards()

    def refresh_folders(self) -> None:
        self.folder_list.clear()
        all_it = QListWidgetItem("All Folders")
        all_it.setData(Qt.ItemDataRole.UserRole, "")
        self.folder_list.addItem(all_it)
        for f in self.db.list_watched_folders():
            it = QListWidgetItem(Path(f["path"]).name or f["path"])
            it.setToolTip(f["path"])
            it.setData(Qt.ItemDataRole.UserRole, f)
            self.folder_list.addItem(it)
        self.folder_list.setCurrentRow(0)
        self._sync_folder_buttons()

    def _sync_folder_buttons(self) -> None:
        """Remove and Scan need a folder to work on."""
        it = self.folder_list.currentItem()
        self.btn_rem_f.setEnabled(it is not None and isinstance(it.data(Qt.ItemDataRole.UserRole), dict))
        has_folders = self.folder_list.count() > 1
        self.btn_scan.setEnabled(has_folders and self._scan_worker is None)
        self.btn_scan.setToolTip("" if has_folders else "Add a folder first")

    def _add_watched_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add Watched Library Folder")
        if folder:
            self.db.add_watched_folder(folder, recursive=self.config.playlist.recursive_folder)
            self.refresh_folders()
            self.start_scan()

    def _remove_watched_folder(self) -> None:
        it = self.folder_list.currentItem()
        data = it.data(Qt.ItemDataRole.UserRole) if it else None
        if isinstance(data, dict) and "id" in data:
            self.db.remove_watched_folder(int(data["id"]))
            self.refresh_folders()
            self.refresh_cards()

    def start_scan(self) -> None:
        if self._scan_worker is not None:
            return
        data_dir = self.store.data_dir_for(self.config)
        worker = LibraryScanWorker(
            db=self.db,
            data_dir=data_dir,
            generate_sprites=not self.config.interface.private_mode,
            private_mode=self.config.interface.private_mode,
        )
        self._scan_worker = worker
        self.scan_progress.setVisible(True)
        self.scan_progress.setRange(0, 100)
        self.scan_progress.setValue(0)
        self.btn_scan.setEnabled(False)
        self.btn_cancel_scan.setVisible(True)

        worker.signals.progress.connect(self._on_scan_progress)
        worker.signals.item_ready.connect(lambda _: self.schedule_refresh(600))
        worker.signals.finished.connect(self._on_scan_finished)
        QThreadPool.globalInstance().start(worker)

    def cancel_scan(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.cancel_event.set()

    def _on_scan_progress(self, done: int, total: int, name: str) -> None:
        if total > 0:
            self.scan_progress.setMaximum(total)
            self.scan_progress.setValue(done)
        self.scan_progress.setFormat(f"Scanning {done}/{total}: {name}")
        self.scan_updated.emit(done, max(1, total))

    def schedule_refresh(self, delay_ms: int = 150) -> None:
        """Debounced refresh_cards(); repeated calls within *delay_ms* collapse into one."""
        if not self._refresh_debounce.isActive():
            self._refresh_debounce.start(max(0, int(delay_ms)))

    def _on_scan_finished(self) -> None:
        self._refresh_debounce.stop()
        self._scan_worker = None
        self.scan_progress.setVisible(False)
        self._sync_folder_buttons()
        self.btn_cancel_scan.setVisible(False)
        self.refresh_cards()
        self.scan_updated.emit(0, 0)

    def _on_section_changed(self, cur: QListWidgetItem | None) -> None:
        if cur:
            self._active_section = str(cur.data(Qt.ItemDataRole.UserRole))
            self.refresh_cards()

    def refresh_cards(self) -> None:
        self._refresh_debounce.stop()
        # Suspend repaint/relayout while rebuilding; one layout pass at the end
        # instead of one per inserted card.
        self.cards_list.setUpdatesEnabled(False)
        try:
            self._rebuild_cards()
        finally:
            self.cards_list.setUpdatesEnabled(True)

    def _rebuild_cards(self) -> None:
        self.cards_list.clear()
        search = self.search_edit.text().strip().lower()

        if self._active_section == "continue":
            entries = self.db.get_continue_watching(limit=50)
            for e in entries:
                if search and search not in e.title.lower() and search not in e.path.lower():
                    continue
                pct = int(round((e.position / e.duration) * 100)) if e.duration > 0 else 0
                fav_tag = " [Fav]" if e.is_favorite else ""
                lbl = f"{e.title}{fav_tag}\n{pct}% • {format_timestamp(e.position)} / {format_timestamp(e.duration)}"
                self._add_card_item(e.path, lbl, e.thumb_path, e.position, e.is_favorite)
            return

        if self._active_section == "history":
            entries = self.db.get_recent_history(limit=80)
            for e in entries:
                if search and search not in e.title.lower() and search not in e.path.lower():
                    continue
                when = datetime.fromtimestamp(e.played_at).strftime("%Y-%m-%d %H:%M")
                fav_tag = " [Fav]" if e.is_favorite else ""
                lbl = f"{e.title}{fav_tag}\n{when} • {format_timestamp(e.position)}"
                self._add_card_item(e.path, lbl, e.thumb_path, e.position, e.is_favorite)
            return

        selected_folders: list[str] = []
        for f_item in self.folder_list.selectedItems():
            fdata = f_item.data(Qt.ItemDataRole.UserRole)
            if isinstance(fdata, dict) and fdata.get("path"):
                selected_folders.append(str(fdata["path"]))
        if not selected_folders:
            f_item = self.folder_list.currentItem()
            if f_item:
                fdata = f_item.data(Qt.ItemDataRole.UserRole)
                if isinstance(fdata, dict) and fdata.get("path"):
                    selected_folders.append(str(fdata["path"]))

        mtype_val = str(self.cmb_media_type.currentData() or "")
        media_filter = "audio" if mtype_val in ("audio", "lyrics") else mtype_val
        has_lyrics_only = mtype_val == "lyrics"
        sort_by = str(self.cmb_sort.currentData() or "name")
        fav_only = self.chk_fav_only.isChecked() or self._active_section == "favorites"

        if len(selected_folders) > 1:
            seen_paths: set[str] = set()
            records = []
            for fp in selected_folders:
                for rec in self.db.query_library_items(
                    search=search,
                    sort_by=sort_by,
                    sort_desc=self.chk_desc.isChecked(),
                    favorites_only=fav_only,
                    unwatched_only=self.chk_unwatched.isChecked(),
                    folder_prefix=fp,
                    media_type_filter=media_filter,
                    has_lyrics_only=has_lyrics_only,
                ):
                    if rec.path not in seen_paths:
                        seen_paths.add(rec.path)
                        records.append(rec)
        else:
            records = self.db.query_library_items(
                search=search,
                sort_by=sort_by,
                sort_desc=self.chk_desc.isChecked(),
                favorites_only=fav_only,
                unwatched_only=self.chk_unwatched.isChecked(),
                folder_prefix=selected_folders[0] if selected_folders else "",
                media_type_filter=media_filter,
                has_lyrics_only=has_lyrics_only,
            )

        for rec in records:
            badges: list[str] = []
            if rec.is_favorite:
                badges.append("Fav")
            if rec.has_lyrics:
                badges.append("Lyrics")
            badge_str = f" · {' • '.join(badges)}" if badges else ""
            dur = format_timestamp(rec.duration) if rec.duration > 0 else "--:--"
            if rec.media_type == "audio":
                sub_parts = [p for p in (rec.artist or "", rec.album or "", dur, rec.codec or "") if p]
                lbl = f"{rec.title}\n" + " • ".join(sub_parts[:3]) + badge_str
            else:
                res = f"{rec.height}p" if rec.height > 0 else rec.media_type.upper()
                lbl = f"{rec.title}\n{res} • {dur} • {rec.codec or '-'}{badge_str}"
            self._add_card_item(rec.path, lbl, rec.thumb_path, rec.last_position, rec.is_favorite)
        self._update_batch_bar()

    def _add_card_item(self, path: str, label: str, thumb_path: str, resume_pos: float, is_fav: bool) -> None:
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, {"path": path, "resume": resume_pos, "fav": is_fav})
        item.setToolTip(path)
        pm = self._load_thumb(thumb_path) if thumb_path else None
        if pm is not None:
            item.setIcon(QIcon(pm))
        self.cards_list.addItem(item)

    @staticmethod
    def _load_thumb(thumb_path: str) -> QPixmap | None:
        """Decode a card thumbnail once and reuse it from QPixmapCache (keyed by path + mtime)."""
        try:
            st = os.stat(thumb_path)
        except OSError:
            return None
        key = f"rvl-libthumb:{thumb_path}:{st.st_mtime_ns}:{st.st_size}"
        pm = QPixmap()
        if QPixmapCache.find(key, pm) and not pm.isNull():
            return pm
        pm = QPixmap(thumb_path)
        if pm.isNull():
            return None
        QPixmapCache.insert(key, pm)
        return pm

    def _on_card_double_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, dict):
            self.play_requested.emit(str(data["path"]), float(data.get("resume", 0.0)))

    def apply_section_filter(self, mode: str) -> None:
        """Jump directly to Music All/Albums/Artists/Favorites filter from Music Sidebar."""
        self.section_list.setCurrentRow(0)
        if mode == "favorites":
            self.section_list.setCurrentRow(2)
            idx = self.cmb_media_type.findData("audio")
            if idx >= 0:
                self.cmb_media_type.setCurrentIndex(idx)
        elif mode == "video":
            idx = self.cmb_media_type.findData("video")
            if idx >= 0:
                self.cmb_media_type.setCurrentIndex(idx)
        elif mode == "albums":
            idx = self.cmb_media_type.findData("audio")
            if idx >= 0:
                self.cmb_media_type.setCurrentIndex(idx)
            sidx = self.cmb_sort.findData("album")
            if sidx >= 0:
                self.cmb_sort.setCurrentIndex(sidx)
        elif mode == "artists":
            idx = self.cmb_media_type.findData("audio")
            if idx >= 0:
                self.cmb_media_type.setCurrentIndex(idx)
            sidx = self.cmb_sort.findData("artist")
            if sidx >= 0:
                self.cmb_sort.setCurrentIndex(sidx)
        else:
            idx = self.cmb_media_type.findData("audio")
            if idx >= 0:
                self.cmb_media_type.setCurrentIndex(idx)
            sidx = self.cmb_sort.findData("name")
            if sidx >= 0:
                self.cmb_sort.setCurrentIndex(sidx)
        self.refresh_cards()

    def _selected_card_entries(self) -> list[dict]:
        out = []
        for it in self.cards_list.selectedItems():
            data = it.data(Qt.ItemDataRole.UserRole)
            if isinstance(data, dict) and data.get("path"):
                out.append(data)
        return out

    def _update_batch_bar(self) -> None:
        sel = self._selected_card_entries()
        has_sel = len(sel) > 0
        for b in (self.btn_batch_play, self.btn_batch_next, self.btn_batch_queue):
            b.setEnabled(has_sel)
        if has_sel:
            self.lbl_sel_count.setText(f"{len(sel)} media item(s) selected")
        else:
            self.lbl_sel_count.setText("Tip: Ctrl/Shift-click multiple tracks or folders to queue together")

    def _emit_selected_batch(self, mode: str) -> None:
        paths = [str(d["path"]) for d in self._selected_card_entries()]
        if not paths:
            return
        if mode == "play":
            self.play_batch_requested.emit(paths)
        elif mode == "next":
            self.play_next_batch_requested.emit(paths)
        else:
            self.enqueue_batch_requested.emit(paths)

    def _show_card_context_menu(self, pos) -> None:
        item = self.cards_list.itemAt(pos)
        if not item:
            return
        if not item.isSelected():
            self.cards_list.setCurrentItem(item)
        sel = self._selected_card_entries()
        if len(sel) > 1:
            paths = [str(d["path"]) for d in sel]
            menu = QMenu(self)
            menu.addAction(line_icon("play", 14, "#FFFFFF"), f"Play Selected ({len(paths)})", lambda: self.play_batch_requested.emit(paths))
            menu.addAction(line_icon("next", 14, "#FFFFFF"), f"Play Next ({len(paths)})", lambda: self.play_next_batch_requested.emit(paths))
            menu.addAction(f"+ Add {len(paths)} to Active Queue", lambda: self.enqueue_batch_requested.emit(paths))
            menu.exec(self.cards_list.viewport().mapToGlobal(pos))
            return

        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            return
        path = str(data["path"])
        is_fav = bool(data.get("fav", False))
        resume = float(data.get("resume", 0.0))

        menu = QMenu(self)
        menu.addAction(line_icon("play", 14, "#FFFFFF"), "Play", lambda: self.play_requested.emit(path, resume))
        menu.addAction(line_icon("next", 14, "#FFFFFF"), "Play Next", lambda: self.play_next_batch_requested.emit([path]))
        menu.addAction("+ Add to Active Playlist", lambda: self.add_to_playlist_requested.emit(path))
        menu.addAction(
            line_icon("heart_filled" if is_fav else "heart", 14, "#FFFFFF"),
            "Remove Favourite" if is_fav else "Add to Favourites",
            lambda: self._toggle_fav(path, not is_fav),
        )
        menu.addAction("Reset This File's Settings", lambda: self.reset_file_settings_requested.emit(path))
        menu.exec(self.cards_list.viewport().mapToGlobal(pos))

    def _toggle_fav(self, path: str, fav: bool) -> None:
        self.db.set_favorite(path, fav)
        self.refresh_cards()
