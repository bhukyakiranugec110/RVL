"""Background black-bar / active-picture-area detector using bundled ffmpeg cropdetect."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.engine.dll_loader import find_ffmpeg_executable

_CROP_LINE_RE = re.compile(r"\bcrop=(-?\d+):(-?\d+):(-?\d+):(-?\d+)\b")
_SAMPLE_FRACTIONS: tuple[float, ...] = (0.10, 0.233, 0.367, 0.50, 0.633, 0.767, 0.90)


def make_crop_file_cache_key(path: str) -> str:
    """Build a stable per-file cache key using normalized path, byte size, and mtime_ns."""
    try:
        p = Path(path).resolve()
        st = p.stat()
        return f"{str(p).lower()}|{int(st.st_size)}|{int(st.st_mtime_ns)}"
    except Exception:
        return str(path or "").strip().lower()


def _parse_valid_crop_rects(
    stderr_text: str,
    src_w: int,
    src_h: int,
) -> list[tuple[int, int, int, int]]:
    """Parse ffmpeg cropdetect output lines, ignoring dark/invalid frames."""
    rects: list[tuple[int, int, int, int]] = []
    min_w = max(64, int(src_w * 0.25)) if src_w > 0 else 64
    min_h = max(64, int(src_h * 0.25)) if src_h > 0 else 64
    for m in _CROP_LINE_RE.finditer(stderr_text or ""):
        try:
            w, h, x, y = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        except ValueError:
            continue
        if w < min_w or h < min_h or x < 0 or y < 0:
            continue
        if src_w > 0 and (x + w > src_w or w > src_w):
            continue
        if src_h > 0 and (y + h > src_h or h > src_h):
            continue
        rects.append((x, y, w, h))
    return rects


def detect_active_picture_rect(
    path: str,
    duration: float,
    src_w: int = 0,
    src_h: int = 0,
    *,
    cancel_event: threading.Event | None = None,
    ffmpeg_path: str | None = None,
) -> tuple[int, int, int, int] | None:
    """Sample 7 points between 10% and 90% of *path* and return the union (x, y, w, h) active rect.

    Ignores dark/empty frames where cropdetect yields invalid or tiny regions.
    Returns None if cancelled, unreadable, or no valid frames were decoded.
    """
    if not path or not Path(path).is_file():
        return None
    if cancel_event is not None and cancel_event.is_set():
        return None

    ff = ffmpeg_path or find_ffmpeg_executable("ffmpeg.exe")
    dur = float(duration or 0.0)
    if dur > 0.5:
        timestamps = [round(dur * f, 3) for f in _SAMPLE_FRACTIONS]
    else:
        timestamps = [0.0]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    collected: list[tuple[int, int, int, int]] = []

    for ts in timestamps:
        if cancel_event is not None and cancel_event.is_set():
            return None
        cmd = [
            ff,
            "-hide_banner",
            "-nostats",
            "-hwaccel",
            "none",
            "-an",
            "-sn",
            "-dn",
        ]
        if ts > 0.0:
            cmd.extend(["-ss", f"{ts:.3f}"])
        cmd.extend([
            "-i",
            path,
            "-frames:v",
            "4",
            "-vf",
            "cropdetect=limit=24/255:round=2:skip=0:reset=1",
            "-f",
            "null",
            os.devnull,
        ])
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                creationflags=creationflags,
                check=False,
            )
            collected.extend(_parse_valid_crop_rects(proc.stderr, src_w, src_h))
        except Exception:
            continue

    if cancel_event is not None and cancel_event.is_set():
        return None
    if not collected:
        return None

    # Union of all valid non-dark samples (never clips real picture content from darker scenes)
    x0 = min(r[0] for r in collected) & ~1
    y0 = min(r[1] for r in collected) & ~1
    x1 = max(r[0] + r[2] for r in collected)
    y1 = max(r[1] + r[3] for r in collected)
    if src_w >= 2:
        x0 = max(0, min(x0, src_w - 2))
        x1 = max(x0 + 2, min(x1, src_w))
    if src_h >= 2:
        y0 = max(0, min(y0, src_h - 2))
        y1 = max(y0 + 2, min(y1, src_h))

    uw = max(2, (x1 - x0) & ~1)
    uh = max(2, (y1 - y0) & ~1)
    if src_w >= 2 and x0 + uw > src_w:
        uw = max(2, (src_w - x0) & ~1)
    if src_h >= 2 and y0 + uh > src_h:
        uh = max(2, (src_h - y0) & ~1)
    return (x0, y0, uw, uh)


class CropDetectSignals(QObject):
    finished = Signal(int, str, object)  # generation, cache_key, (x, y, w, h) | None


class CropDetectWorker(QRunnable):
    """Non-blocking QRunnable running ffmpeg cropdetect for a single media file."""

    def __init__(
        self,
        generation: int,
        cache_key: str,
        path: str,
        duration: float,
        src_w: int,
        src_h: int,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self.generation = int(generation)
        self.cache_key = cache_key
        self.path = path
        self.duration = float(duration or 0.0)
        self.src_w = int(src_w or 0)
        self.src_h = int(src_h or 0)
        self.cancel_event = cancel_event
        self.signals = CropDetectSignals()

    def run(self) -> None:
        rect = detect_active_picture_rect(
            self.path,
            self.duration,
            self.src_w,
            self.src_h,
            cancel_event=self.cancel_event,
        )
        if not self.cancel_event.is_set():
            self.signals.finished.emit(self.generation, self.cache_key, rect)
