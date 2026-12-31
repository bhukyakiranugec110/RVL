"""VLC-compatible hotkeys, mouse map defaults, conflict detection, and JSON I/O."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class HotkeyDef:
    action_id: str
    label: str
    category: str
    default_key: str


HOTKEY_DEFINITIONS: tuple[HotkeyDef, ...] = (
    # Playback
    HotkeyDef("play_pause", "Play / Pause", "Playback", "Space"),
    HotkeyDef("stop", "Stop", "Playback", "X"),
    HotkeyDef("next_track", "Next Item", "Playback", "N"),
    HotkeyDef("prev_track", "Previous Item", "Playback", "P"),
    HotkeyDef("frame_step", "Frame Step Forward", "Playback", "W"),
    HotkeyDef("frame_step_back", "Frame Step Backward", "Playback", "E"),
    HotkeyDef("speed_slower", "Decrease Speed", "Playback", "["),
    HotkeyDef("speed_faster", "Increase Speed", "Playback", "]"),
    HotkeyDef("speed_normal", "Normal Speed (1.0x)", "Playback", "="),
    HotkeyDef("goto_time", "Jump to Time...", "Playback", "Ctrl+T"),
    HotkeyDef("ab_loop", "Toggle A-B Loop", "Playback", "Shift+L"),
    HotkeyDef("cycle_loop", "Cycle Repeat Mode", "Playback", "L"),
    HotkeyDef("toggle_shuffle", "Toggle Shuffle", "Playback", "R"),
    # Seeking
    HotkeyDef("seek_back_tiny", "Jump Back 3s", "Seeking", "Shift+Left"),
    HotkeyDef("seek_fwd_tiny", "Jump Forward 3s", "Seeking", "Shift+Right"),
    HotkeyDef("seek_back_short", "Jump Back 10s", "Seeking", "Left"),
    HotkeyDef("seek_fwd_short", "Jump Forward 10s", "Seeking", "Right"),
    HotkeyDef("seek_back_medium", "Jump Back 30s", "Seeking", "Alt+Left"),
    HotkeyDef("seek_fwd_medium", "Jump Forward 30s", "Seeking", "Alt+Right"),
    HotkeyDef("seek_back_long", "Jump Back 1 min", "Seeking", "Ctrl+Left"),
    HotkeyDef("seek_fwd_long", "Jump Forward 1 min", "Seeking", "Ctrl+Right"),
    # Audio
    HotkeyDef("volume_up", "Volume Up", "Audio", "Up"),
    HotkeyDef("volume_down", "Volume Down", "Audio", "Down"),
    HotkeyDef("mute", "Mute / Unmute", "Audio", "M"),
    HotkeyDef("cycle_audio", "Cycle Audio Track", "Audio", "A"),
    HotkeyDef("audio_delay_minus", "Audio Delay -10 ms", "Audio", "J"),
    HotkeyDef("audio_delay_plus", "Audio Delay +10 ms", "Audio", "K"),
    # Video
    HotkeyDef("fullscreen", "Toggle Fullscreen", "Video", "F"),
    HotkeyDef("exit_fullscreen", "Exit Fullscreen", "Video", "Esc"),
    HotkeyDef("pip_toggle", "Picture-in-Picture", "Video", "Ctrl+Shift+P"),
    HotkeyDef("cycle_aspect", "Cycle Aspect Ratio", "Video", "Shift+A"),
    HotkeyDef("cycle_crop", "Cycle Crop", "Video", "C"),
    HotkeyDef("cycle_zoom", "Cycle Zoom / 1:1", "Video", "Z"),
    HotkeyDef("cycle_deinterlace", "Cycle Deinterlace", "Video", "D"),
    HotkeyDef("snapshot", "Take Snapshot", "Video", "Shift+S"),
    HotkeyDef("always_on_top", "Always on Top", "Video", "T"),
    HotkeyDef("cycle_hdr_mode", "Cycle HDR / SDR / SDR-to-HDR Mode", "Video", "Shift+H"),
    # Subtitles
    HotkeyDef("cycle_subtitle", "Cycle Subtitle Track", "Subtitles", "S"),
    HotkeyDef("cycle_secondary_sub", "Cycle Secondary Subtitle", "Subtitles", "Shift+V"),
    HotkeyDef("sub_size_up", "Subtitle Size +2", "Subtitles", ""),
    HotkeyDef("sub_size_down", "Subtitle Size -2", "Subtitles", ""),
    HotkeyDef("sub_delay_minus", "Subtitle Delay -10 ms", "Subtitles", "G"),
    HotkeyDef("sub_delay_plus", "Subtitle Delay +10 ms", "Subtitles", "H"),
    # Tools & Trim
    HotkeyDef("mark_in", "Set Trim Mark In", "Tools", "I"),
    HotkeyDef("mark_out", "Set Trim Mark Out", "Tools", "O"),
    HotkeyDef("frame_compare", "Frame Compare...", "Tools", "Ctrl+Shift+C"),
    HotkeyDef("ai_subtitles", "AI Subtitles & Translate...", "Tools", "Ctrl+Shift+A"),
    HotkeyDef("effects_filters", "Effects & Filters...", "Tools", "Ctrl+E"),
    HotkeyDef("media_info", "Media Information...", "Tools", "Ctrl+I"),
    HotkeyDef("toggle_stats", "Stats for Nerds", "Tools", "Ctrl+Shift+I"),
    HotkeyDef("track_sync", "Track Synchronization...", "Tools", "Ctrl+J"),
    HotkeyDef("preferences", "Preferences...", "Tools", "Ctrl+P"),
    # File & View
    HotkeyDef("open_file", "Open File...", "File & View", "Ctrl+O"),
    HotkeyDef("open_multiple", "Open Multiple Files...", "File & View", "Ctrl+Shift+O"),
    HotkeyDef("open_folder", "Open Folder...", "File & View", "Ctrl+F"),
    HotkeyDef("open_disc", "Open Disc (ISO / Folder)...", "File & View", "Ctrl+D"),
    HotkeyDef("new_window", "Open New Window", "File & View", "Ctrl+N"),
    HotkeyDef("toggle_playlist", "Toggle Playlist", "File & View", "Ctrl+L"),
    HotkeyDef("toggle_library", "Toggle Media Library", "File & View", "Ctrl+Shift+L"),
    HotkeyDef("toggle_music_mini", "Compact Music Mini Card", "File & View", "Ctrl+Shift+M"),
    HotkeyDef("command_palette", "Command Palette...", "File & View", "Ctrl+K"),
    HotkeyDef("toggle_touch_mode", "Toggle Touch Mode", "File & View", "Ctrl+Shift+T"),
    HotkeyDef("quit", "Quit", "File & View", "Ctrl+Q"),
)

# Mouse event slots customizable in Preferences -> Mouse Map
MOUSE_SLOTS: tuple[tuple[str, str, str], ...] = (
    ("MBTN_LEFT", "Left Click", "none"),
    ("MBTN_LEFT_DBL", "Left Double-Click", "fullscreen"),
    ("MBTN_MID", "Middle Click", "mute"),
    ("MBTN_RIGHT", "Right Click", "context_menu"),
    ("WHEEL_UP", "Wheel Up", "volume_up"),
    ("WHEEL_DOWN", "Wheel Down", "volume_down"),
    ("MBTN_BACK", "Mouse Side Back", "prev_track"),
    ("MBTN_FORWARD", "Mouse Side Forward", "next_track"),
    ("Ctrl+WHEEL_UP", "Ctrl + Wheel Up", "sub_size_up"),
    ("Ctrl+WHEEL_DOWN", "Ctrl + Wheel Down", "sub_size_down"),
    ("Shift+WHEEL_UP", "Shift + Wheel Up", "speed_faster"),
    ("Shift+WHEEL_DOWN", "Shift + Wheel Down", "speed_slower"),
    ("Alt+MBTN_LEFT", "Alt + Left Click", "pip_toggle"),
)

MOUSE_ACTION_CHOICES: tuple[tuple[str, str], ...] = (
    ("none", "Disabled / None"),
    ("play_pause", "Play / Pause"),
    ("fullscreen", "Toggle Fullscreen"),
    ("mute", "Mute / Unmute"),
    ("context_menu", "Show Context Menu"),
    ("volume_up", "Volume Up (+5%)"),
    ("volume_down", "Volume Down (-5%)"),
    ("seek_fwd_short", "Seek Forward (+10s)"),
    ("seek_back_short", "Seek Backward (-10s)"),
    ("seek_fwd_tiny", "Seek Forward (+3s)"),
    ("seek_back_tiny", "Seek Backward (-3s)"),
    ("speed_faster", "Speed Faster"),
    ("speed_slower", "Speed Slower"),
    ("sub_size_up", "Subtitle Size (+2)"),
    ("sub_size_down", "Subtitle Size (-2)"),
    ("next_track", "Next Track"),
    ("prev_track", "Previous Track"),
    ("snapshot", "Take Snapshot"),
    ("pip_toggle", "Toggle Picture-in-Picture"),
    ("stop", "Stop"),
)


def default_hotkey_bindings() -> dict[str, str]:
    """Return a fresh mapping of action_id -> default key string."""
    return {item.action_id: item.default_key for item in HOTKEY_DEFINITIONS}


def default_mouse_bindings() -> dict[str, str]:
    """Return default mouse button/wheel + modifier -> action_id map."""
    return {slot: action for slot, _lbl, action in MOUSE_SLOTS}


def normalize_key_combo(combo: str) -> str:
    """Normalize key combo casing for reliable conflict detection."""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        return ""
    mods = []
    key = parts[-1]
    for m in parts[:-1]:
        low = m.lower()
        if low in ("ctrl", "control"):
            mods.append("Ctrl")
        elif low == "shift":
            mods.append("Shift")
        elif low == "alt":
            mods.append("Alt")
        else:
            mods.append(m.capitalize())
    ordered_mods = [m for m in ("Ctrl", "Shift", "Alt") if m in mods]
    if len(key) == 1:
        key_norm = key.upper()
    else:
        key_norm = key[0].upper() + key[1:]
    return "+".join([*ordered_mods, key_norm])


def find_hotkey_conflicts(bindings: dict[str, str]) -> dict[str, list[str]]:
    """Return {normalized_key: [action_ids...]} for any duplicate non-empty bindings."""
    rev: dict[str, list[str]] = {}
    for action_id, raw_key in bindings.items():
        norm = normalize_key_combo(raw_key)
        if not norm:
            continue
        rev.setdefault(norm, []).append(action_id)
    return {k: v for k, v in rev.items() if len(v) > 1}


def qt_key_to_mpv_key(qt_seq: str) -> str:
    """Convert a Qt portable key sequence string into an mpv `keybind` key name."""
    if not qt_seq:
        return ""
    parts = [p.strip() for p in qt_seq.split("+") if p.strip()]
    if not parts:
        return ""
    mpv_mods = []
    for m in parts[:-1]:
        low = m.lower()
        if low in ("ctrl", "control"):
            mpv_mods.append("Ctrl")
        elif low == "shift":
            mpv_mods.append("Shift")
        elif low == "alt":
            mpv_mods.append("Alt")
    key = parts[-1]
    key_map = {
        "Space": "SPACE",
        "Esc": "ESC",
        "Escape": "ESC",
        "Left": "LEFT",
        "Right": "RIGHT",
        "Up": "UP",
        "Down": "DOWN",
        "Return": "ENTER",
        "Enter": "ENTER",
        "Tab": "TAB",
        "Backspace": "BS",
        "Del": "DEL",
        "Delete": "DEL",
    }
    mpv_key = key_map.get(key, key.lower() if len(key) == 1 and not ("Shift" in mpv_mods) else key)
    if len(key) == 1 and key.isalpha():
        if "Shift" in mpv_mods:
            mpv_key = key.upper()
            mpv_mods = [m for m in mpv_mods if m != "Shift"]
        else:
            mpv_key = key.lower()
    return "+".join([*mpv_mods, mpv_key])


def export_input_bindings(path: str | Path, hotkeys: dict[str, str], mouse_bindings: dict[str, str]) -> None:
    payload = {"hotkeys": dict(hotkeys), "mouse_bindings": dict(mouse_bindings)}
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def import_input_bindings(path: str | Path) -> tuple[dict[str, str], dict[str, str]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid bindings JSON")
    hk = default_hotkey_bindings()
    raw_hk = data.get("hotkeys")
    if isinstance(raw_hk, dict):
        for k, v in raw_hk.items():
            if k in hk and isinstance(v, str):
                hk[k] = v
    mb = default_mouse_bindings()
    raw_mb = data.get("mouse_bindings")
    if isinstance(raw_mb, dict):
        for k, v in raw_mb.items():
            if k in mb and isinstance(v, str):
                mb[k] = v
    return hk, mb
