"""DVD/Blu-ray detection, CUE sheet parsing, and external subtitle discovery."""

from __future__ import annotations

import re
from pathlib import Path

from rvl.playlist.item import PlaylistItem, SUBTITLE_EXTENSIONS


def detect_disc_source(path_str: str) -> tuple[str, str] | None:
    """Detect whether *path_str* is a DVD or Blu-ray folder or ISO.

    Returns ("bluray"|"dvd", device_path) or None for regular media files.
    """
    p = Path(path_str)
    if p.is_dir():
        if (p / "BDMV").is_dir() or p.name.upper() == "BDMV":
            device = str(p.parent if p.name.upper() == "BDMV" else p)
            return ("bluray", device)
        if (p / "VIDEO_TS").is_dir() or p.name.upper() == "VIDEO_TS":
            device = str(p.parent if p.name.upper() == "VIDEO_TS" else p)
            return ("dvd", device)
        return None

    if p.suffix.lower() == ".iso":
        # Heuristic: Blu-ray ISOs are typically > 9 GB or named BD/BluRay; otherwise try bluray/dvd fallback
        name_low = p.name.lower()
        if "bluray" in name_low or "blu-ray" in name_low or "bdmv" in name_low:
            return ("bluray", str(p))
        try:
            if p.stat().st_size > 9 * 1024 * 1024 * 1024:
                return ("bluray", str(p))
        except OSError:
            pass
        return ("dvd", str(p))

    return None


def find_matching_subtitles(media_path: str, mode: str = "fuzzy") -> list[str]:
    """Find external subtitle files matching *media_path* in the same folder or Subs/Subtitles."""
    if mode == "no":
        return []
    p = Path(media_path)
    if not p.exists() or p.is_dir():
        return []

    stem = p.stem.lower()
    search_dirs = [p.parent]
    for sub_dir_name in ("Subs", "subs", "Subtitles", "subtitles", p.stem):
        sub_dir = p.parent / sub_dir_name
        if sub_dir.is_dir():
            search_dirs.append(sub_dir)

    found: list[str] = []
    seen: set[str] = set()

    for d in search_dirs:
        try:
            entries = sorted(d.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or entry.suffix.lower() not in SUBTITLE_EXTENSIONS:
                continue
            entry_stem = entry.stem.lower()
            matched = False
            if mode == "all":
                matched = True
            elif mode == "exact":
                matched = entry_stem == stem or entry_stem.startswith(stem + ".")
            else:  # fuzzy
                matched = (
                    entry_stem == stem
                    or entry_stem.startswith(stem + ".")
                    or entry_stem.startswith(stem + "_")
                    or entry_stem.startswith(stem + " ")
                    or stem in entry_stem
                    or d != p.parent
                )
            if matched:
                resolved = str(entry.resolve())
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(resolved)
    return found


def parse_cue_sheet(cue_path: str) -> list[PlaylistItem]:
    """Parse a local .cue file into track PlaylistItems with start/end timestamps."""
    p = Path(cue_path)
    if not p.is_file():
        return []
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    album_performer = ""
    album_title = ""
    current_file: str | None = None
    tracks: list[dict[str, object]] = []
    current_track: dict[str, object] | None = None

    file_re = re.compile(r'^\s*FILE\s+"([^"]+)"', re.IGNORECASE)
    track_re = re.compile(r"^\s*TRACK\s+(\d+)\s+AUDIO", re.IGNORECASE)
    title_re = re.compile(r'^\s*TITLE\s+"([^"]*)"', re.IGNORECASE)
    perf_re = re.compile(r'^\s*PERFORMER\s+"([^"]*)"', re.IGNORECASE)
    index_re = re.compile(r"^\s*INDEX\s+01\s+(\d+):(\d+):(\d+)", re.IGNORECASE)

    for line in lines:
        if m := file_re.match(line):
            rel = Path(m.group(1))
            resolved = (p.parent / rel) if not rel.is_absolute() else rel
            current_file = str(resolved)
        elif m := track_re.match(line):
            if current_track is not None:
                tracks.append(current_track)
            current_track = {
                "num": int(m.group(1)),
                "file": current_file or "",
                "title": "",
                "performer": "",
                "start": 0.0,
            }
        elif m := title_re.match(line):
            if current_track is not None:
                current_track["title"] = m.group(1)
            else:
                album_title = m.group(1)
        elif m := perf_re.match(line):
            if current_track is not None:
                current_track["performer"] = m.group(1)
            else:
                album_performer = m.group(1)
        elif m := index_re.match(line):
            if current_track is not None:
                mins, secs, frames = int(m.group(1)), int(m.group(2)), int(m.group(3))
                current_track["start"] = mins * 60.0 + secs + frames / 75.0

    if current_track is not None:
        tracks.append(current_track)

    items: list[PlaylistItem] = []
    for idx, tr in enumerate(tracks):
        fpath = str(tr["file"])
        if not fpath or not Path(fpath).is_file():
            continue
        start = float(tr["start"])  # type: ignore[arg-type]
        end: float | None = None
        if idx + 1 < len(tracks) and str(tracks[idx + 1]["file"]) == fpath:
            end = float(tracks[idx + 1]["start"])  # type: ignore[arg-type]
        perf = str(tr["performer"] or album_performer)
        title_txt = str(tr["title"] or f"Track {tr['num']:02d}")
        display = f"{perf} - {title_txt}" if perf else title_txt
        items.append(
            PlaylistItem(
                path=fpath,
                title=display,
                start_time=start,
                end_time=end,
                duration=(end - start) if end is not None else None,
                is_audio_only=True,
                metadata={"artist": perf, "album": album_title, "title": title_txt},
            )
        )
    return items
