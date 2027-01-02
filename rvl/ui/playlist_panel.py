"""Multi-tab collapsible playlist panel with drag-drop reorder, cross-tab transfer, and M3U/M3U8 I/O."""

from __future__ import annotations

import json
from PySide6.QtCore import QMimeData, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QDragEnterEvent, QDropEvent, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.playlist.item import PlaylistItem
from rvl.playlist.manager import PlaylistManager
from rvl.ui.icons import line_icon
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.tokens import accent_hex

MIME_RVL_ITEMS = "application/x-rvl-playlist-items"


class _ReorderableListWidget(QListWidget):
    """QListWidget supporting internal reorder, external drops, and cross-tab drag."""

    order_changed = Signal(int, int)
    multi_order_changed = Signal(list, int)  # ([src_indices], insert_slot)
    external_files_dropped = Signal(list)
    items_received_from_tab = Signal(int, list)  # source_tab_idx, [row_indices]
    context_action_requested = Signal(str, list)  # action, [row_indices]

    def __init__(self, tab_index: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tab_index = tab_index
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self._drag_row: int = -1

    def selected_source_rows(self) -> list[int]:
        return sorted(
            {
                int(it.data(Qt.ItemDataRole.UserRole))
                for it in self.selectedItems()
                if isinstance(it.data(Qt.ItemDataRole.UserRole), int)
            }
        )

    def _show_context_menu(self, pos) -> None:
        hit = self.itemAt(pos)
        if hit is not None and not hit.isSelected():
            self.setCurrentItem(hit)
        rows = self.selected_source_rows()
        if not rows:
            return
        menu = QMenu(self)
        act_play = menu.addAction(line_icon("play", 14, "#FFFFFF"), "Play", lambda: self.context_action_requested.emit("play", rows))
        act_next = menu.addAction(line_icon("next", 14, "#FFFFFF"), "Play Next (After Current)", lambda: self.context_action_requested.emit("play_next", rows))
        _ = (act_play, act_next)
        menu.addSeparator()
        menu.addAction(line_icon("up", 14, "#FFFFFF"), "Move Up", lambda: self.context_action_requested.emit("move_up", rows))
        menu.addAction(line_icon("down", 14, "#FFFFFF"), "Move Down", lambda: self.context_action_requested.emit("move_down", rows))
        menu.addAction("Move to Top", lambda: self.context_action_requested.emit("move_top", rows))
        menu.addAction("Move to Bottom", lambda: self.context_action_requested.emit("move_bottom", rows))
        menu.addSeparator()
        menu.addAction(line_icon("close", 14, "#FFFFFF"), f"Remove ({len(rows)})", lambda: self.context_action_requested.emit("remove", rows))
        menu.exec(self.viewport().mapToGlobal(pos))

    def startDrag(self, supportedActions: Qt.DropAction) -> None:
        self._drag_row = self.currentRow()
        rows = [
            it.data(Qt.ItemDataRole.UserRole)
            for it in self.selectedItems()
            if isinstance(it.data(Qt.ItemDataRole.UserRole), int)
        ]
        if rows:
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(MIME_RVL_ITEMS, json.dumps({"tab": self.tab_index, "rows": rows}).encode("utf-8"))
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction | Qt.DropAction.CopyAction)
            return
        super().startDrag(supportedActions)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasFormat(MIME_RVL_ITEMS):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasFormat(MIME_RVL_ITEMS):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.external_files_dropped.emit(paths)
                event.acceptProposedAction()
            return

        if event.mimeData().hasFormat(MIME_RVL_ITEMS):
            payload = json.loads(bytes(event.mimeData().data(MIME_RVL_ITEMS)).decode("utf-8"))
            src_tab = int(payload["tab"])
            rows = [int(r) for r in payload["rows"]]
            if src_tab != self.tab_index:
                self.items_received_from_tab.emit(src_tab, rows)
                event.acceptProposedAction()
                return
            # Same tab reorder
            unique_rows = sorted(set(rows))
            drop_item = self.itemAt(event.position().toPoint())
            ind_pos = self.dropIndicatorPosition()
            if drop_item is None or ind_pos == QAbstractItemView.DropIndicatorPosition.OnViewport:
                slot = self.count()
            else:
                target_row = drop_item.data(Qt.ItemDataRole.UserRole)
                slot = int(target_row) if isinstance(target_row, int) else self.count()
                if ind_pos == QAbstractItemView.DropIndicatorPosition.BelowItem:
                    slot += 1
            if len(unique_rows) == 1:
                src_row = unique_rows[0]
                dst = slot - 1 if src_row < slot else slot
                if 0 <= dst < self.count() and dst != src_row:
                    self.order_changed.emit(src_row, dst)
            elif len(unique_rows) > 1:
                self.multi_order_changed.emit(unique_rows, slot)
            event.acceptProposedAction()
            return

        src = self._drag_row
        super().dropEvent(event)
        if src >= 0:
            dst = self.currentRow()
            if dst >= 0 and dst != src:
                self.order_changed.emit(src, dst)
        self._drag_row = -1


