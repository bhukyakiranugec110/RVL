"""Local SQLite store for media library, history, favourites, per-file settings, and named playlists."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from typing import Any


DB_SCHEMA_VERSION = 2


@dataclass
class LibraryRecord:
    id: int
    path: str
    folder_id: int | None
    title: str
    media_type: str
    duration: float
    size_bytes: int
    width: int
    height: int
    codec: str
    date_added: float
    date_modified: float
    thumb_path: str
    sprite_path: str
    sprite_cols: int
    sprite_rows: int
    sprite_interval: float
    is_favorite: bool
    last_position: float = 0.0
    last_played_at: float = 0.0
    artist: str = ""
    album: str = ""
    genre: str = ""
    has_lyrics: bool = False
    integrated_lufs: float | None = None
    true_peak_db: float | None = None
    waveform_json: str = ""


@dataclass
class HistoryEntry:
    id: int
    path: str
    title: str
    played_at: float
    position: float
    duration: float
    completed: bool
    thumb_path: str = ""
    is_favorite: bool = False


def migrate_legacy_database(data_dir: Path) -> Path:
    """One-time copy migration of legacy lumen.db -> rvl.db inside *data_dir*."""
    data_dir = Path(data_dir)
    rvl_db = data_dir / "rvl.db"
    legacy_db = data_dir / "lumen.db"
    if not rvl_db.exists() and legacy_db.is_file():
        data_dir.mkdir(parents=True, exist_ok=True)
        tmp_db = data_dir / "rvl.db.migrating"
        try:
            src = sqlite3.connect(str(legacy_db))
            dst = sqlite3.connect(str(tmp_db))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            tmp_db.replace(rvl_db)
        except Exception:
            if tmp_db.exists():
                tmp_db.unlink(missing_ok=True)
            shutil.copy2(legacy_db, rvl_db)
    return rvl_db


class RvlDatabase:
    """Thread-safe local SQLite storage with automatic schema migrations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.db_path.name.lower() == "rvl.db" and not self.db_path.exists():
            migrate_legacy_database(self.db_path.parent)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._ensure_indexes()

    def _ensure_indexes(self) -> None:
        """Idempotent performance tuning; safe on every start and on existing databases."""
        with self._lock:
            cur = self._conn.cursor()
            # WAL + NORMAL is durable against app crashes and much faster than FULL
            # for the frequent small writes (resume/history every few seconds).
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA temp_store=MEMORY;")
            cur.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_history_played_at ON playback_history(played_at DESC);
                CREATE INDEX IF NOT EXISTS idx_library_folder ON library_items(folder_id);
                CREATE INDEX IF NOT EXISTS idx_library_media_type ON library_items(media_type);
                CREATE INDEX IF NOT EXISTS idx_playlist_items_pl ON playlist_items(playlist_id, position);
                """
            )
            self._conn.commit()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER PRIMARY KEY)")
            row = cur.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
            ver = int(row["version"]) if row else 0
            if ver < 1:
                cur.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS watched_folders (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        path TEXT UNIQUE NOT NULL,
                        recursive INTEGER NOT NULL DEFAULT 1,
                        last_scan REAL NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS library_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        path TEXT UNIQUE NOT NULL,
                        folder_id INTEGER REFERENCES watched_folders(id) ON DELETE SET NULL,
                        title TEXT NOT NULL,
                        media_type TEXT NOT NULL DEFAULT 'video',
                        duration REAL NOT NULL DEFAULT 0,
                        size_bytes INTEGER NOT NULL DEFAULT 0,
                        width INTEGER NOT NULL DEFAULT 0,
                        height INTEGER NOT NULL DEFAULT 0,
                        codec TEXT NOT NULL DEFAULT '',
                        date_added REAL NOT NULL DEFAULT 0,
                        date_modified REAL NOT NULL DEFAULT 0,
                        thumb_path TEXT NOT NULL DEFAULT '',
                        sprite_path TEXT NOT NULL DEFAULT '',
                        sprite_cols INTEGER NOT NULL DEFAULT 0,
                        sprite_rows INTEGER NOT NULL DEFAULT 0,
                        sprite_interval REAL NOT NULL DEFAULT 0,
                        is_favorite INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS playback_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        path TEXT NOT NULL,
                        title TEXT NOT NULL,
                        played_at REAL NOT NULL,
                        position REAL NOT NULL DEFAULT 0,
                        duration REAL NOT NULL DEFAULT 0,
                        completed INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS idx_history_path_time ON playback_history(path, played_at DESC);
                    CREATE TABLE IF NOT EXISTS per_file_settings (
                        path TEXT PRIMARY KEY,
                        audio_track TEXT NOT NULL DEFAULT '',
                        sub_track TEXT NOT NULL DEFAULT '',
                        secondary_sub_track TEXT NOT NULL DEFAULT '',
                        audio_delay REAL NOT NULL DEFAULT 0,
                        sub_delay REAL NOT NULL DEFAULT 0,
                        zoom REAL NOT NULL DEFAULT 0,
                        pan_x REAL NOT NULL DEFAULT 0,
                        pan_y REAL NOT NULL DEFAULT 0,
                        aspect TEXT NOT NULL DEFAULT 'auto',
                        rotate INTEGER NOT NULL DEFAULT 0,
                        speed REAL NOT NULL DEFAULT 1.0,
                        overrides_json TEXT NOT NULL DEFAULT '{}',
                        updated_at REAL NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS playlists (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT UNIQUE NOT NULL,
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        is_active INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS playlist_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
                        position INTEGER NOT NULL,
                        path TEXT NOT NULL,
                        title TEXT NOT NULL,
                        duration REAL,
                        disc_type TEXT NOT NULL DEFAULT '',
                        disc_device TEXT NOT NULL DEFAULT '',
                        start_time REAL,
                        end_time REAL
                    );
                    """
                )
                cur.execute("DELETE FROM schema_meta")
                cur.execute("INSERT INTO schema_meta(version) VALUES (?)", (1,))
                ver = 1
            if ver < 2:
                cols = {r["name"] for r in cur.execute("PRAGMA table_info(library_items)").fetchall()}
                for col_name, col_def in (
                    ("artist", "TEXT NOT NULL DEFAULT ''"),
                    ("album", "TEXT NOT NULL DEFAULT ''"),
                    ("genre", "TEXT NOT NULL DEFAULT ''"),
                    ("has_lyrics", "INTEGER NOT NULL DEFAULT 0"),
                    ("integrated_lufs", "REAL"),
                    ("true_peak_db", "REAL"),
                    ("waveform_json", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if col_name not in cols:
                        cur.execute(f"ALTER TABLE library_items ADD COLUMN {col_name} {col_def}")
                cur.execute("DELETE FROM schema_meta")
                cur.execute("INSERT INTO schema_meta(version) VALUES (?)", (DB_SCHEMA_VERSION,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                # Lets SQLite refresh planner statistics for the new indexes; cheap no-op otherwise.
                self._conn.execute("PRAGMA optimize;")
            except sqlite3.Error:
                pass
            self._conn.close()

    # --- Watched folders ---

    def add_watched_folder(self, path: str, recursive: bool = True) -> int:
        norm = str(Path(path).resolve())
        with self._lock:
            self._conn.execute(
                "INSERT INTO watched_folders(path, recursive, last_scan) VALUES (?, ?, 0) "
                "ON CONFLICT(path) DO UPDATE SET recursive=excluded.recursive",
                (norm, 1 if recursive else 0),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id FROM watched_folders WHERE path=?", (norm,)).fetchone()
            return int(row["id"])

    def remove_watched_folder(self, folder_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM library_items WHERE folder_id=?", (folder_id,))
            self._conn.execute("DELETE FROM watched_folders WHERE id=?", (folder_id,))
            self._conn.commit()

    def list_watched_folders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT id, path, recursive, last_scan FROM watched_folders ORDER BY path").fetchall()
            return [dict(r) for r in rows]

    def mark_folder_scanned(self, folder_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE watched_folders SET last_scan=? WHERE id=?", (time.time(), folder_id))
            self._conn.commit()

    # --- Library items ---

    def upsert_library_item(
        self,
        path: str,
        folder_id: int | None,
        title: str,
        media_type: str,
        duration: float,
        size_bytes: int,
        width: int,
        height: int,
        codec: str,
        date_modified: float,
        thumb_path: str = "",
        sprite_path: str = "",
        sprite_cols: int = 0,
        sprite_rows: int = 0,
        sprite_interval: float = 0.0,
        artist: str = "",
        album: str = "",
        genre: str = "",
        has_lyrics: bool = False,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO library_items(
                    path, folder_id, title, media_type, duration, size_bytes,
                    width, height, codec, date_added, date_modified,
                    thumb_path, sprite_path, sprite_cols, sprite_rows, sprite_interval,
                    artist, album, genre, has_lyrics
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    folder_id=COALESCE(excluded.folder_id, library_items.folder_id),
                    title=excluded.title,
                    media_type=excluded.media_type,
                    duration=CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE library_items.duration END,
                    size_bytes=excluded.size_bytes,
                    width=CASE WHEN excluded.width > 0 THEN excluded.width ELSE library_items.width END,
                    height=CASE WHEN excluded.height > 0 THEN excluded.height ELSE library_items.height END,
                    codec=CASE WHEN excluded.codec != '' THEN excluded.codec ELSE library_items.codec END,
                    date_modified=excluded.date_modified,
                    thumb_path=CASE WHEN excluded.thumb_path != '' THEN excluded.thumb_path ELSE library_items.thumb_path END,
                    sprite_path=CASE WHEN excluded.sprite_path != '' THEN excluded.sprite_path ELSE library_items.sprite_path END,
                    sprite_cols=CASE WHEN excluded.sprite_cols > 0 THEN excluded.sprite_cols ELSE library_items.sprite_cols END,
                    sprite_rows=CASE WHEN excluded.sprite_rows > 0 THEN excluded.sprite_rows ELSE library_items.sprite_rows END,
                    sprite_interval=CASE WHEN excluded.sprite_interval > 0 THEN excluded.sprite_interval ELSE library_items.sprite_interval END,
                    artist=CASE WHEN excluded.artist != '' THEN excluded.artist ELSE library_items.artist END,
                    album=CASE WHEN excluded.album != '' THEN excluded.album ELSE library_items.album END,
                    genre=CASE WHEN excluded.genre != '' THEN excluded.genre ELSE library_items.genre END,
                    has_lyrics=MAX(library_items.has_lyrics, excluded.has_lyrics)
                """,
                (
                    path,
                    folder_id,
                    title,
                    media_type,
                    duration,
                    size_bytes,
                    width,
                    height,
                    codec,
                    now,
                    date_modified,
                    thumb_path,
                    sprite_path,
                    sprite_cols,
                    sprite_rows,
                    sprite_interval,
                    artist,
                    album,
                    genre,
                    1 if has_lyrics else 0,
                ),
            )
            self._conn.commit()

    def update_library_audio_analysis(
        self,
        path: str,
        *,
        integrated_lufs: float | None = None,
        true_peak_db: float | None = None,
        waveform_json: str | None = None,
        has_lyrics: bool | None = None,
        artist: str | None = None,
        album: str | None = None,
        genre: str | None = None,
        thumb_path: str | None = None,
    ) -> None:
        if not path:
            return
        wf = waveform_json or ""
        art_txt = (artist or "").strip()
        alb_txt = (album or "").strip()
        gen_txt = (genre or "").strip()
        thm_txt = (thumb_path or "").strip()
        with self._lock:
            row = self._conn.execute("SELECT id FROM library_items WHERE path=?", (path,)).fetchone()
            if not row:
                now = time.time()
                self._conn.execute(
                    "INSERT INTO library_items(path, title, media_type, date_added, date_modified) VALUES (?, ?, 'audio', ?, ?)",
                    (path, Path(path).stem, now, now),
                )
            self._conn.execute(
                """
                UPDATE library_items SET
                    integrated_lufs=COALESCE(?, integrated_lufs),
                    true_peak_db=COALESCE(?, true_peak_db),
                    waveform_json=CASE WHEN ? != '' THEN ? ELSE waveform_json END,
                    has_lyrics=CASE WHEN ? IS NOT NULL THEN ? ELSE has_lyrics END,
                    artist=CASE WHEN ? != '' THEN ? ELSE artist END,
                    album=CASE WHEN ? != '' THEN ? ELSE album END,
                    genre=CASE WHEN ? != '' THEN ? ELSE genre END,
                    thumb_path=CASE WHEN ? != '' THEN ? ELSE thumb_path END
                WHERE path=?
                """,
                (
                    integrated_lufs,
                    true_peak_db,
                    wf,
                    wf,
                    None if has_lyrics is None else (1 if has_lyrics else 0),
                    0 if has_lyrics is None else (1 if has_lyrics else 0),
                    art_txt,
                    art_txt,
                    alb_txt,
                    alb_txt,
                    gen_txt,
                    gen_txt,
                    thm_txt,
                    thm_txt,
                    path,
                ),
            )
            self._conn.commit()

    def update_media_thumbs(
        self,
        path: str,
        thumb_path: str = "",
        sprite_path: str = "",
        sprite_cols: int = 0,
        sprite_rows: int = 0,
        sprite_interval: float = 0.0,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE library_items SET
                    thumb_path=CASE WHEN ? != '' THEN ? ELSE thumb_path END,
                    sprite_path=CASE WHEN ? != '' THEN ? ELSE sprite_path END,
                    sprite_cols=CASE WHEN ? > 0 THEN ? ELSE sprite_cols END,
                    sprite_rows=CASE WHEN ? > 0 THEN ? ELSE sprite_rows END,
                    sprite_interval=CASE WHEN ? > 0 THEN ? ELSE sprite_interval END
                WHERE path=?
                """,
                (
                    thumb_path, thumb_path,
                    sprite_path, sprite_path,
                    sprite_cols, sprite_cols,
                    sprite_rows, sprite_rows,
                    sprite_interval, sprite_interval,
                    path,
                ),
            )
            self._conn.commit()

    def get_library_item(self, path: str) -> LibraryRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM library_items WHERE path=?", (path,)).fetchone()
            if not row:
                return None
            return self._row_to_lib(row)

    def set_favorite(self, path: str, fav: bool) -> None:
        from rvl.playlist.item import is_audio_only_extension

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO library_items(path, title, date_added, date_modified, is_favorite, media_type)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET is_favorite=excluded.is_favorite
                """,
                (path, Path(path).name, time.time(), time.time(), 1 if fav else 0, "audio" if is_audio_only_extension(path) else "video"),
            )
            self._conn.commit()

    def query_library_items(
        self,
        search: str = "",
        sort_by: str = "name",
        sort_desc: bool = False,
        favorites_only: bool = False,
        unwatched_only: bool = False,
        folder_prefix: str = "",
        media_type_filter: str = "",
        has_lyrics_only: bool = False,
    ) -> list[LibraryRecord]:
        sort_map = {
            "name": "LOWER(li.title)",
            "artist": "LOWER(li.artist), LOWER(li.album), LOWER(li.title)",
            "album": "LOWER(li.album), LOWER(li.title)",
            "date_added": "li.date_added",
            "date_modified": "li.date_modified",
            "duration": "li.duration",
            "size": "li.size_bytes",
            "resolution": "(li.width * li.height)",
        }
        order_expr = sort_map.get(sort_by, "LOWER(li.title)")
        direction = "DESC" if sort_desc else "ASC"

        sql = """
            SELECT li.*,
                   COALESCE(h.position, 0) AS last_position,
                   COALESCE(h.played_at, 0) AS last_played_at,
                   COALESCE(h.completed, 0) AS last_completed
            FROM library_items li
            LEFT JOIN (
                SELECT h1.path, h1.position, h1.played_at, h1.completed
                FROM playback_history h1
                INNER JOIN (
                    SELECT path, MAX(played_at) AS max_t FROM playback_history GROUP BY path
                ) h2 ON h1.path = h2.path AND h1.played_at = h2.max_t
            ) h ON li.path = h.path
            WHERE 1=1
        """
        params: list[Any] = []
        if search.strip():
            like = f"%{search.strip().lower()}%"
            sql += " AND (LOWER(li.title) LIKE ? OR LOWER(li.path) LIKE ? OR LOWER(li.artist) LIKE ? OR LOWER(li.album) LIKE ?)"
            params.extend([like, like, like, like])
        if favorites_only:
            sql += " AND li.is_favorite = 1"
        if unwatched_only:
            sql += " AND (h.played_at IS NULL OR (h.completed = 0 AND (li.duration <= 0 OR h.position / li.duration < 0.05)))"
        if folder_prefix:
            sql += " AND LOWER(li.path) LIKE ?"
            params.append(folder_prefix.lower().rstrip("\\/") + "%")
        if media_type_filter in ("audio", "video"):
            sql += " AND li.media_type = ?"
            params.append(media_type_filter)
        if has_lyrics_only:
            sql += " AND li.has_lyrics = 1"

        sql += f" ORDER BY {order_expr} {direction}"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_lib(r) for r in rows]

    @staticmethod
    def _row_to_lib(r: sqlite3.Row) -> LibraryRecord:
        keys = r.keys()
        return LibraryRecord(
            id=int(r["id"]),
            path=str(r["path"]),
            folder_id=r["folder_id"],
            title=str(r["title"]),
            media_type=str(r["media_type"]),
            duration=float(r["duration"]),
            size_bytes=int(r["size_bytes"]),
            width=int(r["width"]),
            height=int(r["height"]),
            codec=str(r["codec"]),
            date_added=float(r["date_added"]),
            date_modified=float(r["date_modified"]),
            thumb_path=str(r["thumb_path"]),
            sprite_path=str(r["sprite_path"]),
            sprite_cols=int(r["sprite_cols"]),
            sprite_rows=int(r["sprite_rows"]),
            sprite_interval=float(r["sprite_interval"]),
            is_favorite=bool(r["is_favorite"]),
            last_position=float(r["last_position"]) if "last_position" in keys else 0.0,
            last_played_at=float(r["last_played_at"]) if "last_played_at" in keys else 0.0,
            artist=str(r["artist"]) if "artist" in keys else "",
            album=str(r["album"]) if "album" in keys else "",
            genre=str(r["genre"]) if "genre" in keys else "",
            has_lyrics=bool(r["has_lyrics"]) if "has_lyrics" in keys else False,
            integrated_lufs=r["integrated_lufs"] if "integrated_lufs" in keys else None,
            true_peak_db=r["true_peak_db"] if "true_peak_db" in keys else None,
            waveform_json=str(r["waveform_json"]) if "waveform_json" in keys else "",
        )

    # --- History & Continue Watching (5% - 95%) ---

    def record_history(self, path: str, title: str, position: float, duration: float) -> None:
        if not path:
            return
        completed = 1 if (duration > 0 and position / duration >= 0.95) else 0
        now = time.time()
        with self._lock:
            # Update latest entry if played within last 10 minutes for same file, else insert
            recent = self._conn.execute(
                "SELECT id, played_at FROM playback_history WHERE path=? ORDER BY played_at DESC LIMIT 1",
                (path,),
            ).fetchone()
            if recent and (now - float(recent["played_at"])) < 600:
                self._conn.execute(
                    "UPDATE playback_history SET title=?, played_at=?, position=?, duration=?, completed=? WHERE id=?",
                    (title, now, max(0.0, position), max(0.0, duration), completed, recent["id"]),
                )
            else:
                self._conn.execute(
                    "INSERT INTO playback_history(path, title, played_at, position, duration, completed) VALUES (?, ?, ?, ?, ?, ?)",
                    (path, title, now, max(0.0, position), max(0.0, duration), completed),
                )
            self._conn.commit()

    def get_continue_watching(self, limit: int = 20) -> list[HistoryEntry]:
        sql = """
            SELECT h.*, COALESCE(li.thumb_path, '') AS thumb_path, COALESCE(li.is_favorite, 0) AS is_favorite
            FROM playback_history h
            INNER JOIN (
                SELECT path, MAX(played_at) AS max_t FROM playback_history GROUP BY path
            ) latest ON h.path = latest.path AND h.played_at = latest.max_t
            LEFT JOIN library_items li ON li.path = h.path
            WHERE h.duration > 5 AND (h.position / h.duration) BETWEEN 0.05 AND 0.95
            ORDER BY h.played_at DESC
            LIMIT ?
        """
        with self._lock:
            rows = self._conn.execute(sql, (limit,)).fetchall()
            return [self._row_to_hist(r) for r in rows]

    def get_recent_history(self, limit: int = 50) -> list[HistoryEntry]:
        sql = """
            SELECT h.*, COALESCE(li.thumb_path, '') AS thumb_path, COALESCE(li.is_favorite, 0) AS is_favorite
            FROM playback_history h
            LEFT JOIN library_items li ON li.path = h.path
            ORDER BY h.played_at DESC
            LIMIT ?
        """
        with self._lock:
            rows = self._conn.execute(sql, (limit,)).fetchall()
            return [self._row_to_hist(r) for r in rows]

    @staticmethod
    def _row_to_hist(r: sqlite3.Row) -> HistoryEntry:
        return HistoryEntry(
            id=int(r["id"]),
            path=str(r["path"]),
            title=str(r["title"]),
            played_at=float(r["played_at"]),
            position=float(r["position"]),
            duration=float(r["duration"]),
            completed=bool(r["completed"]),
            thumb_path=str(r["thumb_path"]),
            is_favorite=bool(r["is_favorite"]),
        )

    # --- Per-file settings ---

    _FILE_CHOICES = ("audio_profile_override", "video_kind")  # what the user chose for this one file

    def save_per_file_settings(self, path: str, data: dict[str, Any]) -> None:
        if not path:
            return
        overrides = dict(data.get("overrides") or {})
        for key in self._FILE_CHOICES:
            if data.get(key):
                overrides[key] = str(data[key])
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO per_file_settings(
                    path, audio_track, sub_track, secondary_sub_track,
                    audio_delay, sub_delay, zoom, pan_x, pan_y,
                    aspect, rotate, speed, overrides_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    audio_track=excluded.audio_track,
                    sub_track=excluded.sub_track,
                    secondary_sub_track=excluded.secondary_sub_track,
                    audio_delay=excluded.audio_delay,
                    sub_delay=excluded.sub_delay,
                    zoom=excluded.zoom,
                    pan_x=excluded.pan_x,
                    pan_y=excluded.pan_y,
                    aspect=excluded.aspect,
                    rotate=excluded.rotate,
                    speed=excluded.speed,
                    overrides_json=excluded.overrides_json,
                    updated_at=excluded.updated_at
                """,
                (
                    path,
                    str(data.get("audio_track", "")),
                    str(data.get("sub_track", "")),
                    str(data.get("secondary_sub_track", "")),
                    float(data.get("audio_delay", 0.0)),
                    float(data.get("sub_delay", 0.0)),
                    float(data.get("zoom", 0.0)),
                    float(data.get("pan_x", 0.0)),
                    float(data.get("pan_y", 0.0)),
                    str(data.get("aspect", "auto")),
                    int(data.get("rotate", 0)),
                    float(data.get("speed", 1.0)),
                    json.dumps(overrides),
                    time.time(),
                ),
            )
            self._conn.commit()

    def get_per_file_settings(self, path: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM per_file_settings WHERE path=?", (path,)).fetchone()
            if not row:
                return None
            out = dict(row)
            try:
                out["overrides"] = json.loads(out.pop("overrides_json", "{}") or "{}")
            except Exception:
                out["overrides"] = {}
            for key in self._FILE_CHOICES:
                out[key] = str(out["overrides"].get(key, "") or "")
            return out

    def delete_per_file_settings(self, path: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM per_file_settings WHERE path=?", (path,))
            self._conn.commit()

    # --- Multi-tab Playlists ---

    def save_all_playlists(self, tabs: list[tuple[str, list[dict[str, Any]], bool]]) -> None:
        """Persist all named playlist tabs [(name, items_dicts, is_active), ...]."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM playlist_items")
            cur.execute("DELETE FROM playlists")
            for order_idx, (name, items, active) in enumerate(tabs):
                cur.execute(
                    "INSERT INTO playlists(name, sort_order, is_active) VALUES (?, ?, ?)",
                    (name, order_idx, 1 if active else 0),
                )
                pid = cur.lastrowid
                for pos, it in enumerate(items):
                    cur.execute(
                        """
                        INSERT INTO playlist_items(
                            playlist_id, position, path, title, duration,
                            disc_type, disc_device, start_time, end_time
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            pid,
                            pos,
                            str(it.get("path", "")),
                            str(it.get("title", "")),
                            it.get("duration"),
                            str(it.get("disc_type", "")),
                            str(it.get("disc_device", "")),
                            it.get("start_time"),
                            it.get("end_time"),
                        ),
                    )
            self._conn.commit()

    def load_all_playlists(self) -> list[tuple[str, list[dict[str, Any]], bool]]:
        with self._lock:
            pl_rows = self._conn.execute("SELECT * FROM playlists ORDER BY sort_order ASC, id ASC").fetchall()
            result: list[tuple[str, list[dict[str, Any]], bool]] = []
            for pl in pl_rows:
                items = self._conn.execute(
                    "SELECT * FROM playlist_items WHERE playlist_id=? ORDER BY position ASC",
                    (pl["id"],),
                ).fetchall()
                result.append((str(pl["name"]), [dict(it) for it in items], bool(pl["is_active"])))
            return result

    # --- Privacy & Cleanup ---

    def clear_history(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM playback_history")
            self._conn.commit()

    def clear_thumbnails_metadata(self) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE library_items SET thumb_path='', sprite_path='', sprite_cols=0, sprite_rows=0, sprite_interval=0"
            )
            self._conn.commit()

    def clear_all_data(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                DELETE FROM playback_history;
                DELETE FROM per_file_settings;
                DELETE FROM library_items;
                DELETE FROM watched_folders;
                DELETE FROM playlist_items;
                DELETE FROM playlists;
                """
            )
            self._conn.commit()


LumenDatabase = RvlDatabase
