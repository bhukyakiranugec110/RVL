"""Song lists for the music player: tag/cover loading off the UI thread, and lists that only draw visible rows."""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.audio_metadata import extract_audio_details
from rvl.ui.icons import draw_line_icon, line_icon
from rvl.ui.liquid_glass import GlassPillButton
from rvl.ui.seek_slider import format_timestamp
from rvl.ui.tokens import LiquidThemePalette, resolve_liquid_palette, split_song_title_and_subtitle, ui_font

_THUMB_PX = 192
_TRACK_NO = re.compile(r"^\s*(?:\d{1,3}\s*[-._)]+\s*|0\d\s+)(?=\S)")


def names_from_filename(path: str) -> tuple[str, str]:
    """(title, artist) for an untagged file: drops the track number and reads 'Artist - Title'."""
    stem = Path(path).stem.replace("_", " ").strip()
    name = _TRACK_NO.sub("", stem, count=1).strip() or stem
    if " - " in name:
        artist, title = (x.strip() for x in name.split(" - ", 1))
        if artist and title:
            return title, artist
    return name or "Untitled", ""


def clean_names(path: str, title: str, artist: str) -> tuple[str, str]:
    """Names to show for a track. A title that is only the file name counts as untagged."""
    title, artist = (title or "").strip(), (artist or "").strip()
    if artist == "Unknown Artist":
        artist = ""
    p = Path(path)
    if not title or title in (p.name, p.stem):
        file_title, file_artist = names_from_filename(path)
        if artist and file_artist and file_artist.lower() not in artist.lower():
            return f"{file_artist} - {file_title}", artist
        return file_title, artist or file_artist
    if artist:
        title, artist, _ = split_song_title_and_subtitle(title, artist)
    return title, artist


@dataclass(slots=True)
class TrackInfo:
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0
    thumb: QPixmap | None = None


class _InfoSignals(QObject):
    done = Signal(str, object, object)  # path, AudioDetails | None, QImage


