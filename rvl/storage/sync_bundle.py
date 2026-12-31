"""Local .zip backup export/import and data folder relocation (local sync alternative)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zipfile

from rvl.config.settings import AppConfig, ConfigStore
from rvl.storage.database import migrate_legacy_database


def default_backup_filename() -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"rvl_backup_{stamp}.zip"


def export_local_backup_zip(
    zip_path: str | Path,
    store: ConfigStore,
    config: AppConfig,
) -> Path:
    """Export settings, resume map, and SQLite database (playlists/history/library) to a local .zip."""
    out_zip = Path(zip_path)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    data_dir = store.data_dir_for(config)
    db_file = migrate_legacy_database(data_dir)
    if not db_file.is_file() and (data_dir / "lumen.db").is_file():
        db_file = data_dir / "lumen.db"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if store.config_path.is_file():
                zf.write(store.config_path, arcname="config.json")
            if store.resume_path.is_file():
                zf.write(store.resume_path, arcname="resume.json")
            if db_file.is_file():
                snap_db = tmp / "rvl.db"
                src_conn = sqlite3.connect(str(db_file))
                dst_conn = sqlite3.connect(str(snap_db))
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                zf.write(snap_db, arcname="rvl.db")
    return out_zip


def import_local_backup_zip(
    zip_path: str | Path,
    store: ConfigStore,
    config: AppConfig,
) -> list[str]:
    """Restore settings, resume positions, and SQLite database from a local .zip backup."""
    in_zip = Path(zip_path)
    data_dir = store.data_dir_for(config)
    store.base_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    restored: list[str] = []

    with zipfile.ZipFile(in_zip, "r") as zf:
        names = set(zf.namelist())
        if "config.json" in names:
            (store.base_dir / "config.json").write_bytes(zf.read("config.json"))
            restored.append("config.json")
        if "resume.json" in names:
            (store.base_dir / "resume.json").write_bytes(zf.read("resume.json"))
            restored.append("resume.json")
        if "rvl.db" in names:
            (data_dir / "rvl.db").write_bytes(zf.read("rvl.db"))
            restored.append("rvl.db")
        elif "lumen.db" in names:
            (data_dir / "rvl.db").write_bytes(zf.read("lumen.db"))
            restored.append("rvl.db")
    return restored


def relocate_data_folder(old_dir: Path, new_dir: Path) -> None:
    """Copy SQLite DB, thumbnails, sprites, and models to a new local/OneDrive data folder."""
    new_dir.mkdir(parents=True, exist_ok=True)
    migrate_legacy_database(old_dir)
    for item_name in ("rvl.db", "thumbs", "sprites", "models"):
        src = old_dir / item_name
        dst = new_dir / item_name
        if not src.exists() or src.resolve() == dst.resolve():
            continue
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
