"""Playlist item definitions and strict local-only URI/path validation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

VIDEO_EXTENSIONS: frozenset[str] = frozenset({
    ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".wmv", ".asf", ".flv", ".webm",
    ".ts", ".m2ts", ".mts", ".mpg", ".mpeg", ".vob", ".ogv", ".3gp", ".3g2",
    ".rm", ".rmvb", ".mxf", ".divx", ".f4v", ".y4m", ".nut",
})

AUDIO_EXTENSIONS: frozenset[str] = frozenset({
    ".flac", ".alac", ".wav", ".aiff", ".aif", ".ape", ".wv", ".tta", ".wma",
    ".mka", ".mp3", ".aac", ".m4a", ".ogg", ".opus", ".dsf", ".dff", ".ac3",
    ".dts", ".thd", ".tak",
})

DISC_EXTENSIONS: frozenset[str] = frozenset({".iso"})
PLAYLIST_EXTENSIONS: frozenset[str] = frozenset({".m3u", ".m3u8", ".cue"})
SUBTITLE_EXTENSIONS: frozenset[str] = frozenset({
    ".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup", ".smi", ".lrc", ".ttml", ".dfxp",
})

MEDIA_EXTENSIONS: frozenset[str] = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | DISC_EXTENSIONS

_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")

BLOCKED_SCHEMES: frozenset[str] = frozenset({
    "http", "https", "rtsp", "rtsps", "rtmp", "rtmpe", "rtmps", "rtmpt",
    "mms", "mmsh", "mmst", "mmshttp", "udp", "udplite", "tcp", "tls", "dtls",
    "ftp", "ftps", "sftp", "dav", "davs", "webdav", "webdavs", "ytdl",
    "gopher", "gophers", "srt", "rtp", "srtp", "ipfs", "ipns", "smb", "nfs",
    "edl", "lavf", "ffmpeg", "libcurl",
})


_SHARE_RE = re.compile(r"^[\\/]{2}[^\\/?.:][^\\/:]*[\\/][^\\/]")
_network_folders_allowed = False


def set_network_folders_allowed(allowed: bool) -> None:
    """Let files on a NAS or another PC (\\\\server\\share) open. Off unless the user turns it on."""
    global _network_folders_allowed
    _network_folders_allowed = bool(allowed)


def is_network_folder_path(raw: str) -> bool:
    return bool(_SHARE_RE.match(str(raw).strip().strip('"')))


def normalize_local_target(raw: str) -> str | None:
    """Validate that *raw* is strictly a local file/folder or disc URI.

    Returns normalized path/URI if allowed, or None if it is a network URL or disallowed scheme.
    """
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip().strip('"')
    if not text:
        return None

    # Allow explicit dvd:// or bd:// disc URIs (local device set separately)
    low = text.lower()
    if low.startswith("dvd://") or low.startswith("bd://"):
        # Ensure no embedded remote host/URL after scheme
        rest = text.split("://", 1)[1]
        if "://" in rest:
            return None
        return text

    # Windows drive path like C:\... or C:/...
    if _DRIVE_PATH_RE.match(text):
        return os.path.normpath(text)

    if _network_folders_allowed and is_network_folder_path(text):
        return os.path.normpath(text)

    # Reject UNC paths or protocol-relative URLs (//host/...): opening one sends Windows sign-in data to that host
    if text.startswith("\\\\") or text.startswith("//"):
        return None

    # Check scheme
    m = _SCHEME_RE.match(text)
    if m:
        scheme = m.group(1).lower()
        if scheme == "file":
            parsed = urlparse(text)
            if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
                return None
            local_path = unquote(parsed.path)
            if len(local_path) >= 3 and local_path[0] == "/" and local_path[2] == ":":
                local_path = local_path[1:]
            return os.path.normpath(local_path)
        # Block all network/other schemes
        return None

    # Plain relative or local path
    return os.path.normpath(os.path.abspath(text))


def is_allowed_local_target(raw: str) -> bool:
    """Return True iff *raw* passes strict local-only validation."""
    return normalize_local_target(raw) is not None


def is_audio_only_extension(path_str: str) -> bool:
    return Path(path_str).suffix.lower() in AUDIO_EXTENSIONS


@dataclass
class PlaylistItem:
    path: str
    title: str = ""
    duration: float | None = None
    disc_type: str = ""  # "" | "dvd" | "bluray"
    disc_device: str = ""
    start_time: float | None = None
    end_time: float | None = None
    is_audio_only: bool = False
    metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.title:
            if self.disc_device:
                self.title = f"[{self.disc_type.upper()}] {Path(self.disc_device).name}"
            else:
                self.title = Path(self.path).name or self.path
        if not self.is_audio_only and not self.disc_type:
            self.is_audio_only = is_audio_only_extension(self.path)