class _InfoJob(QRunnable):
    def __init__(self, path: str, signals: _InfoSignals) -> None:
        super().__init__()
        self._path, self._signals = path, signals

    def run(self) -> None:
        details, img = None, QImage()
        try:
            details = extract_audio_details(self._path, include_cover=True)
            if details.cover_bytes:
                raw = QImage.fromData(details.cover_bytes)
                if not raw.isNull():
                    side = min(raw.width(), raw.height())
                    raw = raw.copy((raw.width() - side) // 2, (raw.height() - side) // 2, side, side)
                    img = raw.scaled(
                        _THUMB_PX, _THUMB_PX, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
                    )
        except Exception:
            details = None
        try:
            self._signals.done.emit(self._path, details, img)
        except RuntimeError:
            pass  # the window closed while this file was being read


class TrackInfoLoader(QObject):
    """Reads tags and covers in the background, newest request first (what is on screen right now)."""

    ready = Signal(str)
    _KEEP = 400
    _WAITING = 60

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache: OrderedDict[str, TrackInfo] = OrderedDict()
        self._waiting: OrderedDict[str, None] = OrderedDict()
        self._running: set[str] = set()
        self._stopped = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._signals = _InfoSignals()
        self._signals.done.connect(self._on_done)

    def info(self, path: str) -> TrackInfo | None:
        hit = self._cache.get(path)
        if hit is not None:
            self._cache.move_to_end(path)
            return hit
        if path and not self._stopped and path not in self._running and "://" not in path:
            self._waiting.pop(path, None)
            self._waiting[path] = None
            while len(self._waiting) > self._WAITING:
                self._waiting.popitem(last=False)  # scrolled past; asked for again when visible
            self._pump()
        return None

    def known_duration(self, path: str) -> float:
        hit = self._cache.get(path)
        return hit.duration if hit is not None else 0.0

    def put_cover(self, path: str, pm: QPixmap) -> None:
        """Reuse the cover the player already decoded for the current song."""
        hit = self._cache.get(path)
        if hit is not None and hit.thumb is None and not pm.isNull():
            hit.thumb = pm.scaled(
                _THUMB_PX, _THUMB_PX, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
            )

    def stop(self) -> None:
        self._stopped = True
        self._waiting.clear()
        self._pool.clear()
        self._pool.waitForDone(1500)

    def _pump(self) -> None:
        while self._waiting and len(self._running) < 2:
            path, _ = self._waiting.popitem(last=True)
            self._running.add(path)
            self._pool.start(_InfoJob(path, self._signals))

    def _on_done(self, path: str, details: Any, img: QImage) -> None:
        self._running.discard(path)
        if self._stopped:
            return
        info = TrackInfo()
        if details is not None:
            info.title, info.artist = clean_names(path, details.title, details.artist)
            info.album, info.duration = details.album, float(details.duration_sec or 0.0)
        if not img.isNull():
            info.thumb = QPixmap.fromImage(img)
        self._cache[path] = info
        while len(self._cache) > self._KEEP:
            self._cache.popitem(last=False)
        self._pump()
        self.ready.emit(path)


def paint_cover(p: QPainter, rect: QRectF, pm: QPixmap | None, radius: float, icon: str = "songs") -> None:
    """Rounded cover, or a quiet note icon when the song has none."""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    if pm is not None and not pm.isNull():
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setClipPath(path)
        p.drawPixmap(rect, pm, QRectF(pm.rect()))
        p.restore()
        return
    p.fillPath(path, QColor(255, 255, 255, 20))
    s = min(28.0, rect.width() * 0.42)
    draw_line_icon(p, icon, QRectF(rect.center().x() - s / 2, rect.center().y() - s / 2, s, s), "#8EFFFFFF", stroke=1.7)


class TrackListModel(QAbstractListModel):
    """Rows of {path, title, artist, album, duration, favorite}; names are filled in from tags as they arrive."""

    def __init__(self, loader: TrackInfoLoader, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.loader = loader
        self.rows: list[dict[str, Any]] = []
        self.current = -1
        self.current_path = ""
        self._by_path: dict[str, list[int]] = {}
        loader.ready.connect(self._on_info)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            title, artist, *_ = self.names(index.row())
            return f"{title}, {artist}" if artist else title
        if role == Qt.ItemDataRole.ToolTipRole:
            return self.rows[index.row()].get("path")
        return None

    def names(self, row: int) -> tuple[str, str, str, float]:
        r = self.rows[row]
        info = self.loader.info(str(r.get("path") or ""))
        title, artist = clean_names(str(r.get("path") or ""), str(r.get("title") or ""), str(r.get("artist") or ""))
        album, dur = str(r.get("album") or ""), float(r.get("duration") or 0.0)
        if info is not None and info.title:
            return info.title, info.artist or artist, info.album or album, info.duration or dur
        return title, artist, album, dur

    def set_rows(self, rows: list[dict[str, Any]], current: int = -1) -> bool:
        """Show *rows*; returns False (and keeps selection and scroll) when nothing changed."""
        if rows == self.rows:
            if current != self.current:
                old, self.current = self.current, current
                for r in (old, current):
                    if 0 <= r < len(self.rows):
                        self.dataChanged.emit(self.index(r), self.index(r))
            return False
        self.beginResetModel()
        self.rows, self.current = rows, current
        self._by_path = {}
        for i, r in enumerate(rows):
            self._by_path.setdefault(str(r.get("path") or ""), []).append(i)
        self.endResetModel()
        return True

    def set_current_path(self, path: str) -> None:
        if path != self.current_path:
            old, self.current_path = self.current_path, path
            for i in (*self._by_path.get(old, ()), *self._by_path.get(path, ())):
                self.dataChanged.emit(self.index(i), self.index(i))

    def is_current(self, row: int) -> bool:
        return row == self.current or (bool(self.current_path) and self.rows[row].get("path") == self.current_path)

    def _on_info(self, path: str) -> None:
        for i in self._by_path.get(path, ()):
            self.dataChanged.emit(self.index(i), self.index(i))

    # Drag to reorder (queue only): rows may be dropped between rows, never onto one
    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        return base | (Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else Qt.ItemFlag.ItemIsDropEnabled)

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction


class TrackDelegate(QStyledItemDelegate):
    def __init__(self, *, album_column: bool, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.palette_tokens: LiquidThemePalette = resolve_liquid_palette("auto")
        self._album_column = album_column
        self._ft, self._fa = ui_font(13, QFont.Weight.DemiBold), ui_font(11, QFont.Weight.Medium)
        self._fd = ui_font(11, QFont.Weight.Medium, tabular=True)
        self._mt, self._ma = QFontMetricsF(self._ft), QFontMetricsF(self._fa)

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(120, 54)

    def paint(self, p: QPainter, option, index: QModelIndex) -> None:
        model: TrackListModel = index.model()  # type: ignore[assignment]
        row = index.row()
        title, artist, album, dur = model.names(row)
        info = model.loader.info(str(model.rows[row].get("path") or ""))
        pal, cur = self.palette_tokens, model.is_current(row)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(option.rect).adjusted(2, 1, -2, -1)
        sel = bool(option.state & QStyle.StateFlag.State_Selected)
        hov = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if sel or hov or cur:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 38 if sel else 20 if hov else 14))
            p.drawRoundedRect(r, 10, 10)
        art = QRectF(r.left() + 7, r.center().y() - 19, 38, 38)
        paint_cover(p, art, info.thumb if info else None, 7)
        if cur:
            shade = QPainterPath()
            shade.addRoundedRect(art, 7, 7)
            p.fillPath(shade, QColor(0, 0, 0, 120))
            draw_line_icon(p, "play", art.adjusted(11, 11, -11, -11), "#FFFFFF", stroke=1.8)
        x, right = art.right() + 11, r.right() - 10
        p.setFont(self._fd)
        p.setPen(QColor(255, 255, 255, 150))
        if dur > 0:
            p.drawText(QRectF(right - 52, r.top(), 52, r.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, format_timestamp(dur))
        right -= 62
        if model.rows[row].get("favorite"):
            draw_line_icon(p, "heart_filled", QRectF(right - 15, r.center().y() - 7, 14, 14), pal.accent, stroke=1.6)
            right -= 24
        width = max(40.0, right - x)
        if self._album_column and width > 430 and album:
            aw = width * 0.38
            p.setFont(self._fa)
            p.drawText(
                QRectF(right - aw, r.top(), aw, r.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._ma.elidedText(album, Qt.TextElideMode.ElideRight, aw - 8),
            )
            width -= aw + 14
        p.setFont(self._ft)
        p.setPen(QColor(pal.accent_text) if cur else QColor(255, 255, 255, 240))
        two = bool(artist)
        tr = QRectF(x, r.top() + (8 if two else 0), width, 18 if two else r.height())
        p.drawText(tr, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._mt.elidedText(title, Qt.TextElideMode.ElideRight, width))
        if two:
            p.setFont(self._fa)
            p.setPen(QColor(255, 255, 255, 160))
            p.drawText(
                QRectF(x, r.top() + 27, width, 16),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._ma.elidedText(artist, Qt.TextElideMode.ElideRight, width),
            )
        p.restore()


_LIST_CSS = (
    "QListView { background: transparent; border: none; outline: none; }"
    "QScrollBar:vertical { background: transparent; width: 8px; margin: 2px 0; border: none; }"
    "QScrollBar::handle:vertical { background: rgba(255,255,255,60); border-radius: 4px; min-height: 28px; }"
    "QScrollBar::handle:vertical:hover { background: rgba(255,255,255,100); }"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
)


class TrackListView(QListView):
    """Double-click or Enter plays; the owner supplies the right-click menu."""

    play_row = Signal(int)
    delete_pressed = Signal()
    menu_requested = Signal(object)  # global QPoint
    row_dropped = Signal(int, int)  # from, to

    def __init__(self, loader: TrackInfoLoader, *, reorder: bool = False, album_column: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks = TrackListModel(loader, self)
        self.delegate = TrackDelegate(album_column=album_column, parent=self)
        self.setModel(self.tracks)
        self.setItemDelegate(self.delegate)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(_LIST_CSS)
        self.viewport().setAutoFillBackground(False)
        if reorder:
            self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
            self.setDefaultDropAction(Qt.DropAction.MoveAction)
            self.setDropIndicatorShown(True)
        self.doubleClicked.connect(lambda ix: self.play_row.emit(ix.row()))

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        self.delegate.palette_tokens = pal
        self.viewport().update()

    def selected_rows(self) -> list[int]:
        return sorted(ix.row() for ix in self.selectedIndexes())

    def select_rows(self, rows: list[int]) -> None:
        self.clearSelection()
        for r in rows:
            if 0 <= r < self.tracks.rowCount():
                self.selectionModel().select(self.tracks.index(r), self.selectionModel().SelectionFlag.Select)
        if rows and 0 <= rows[0] < self.tracks.rowCount():
            self.selectionModel().setCurrentIndex(self.tracks.index(rows[0]), self.selectionModel().SelectionFlag.NoUpdate)
            self.scrollTo(self.tracks.index(rows[0]))

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.play_row.emit(self.currentIndex().row())
            return
        if event.key() == Qt.Key.Key_Delete:
            self.delete_pressed.emit()
            return
        super().keyPressEvent(event)

    def dropEvent(self, event) -> None:
        rows = self.selected_rows()
        if event.source() is self and rows:
            pos = event.position().toPoint()
            ix = self.indexAt(pos)
            slot = self.tracks.rowCount() if not ix.isValid() else ix.row() + (pos.y() > self.visualRect(ix).center().y())
            src = self.currentIndex().row() if self.currentIndex().row() in rows else rows[0]
            dst = slot - 1 if slot > src else slot
            if dst != src:
                # After the drag has finished: the move rebuilds these rows
                QTimer.singleShot(0, lambda: self.row_dropped.emit(src, dst))
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        self.setState(QAbstractItemView.State.NoState)
        self.viewport().update()

    def contextMenuEvent(self, event) -> None:
        ix = self.indexAt(event.pos())
        if ix.isValid():
            if not self.selectionModel().isSelected(ix):
                self.select_rows([ix.row()])
            self.menu_requested.emit(event.globalPos())


class _GroupModel(QAbstractListModel):
    def __init__(self, loader: TrackInfoLoader, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.loader = loader
        self.groups: list[dict[str, Any]] = []
        self.round_art = False
        loader.ready.connect(self._on_info)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.groups)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.groups[index.row()]["name"]
        return None

    def set_groups(self, groups: list[dict[str, Any]], round_art: bool) -> None:
        self.beginResetModel()
        self.groups, self.round_art = groups, round_art
        self._by_path = {g["cover_path"]: i for i, g in enumerate(groups)}
        self.endResetModel()

    def _on_info(self, path: str) -> None:
        i = getattr(self, "_by_path", {}).get(path)
        if i is not None:
            self.dataChanged.emit(self.index(i), self.index(i))


class _GroupDelegate(QStyledItemDelegate):
    CELL = QSize(168, 216)

    def sizeHint(self, _option, _index) -> QSize:
        return self.CELL

    def paint(self, p: QPainter, option, index: QModelIndex) -> None:
        model: _GroupModel = index.model()  # type: ignore[assignment]
        g = model.groups[index.row()]
        info = model.loader.info(g["cover_path"])
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(option.rect).adjusted(4, 4, -4, -4)
        if option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(r, 14, 14)
        side = r.width() - 20
        art = QRectF(r.left() + 10, r.top() + 10, side, side)
        paint_cover(p, art, info.thumb if info else None, side / 2 if model.round_art else 10, "artists" if model.round_art else "albums")
        align = Qt.AlignmentFlag.AlignHCenter if model.round_art else Qt.AlignmentFlag.AlignLeft
        for text, dy, font, alpha in ((g["name"], 8, ui_font(12, QFont.Weight.DemiBold), 240), (g["sub"], 26, ui_font(11, QFont.Weight.Medium), 155)):
            p.setFont(font)
            p.setPen(QColor(255, 255, 255, alpha))
            p.drawText(
                QRectF(art.left(), art.bottom() + dy, side, 17),
                align | Qt.AlignmentFlag.AlignVCenter,
                QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, side),
            )
        p.restore()


def _songs(n: int) -> str:
    return f"{n} song{'' if n == 1 else 's'}"


def add_menu_item(menu: QMenu, icon: str, text: str, fn) -> None:
    """Menu entry whose icon name is kept too, so the iOS-style menu can draw it itself."""
    menu.addAction(line_icon(icon, 14, "#FFFFFF"), text, fn).setProperty("icon_name", icon)


def show_plain_menu(menu: QMenu, pos) -> None:
    menu.exec(pos)
    menu.deleteLater()


class MusicBrowsePage(QWidget):
    """Songs, Albums, Artists and Favourites inside the music player."""

    play_tracks_requested = Signal(list, int)
    shuffle_tracks_requested = Signal(list)
    play_next_requested = Signal(list)
    enqueue_requested = Signal(list)
    favorite_requested = Signal(str, bool)
    add_folder_requested = Signal()

    _TITLES = {"all": "Songs", "albums": "Albums", "artists": "Artists", "favorites": "Favourites"}

    def __init__(self, loader: TrackInfoLoader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.loader = loader
        self.provider: Callable[[], list[dict[str, Any]]] = list
        self.section = "all"
        self._all: list[dict[str, Any]] = []
        self._solo: set[str] = set()
        self._rows: list[dict[str, Any]] = []
        self._group: str | None = None  # name of the open album/artist

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.btn_back = GlassPillButton("", icon_name="back", circle=True, icon_size=15)
        self.btn_back.setFixedSize(32, 32)
        self.btn_back.setToolTip("Back")
        self.btn_back.clicked.connect(self.close_group)
        self.lbl_title = QLabel("Songs")
        self.lbl_title.setFont(ui_font(20, QFont.Weight.ExtraBold, tight_tracking=True))
        self.lbl_count = QLabel("")
        self.lbl_count.setFont(ui_font(12, QFont.Weight.Medium))
        self.btn_play = GlassPillButton("Play", icon_name="play", primary=True, icon_size=13)
        self.btn_play.clicked.connect(lambda: self._play_from(0))
        self.btn_shuffle = GlassPillButton("Shuffle", icon_name="shuffle", icon_size=14)
        self.btn_shuffle.clicked.connect(self._shuffle)
        for b in (self.btn_play, self.btn_shuffle):
            b.setFixedHeight(32)
            b.setFont(ui_font(12, QFont.Weight.DemiBold))
        head.addWidget(self.btn_back)
        head.addWidget(self.lbl_title)
        head.addWidget(self.lbl_count, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch(1)
        head.addWidget(self.btn_play)
        head.addWidget(self.btn_shuffle)
        lay.addLayout(head)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(32)
        self.search.textChanged.connect(self._show)
        self.cmb_sort = QComboBox()
        self.cmb_sort.setFixedHeight(32)
        for key, lbl in (("title", "Title"), ("artist", "Artist"), ("album", "Album"), ("added", "Recently added"), ("duration", "Length")):
            self.cmb_sort.addItem(lbl, key)
        self.cmb_sort.setToolTip("Sort songs by")
        self.cmb_sort.currentIndexChanged.connect(self._show)
        self.btn_add = GlassPillButton("Add Folder", icon_name="folder", icon_size=14)
        self.btn_add.setFixedHeight(32)
        self.btn_add.setFont(ui_font(12, QFont.Weight.DemiBold))
        self.btn_add.setToolTip("Add a folder of songs to your music library")
        self.btn_add.clicked.connect(self.add_folder_requested)
        tools.addWidget(self.search, 1)
        tools.addWidget(self.cmb_sort)
        tools.addWidget(self.btn_add)
        lay.addLayout(tools)

        self.stack = QStackedWidget()
        self.list = TrackListView(loader, album_column=True)
        self.list.play_row.connect(self._play_from)
        self.list.menu_requested.connect(self._menu)
        self.present_menu = show_plain_menu  # the main window swaps in the iOS-style menu
        self.grid = QListView()
        self.groups = _GroupModel(loader, self)
        self.grid.setModel(self.groups)
        self.grid.setItemDelegate(_GroupDelegate(self.grid))
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setMouseTracking(True)
        self.grid.setFrameShape(QFrame.Shape.NoFrame)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setStyleSheet(_LIST_CSS)
        self.grid.viewport().setAutoFillBackground(False)
        self.grid.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.grid.clicked.connect(lambda ix: self.open_group(self.groups.groups[ix.row()]["name"]))
        self.grid.activated.connect(lambda ix: self.open_group(self.groups.groups[ix.row()]["name"]) if self._group is None else None)
        self.lbl_empty = QLabel("")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setFont(ui_font(13, QFont.Weight.Medium))
        for w in (self.list, self.grid, self.lbl_empty):
            self.stack.addWidget(w)
        lay.addWidget(self.stack, 1)

    def set_palette_tokens(self, pal: LiquidThemePalette) -> None:
        for b in (self.btn_back, self.btn_play, self.btn_shuffle, self.btn_add):
            b.set_palette_tokens(pal)
        self.list.set_palette_tokens(pal)
        self.lbl_title.setStyleSheet(f"color: {pal.text_primary}; background: transparent;")
        self.lbl_count.setStyleSheet(f"color: {pal.text_muted}; background: transparent; padding-bottom: 4px;")
        self.lbl_empty.setStyleSheet(f"color: {pal.text_secondary}; background: transparent;")
        focus = "rgba(255,255,255,90)" if pal.slider_fill == "#FFFFFF" else pal.slider_fill
        self.search.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,16); border: 1px solid rgba(255,255,255,30); border-radius: 10px;"
            " padding: 0 10px; color: #FFFFFF; font-size: 12px; }"
            f"QLineEdit:focus {{ border-color: {focus}; }}"
        )

    # ---- data ----
    def open_section(self, section: str) -> None:
        self.section = section if section in self._TITLES else "all"
        self._group = None
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.reload()

    def reload(self) -> None:
        rows = []
        for r in self.provider():
            title, artist = clean_names(r["path"], r.get("title") or "", r.get("artist") or "")
            rows.append({**r, "title": title, "artist": artist})
        self._all = rows
        self._solo = {r["artist"] for r in rows}
        self._show()

    def show_scan(self, done: int, total: int) -> None:
        """Progress of adding a folder; the page fills up when it is finished."""
        busy = total > 0
        self.btn_add.setEnabled(not busy)
        self.btn_add.setText(f"Adding {done}/{total}" if busy else "Add Folder")
        self.btn_add.updateGeometry()
        if not busy and self.isVisible():
            self.reload()

    def set_current_path(self, path: str) -> None:
        self.list.tracks.set_current_path(path)

    def _group_keys(self, r: dict[str, Any]) -> list[str]:
        if self.section == "albums":
            return [r.get("album") or "Unknown Album"]
        artist = r.get("artist") or "Unknown Artist"
        parts = [x.strip() for x in re.split(r"[;,]", artist) if x.strip()]
        # "A, B" is two artists when either also has songs alone; "Tyler, The Creator" stays one.
        return parts if len(parts) > 1 and any(x in self._solo for x in parts) else [artist]

    def open_group(self, name: str) -> None:
        self._group = name
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._show()

    def close_group(self) -> None:
        self._group = None
        self._show()

    def _show(self, *_a) -> None:
        q = self.search.text().strip().lower()
        grouped = self.section in ("albums", "artists")
        rows = [r for r in self._all if r.get("favorite")] if self.section == "favorites" else self._all
        if grouped and self._group is not None:
            rows = [r for r in rows if self._group in self._group_keys(r)]
        if q:
            rows = [r for r in rows if q in r["title"].lower() or q in r["artist"].lower() or q in (r.get("album") or "").lower()]
        as_groups = grouped and self._group is None
        title = self._group or self._TITLES[self.section]
        self.lbl_title.setText(self.lbl_title.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 300))
        self.btn_back.setVisible(grouped and self._group is not None)
        self.cmb_sort.setVisible(not as_groups and self._group is None)
        self.search.setPlaceholderText(f"Search {title.lower() if self._group is None else 'these songs'}")
        for b in (self.btn_play, self.btn_shuffle):
            b.setVisible(bool(rows))
        if self._group is not None:
            rows = sorted(rows, key=lambda r: r["path"].lower())  # file order keeps an album's track order
        elif not as_groups:
            key = str(self.cmb_sort.currentData())
            if key in ("added", "duration"):
                rows = sorted(rows, key=lambda r: -float(r.get(key) or 0.0))
            else:
                rows = sorted(rows, key=lambda r: ((r.get(key) or "\uffff").lower(), r["title"].lower()))
        self._rows = rows
        if as_groups:
            found: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
            for r in sorted(rows, key=lambda r: r["path"].lower()):
                for name in self._group_keys(r):
                    found.setdefault(name, []).append(r)
            found = OrderedDict(sorted(found.items(), key=lambda kv: kv[0].lower()))
            self._rows = list({r["path"]: r for g in found.values() for r in g}.values())
            groups = []
            for name, items in found.items():
                artists = {r["artist"] for r in items if r["artist"]}
                who = (next(iter(artists)) if len(artists) == 1 else "Various artists") if self.section == "albums" and artists else ""
                groups.append({"name": name, "sub": f"{who} · {_songs(len(items))}" if who else _songs(len(items)), "cover_path": items[0]["path"]})
            self.groups.set_groups(groups, self.section == "artists")
            self.lbl_count.setText(str(len(groups)) if groups else "")
        else:
            self.list.tracks.set_rows(rows)
            self.lbl_count.setText(_songs(len(rows)) if rows else "")
        if not rows:
            if q:
                msg = f"Nothing matches “{self.search.text().strip()}”."
            elif self.section == "favorites":
                msg = "No favourites yet.\nTap the heart on a song you like and it will show up here."
            else:
                msg = "Your music library is empty.\nUse Add Folder to bring in your songs."
            self.lbl_empty.setText(msg)
        self.stack.setCurrentWidget(self.lbl_empty if not rows else self.grid if as_groups else self.list)

    # ---- actions ----
    def _paths(self) -> list[str]:
        return [r["path"] for r in self._rows]

    def _play_from(self, row: int) -> None:
        if self._rows:
            self.play_tracks_requested.emit(self._paths(), max(0, min(row, len(self._rows) - 1)))

    def _shuffle(self) -> None:
        if self._rows:
            self.shuffle_tracks_requested.emit(self._paths())

    def _menu(self, pos) -> None:
        rows = [r for r in self.list.selected_rows() if r < len(self._rows)]
        if not rows:
            return
        paths = [self._rows[r]["path"] for r in rows]
        menu = QMenu(self)
        add_menu_item(menu, "play", "Play", lambda: self._play_from(rows[0]) if len(rows) == 1 else self.play_tracks_requested.emit(paths, 0))
        add_menu_item(menu, "next", "Play Next", lambda: self.play_next_requested.emit(paths))
        add_menu_item(menu, "now_playing", "Add to Queue", lambda: self.enqueue_requested.emit(paths))
        if len(rows) == 1:
            fav = bool(self._rows[rows[0]].get("favorite"))
            add_menu_item(
                menu,
                "heart_filled" if fav else "heart",
                "Remove from Favourites" if fav else "Add to Favourites",
                lambda: self.favorite_requested.emit(paths[0], not fav),
            )
        self.present_menu(menu, pos)
