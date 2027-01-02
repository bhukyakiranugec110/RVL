"""Regression tests for v0.6.5: Acrylic startup default, iOS mode switching, and overlay controls."""

from __future__ import annotations

import inspect
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QWidget

from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.win32_shell import apply_win11_window_style
from rvl.ui.dialogs.effects_dialog import EffectsDialog
from rvl.ui.ios_effects_sheet import IosEffectsSheet
from rvl.ui.ios_video_overlays import IosGlassMenuPopup, _KeycapRow
from rvl.ui.main_window import MainWindow
from rvl.ui.tokens import resolve_video_style_tokens


def _make_isolated_window(tmp_path: Path, *, app_style: str = "windows", backdrop: str = "acrylic") -> MainWindow:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.app_style = app_style
    cfg.interface.win11_backdrop = backdrop
    cfg.interface.remember_window = False
    cfg.interface.window_maximized = False
    cfg.interface.window_width = 1280
    cfg.interface.window_height = 720
    store.save(cfg)
    win = MainWindow(store=store, config=cfg, initial_files=[], spawn_new_window_cb=lambda _f: None)
    return win


def test_acrylic_default_across_all_layers(tmp_path: Path) -> None:
    sig_ws = inspect.signature(apply_win11_window_style)
    assert sig_ws.parameters["backdrop"].default == "acrylic"

    sig_tok = inspect.signature(resolve_video_style_tokens)
    assert sig_tok.parameters["backdrop"].default == "acrylic"

    tok_invalid = resolve_video_style_tokens("windows", backdrop="nonsense", os_transparency=True)
    tok_acrylic = resolve_video_style_tokens("windows", backdrop="acrylic", os_transparency=True)
    assert tok_invalid == tok_acrylic

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig()
    cfg.interface.win11_backdrop = "acrylic"
    fake_mpv = MagicMock()
    fake_mpv.get_display_capabilities.return_value = MagicMock(
        pnp_id="", hdr_capable=False, summary_line=lambda: "SDR 60 Hz"
    )
    fake_mpv.query_hardware_brightness.return_value = (50, "wmi")
    fake_mpv.picture_mode_text.return_value = ""
    fake_mpv.get_audio_endpoint_info.return_value = MagicMock(
        is_bluetooth=False,
        is_headphones=False,
        friendly_name="Test Speakers",
        sample_rate=48000,
        bits_per_sample=32,
        period_ms=10.0,
    )
    dlg = EffectsDialog(cfg, fake_mpv, None)
    try:
        assert dlg._video_tokens.dwm_bar_mode == "clear"
        assert dlg._video_tokens.bar_bg == tok_acrylic.bar_bg
    finally:
        dlg.close()
        dlg.deleteLater()

    win = _make_isolated_window(tmp_path, app_style="windows", backdrop="acrylic")
    try:
        assert win.control_bar._video_tokens.bar_bg == tok_acrylic.bar_bg
        assert win._menubar_host._tokens.menubar_bg == tok_acrylic.menubar_bg
        assert win.fs_controller._video_tokens.bar_bg == tok_acrylic.bar_bg
        assert win.status_popup._video_tokens.bar_bg == tok_acrylic.bar_bg
        assert win.ios_dock._tokens.bar_bg == tok_acrylic.bar_bg

        # Invalid backdrop falls back to acrylic
        win._set_window_backdrop("bogus_mode")
        assert win.config.interface.win11_backdrop == "acrylic"

        # showEvent must re-apply Win11 chrome after HWND mapping
        with patch.object(win, "_apply_win11_chrome") as spy:
            win.showEvent(QShowEvent())
            assert spy.call_count >= 1
        app.processEvents()

        # reduce_transparency forces "none" when calling apply_win11_window_style
        win.config.interface.reduce_transparency = True
        with patch("rvl.ui.main_window.apply_win11_window_style") as spy_ws:
            win._apply_win11_chrome()
            assert spy_ws.call_count == 1
            assert spy_ws.call_args[0][2] == "none"
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


