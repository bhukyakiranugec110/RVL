"""The "Video profile" list: automatic, None, RVL's looks and the user's own ones, the same in every window."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox

from rvl.config.settings import VideoConfig, pick_video_look
from rvl.config.video_looks import AUTO_LOOK_TEXT, BUILTIN_VIDEO_COLOR_PROFILES, CONTENT_LABELS, NO_EFFECTS, OWN_LOOK

LookChoice = tuple[str, str]  # ("auto" | "own" | "custom" | "builtin", name)

LOOK_HELP: dict[str, str] = {
    NO_EFFECTS: "Switches every video effect off: colors, sharpening, noise and banding removal, HDR look, AI upscaling.",
    "Movie": "Warm and rich, with deeper contrast and brighter highlights.",
    "TV Series": "A milder version of Movie.",
    "Anime": "Vibrant colors, sharp lines and smooth skies.",
    "Short Video": "Shown the way it was filmed.",
    "Original / Reference": "No color changes. Your other video effects stay on.",
}


def look_choices(v: VideoConfig, kind: str = "") -> list[tuple[LookChoice, str]]:
    auto = f"Automatic (now: {CONTENT_LABELS[kind]})" if v.auto_look and kind in CONTENT_LABELS else AUTO_LOOK_TEXT
    out: list[tuple[LookChoice, str]] = [(("auto", ""), auto)]
    if not v.auto_look and v.color_profile_name == OWN_LOOK:
        out.append((("own", OWN_LOOK), OWN_LOOK))
    out.append((("builtin", NO_EFFECTS), NO_EFFECTS))
    out += [(("custom", n), f"[Profile] {n}") for n in sorted(v.saved_looks, key=str.lower)]
    out += [(("builtin", n), n) for n in BUILTIN_VIDEO_COLOR_PROFILES if n != NO_EFFECTS and n not in v.saved_looks]
    if NO_EFFECTS in v.saved_looks:
        out = [c for c in out if c[0] != ("builtin", NO_EFFECTS)]
    return out


def current_choice(v: VideoConfig) -> LookChoice:
    if v.auto_look:
        return ("auto", "")
    name = v.color_profile_name or "Default"
    return ("own" if name == OWN_LOOK else "custom" if name in v.saved_looks else "builtin", name)


def choose_look(v: VideoConfig, choice: Any) -> bool:
    """Apply a choice from the list. For "Automatic" the main window picks the look for what is playing."""
    if not isinstance(choice, (tuple, list)) or len(choice) != 2 or choice[0] == "own":
        return False
    if choice[0] == "auto":
        v.auto_look = True
        return True
    return pick_video_look(v, str(choice[1]))


def fill_look_combo(cmb: QComboBox, v: VideoConfig, kind: str = "") -> None:
    now = current_choice(v)
    with QSignalBlocker(cmb):
        cmb.clear()
        for idx, (choice, text) in enumerate(look_choices(v, kind)):
            cmb.addItem(text, choice)
            if help_text := LOOK_HELP.get(choice[1]) if choice[0] == "builtin" else "":
                cmb.setItemData(idx, help_text, Qt.ItemDataRole.ToolTipRole)
            if choice == now:
                cmb.setCurrentIndex(idx)
