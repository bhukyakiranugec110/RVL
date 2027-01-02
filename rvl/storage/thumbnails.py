"""Background FFmpeg/FFprobe workers for library scanning, thumbnails, and seek-preview sprites."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.playlist.item import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS
from rvl.storage.database import RvlDatabase

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def probe_media_file(path: str) -> dict[str, Any]:
    """Probe metadata via fast in-process PyAV (falling back to ffprobe for obscure containers)."""
    p = Path(path)
    out: dict[str, Any] = {
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "codec": "",
        "media_type": "audio" if p.suffix.lower() in AUDIO_EXTENSIONS else "video",
        "title": "",
        "artist": "",
        "album": "",
        "genre": "",
        "has_lyrics": False,
        "cover_bytes": None,
    }
    try:
        import av  # type: ignore
        from rvl.engine.audio_metadata import extract_audio_details

        det = extract_audio_details(path, include_cover=(p.suffix.lower() in AUDIO_EXTENSIONS))
        out["duration"] = float(det.duration_sec or 0.0)
        out["title"] = det.title if det.title != p.stem else ""
        out["artist"] = det.artist
        out["album"] = det.album
        out["genre"] = det.genre
        out["has_lyrics"] = bool(det.lyrics.plain_text or det.lyrics.lines)
        out["cover_bytes"] = det.cover_bytes
        if p.suffix.lower() not in AUDIO_EXTENSIONS:
            with av.open(path) as container:
                v_st = next(
                    (s for s in container.streams if s.type == "video" and not getattr(s.disposition, "attached_pic", False)),
                    None,
                )
                if v_st is not None:
                    out["media_type"] = "video"
                    out["width"] = int(v_st.codec_context.width or 0)
                    out["height"] = int(v_st.codec_context.height or 0)
                    out["codec"] = str(v_st.codec_context.name or "")
                elif det.codec:
                    out["media_type"] = "audio"
                    out["codec"] = det.codec
        else:
            out["media_type"] = "audio"
            out["codec"] = det.codec
        if out["duration"] > 0 or out["codec"]:
            return out
    except Exception:
        pass

    ffprobe = find_ffmpeg_executable("ffprobe.exe")
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0 or not proc.stdout:
            return out
        data = json.loads(proc.stdout)
        fmt = data.get("format") or {}
        if fmt.get("duration"):
            out["duration"] = float(fmt["duration"])
        streams = data.get("streams") or []
        v_stream = next(
            (s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")),
            None,
        )
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if v_stream:
            out["media_type"] = "video"
            out["width"] = int(v_stream.get("width") or 0)
            out["height"] = int(v_stream.get("height") or 0)
            out["codec"] = str(v_stream.get("codec_name") or "")
        elif a_stream:
            out["media_type"] = "audio"
            out["codec"] = str(a_stream.get("codec_name") or "")
    except Exception:
        pass
    return out


def generate_card_thumbnail(media_path: str, out_jpg: Path, duration: float) -> bool:
    """Extract a 320x180 JPEG card thumbnail for *media_path*."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    ts = max(0.2, min(duration * 0.15, 60.0)) if duration > 1.5 else 0.0
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-ss",
                f"{ts:.2f}",
                "-i",
                media_path,
                "-frames:v",
                "1",
                "-vf",
                "scale=320:-2:flags=bilinear",
                "-q:v",
                "4",
                str(out_jpg),
            ],
            capture_output=True,
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
        return proc.returncode == 0 and out_jpg.is_file() and out_jpg.stat().st_size > 0
    except Exception:
        return False