def test_ios_startup_and_style_switching_no_leaks(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    win = _make_isolated_window(tmp_path, app_style="windows", backdrop="acrylic")
    try:
        win.show()
        app.processEvents()
        win._idle = False
        win._current_tracks = [{"type": "video", "id": 1, "albumart": False}]
        win._update_media_surface_mode()
        app.processEvents()
        assert win.media_stack.currentWidget() is win.video_surface

        # Switch windows -> ios -> windows -> ios with popups and effects dialogs
        win._set_app_style("ios")
        app.processEvents()
        assert win.config.interface.app_style == "ios"
        assert win.ios_dock.isVisible()
        assert win.ios_top_bar.isVisible()
        assert win.ios_menu_capsule.isVisible()
        assert not win.control_bar.isVisible()
        assert not win._menubar_host.isVisible()

        # Test stop_playback() in iOS mode keeps PURE iOS overlays on idle screen (never mixes Windows bars!)
        win.stop_playback()
        app.processEvents()
        assert win.ios_dock.isVisible()
        assert win.ios_top_bar.isVisible()
        assert win.ios_menu_capsule.isVisible()
        assert not win._menubar_host.isVisible()
        assert not win.control_bar.isVisible()
        assert not win._ios_hide_timer.isActive()
        win._idle = False
        win._current_tracks = [{"type": "video", "id": 1, "albumart": False}]
        win._update_media_surface_mode()
        app.processEvents()
        assert win.ios_dock.isVisible()

        # Open IosEffectsSheet and confirm all 4 tabs, compact sliders, no fake preview & merged closeEvent
        win.open_effects_dialog(0)
        app.processEvents()
        assert isinstance(win._effects_dialog, IosEffectsSheet)
        assert win._effects_dialog.stack.count() == 4
        assert not hasattr(win._effects_dialog, "_preview")
        sheet = win._effects_dialog
        assert sheet._backing_dlg.sld_preamp.maximumHeight() == 130
        assert sheet._backing_dlg.eq_sliders[0].maximumHeight() == 130
        assert sheet._backing_dlg.sld_comp_rms.maximumHeight() == 130
        assert sheet._backing_dlg.sld_w_delay.maximumHeight() == 130
        assert win.config.interface.ask_default_player is False
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QComboBox
        cmb = QComboBox(sheet)
        cmb.addItems(["auto", "hable", "mobius"])
        cmb.setCurrentIndex(0)
        we = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        assert win.eventFilter(cmb, we) is True
        assert cmb.currentIndex() == 0
        sheet.seg_hdr.set_value("auto")
        sheet._select_tab(1)
        sheet._select_tab(2)
        sheet._select_tab(3)
        sheet._select_tab(0)

        # Close via Done / X / close(), then reopen — MUST NOT crash or lose _backing_dlg!
        sheet.btn_done.click()
        app.processEvents()
        assert not sheet.isVisible()
        assert sheet._backing_dlg is not None
        win.open_effects_dialog(1)
        app.processEvents()
        assert win._effects_dialog.isVisible()
        assert win._effects_dialog.stack.currentIndex() == 1
        win._effects_dialog.close()
        app.processEvents()
        assert not win._effects_dialog.isVisible()
        assert win._effects_dialog._backing_dlg is not None
        win.open_effects_dialog(0)
        app.processEvents()
        assert win._effects_dialog.isVisible()

        # Hold to compare snapshots & restores all live picture controls
        win.config.video.brightness = 18.0
        sheet._begin_compare()
        assert win.config.video.brightness == 0.0
        sheet._end_compare()
        assert win.config.video.brightness == 18.0
        win.config.video.brightness = 0.0

        # Open a menu popup too, then switch back to windows
        win._open_ios_menu_by_name("Playback", anchor=win.ios_menu_capsule)
        app.processEvents()
        assert win._active_ios_popup is not None
        win._set_app_style("windows")
        app.processEvents()
        assert win._active_ios_popup is None
        assert not win.ios_dock.isVisible()
        assert not win.ios_top_bar.isVisible()
        assert not win.ios_menu_capsule.isVisible()
        assert win.control_bar.isVisible()
        assert win._menubar_host.isVisible()
        assert isinstance(win._effects_dialog, EffectsDialog)
        # Windows EffectsDialog keeps its original stretched vertical sliders (NOT compact 130px!)
        assert win._effects_dialog.sld_preamp.maximumHeight() > 130
        assert win._effects_dialog.sld_comp_rms.maximumHeight() > 130
        # Backing dialog inside closed IosEffectsSheet was cleared
        assert sheet._backing_dlg is None

        # Close EffectsDialog (now hidden), switch to ios -> stale dialog must be discarded
        win._effects_dialog.hide()
        win._set_app_style("ios")
        app.processEvents()
        assert win._effects_dialog is None
        assert win.ios_dock.isVisible()

        # Test Alt menu capsule toggle leaves it visible
        win._toggle_ios_menu_capsule()
        app.processEvents()
        win._toggle_ios_menu_capsule()
        app.processEvents()
        assert win.ios_menu_capsule.isVisible()
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


def test_ios_playback_frame_step_and_disabled_menu_rows(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    win = _make_isolated_window(tmp_path, app_style="ios", backdrop="acrylic")
    try:
        win.show()
        app.processEvents()
        win._idle = False
        win._current_tracks = [{"type": "video", "id": 1, "albumart": False}]
        win._update_media_surface_mode()
        app.processEvents()

        # Open Playback menu and click Frame Step Forward & Backward — must NOT raise TypeError
        with patch.object(win.mpv, "frame_step") as fwd_spy, patch.object(win.mpv, "frame_back_step") as back_spy:
            win._open_ios_menu_by_name("Playback", anchor=win.ios_menu_capsule)
            pop = win._active_ios_popup
            assert pop is not None
            rows = {r._label: r for r in pop.findChildren(_KeycapRow)}
            assert "Frame Step Forward" in rows
            assert "Frame Step Backward" in rows
            rows["Frame Step Forward"].click()
            app.processEvents()
            assert fwd_spy.call_count == 1

            win._open_ios_menu_by_name("Playback", anchor=win.ios_menu_capsule)
            pop = win._active_ios_popup
            assert pop is not None
            rows = {r._label: r for r in pop.findChildren(_KeycapRow)}
            rows["Frame Step Backward"].click()
            app.processEvents()
            assert back_spy.call_count == 1

        # Re-clicking the same category right after closing toggles closed instead of reopening
        win._last_ios_popup_closed = ("", 0.0)
        win._open_ios_menu_by_name("Playback", anchor=win.ios_menu_capsule)
        assert win._active_ios_popup is not None
        win._open_ios_menu_by_name("Playback", anchor=win.ios_menu_capsule)
        assert win._active_ios_popup is None

        # Disabled QActions must stay disabled in IosGlassMenuPopup
        qm = QMenu()
        a_off = qm.addAction("Disabled Entry")
        a_off.setEnabled(False)
        a_on = qm.addAction("Enabled Entry")
        triggered = []
        a_on.triggered.connect(lambda: triggered.append(True))
        pop2 = IosGlassMenuPopup(win)
        try:
            win._populate_ios_popup_from_qmenu(pop2, qm)
            r_map = {r._label: r for r in pop2.findChildren(_KeycapRow)}
            assert not r_map["Disabled Entry"].isEnabled()
            assert r_map["Enabled Entry"].isEnabled()
            r_map["Enabled Entry"].click()
            app.processEvents()
            assert triggered == [True]
        finally:
            pop2.close()
            pop2.deleteLater()

        # Verify all 3 top iOS capsules sit LEVEL on the exact same row with zero overlap at laptop & FHD widths
        for w, h in ((1280, 720), (1366, 768), (1529, 785), (1920, 1080)):
            area = QRect(0, 0, w, h)
            win.ios_top_bar.set_track_info("The.Avengers.2012.2160p.BluRay.REMUX.DV.HDR10.TrueHD.7.1.mkv")
            r_top = win.ios_top_bar.position_over_area(area)
            r_menu = win._position_ios_menu_capsule(area)
            win.ios_top_bar.layout().activate()
            win.ios_menu_capsule.layout().activate()
            assert r_menu.y() == r_top.y(), f"Top capsules not level at {w}x{h}: {r_menu.y()} vs {r_top.y()}"
            assert r_menu.height() == r_top.height(), f"Top capsule heights differ at {w}x{h}: {r_menu.height()} vs {r_top.height()}"
            # Map title_cap and right_cap into global area coords
            t_rect = QRect(r_top.topLeft() + win.ios_top_bar.title_cap.pos(), win.ios_top_bar.title_cap.size())
            rc_rect = QRect(r_top.topLeft() + win.ios_top_bar.right_cap.pos(), win.ios_top_bar.right_cap.size())
            assert not r_menu.intersects(t_rect), f"Overlap with title_cap at {w}x{h}: {r_menu} vs {t_rect}"
            assert not r_menu.intersects(rc_rect), f"Overlap with right_cap at {w}x{h}: {r_menu} vs {rc_rect}"
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


def test_ios_fullscreen_never_shows_windows_fs_controller(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    win = _make_isolated_window(tmp_path, app_style="ios", backdrop="acrylic")
    try:
        win.show()
        app.processEvents()
        win._idle = False
        win._current_tracks = [{"type": "video", "id": 1, "albumart": False}]
        win._update_media_surface_mode()
        app.processEvents()

        # Enter fullscreen via iOS mode and let settle timeout fire
        win.enter_fullscreen()
        win._on_fs_settle_timeout()
        app.processEvents()
        assert win._is_fullscreen
        assert win.ios_dock.isVisible()
        assert win.ios_top_bar.isVisible()
        assert win.ios_menu_capsule.isVisible()
        assert not win.fs_controller.isVisible()
        assert not win.control_bar.isVisible()

        # Mouse movement / mpv mouse events / direct _show_fullscreen_overlay must NEVER show fs_controller
        win._on_mpv_mouse_pos(500, 500, False)
        win._on_fullscreen_mouse_move()
        win._show_fullscreen_overlay(force_reposition=True)
        win._on_video_surface_resize_settled(win.video_surface.size())
        app.processEvents()
        assert not win.fs_controller.isVisible()
        assert win.ios_dock.isVisible()

        # Switching to windows while fullscreen brings back fs_controller and hides iOS overlays
        win._set_app_style("windows")
        app.processEvents()
        assert win.fs_controller.isVisible()
        assert not win.ios_dock.isVisible()

        # Switching back to ios while fullscreen immediately hides fs_controller again
        win._set_app_style("ios")
        app.processEvents()
        assert not win.fs_controller.isVisible()
        assert win.ios_dock.isVisible()

        # Exit fullscreen in iOS mode -> stays purely iOS
        win.exit_fullscreen()
        win._on_fs_settle_timeout()
        app.processEvents()
        assert not win._is_fullscreen
        assert not win.fs_controller.isVisible()
        assert not win.control_bar.isVisible()
        assert win.ios_dock.isVisible()
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()
