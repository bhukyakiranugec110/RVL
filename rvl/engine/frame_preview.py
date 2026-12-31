"""Background keyframe-only video thumbnail preview extractor with 2-second bucket LRU cache.

Rules:
- Never touches the live libmpv playback instance.
- Uses PyAV with skip_frame='NONKEY' (falling back gracefully to None on network/DRM/slow files).
- Decodes to ~160x90 RGBA, cached in 2-second buckets, LRU capped at 200 frames / ~30 MB per file.
- Debounces hover (~100 ms) and cancels stale requests via monotonic generation counters.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

_BUCKET_SEC = 2.0
_MAX_FRAMES_PER_FILE = 200
_MAX_BYTES_PER_FILE = 30 * 1024 * 1024
_THUMB_W = 160
_THUMB_H = 90
_NETWORK_PREFIXES = ("http://", "https://", "rtsp://", "rtmp://", "mms://", "udp://", "ftp://")


def _is_local_video_path(path: str) -> bool:
    if not path:
        return False
    low = path.strip().lower()
    if low.startswith(_NETWORK_PREFIXES):
        return False
    try:
        return Path(path).is_file()
    except OSError:
        return False


class _FrameExtractSignals(QObject):
    ready = Signal(int, str, int, object)  # req_id, path, bucket_idx, QImage | None


class _FrameExtractWorker(QRunnable):
    def __init__(self, req_id: int, path: str, target_sec: float, bucket_idx: int, is_stale: Callable[[int], bool]) -> None:
        super().__init__()
        self.req_id = int(req_id)
        self.path = path
        self.target_sec = max(0.0, float(target_sec))
        self.bucket_idx = int(bucket_idx)
        self._is_stale = is_stale
        self.signals = _FrameExtractSignals()

    def run(self) -> None:
        if self._is_stale(self.req_id) or not _is_local_video_path(self.path):
            self.signals.ready.emit(self.req_id, self.path, self.bucket_idx, None)
            return
        t0 = time.monotonic()
        img: QImage | None = None
        try:
            import av  # type: ignore

            with av.open(self.path) as container:
                if self._is_stale(self.req_id) or not container.streams.video:
                    self.signals.ready.emit(self.req_id, self.path, self.bucket_idx, None)
                    return
                stream = container.streams.video[0]
                stream.codec_context.skip_frame = "NONKEY"
                stream.thread_type = "AUTO"
                tb = stream.time_base
                if tb is not None and self.target_sec > 0.0:
                    pts = int(round(self.target_sec / float(tb)))
                    container.seek(max(0, pts), backward=True, any_frame=False, stream=stream)
                for frame in container.decode(stream):
                    if self._is_stale(self.req_id) or (time.monotonic() - t0) > 2.2:
                        img = None
                        break
                    reformatted = frame.reformat(width=_THUMB_W, height=_THUMB_H, format="rgba")
                    arr = reformatted.to_ndarray()
                    h, w, _ch = arr.shape
                    img = QImage(arr.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
                    break
        except Exception:
            img = None
        self.signals.ready.emit(self.req_id, self.path, self.bucket_idx, img)


class FramePreviewCache(QObject):
    """Debounced, LRU-capped background keyframe thumbnail provider for SeekSlider bubbles."""

    frame_ready = Signal(str, float, object)  # path, bucket_sec, QPixmap | None

    def __init__(self, parent: QObject | None = None, *, debounce_ms: int = 100) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cache: dict[str, OrderedDict[int, QImage]] = {}
        self._bytes_per_file: dict[str, int] = {}
        self._active_path: str = ""
        self._req_id: int = 0
        self._pending_req: tuple[str, float, int] | None = None
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(1)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(max(20, int(debounce_ms)))
        self._debounce_timer.timeout.connect(self._dispatch_pending)

    @staticmethod
    def bucket_for_time(seconds: float) -> int:
        return max(0, int(max(0.0, float(seconds)) // _BUCKET_SEC))

    def get_cached(self, path: str, seconds: float) -> QPixmap | None:
        if not path:
            return None
        b = self.bucket_for_time(seconds)
        with self._lock:
            lru = self._cache.get(path)
            if lru is None or b not in lru:
                return None
            lru.move_to_end(b)
            return QPixmap.fromImage(lru[b])

    def cache_size(self, path: str) -> int:
        with self._lock:
            lru = self._cache.get(path)
            return len(lru) if lru is not None else 0

    def put_cached_image(self, path: str, seconds: float, img: QImage) -> None:
        """Store an extracted thumbnail in the 2-second bucket LRU cache (bounded to 200 frames / 30 MB)."""
        if not path or img.isNull():
            return
        b = self.bucket_for_time(seconds)
        nbytes = int(img.sizeInBytes())
        with self._lock:
            lru = self._cache.setdefault(path, OrderedDict())
            if b in lru:
                self._bytes_per_file[path] = self._bytes_per_file.get(path, 0) - int(lru[b].sizeInBytes())
                lru.move_to_end(b)
            lru[b] = img
            self._bytes_per_file[path] = self._bytes_per_file.get(path, 0) + nbytes
            while len(lru) > _MAX_FRAMES_PER_FILE or self._bytes_per_file[path] > _MAX_BYTES_PER_FILE:
                _old_b, old_img = lru.popitem(last=False)
                self._bytes_per_file[path] = max(0, self._bytes_per_file[path] - int(old_img.sizeInBytes()))

    def set_media_path(self, path: str) -> None:
        if path != self._active_path:
            self._active_path = path
            self._req_id += 1
            self._pending_req = None
            self._debounce_timer.stop()

    def request_frame(self, path: str, seconds: float) -> QPixmap | None:
        """Return cached pixmap immediately if present, else debounce a background keyframe decode."""
        if not path:
            return None
        cached = self.get_cached(path, seconds)
        if cached is not None:
            return cached
        if not _is_local_video_path(path):
            return None
        b = self.bucket_for_time(seconds)
        self._active_path = path
        self._req_id += 1
        self._pending_req = (path, float(b * _BUCKET_SEC), b)
        self._debounce_timer.start()
        return None

    def cancel_pending(self) -> None:
        self._req_id += 1
        self._pending_req = None
        self._debounce_timer.stop()

    def shutdown(self, timeout_ms: int = 300) -> None:
        """Cancel queued extractions and wait briefly for active PyAV decode to exit cleanly."""
        self.cancel_pending()
        try:
            self._pool.clear()
            self._pool.waitForDone(max(0, int(timeout_ms)))
        except Exception:
            pass

    def _is_stale(self, req_id: int) -> bool:
        return req_id != self._req_id

    def _dispatch_pending(self) -> None:
        if self._pending_req is None:
            return
        path, target_sec, bucket_idx = self._pending_req
        self._pending_req = None
        req_id = self._req_id
        worker = _FrameExtractWorker(req_id, path, target_sec, bucket_idx, self._is_stale)
        worker.signals.ready.connect(self._on_worker_done)
        self._pool.start(worker)

    def _on_worker_done(self, req_id: int, path: str, bucket_idx: int, img_obj: object) -> None:
        if req_id != self._req_id:
            return
        if isinstance(img_obj, QImage) and not img_obj.isNull():
            self.put_cached_image(path, float(bucket_idx * _BUCKET_SEC), img_obj)
            self.frame_ready.emit(path, float(bucket_idx * _BUCKET_SEC), QPixmap.fromImage(img_obj))
        else:
            self.frame_ready.emit(path, float(bucket_idx * _BUCKET_SEC), None)
