"""Choices shared by the Defaults menu and the Defaults window."""

from __future__ import annotations

from typing import Any

WINDOW_CHOICES: tuple[tuple[str, str], ...] = (
    ("full", "Full screen"),
    ("last", "Same size and place as last time"),
    ("max", "Maximized"),
    ("normal", "Normal size, centered"),
)
VIEW_CHOICES: tuple[tuple[str, str], ...] = (
    ("home", "Home screen"),
    ("library", "My library"),
    ("last", "The last video or song"),
)
RESUME_CHOICES: tuple[tuple[str, str], ...] = (
    ("always", "Continue where I stopped"),
    ("ask", "Ask me each time"),
    ("never", "Start from the beginning"),
)
END_CHOICES: tuple[tuple[str, str], ...] = (
    ("next", "Play the next one"),
    ("stop", "Stop"),
    ("one", "Repeat the same one"),
    ("all", "Repeat the whole list"),
)
SKIP_CHOICES: tuple[int, ...] = (5, 10, 15, 20, 30, 60)
VOLUME_CHOICES: tuple[int, ...] = (1, 2, 5, 10)
BACKDROP_CHOICES: tuple[tuple[str, str], ...] = (("frost", "Frosted Glass"), ("acrylic", "Acrylic"), ("mica", "Mica"))
GLASS_CHOICES: tuple[tuple[int, str], ...] = (
    (0, "Clearest"),
    (15, "Clear"),
    (30, "Standard"),
    (60, "Strong"),
    (90, "Almost solid"),
)


def window_choice(ic: Any) -> str:
    if ic.start_fullscreen:
        return "full"
    if ic.start_maximized:
        return "max"
    return "last" if ic.remember_window else "normal"


def set_window_choice(ic: Any, choice: str) -> None:
    ic.start_fullscreen = choice == "full"
    ic.start_maximized = choice == "max"
    ic.remember_window = choice != "normal"


def end_choice(config: Any) -> str:
    mode = config.playlist.repeat_mode
    if not config.playlist.auto_advance:
        return "stop"
    return mode if mode in ("one", "all") else "next"


def set_end_choice(config: Any, choice: str) -> None:
    config.playlist.auto_advance = choice != "stop"
    config.playlist.repeat_mode = choice if choice in ("one", "all") else "off"
