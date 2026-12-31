"""DLL lookup, portable mode path resolution, resource paths, and LC_NUMERIC=C guard."""

from __future__ import annotations

import locale
import os
import sys
from pathlib import Path

_INITIALIZED = False


def get_app_root() -> Path:
    """Return the application base directory in dev or PyInstaller frozen builds."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def get_exe_dir() -> Path:
    """Return the directory containing the executable (or repo root in dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def is_portable_mode() -> bool:
    """Return True if portable.txt sits beside the exe (or repo root in dev)."""
    return (get_exe_dir() / "portable.txt").is_file()


def get_portable_data_dir() -> Path:
    """Return ./data directory next to the exe/repo root."""
    return get_exe_dir() / "data"


def get_resource_path(*parts: str) -> Path:
    """Resolve a bundled resource path (assets, shaders, bin, LICENSE, notices)."""
    root = get_app_root()
    candidate = root.joinpath(*parts)
    if candidate.exists():
        return candidate
    exe_dir = get_exe_dir()
    alt = exe_dir.joinpath(*parts)
    if alt.exists():
        return alt
    return candidate


def find_libmpv_dir() -> Path | None:
    """Locate the directory containing libmpv-2.dll (or mpv-2.dll / mpv-1.dll)."""
    dll_names = ("libmpv-2.dll", "mpv-2.dll", "mpv-1.dll")
    candidates: list[Path] = []

    if getattr(sys, "frozen", False):
        exe_dir = get_exe_dir()
        candidates.extend([exe_dir, exe_dir / "bin", exe_dir / "_internal", exe_dir / "_internal" / "bin"])
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            mp = Path(meipass)
            candidates.extend([mp, mp / "bin"])
    else:
        root = get_app_root()
        candidates.extend([root / "bin", root])

    env_dir = os.environ.get("RVL_MPV_DIR") or os.environ.get("LUMEN_MPV_DIR")
    if env_dir:
        candidates.insert(0, Path(env_dir))

    for d in candidates:
        if any((d / name).is_file() for name in dll_names):
            return d
    return None


def find_ffmpeg_executable(name: str = "ffmpeg.exe") -> str:
    """Locate bundled ffmpeg.exe / ffprobe.exe in bin/ or _internal/bin/, falling back to PATH."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = get_exe_dir()
        candidates.extend([exe_dir / name, exe_dir / "bin" / name, exe_dir / "_internal" / name, exe_dir / "_internal" / "bin" / name])
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            mp = Path(meipass)
            candidates.extend([mp / name, mp / "bin" / name])
    else:
        root = get_app_root()
        candidates.extend([root / "bin" / name, root / name])

    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return name


def prepare_mpv_environment() -> Path | None:
    """Set LC_NUMERIC=C and register libmpv/ffmpeg DLL paths before importing mpv."""
    global _INITIALIZED
    os.environ["LC_NUMERIC"] = "C"
    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
    except locale.Error:
        pass

    dll_dir = find_libmpv_dir()
    if dll_dir is not None and not _INITIALIZED:
        dll_str = str(dll_dir)
        current_path = os.environ.get("PATH", "")
        if dll_str not in current_path.split(os.pathsep):
            os.environ["PATH"] = dll_str + os.pathsep + current_path
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(dll_str)
    _INITIALIZED = True
    return dll_dir
