"""Defaults menu and window, saved setups, remembered look, and the Windows default player helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton

from rvl import __version__
from rvl.config.settings import (
    OLD_DEFAULTS_SETUP,
    AppConfig,
    ConfigStore,
    capture_setup,
    migrate_config_dict,
)
from rvl.engine.default_player import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    get_default_player_status,
    summarize_registered_extensions,
)
from rvl.engine.dll_loader import get_resource_path
from rvl.engine.win32_shell import window_corner_radius
from rvl.ui import frost
from rvl.ui.dialogs.default_player_dialog import DefaultPlayerDialog
from rvl.ui.main_window import MainWindow
from rvl.ui.tokens import accent_hex, accent_ink, glass_alpha, resolve_video_style_tokens, set_look_choices


def _window(tmp_path: Path, cfg: AppConfig | None = None) -> MainWindow:
    store = ConfigStore(base_dir=tmp_path / "cfg")
    if cfg is not None:
        store.save(cfg)
    cfg = store.load()
    cfg.interface.reduce_motion = True
    return MainWindow(store=store, config=cfg, initial_files=[], spawn_new_window_cb=lambda _f: None)


def _close(win: MainWindow) -> None:
    win.close()
    win.deleteLater()
    QApplication.instance().processEvents()


def _plain_config() -> AppConfig:
    cfg = AppConfig()
    cfg.interface.remember_window = False
    cfg.interface.start_fullscreen = False
    return cfg


@pytest.fixture
def win(tmp_path: Path):
    QApplication.instance() or QApplication([])
    w = _window(tmp_path, _plain_config())
    yield w
    _close(w)


def test_version() -> None:
    assert __version__ == "0.11.0"


@pytest.mark.parametrize("style", ["windows", "ios"])
def test_style_and_backdrop_survive_restarts(tmp_path: Path, style: str) -> None:
    QApplication.instance() or QApplication([])
    w = _window(tmp_path, _plain_config())
    w._set_app_style(style)
    w._set_window_backdrop("mica")
    w._set_appearance_preset("lagoon")
    w._set_accent_color("#FBBF24")
    w._set_glass_solidity(60)
    _close(w)
    for _ in range(2):
        w = _window(tmp_path)
        ic = w.config.interface
        assert (ic.app_style, ic.win11_backdrop, ic.appearance_preset) == (style, "mica", "lagoon")
        assert (ic.accent_color, ic.glass_solidity) == ("#FBBF24", 60)
        _close(w)


def test_old_startup_defaults_no_longer_overwrite_the_look() -> None:
    """RVL 0.10.0 put its saved copy back at every start, so a newly chosen style or backdrop never lasted."""
    old = {
        "ui_revision": 4,
        "interface": {
            "app_style": "windows",
            "win11_backdrop": "frost",
            "apply_startup_defaults": True,
            "startup_defaults": {"interface": {"app_style": "ios", "win11_backdrop": "acrylic"}},
        },
    }
    cfg = AppConfig.from_dict(migrate_config_dict(old))
    assert (cfg.interface.app_style, cfg.interface.win11_backdrop) == ("windows", "frost")
    assert cfg.interface.setups == {} and cfg.interface.start_setup == ""


@pytest.mark.parametrize("auto", [True, False])
def test_old_saved_picture_and_sound_defaults_become_a_setup(tmp_path: Path, auto: bool) -> None:
    store = ConfigStore(base_dir=tmp_path / "cfg")
    store.save(AppConfig())
    data = json.loads(store.config_path.read_text(encoding="utf-8"))
    data["ui_revision"] = 4
    data["interface"]["apply_startup_defaults"] = auto
    data["interface"]["startup_defaults"] = {
        "video": {"tone_mapping": "hable"},
        "video_geometry": {"panscan": 1.0},
        "audio": {"volume": 85.0, "device": "some-other-device"},
        "audio_eq": {"eq_2pass": True},
        "playback": {"speed": 1.25, "repeat_mode": "all"},
        "interface": {"app_style": "ios"},
    }
    store.config_path.write_text(json.dumps(data), encoding="utf-8")
    cfg = store.load()
    setup = cfg.interface.setups[OLD_DEFAULTS_SETUP]
    assert setup["playback"]["speed"] == 1.25 and "look" not in setup
    assert cfg.interface.app_style == "windows" and cfg.audio.device == "auto"
    assert cfg.interface.start_setup == (OLD_DEFAULTS_SETUP if auto else "")
    assert (cfg.video.tone_mapping == "hable") is auto
    assert (cfg.video.panscan == 1.0) is auto
    assert (cfg.audio.volume == 85.0) is auto and cfg.audio.eq_2pass is auto


def test_start_setup_never_changes_the_look_and_volume_can_be_fixed(tmp_path: Path) -> None:
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.app_style = "ios"
    cfg.subtitles.font_size = 54
    cfg.interface.setups["Night"] = capture_setup(cfg, {"speed": 1.0})
    cfg.interface.start_setup = "Night"
    cfg.interface.app_style = "windows"
    cfg.subtitles.font_size = 20
    cfg.audio.start_volume = 40
    cfg.audio.volume = 130
    store.save(cfg)
    cfg = store.load()
    assert cfg.subtitles.font_size == 54
    assert cfg.interface.app_style == "windows"
    assert cfg.audio.volume == 40


def test_bad_values_are_repaired() -> None:
    cfg = AppConfig.from_dict({
        "interface": {"accent_color": "red; }", "glass_solidity": 900, "start_view": "x", "skip_seconds": 0,
                      "volume_step": 99, "start_setup": "gone", "setups": {"ok": {}, "bad": 3}},
        "audio": {"start_volume": 900},
    })
    ic = cfg.interface
    assert (ic.accent_color, ic.glass_solidity, ic.start_view, ic.skip_seconds, ic.volume_step) == ("", 100, "home", 1, 20)
    assert ic.start_setup == "" and ic.setups == {"ok": {}} and cfg.audio.start_volume == 200


def test_defaults_menu_position_and_choices(win) -> None:
    labels = [a.text().replace("&", "") for a in win._menu_bar.actions()]
    assert labels.index("Defaults") == labels.index("View") + 1
    ios_labels = list(win.ios_menu_capsule._buttons.keys())
    assert ios_labels.index("Defaults") == ios_labels.index("View") + 1

    ic = win.config.interface
    by_text = {a.text(): a for a, _on in win._choice_actions}
    for text, check in (
        ("Maximized", lambda: ic.start_maximized and not ic.start_fullscreen),
        ("Full screen", lambda: ic.start_fullscreen and not ic.start_maximized),
        ("Normal size, centered", lambda: not ic.remember_window),
        ("Same size and place as last time", lambda: ic.remember_window and not ic.start_fullscreen),
        ("My library", lambda: ic.start_view == "library"),
        ("Ask me each time", lambda: ic.resume_playback == "ask"),
        ("Stop", lambda: not win.config.playlist.auto_advance),
        ("Repeat the same one", lambda: win.playlist.repeat_mode == "one" and win.config.playlist.auto_advance),
        ("Play the next one", lambda: win.playlist.repeat_mode == "off"),
        ("30 seconds", lambda: ic.skip_seconds == 30),
        ("2%", lambda: ic.volume_step == 2),
        ("Violet", lambda: ic.accent_color == "#A78BFA"),
        ("Strong", lambda: ic.glass_solidity == 60),
    ):
        by_text[text].trigger()
        assert check(), text
        assert by_text[text].isChecked(), text
    for act, is_on in win._choice_actions:
        assert act.isChecked() == is_on(), act.text()


def test_skip_and_volume_keys_use_the_chosen_steps(win) -> None:
    ic = win.config.interface
    ic.skip_seconds, ic.volume_step = 20, 2
    acts = win._action_dispatch_table()
    with patch.object(win.mpv, "seek_relative") as seek:
        acts["seek_fwd_short"]()
        acts["seek_back_short"]()
    assert [c.args[0] for c in seek.call_args_list] == [20, -20]
    win.vol_slider.setValue(50)
    acts["volume_up"]()
    assert win.config.audio.volume == 52
    win._on_wheel_volume(-1)
    assert win.config.audio.volume == 50


def test_setups_save_switch_and_reset(win) -> None:
    cfg = win.config
    cfg.video.saturation = 20.0
    cfg.audio.content_auto_mode = False
    cfg.audio.bass_db = 5.0
    win._set_speed(1.5)
    win.save_setup("Movie night")
    cfg.video.saturation = 0.0
    cfg.audio.bass_db = 0.0
    win._set_speed(1.0)
    win._set_app_style("ios")
    win.save_setup("Plain", ["picture"])
    win.use_setup("Movie night")
    assert cfg.video.saturation == 20.0 and cfg.audio.bass_db == 5.0
    assert cfg.interface.app_style == "windows"
    assert float(win.mpv.get_prop("speed", 0)) == 1.5
    win.use_setup("Plain")
    assert cfg.video.saturation == 0.0 and cfg.audio.bass_db == 5.0
    assert [a.text() for a in win._setups_menu.actions() if a.text()][:1] != []
    win._populate_setups_menu()
    assert [a.text() for a in win._setups_menu.actions()][:2] == ["Movie night", "Plain"]

    cfg.interface.skip_seconds = 30
    cfg.video.saved_looks["Mine"] = {"saturation": 3.0}
    win.reset_defaults_area("controls")
    assert cfg.interface.skip_seconds == 10 and cfg.audio.bass_db == 5.0
    win.reset_defaults_area("all")
    assert cfg.audio.bass_db == 0.0 and float(win.mpv.get_prop("speed", 0)) == 1.0
    assert set(cfg.interface.setups) == {"Movie night", "Plain"} and "Mine" in cfg.video.saved_looks


def test_first_screen_choices(win, tmp_path: Path) -> None:
    ic = win.config.interface
    ic.start_view = "library"
    win.open_first_screen()
    assert win.media_stack.currentWidget() is win.library_view
    win.go_home()
    song = tmp_path / "last one.mp4"
    song.write_bytes(b"x")
    win.db.record_history(str(tmp_path / "deleted.mp4"), "gone", 1, 100)
    ic.recent_files = [str(song)]
    ic.start_view = "last"
    with patch.object(win, "open_external_targets") as opened:
        win.open_first_screen()
        opened.assert_called_once_with([str(song)], replace=False)
        ic.private_mode = True
        win.open_first_screen()
        assert opened.call_count == 1


def test_every_control_in_the_defaults_window_works(win) -> None:
    """Turn every switch, pick every entry and press every button: each must change a setting or open something."""
    win.open_defaults_dialog()
    dlg = win._defaults_dialog
    for i in range(dlg.stack.count()):
        dlg.show_page(i)
    dead = []

    def state() -> str:
        return json.dumps(win.config.to_dict(), sort_keys=True, default=str)

    for sw in dlg.findChildren(QPushButton):
        if type(sw).__name__ != "_IosToggleSwitch":
            continue
        a = state()
        sw.click()
        b = state()
        sw.click()
        if a == b or state() != a:
            dead.append(sw.accessibleName())
    for cmb in dlg.findChildren(QComboBox):
        name = cmb.accessibleName()
        if not cmb.isEnabled():
            continue
        for i in range(min(cmb.count(), 4)):
            dlg.refresh()
            if i >= cmb.count() or i == cmb.currentIndex():
                continue
            a = state()
            cmb.setCurrentIndex(i)
            cmb.activated.emit(i)
            if state() == a:
                dead.append(f"{name}: {cmb.itemText(i)}")
            want = cmb.itemText(i)
            dlg.refresh()
            if cmb.currentText() != want:
                dead.append(f"{name}: shows {cmb.currentText()} after choosing {want}")
    a = state()
    dlg.sld_glass.setValue(80)
    dlg._look_timer.timeout.emit()
    assert state() != a
    for value, b in dlg._swatch.items():
        if value != "custom":
            b.click()
            assert win.config.interface.accent_color == value
    assert dead == []


def test_defaults_window_buttons_open_the_right_place(win) -> None:
    win.open_defaults_dialog("Controls")
    dlg = win._defaults_dialog
    assert dlg.stack.currentIndex() == 4
    for i in range(dlg.stack.count()):
        dlg.show_page(i)
    buttons = {b.accessibleName(): b for b in dlg.findChildren(QPushButton) if b.accessibleName()}
    with patch.object(win, "open_preferences_dialog") as prefs, patch.object(win, "open_effects_dialog") as fx, \
         patch.object(win, "open_default_player_dialog") as player:
        buttons["Keyboard shortcuts"].click()
        buttons["Mouse buttons and wheel"].click()
        buttons["More picture and sound"].click()
        buttons["Default player"].click()
    assert [c.args[0] for c in prefs.call_args_list] == ["Hotkeys", "Mouse Map"]
    assert fx.call_count == 1 and player.call_count == 1
    dlg.edit_setup.setText("  My   setup ")
    dlg.btn_save_setup.click()
    assert list(win.config.interface.setups) == ["My setup"]
    with patch.object(dlg, "_ask", return_value=True):
        dlg._delete_setup("My setup")
        assert win.config.interface.setups == {}
        win.config.interface.skip_seconds = 60
        buttons["Keyboard and mouse"].click()
        assert win.config.interface.skip_seconds == 10
    with patch.object(dlg, "_ask", return_value=False):
        win.config.interface.skip_seconds = 60
        buttons["Everything above"].click()
        assert win.config.interface.skip_seconds == 60


def test_big_windows_are_frosted_with_every_backdrop(win) -> None:
    """Effects, Defaults and the other big windows blur the video behind them even with Mica or Acrylic chosen."""
    win._set_window_backdrop("acrylic")
    win.show()
    win._idle = False
    win._current_tracks = [{"type": "video", "id": 1, "albumart": False}]
    win._update_media_surface_mode()
    if not win._current_video_tokens().effective_transparency:
        pytest.skip("Windows transparency effects are off on this PC")
    assert not win.frost.active()
    win.open_defaults_dialog()
    assert win.frost.active() and len(win.frost._panels()) == 1
    win.config.video.profile = "bit_perfect"
    assert win.frost.video_rect().isEmpty()
    win.config.video.profile = "high"
    win._defaults_dialog.close()
    assert not win.frost.active()


def test_glass_ignores_rvl_windows_that_were_closed(win, tmp_path: Path) -> None:
    other = _window(tmp_path / "other", _plain_config())
    other.show()
    other.open_defaults_dialog()
    old = other.frost
    _close(other)
    QApplication.sendPostedEvents(None, int(QEvent.Type.DeferredDelete))
    assert old in frost._players
    win.open_defaults_dialog()
    assert not win._defaults_dialog.grab().isNull()
    win._set_app_style("ios")
    assert not win._defaults_dialog.grab().isNull()


def test_accent_and_glass_reach_the_tokens() -> None:
    try:
        base = resolve_video_style_tokens("windows", backdrop="frost")
        set_look_choices("#34D399", 100)
        tok = resolve_video_style_tokens("windows", backdrop="frost")
        assert tok.accent == tok.slider_fill == "#34D399"
        if base.effective_transparency:
            assert int(tok.menu_bg.rsplit(",", 1)[1].strip(" )")) > int(base.menu_bg.rsplit(",", 1)[1].strip(" )"))
        set_look_choices("#101010", 30)
        assert QColor(accent_hex()).lightnessF() > 0.5  # a dark pick is lightened so it can be seen
        assert glass_alpha(160) == 160 and accent_ink("#FBBF24") != "#FFFFFF"
    finally:
        set_look_choices("", 30)


def test_open_windows_follow_a_new_highlight_color(win) -> None:
    """The main button, the ticks and the Quick panel's corners match the look while the windows are open."""
    for style in ("windows", "ios"):
        win._set_app_style(style)
        win._set_accent_color("")
        win.open_effects_dialog(1)
        dlg = getattr(win._effects_dialog, "_backing_dlg", win._effects_dialog)
        assert "#2563EB" in dlg.btn_save_audio.styleSheet()
        win._set_accent_color("#34D399")
        assert "#34D399" in dlg.btn_save_audio.styleSheet()
        win._effects_dialog.close()
        win.toggle_quick_effects()
        quick = win._quick_effects
        if sys.platform == "win32":
            radius = window_corner_radius(int(quick.winId()))
            assert radius == round(quick._tokens.dialog_radius * quick.devicePixelRatioF())
        quick.hide()
    assert "check_" in QApplication.instance().styleSheet()
    for name in ("check_white.png", "check_dark.png"):
        assert get_resource_path("assets", "icons", name).is_file()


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
