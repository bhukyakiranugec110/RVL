"""Windows 10/11 non-admin HKCU default media player registration & detection (VLC-style)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

APP_REG_NAME = "RVL"
PROGID_VIDEO = "RVL.Video"
PROGID_AUDIO = "RVL.Audio"

VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".wmv", ".asf",
    ".flv", ".webm", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
    ".vob", ".ogv", ".3gp", ".rm", ".rmvb", ".mxf",
)

AUDIO_EXTENSIONS: tuple[str, ...] = (
    ".flac", ".alac", ".wav", ".aiff", ".aif", ".ape", ".wv",
    ".tta", ".wma", ".mka", ".mp3", ".aac", ".m4a", ".ogg",
    ".opus", ".dsf", ".dff", ".ac3", ".dts", ".thd",
)

PROBE_VIDEO_EXTS: tuple[str, ...] = (".mkv", ".mp4")
PROBE_AUDIO_EXTS: tuple[str, ...] = (".mp3", ".flac")


def resolve_launch_command() -> tuple[str, str]:
    """Return (command_line, icon_spec) for launching RVL from Explorer shell associations."""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return f'"{exe}" "%1"', f'"{exe}",0'
    py_exe = str(Path(sys.executable).resolve())
    return f'"{py_exe}" -m rvl "%1"', f'"{py_exe}",0'


def _read_user_choice_progid(ext: str) -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        path = rf"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            val, _ = winreg.QueryValueEx(key, "ProgId")
            return str(val or "")
    except Exception:
        return ""


def get_default_player_status() -> dict[str, bool]:
    """Check whether RVL is currently registered and set as default for common video/audio files."""
    if sys.platform != "win32":
        return {"registered": False, "video_default": False, "audio_default": False}
    registered = False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\RegisteredApplications") as key:
            val, _ = winreg.QueryValueEx(key, APP_REG_NAME)
            registered = bool(val)
    except Exception:
        registered = False

    def _is_rvl_progid(progid: str) -> bool:
        low = progid.strip().lower()
        return low in (PROGID_VIDEO.lower(), PROGID_AUDIO.lower()) or low.startswith("rvl.")

    video_default = any(_is_rvl_progid(_read_user_choice_progid(ext)) for ext in PROBE_VIDEO_EXTS)
    audio_default = any(_is_rvl_progid(_read_user_choice_progid(ext)) for ext in PROBE_AUDIO_EXTS)
    return {
        "registered": registered,
        "video_default": video_default,
        "audio_default": audio_default,
    }


def register_as_default_player(
    *,
    include_video: bool = True,
    include_audio: bool = True,
    command_override: str = "",
    icon_override: str = "",
) -> tuple[bool, str]:
    """Register RVL capabilities & ProgIDs in HKCU so Windows Default Apps lists RVL cleanly."""
    if sys.platform != "win32":
        return False, "Default media player registration is supported on Windows only."
    if not include_video and not include_audio:
        return False, "Select at least Video or Audio files to register."
    try:
        import winreg

        cmd, ico = resolve_launch_command()
        if command_override:
            cmd = command_override
        if icon_override:
            ico = icon_override

        def _set_progid(progid: str, friendly: str) -> None:
            base = rf"Software\Classes\{progid}"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, friendly)
                winreg.SetValueEx(k, "FriendlyTypeName", 0, winreg.REG_SZ, friendly)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\DefaultIcon") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, ico)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\shell\open\command") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)

        exts: list[tuple[str, str]] = []
        if include_video:
            _set_progid(PROGID_VIDEO, "RVL Video File")
            exts.extend((ext, PROGID_VIDEO) for ext in VIDEO_EXTENSIONS)
        if include_audio:
            _set_progid(PROGID_AUDIO, "RVL Audio File")
            exts.extend((ext, PROGID_AUDIO) for ext in AUDIO_EXTENSIONS)

        # Register Applications\RVL.exe for "Open with"
        exe_name = os.path.basename(sys.executable) if getattr(sys, "frozen", False) else "RVL.exe"
        app_base = rf"Software\Classes\Applications\{exe_name}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_base) as k:
            winreg.SetValueEx(k, "FriendlyAppName", 0, winreg.REG_SZ, "RVL Media Player")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{app_base}\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{app_base}\SupportedTypes") as k:
            for ext, _prog in exts:
                winreg.SetValueEx(k, ext, 0, winreg.REG_SZ, "")

        # Register Windows Default Apps Capabilities
        cap_path = rf"Software\{APP_REG_NAME}\Capabilities"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cap_path) as k:
            winreg.SetValueEx(k, "ApplicationName", 0, winreg.REG_SZ, "RVL Media Player")
            winreg.SetValueEx(
                k,
                "ApplicationDescription",
                0,
                winreg.REG_SZ,
                "Fast offline HDR video and high-resolution audio player for Windows.",
            )
            winreg.SetValueEx(k, "ApplicationIcon", 0, winreg.REG_SZ, ico)

        assoc_path = rf"{cap_path}\FileAssociations"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, assoc_path) as k:
            for ext, prog in exts:
                winreg.SetValueEx(k, ext, 0, winreg.REG_SZ, prog)
                # Also advertise OpenWithProgids so RVL appears immediately in Explorer Open With
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{ext}\OpenWithProgids") as ow:
                    winreg.SetValueEx(ow, prog, 0, winreg.REG_NONE, b"")

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\RegisteredApplications") as k:
            winreg.SetValueEx(k, APP_REG_NAME, 0, winreg.REG_SZ, cap_path)

        return True, f"Registered {len(exts)} media file types for RVL in Windows Default Apps."
    except Exception as exc:
        return False, f"Could not register file associations: {exc}"


def open_windows_default_apps_settings(registered_app: str = APP_REG_NAME) -> bool:
    """Open Windows 10/11 Default Apps page straight to RVL (falls back to generic Default Apps)."""
    if sys.platform != "win32":
        return False
    target = QUrl(f"ms-settings:defaultapps?registeredAppUser={registered_app}")
    if QDesktopServices.openUrl(target):
        return True
    return QDesktopServices.openUrl(QUrl("ms-settings:defaultapps"))


def summarize_registered_extensions(exts: Iterable[str]) -> str:
    items = [e.lstrip(".").upper() for e in exts]
    return ", ".join(items[:8]) + ("…" if len(items) > 8 else "")