def generate_seek_sprite_sheet(
    media_path: str,
    out_jpg: Path,
    duration: float,
    cols: int = 10,
    rows: int = 5,
) -> tuple[bool, float]:
    """Generate a pre-computed seek preview sprite grid JPEG; returns (ok, interval_sec)."""
    if duration <= 1.0:
        return (False, 0.0)
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    total_frames = max(1, cols * rows)
    interval = max(0.5, duration / total_frames)
    fps_expr = 1.0 / interval
    vf = (
        f"fps={fps_expr:.6f},scale=160:90:force_original_aspect_ratio=decrease,"
        f"pad=160:90:(ow-iw)/2:(oh-ih)/2,tile={cols}x{rows}"
    )

    def _run(keyframes_only: bool, timeout_s: int) -> bool:
        cmd = [ffmpeg, "-y", "-v", "error"]
        if keyframes_only:
            # Decode only keyframes: 10-50x faster on long/high-res files, and with
            # tiles spaced >= several seconds apart the visual result is the same.
            cmd += ["-skip_frame", "nokey"]
        cmd += [
            "-i", media_path,
            "-an", "-sn", "-dn",
            "-vf", vf,
            "-frames:v", "1",
            "-q:v", "5",
            str(out_jpg),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout_s,
                creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            return False
        return proc.returncode == 0 and out_jpg.is_file() and out_jpg.stat().st_size > 0

    # Short clips have tiles closer together than typical GOP spacing, so keep full decode there.
    if interval >= 4.0 and _run(keyframes_only=True, timeout_s=45):
        return (True, interval)
    if _run(keyframes_only=False, timeout_s=45):
        return (True, interval)
    return (False, 0.0)


class WorkerSignals(QObject):
    progress = Signal(int, int, str)  # done, total, current_file
    item_ready = Signal(str)
    finished = Signal()


def _tell(signals: WorkerSignals, name: str, *args) -> None:
    """Report progress; RVL may have been closed while the picture was still being made."""
    try:
        getattr(signals, name).emit(*args)
    except RuntimeError:
        pass


class LibraryScanWorker(QRunnable):
    """Background worker scanning watched folders, probing metadata, and caching thumbnails/sprites."""

    def __init__(
        self,
        db: RvlDatabase,
        data_dir: Path,
        generate_sprites: bool = True,
        private_mode: bool = False,
    ) -> None:
        super().__init__()
        self.db = db
        self.data_dir = data_dir
        self.generate_sprites = generate_sprites
        self.private_mode = private_mode
        self.signals = WorkerSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        folders = self.db.list_watched_folders()
        media_exts = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
        to_process: list[tuple[int, Path]] = []

        for f in folders:
            if self.cancel_event.is_set():
                break
            root = Path(f["path"])
            fid = int(f["id"])
            if not root.is_dir():
                continue
            if f["recursive"]:
                for dirpath, _dirs, files in os.walk(root):
                    if self.cancel_event.is_set():
                        break
                    for fn in files:
                        fp = Path(dirpath) / fn
                        if fp.suffix.lower() in media_exts:
                            to_process.append((fid, fp))
            else:
                for fp in root.iterdir():
                    if fp.is_file() and fp.suffix.lower() in media_exts:
                        to_process.append((fid, fp))

        total = len(to_process)
        thumbs_dir = self.data_dir / "thumbs"
        sprites_dir = self.data_dir / "sprites"

        for idx, (fid, fp) in enumerate(to_process, start=1):
            if self.cancel_event.is_set():
                break
            path_str = str(fp)
            _tell(self.signals, "progress", idx - 1, total, fp.name)
            try:
                st = fp.stat()
            except OSError:
                continue

            existing = self.db.get_library_item(path_str)
            if existing and abs(existing.date_modified - st.st_mtime) < 1.0 and existing.duration > 0:
                continue

            info = probe_media_file(path_str)
            thumb_path = existing.thumb_path if existing else ""
            sprite_path = existing.sprite_path if existing else ""
            s_cols = existing.sprite_cols if existing else 0
            s_rows = existing.sprite_rows if existing else 0
            s_interval = existing.sprite_interval if existing else 0.0

            if not self.private_mode:
                key_hash = hashlib.sha1(path_str.encode("utf-8")).hexdigest()[:16]
                t_file = thumbs_dir / f"{key_hash}.jpg"
                if info["media_type"] == "video":
                    if not t_file.is_file():
                        if generate_card_thumbnail(path_str, t_file, info["duration"]):
                            thumb_path = str(t_file)
                    else:
                        thumb_path = str(t_file)

                    if self.generate_sprites and info["duration"] > 2.0:
                        sp_file = sprites_dir / f"{key_hash}.jpg"
                        if not sp_file.is_file():
                            ok, iv = generate_seek_sprite_sheet(path_str, sp_file, info["duration"], 10, 5)
                            if ok:
                                sprite_path = str(sp_file)
                                s_cols, s_rows, s_interval = 10, 5, iv
                        else:
                            sprite_path = str(sp_file)
                            s_cols, s_rows = 10, 5
                            s_interval = s_interval or max(0.5, info["duration"] / 50.0)
                elif info["media_type"] == "audio" and info.get("cover_bytes"):
                    if not t_file.is_file():
                        try:
                            from io import BytesIO
                            from PIL import Image

                            thumbs_dir.mkdir(parents=True, exist_ok=True)
                            img = Image.open(BytesIO(info["cover_bytes"])).convert("RGB")
                            img.thumbnail((320, 320), Image.Resampling.LANCZOS)
                            img.save(t_file, "JPEG", quality=88)
                            thumb_path = str(t_file)
                        except Exception:
                            pass
                    else:
                        thumb_path = str(t_file)

            self.db.upsert_library_item(
                path=path_str,
                folder_id=fid,
                title=info.get("title") or fp.stem,
                media_type=info["media_type"],
                duration=info["duration"],
                size_bytes=st.st_size,
                width=info["width"],
                height=info["height"],
                codec=info["codec"],
                date_modified=st.st_mtime,
                thumb_path=thumb_path,
                sprite_path=sprite_path,
                sprite_cols=s_cols,
                sprite_rows=s_rows,
                sprite_interval=s_interval,
                artist=str(info.get("artist") or ""),
                album=str(info.get("album") or ""),
                genre=str(info.get("genre") or ""),
                has_lyrics=bool(info.get("has_lyrics", False)),
            )
            _tell(self.signals, "item_ready", path_str)

        for f in folders:
            if not self.cancel_event.is_set():
                self.db.mark_folder_scanned(int(f["id"]))
        _tell(self.signals, "progress", total, total, "Done")
        _tell(self.signals, "finished")


class SingleSpriteWorker(QRunnable):
    """Generates a hover-preview sprite sheet on demand for the active playing video."""

    def __init__(self, db: RvlDatabase, data_dir: Path, media_path: str, duration: float) -> None:
        super().__init__()
        self.db = db
        self.data_dir = data_dir
        self.media_path = media_path
        self.duration = duration
        self.signals = WorkerSignals()

    def run(self) -> None:
        if self.duration <= 2.0 or not Path(self.media_path).is_file():
            _tell(self.signals, "finished")
            return
        key_hash = hashlib.sha1(self.media_path.encode("utf-8")).hexdigest()[:16]
        sp_file = self.data_dir / "sprites" / f"{key_hash}.jpg"
        ok = sp_file.is_file()
        iv = max(0.5, self.duration / 50.0)
        if not ok:
            ok, iv = generate_seek_sprite_sheet(self.media_path, sp_file, self.duration, 10, 5)
        if ok:
            try:
                self.db.update_media_thumbs(
                    self.media_path,
                    sprite_path=str(sp_file),
                    sprite_cols=10,
                    sprite_rows=5,
                    sprite_interval=iv,
                )
            except Exception:
                pass
            _tell(self.signals, "item_ready", str(sp_file))
        _tell(self.signals, "finished")