class _DroppableTabBar(QTabBar):
    """Allows dropping playlist items directly onto another playlist tab header."""

    items_dropped_on_tab = Signal(int, int, list)  # src_tab, dst_tab, rows

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(MIME_RVL_ITEMS):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_RVL_ITEMS):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasFormat(MIME_RVL_ITEMS):
            dst_tab = self.tabAt(event.position().toPoint())
            if dst_tab >= 0:
                payload = json.loads(bytes(event.mimeData().data(MIME_RVL_ITEMS)).decode("utf-8"))
                src_tab = int(payload["tab"])
                rows = [int(r) for r in payload["rows"]]
                if src_tab != dst_tab:
                    self.items_dropped_on_tab.emit(src_tab, dst_tab, rows)
                    event.acceptProposedAction()
                    return
        super().dropEvent(event)


class PlaylistPanel(QWidget):
    """Multi-tab side playlist panel mirroring VLC's playlist controls plus multiple playlists."""

    item_activated = Signal(int)
    active_tab_changed = Signal(int)
    playlists_changed = Signal()
    add_files_requested = Signal()
    add_folder_requested = Signal()
    load_m3u_requested = Signal()
    save_m3u_requested = Signal()
    files_dropped = Signal(list)
    order_changed = Signal(int, int)
    multi_order_changed = Signal(list, int)
    play_next_requested = Signal(list)
    browse_folders_requested = Signal()
    remove_requested = Signal(list)
    clear_requested = Signal()

    def __init__(self, manager: PlaylistManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PlaylistPanel")
        self.managers: list[PlaylistManager] = [manager]
        self.tab_names: list[str] = ["Default"]
        self.active_tab_idx: int = 0

        layout = QVBoxLayout(self)
        self._root_layout = layout
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("Playlists")
        title.setStyleSheet("font-weight: 700; font-size: 13px;")
        self.count_lbl = QLabel("0 items")
        self.count_lbl.setProperty("quiet", True)
        self.count_lbl.setStyleSheet("font-size: 11px;")
        btn_new_tab = QPushButton("+ Tab")
        btn_new_tab.setToolTip("Create new named playlist tab")
        btn_ren_tab = QPushButton("Rename")
        btn_new_tab.clicked.connect(self._create_new_tab)
        btn_ren_tab.clicked.connect(self._rename_current_tab)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.count_lbl)
        header.addWidget(btn_new_tab)
        header.addWidget(btn_ren_tab)
        layout.addLayout(header)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter active playlist...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.refresh)
        layout.addWidget(self.search_edit)

        self.tabs = QTabWidget()
        tab_bar = _DroppableTabBar(self.tabs)
        tab_bar.items_dropped_on_tab.connect(self._move_items_between_tabs)
        self.tabs.setTabBar(tab_bar)
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        layout.addWidget(self.tabs, 1)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self.btn_add_files = QPushButton("+ Files")
        self.btn_add_folder = QPushButton("+ Folders...")
        self.btn_add_folder.setToolTip("Browse and check multiple folders & tracks")
        self.btn_remove = QPushButton("Remove")
        self.btn_clear = QPushButton("Clear")
        for b in (self.btn_add_files, self.btn_add_folder, self.btn_remove, self.btn_clear):
            row1.addWidget(b)
        layout.addLayout(row1)

        row_order = QHBoxLayout()
        row_order.setSpacing(4)
        self.btn_move_top = QPushButton("Top")
        self.btn_move_up = QPushButton("")
        self.btn_move_up.setIcon(line_icon("up", 14, "#FFFFFF"))
        self.btn_move_up.setIconSize(QSize(14, 14))
        self.btn_move_up.setToolTip("Move Up")
        self.btn_move_down = QPushButton("")
        self.btn_move_down.setIcon(line_icon("down", 14, "#FFFFFF"))
        self.btn_move_down.setIconSize(QSize(14, 14))
        self.btn_move_down.setToolTip("Move Down")
        self.btn_move_bot = QPushButton("Bot")
        self.btn_play_next = QPushButton("Next")
        self.btn_play_next.setIcon(line_icon("next", 14, "#FFFFFF"))
        self.btn_play_next.setIconSize(QSize(14, 14))
        self.btn_play_next.setToolTip("Move selected items right after the current playing track")
        for b in (self.btn_move_top, self.btn_move_up, self.btn_move_down, self.btn_move_bot, self.btn_play_next):
            row_order.addWidget(b)
        layout.addLayout(row_order)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.btn_load_m3u = QPushButton("Load M3U")
        self.btn_save_m3u = QPushButton("Save M3U")
        row2.addWidget(self.btn_load_m3u)
        row2.addWidget(self.btn_save_m3u)
        layout.addLayout(row2)

        self.btn_add_files.clicked.connect(self.add_files_requested.emit)
        self.btn_add_folder.clicked.connect(self.browse_folders_requested.emit)
        self.btn_load_m3u.clicked.connect(self.load_m3u_requested.emit)
        self.btn_save_m3u.clicked.connect(self.save_m3u_requested.emit)
        self.btn_remove.clicked.connect(self._on_remove_clicked)
        self.btn_clear.clicked.connect(self.clear_requested.emit)
        self.btn_move_top.clicked.connect(lambda: self._on_reorder_btn("move_top"))
        self.btn_move_up.clicked.connect(lambda: self._on_reorder_btn("move_up"))
        self.btn_move_down.clicked.connect(lambda: self._on_reorder_btn("move_down"))
        self.btn_move_bot.clicked.connect(lambda: self._on_reorder_btn("move_bottom"))
        self.btn_play_next.clicked.connect(lambda: self._on_reorder_btn("play_next"))

        self._rebuild_tab_widgets()

    @property
    def manager(self) -> PlaylistManager:
        return self.managers[self.active_tab_idx]

    def load_saved_tabs(self, saved: list[tuple[str, list[dict], bool]], resume_map: dict[str, float]) -> None:
        if not saved:
            return
        self.managers.clear()
        self.tab_names.clear()
        active_idx = 0
        for idx, (name, raw_items, is_act) in enumerate(saved):
            pm = PlaylistManager(resume_map=resume_map)
            for d in raw_items:
                pm.items.append(
                    PlaylistItem(
                        path=str(d.get("path", "")),
                        title=str(d.get("title", "")),
                        duration=d.get("duration"),
                        disc_type=str(d.get("disc_type", "")),
                        disc_device=str(d.get("disc_device", "")),
                        start_time=d.get("start_time"),
                        end_time=d.get("end_time"),
                    )
                )
            pm._rebuild_shuffle()
            self.managers.append(pm)
            self.tab_names.append(name)
            if is_act:
                active_idx = idx
        self.active_tab_idx = active_idx
        self._rebuild_tab_widgets()
        self.tabs.setCurrentIndex(active_idx)
        self.refresh()

    def export_tabs_state(self) -> list[tuple[str, list[dict], bool]]:
        out = []
        for idx, (name, pm) in enumerate(zip(self.tab_names, self.managers)):
            items_dicts = [
                {
                    "path": it.path,
                    "title": it.title,
                    "duration": it.duration,
                    "disc_type": it.disc_type,
                    "disc_device": it.disc_device,
                    "start_time": it.start_time,
                    "end_time": it.end_time,
                }
                for it in pm.items
            ]
            out.append((name, items_dicts, idx == self.active_tab_idx))
        return out

    def _rebuild_tab_widgets(self) -> None:
        self.tabs.blockSignals(True)
        self.tabs.clear()
        for idx, name in enumerate(self.tab_names):
            lw = _ReorderableListWidget(idx)
            lw.itemSelectionChanged.connect(self._sync_buttons)
            lw.itemDoubleClicked.connect(self._on_double_click)
            lw.external_files_dropped.connect(self.files_dropped.emit)
            lw.order_changed.connect(self.order_changed.emit)
            lw.multi_order_changed.connect(self.multi_order_changed.emit)
            lw.context_action_requested.connect(self._on_list_context_action)
            lw.items_received_from_tab.connect(lambda src, rows, dst=idx: self._move_items_between_tabs(src, dst, rows))
            self.tabs.addTab(lw, name)
        self.tabs.setCurrentIndex(self.active_tab_idx)
        self.tabs.blockSignals(False)

    def _create_new_tab(self) -> None:
        name, ok = QInputDialog.getText(self, "New Playlist", "Playlist name:", text=f"Playlist {len(self.tab_names) + 1}")
        if not ok or not name.strip():
            return
        pm = PlaylistManager(resume_map=self.manager.resume_positions)
        pm.repeat_mode = self.manager.repeat_mode
        pm.set_shuffle(self.manager.shuffle)
        self.managers.append(pm)
        self.tab_names.append(name.strip())
        self._rebuild_tab_widgets()
        self.tabs.setCurrentIndex(len(self.tab_names) - 1)
        self.playlists_changed.emit()

    def _rename_current_tab(self) -> None:
        cur = self.active_tab_idx
        name, ok = QInputDialog.getText(self, "Rename Playlist", "Playlist name:", text=self.tab_names[cur])
        if ok and name.strip():
            self.tab_names[cur] = name.strip()
            self.tabs.setTabText(cur, name.strip())
            self.playlists_changed.emit()

    def _close_tab(self, idx: int) -> None:
        if len(self.managers) <= 1:
            return
        self.managers.pop(idx)
        self.tab_names.pop(idx)
        self.active_tab_idx = min(self.active_tab_idx, len(self.managers) - 1)
        self._rebuild_tab_widgets()
        self.refresh()
        self.active_tab_changed.emit(self.active_tab_idx)
        self.playlists_changed.emit()

    def _on_tab_changed(self, idx: int) -> None:
        if 0 <= idx < len(self.managers):
            self.active_tab_idx = idx
            self.refresh()
            self.active_tab_changed.emit(idx)

    def _move_items_between_tabs(self, src_tab: int, dst_tab: int, rows: list[int]) -> None:
        if not (0 <= src_tab < len(self.managers)) or not (0 <= dst_tab < len(self.managers)) or src_tab == dst_tab:
            return
        src_pm = self.managers[src_tab]
        dst_pm = self.managers[dst_tab]
        valid = sorted(set(r for r in rows if 0 <= r < len(src_pm.items)))
        if not valid:
            return
        for r in valid:
            dst_pm.items.append(src_pm.items[r])
        src_pm.remove_indices(valid)
        dst_pm._rebuild_shuffle()
        self.refresh()
        self.playlists_changed.emit()

    def refresh(self) -> None:
        query = self.search_edit.text().strip().lower()
        for tab_idx, pm in enumerate(self.managers):
            lw = self.tabs.widget(tab_idx)
            if not isinstance(lw, QListWidget):
                continue
            lw.setDragEnabled(not bool(query))
            # Keep the selection and scroll position, so Move Up can be pressed again and again.
            shown = getattr(lw, "shown_items", [])
            selected = {id(shown[r]) for r in lw.selected_source_rows() if r < len(shown)}
            scroll = lw.verticalScrollBar().value()
            lw.shown_items = list(pm.items)
            lw.blockSignals(True)
            lw.clear()
            for idx, item in enumerate(pm.items):
                if tab_idx == self.active_tab_idx and query and query not in item.title.lower() and query not in item.path.lower():
                    continue
                dur_txt = f"  [{format_timestamp(item.duration)}]" if item.duration else ""
                lw_item = QListWidgetItem(f"{idx + 1}. {item.title}{dur_txt}")
                lw_item.setData(Qt.ItemDataRole.UserRole, idx)
                lw_item.setToolTip(item.disc_device or item.path)
                if idx == pm.current_index:
                    lw_item.setIcon(line_icon("play", 13, accent_hex()))
                    f = QFont(lw_item.font())
                    f.setBold(True)
                    lw_item.setFont(f)
                lw.addItem(lw_item)
                if id(item) in selected:
                    lw_item.setSelected(True)
            lw.blockSignals(False)
            lw.verticalScrollBar().setValue(scroll)
        self._sync_buttons()
        total_dur = self.manager.total_duration_sec()
        if total_dur > 0:
            self.count_lbl.setText(f"{len(self.manager.items)} items • {format_timestamp(total_dur)}")
        else:
            self.count_lbl.setText(f"{len(self.manager.items)} items")

    def _sync_buttons(self) -> None:
        """Buttons that act on selected items wait for a selection."""
        if not hasattr(self, "btn_play_next"):
            return
        lw = self.tabs.currentWidget()
        chosen = isinstance(lw, _ReorderableListWidget) and bool(lw.selectedItems())
        for b in (self.btn_remove, self.btn_move_top, self.btn_move_up, self.btn_move_down, self.btn_move_bot, self.btn_play_next):
            b.setEnabled(chosen)
        self.btn_clear.setEnabled(bool(self.manager.items))
        self.btn_save_m3u.setEnabled(bool(self.manager.items))

    def _on_reorder_btn(self, action: str) -> None:
        lw = self.tabs.currentWidget()
        if not isinstance(lw, _ReorderableListWidget):
            return
        rows = lw.selected_source_rows()
        if rows:
            self._on_list_context_action(action, rows)

    def _on_list_context_action(self, action: str, rows: list[int]) -> None:
        n = len(self.manager.items)
        if not rows or n == 0:
            return
        if action == "play":
            self.item_activated.emit(rows[0])
        elif action == "play_next":
            self.play_next_requested.emit(rows)
        elif action == "remove":
            self.remove_requested.emit(rows)
            self.playlists_changed.emit()
        elif action == "move_top":
            self.multi_order_changed.emit(rows, 0)
        elif action == "move_bottom":
            self.multi_order_changed.emit(rows, n)
        elif action == "move_up":
            slot = max(0, min(rows) - 1)
            self.multi_order_changed.emit(rows, slot)
        elif action == "move_down":
            slot = min(n, max(rows) + 2)
            self.multi_order_changed.emit(rows, slot)

    def _on_double_click(self, lw_item: QListWidgetItem) -> None:
        idx = lw_item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int):
            self.item_activated.emit(idx)

    def _on_remove_clicked(self) -> None:
        lw = self.tabs.currentWidget()
        if not isinstance(lw, QListWidget):
            return
        indices = []
        for lw_item in lw.selectedItems():
            idx = lw_item.data(Qt.ItemDataRole.UserRole)
            if isinstance(idx, int):
                indices.append(idx)
        if indices:
            self.remove_requested.emit(indices)
            self.playlists_changed.emit()
