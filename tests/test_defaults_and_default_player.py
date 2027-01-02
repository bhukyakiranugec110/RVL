"""Tests for RVL v0.6.7 Defaults menu, startup defaults save/load, and Windows Default Player helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from rvl import __version__
from rvl.config.settings import (
    AppConfig,
    ConfigStore,
    apply_saved_startup_defaults,
    clear_section_default,
    save_section_default,
)
from rvl.engine.default_player import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    get_default_player_status,
    summarize_registered_extensions,
)
from rvl.ui.dialogs.default_player_dialog import DefaultPlayerDialog
from rvl.ui.main_window import MainWindow


def test_version_and_defaults_section_roundtrip(tmp_path: Path) -> None:
    assert __version__ == "0.10.0"
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.video.hdr_mode = "tonemap"
    cfg.video.tone_mapping = "hable"
    cfg.video.crop = "1920x804+0+138"
    cfg.video.panscan = 1.0
    cfg.audio.eq_enabled = True
    cfg.audio.eq_2pass = True
    cfg.audio.volume = 85.0
    cfg.subtitles.font_size = 54
    cfg.interface.app_style = "ios"
    cfg.interface.win11_backdrop = "acrylic"
    save_section_default(
        cfg,
        "all",
        extra={"speed": 1.25, "keep_pitch": True, "repeat_mode": "all", "shuffle": True},
    )
    store.save(cfg)

    # Mutate live config, then verify reload from disk restores all saved startup defaults (including crop/panscan!)
    cfg.video.hdr_mode = "auto"
    cfg.video.crop = ""
    cfg.audio.volume = 30.0
    cfg.subtitles.font_size = 20
    cfg.interface.app_style = "windows"
    store.save(cfg)

    reloaded = store.load()
    assert reloaded.video.hdr_mode == "tonemap"
    assert reloaded.video.tone_mapping == "hable"
    assert reloaded.video.crop == "1920x804+0+138"
    assert reloaded.video.panscan == 1.0
    assert reloaded.audio.eq_2pass is True
    assert reloaded.audio.volume == 85.0
    assert reloaded.subtitles.font_size == 54
    assert reloaded.interface.app_style == "ios"
    assert reloaded.interface.startup_defaults["playback"]["speed"] == 1.25

    # Disable auto-load -> manual apply still works, clear removes only target section
    clear_section_default(reloaded, "audio")
    assert "audio" not in reloaded.interface.startup_defaults
    assert "video" in reloaded.interface.startup_defaults
    applied = apply_saved_startup_defaults(reloaded, sections=["video"])
    assert applied == ["video"]


def test_defaults_menu_position_and_ios_capsule(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.remember_window = False
    cfg.interface.window_maximized = False
    store.save(cfg)
    win = MainWindow(store=store, config=cfg, initial_files=[], spawn_new_window_cb=lambda _f: None)
    try:
        labels = [a.text().replace("&", "") for a in win._menu_bar.actions()]
        assert "View" in labels
        assert "Defaults" in labels
        assert labels.index("Defaults") == labels.index("View") + 1
        ios_labels = list(win.ios_menu_capsule._buttons.keys())
        assert ios_labels.index("Defaults") == ios_labels.index("View") + 1

        # Save & reload video defaults through MainWindow methods + verify tick marks & start_fullscreen default
        assert win.config.interface.start_fullscreen is True
        assert not win._def_submenus["video"][0].title().startswith("✓ ")
        assert not win._def_save_actions["video"].isChecked()
        win.config.video.tone_mapping = "mobius"
        win._save_default_section("video")
        assert win._def_submenus["video"][0].title().startswith("✓ ")
        assert win._def_save_actions["video"].isChecked()
        win.config.video.tone_mapping = "bt.2390"
        win._load_default_section("video")
        assert win.config.video.tone_mapping == "mobius"
        win._clear_default_section("video")
        assert not win._def_submenus["video"][0].title().startswith("✓ ")
        assert not win._def_save_actions["video"].isChecked()
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


def test_default_player_helpers_and_dialog() -> None:
    assert ".mkv" in VIDEO_EXTENSIONS and ".mp4" in VIDEO_EXTENSIONS
    assert ".flac" in AUDIO_EXTENSIONS and ".mp3" in AUDIO_EXTENSIONS
    assert "MKV" in summarize_registered_extensions(VIDEO_EXTENSIONS)
    st = get_default_player_status()
    assert set(st.keys()) == {"registered", "video_default", "audio_default"}

    app = QApplication.instance() or QApplication([])
    dlg = DefaultPlayerDialog(show_dont_ask=True)
    try:
        assert dlg.chk_video.isChecked()
        assert dlg.chk_audio.isChecked()
        assert not dlg.dont_ask_again()
        dlg.chk_dont_ask.setChecked(True)
        assert dlg.dont_ask_again()
        with patch("rvl.ui.dialogs.default_player_dialog.register_as_default_player", return_value=(True, "ok")) as reg, \
             patch("rvl.ui.dialogs.default_player_dialog.open_windows_default_apps_settings", return_value=True) as op:
            dlg._on_apply()
            assert reg.call_count == 1
            assert op.call_count == 1
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()
