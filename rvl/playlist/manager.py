"""Playlist management: ordering, recursive folder scan, shuffle/repeat, M3U/M3U8, resume."""

from __future__ import annotations

import os
import random
from pathlib import Path

from rvl.engine.disc_utils import detect_disc_source, parse_cue_sheet
from rvl.playlist.item import (
    MEDIA_EXTENSIONS,
    PLAYLIST_EXTENSIONS,
    PlaylistItem,
    normalize_local_target,
)


class PlaylistManager:
    """In-memory playlist with repeat, shuffle, M3U/M3U8 persistence, and resume positions."""

    def __init__(self, resume_map: dict[str, float] | None = None) -> None:
        self.items: list[PlaylistItem] = []
        self.current_index: int = -1
        self.repeat_mode: str = "off"  # off | one | all
        self.shuffle: bool = False
        self._shuffle_order: list[int] = []
        self.resume_positions: dict[str, float] = dict(resume_map or {})

    def clear(self) -> None:
        self.items.clear()
        self.current_index = -1
        self._shuffle_order.clear()

    def current_item(self) -> PlaylistItem | None:
        if 0 <= self.current_index < len(self.items):
            return self.items[self.current_index]
        return None

    def add_target(
        self,
        raw_target: str,
        recursive: bool = True,
        insert_at: int | None = None,
    ) -> list[PlaylistItem]:
        """Add a local file, folder, disc folder/ISO, cue sheet, or M3U/M3U8 playlist."""
        normalized = normalize_local_target(raw_target)
        if normalized is None:
            return []

        added: list[PlaylistItem] = []
        low = normalized.lower()

        if low.startswith("dvd://") or low.startswith("bd://"):
            dtype = "dvd" if low.startswith("dvd://") else "bluray"
            added.append(PlaylistItem(path=normalized, disc_type=dtype))
        else:
            p = Path(normalized)
            if p.is_dir():
                disc = detect_disc_source(str(p))
                if disc is not None:
                    dtype, dev = disc
                    scheme = "bd://" if dtype == "bluray" else "dvd://"
                    added.append(
                        PlaylistItem(
                            path=scheme,
                            title=f"[{dtype.upper()}] {Path(dev).name}",
                            disc_type=dtype,
                            disc_device=dev,
                        )
                    )
                else:
                    files = self._scan_folder(p, recursive=recursive)
                    added.extend(PlaylistItem(path=str(f)) for f in files)
            elif p.is_file():
                ext = p.suffix.lower()
                if ext in (".m3u", ".m3u8"):
                    added.extend(self._parse_m3u(p))
                elif ext == ".cue":
                    added.extend(parse_cue_sheet(str(p)))
                elif ext == ".iso":
                    disc = detect_disc_source(str(p))
                    if disc is not None:
                        dtype, dev = disc
                        scheme = "bd://" if dtype == "bluray" else "dvd://"
                        added.append(
                            PlaylistItem(
                                path=scheme,
                                title=f"[{dtype.upper()}] {p.name}",
                                disc_type=dtype,
                                disc_device=dev,
                            )
                        )
                else:
                    # Allow explicit user-opened local media files regardless of extension
                    added.append(PlaylistItem(path=str(p)))

        if not added:
            return []

        if insert_at is None or insert_at < 0 or insert_at >= len(self.items):
            self.items.extend(added)
        else:
            for offset, item in enumerate(added):
                self.items.insert(insert_at + offset, item)
            if self.current_index >= insert_at:
                self.current_index += len(added)

        self._rebuild_shuffle()
        return added

    def _scan_folder(self, folder: Path, recursive: bool = True) -> list[Path]:
        results: list[Path] = []
        if recursive:
            for root, dirs, files in os.walk(folder):
                dirs.sort(key=str.lower)
                for fname in sorted(files, key=str.lower):
                    fp = Path(root) / fname
                    if fp.suffix.lower() in MEDIA_EXTENSIONS:
                        results.append(fp)
        else:
            try:
                for entry in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
                    if entry.is_file() and entry.suffix.lower() in MEDIA_EXTENSIONS:
                        results.append(entry)
            except OSError:
                pass
        return results

    def _parse_m3u(self, m3u_path: Path) -> list[PlaylistItem]:
        items: list[PlaylistItem] = []
        try:
            lines = m3u_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return items

        pending_title = ""
        pending_dur: float | None = None

        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#EXTINF:"):
                info = line[8:]
                if "," in info:
                    dur_part, title_part = info.split(",", 1)
                    pending_title = title_part.strip()
                    try:
                        d = float(dur_part.strip())
                        pending_dur = d if d > 0 else None
                    except ValueError:
                        pending_dur = None
                continue
            if line.startswith("#"):
                continue

            # Resolve relative paths against M3U folder, but still enforce local-only validation!
            if "://" not in line and not (len(line) >= 2 and line[1] == ":"):
                candidate = str((m3u_path.parent / line).resolve())
            else:
                candidate = line

            normalized = normalize_local_target(candidate)
            if normalized is None:
                # Reject remote/network entries inside M3U!
                pending_title = ""
                pending_dur = None
                continue

            if Path(normalized).suffix.lower() in PLAYLIST_EXTENSIONS:
                pending_title = ""
                pending_dur = None
                continue

            items.append(
                PlaylistItem(
                    path=normalized,
                    title=pending_title,
                    duration=pending_dur,
                )
            )
            pending_title = ""
            pending_dur = None
        return items

    def save_m3u(self, target_path: str) -> None:
        out = Path(target_path)
        lines = ["#EXTM3U"]
        for item in self.items:
            dur = int(item.duration) if item.duration and item.duration > 0 else -1
            lines.append(f"#EXTINF:{dur},{item.title}")
            lines.append(item.disc_device or item.path)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def remove_indices(self, indices: list[int]) -> None:
        to_remove = sorted(set(i for i in indices if 0 <= i < len(self.items)), reverse=True)
        for idx in to_remove:
            self.items.pop(idx)
            if idx < self.current_index:
                self.current_index -= 1
            elif idx == self.current_index:
                self.current_index = min(self.current_index, len(self.items) - 1)
        if not self.items:
            self.current_index = -1
        self._rebuild_shuffle()

    def move_item(self, src: int, dst: int) -> int:
        """Move item at *src* to index *dst*, preserving current_index."""
        if not (0 <= src < len(self.items)) or len(self.items) < 2:
            return self.current_index
        dst = max(0, min(len(self.items) - 1, dst))
        if src == dst:
            return self.current_index

        current = self.current_item()
        item = self.items.pop(src)
        self.items.insert(dst, item)
        if current is not None:
            self.current_index = self.items.index(current)
        self._rebuild_shuffle()
        return self.current_index

    def move_items(self, src_indices: list[int], insert_slot: int) -> int:
        """Move selected items cleanly to *insert_slot* (0..len boundary), preserving current_index."""
        n = len(self.items)
        valid = sorted(set(i for i in src_indices if 0 <= i < n))
        if not valid or n < 2:
            return self.current_index

        current = self.current_item()
        slot = max(0, min(n, int(insert_slot)))
        moved = [self.items[i] for i in valid]
        valid_set = set(valid)
        remaining = [it for i, it in enumerate(self.items) if i not in valid_set]
        before_count = sum(1 for i in valid if i < slot)
        adj_slot = max(0, min(len(remaining), slot - before_count))
        self.items = remaining[:adj_slot] + moved + remaining[adj_slot:]

        if current is not None and current in self.items:
            self.current_index = self.items.index(current)
        self._rebuild_shuffle()
        return self.current_index

    def enqueue_next(self, items: list[PlaylistItem]) -> int:
        """Insert *items* immediately after the active track (or at index 0 if stopped)."""
        if not items:
            return self.current_index
        insert_at = (self.current_index + 1) if (0 <= self.current_index < len(self.items)) else 0
        for offset, it in enumerate(items):
            self.items.insert(insert_at + offset, it)
        self._rebuild_shuffle()
        return insert_at

    def total_duration_sec(self) -> float:
        return sum(float(it.duration) for it in self.items if it.duration and it.duration > 0)

    def set_shuffle(self, enabled: bool) -> None:
        self.shuffle = enabled
        self._rebuild_shuffle()

    def _rebuild_shuffle(self) -> None:
        n = len(self.items)
        if n == 0:
            self._shuffle_order = []
            return
        indices = list(range(n))
        if self.shuffle:
            if 0 <= self.current_index < n:
                indices.remove(self.current_index)
                random.shuffle(indices)
                self._shuffle_order = [self.current_index] + indices
            else:
                random.shuffle(indices)
                self._shuffle_order = indices
        else:
            self._shuffle_order = indices

    def next_index(self, manual: bool = False) -> int | None:
        n = len(self.items)
        if n == 0:
            return None
        if not manual and self.repeat_mode == "one" and 0 <= self.current_index < n:
            return self.current_index

        order = self._shuffle_order if self.shuffle and len(self._shuffle_order) == n else list(range(n))
        if self.current_index not in order:
            return order[0]
        pos = order.index(self.current_index)
        if pos + 1 < len(order):
            return order[pos + 1]
        if self.repeat_mode == "all":
            if self.shuffle:
                self._rebuild_shuffle()
                return self._shuffle_order[0]
            return 0
        return None

    def prev_index(self) -> int | None:
        n = len(self.items)
        if n == 0:
            return None
        order = self._shuffle_order if self.shuffle and len(self._shuffle_order) == n else list(range(n))
        if self.current_index not in order:
            return order[0]
        pos = order.index(self.current_index)
        if pos - 1 >= 0:
            return order[pos - 1]
        if self.repeat_mode == "all":
            return order[-1]
        return 0

    @staticmethod
    def _norm_resume_key(key: str) -> str:
        return os.path.normcase(os.path.normpath(key))

    def record_position(self, item: PlaylistItem | None, position: float, duration: float | None) -> None:
        if item is None:
            return
        key = item.disc_device or item.path
        if not key:
            return
        norm_k = self._norm_resume_key(key)
        # Clear resume if essentially finished (>96% or within last 5s of >30s media)
        if duration and duration > 30.0 and (position >= duration - 5.0 or position / duration >= 0.96):
            self.resume_positions.pop(key, None)
            for existing in [k for k in self.resume_positions if self._norm_resume_key(k) == norm_k]:
                self.resume_positions.pop(existing, None)
        elif position >= 5.0:
            self.resume_positions[key] = round(position, 2)

    def get_resume_position(self, item: PlaylistItem | None) -> float:
        if item is None:
            return 0.0
        key = item.disc_device or item.path
        if key in self.resume_positions:
            return float(self.resume_positions[key])
        norm_k = self._norm_resume_key(key)
        for existing, val in self.resume_positions.items():
            if self._norm_resume_key(existing) == norm_k:
                return float(val)
        return 0.0
