from __future__ import annotations

import pytest
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from rvl.config.settings import ConfigStore
from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.engine.win32_display import AudioEndpointInfo, WindowsHdrInfo
from rvl.ui.dialogs.effects_dialog import EffectsDialog
from rvl.ui.dialogs.preferences_dialog import PreferencesDialog
from rvl.ui.fullscreen_controller import FloatingControlBar, StatusBadgeDetailPopup
from rvl.ui.main_window import MainWindow
from rvl.ui.stats_overlay import StatsOverlayWidget

ROOT = Path(__file__).resolve().parent.parent
TEST_MEDIA = ROOT / "test_media"


@pytest.fixture(autouse=True)
def _wired_sound_device(monkeypatch):
    """The sound rows differ for Bluetooth; these tests must not depend on the headphones of this PC."""
    import rvl.engine.mpv_controller as controller

    real = controller.query_active_audio_endpoint_info

    def wired(*args, **kwargs):
        info = real(*args, **kwargs)
        info.is_bluetooth = False
        return info

    monkeypatch.setattr(controller, "query_active_audio_endpoint_info", wired)


def _pump(app: QApplication, secs: float = 0.05) -> None:
    dl = time.monotonic() + secs
    while time.monotonic() < dl:
        app.processEvents()
        time.sleep(0.01)


def test_r2_r4_unified_floating_bar_badge_popup_and_dialogs(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = store.load()
    cfg.interface.remember_window = False

    win = MainWindow(store, cfg)
    try:
        win.resize(1024, 640)
        win.show()
        win.activateWindow()
        _pump(app, 0.08)

        # 1. Both control_bar and fs_controller share FloatingControlBar layout, NOT docked in central layout
        assert isinstance(win.control_bar, FloatingControlBar)
        assert isinstance(win.fs_controller, FloatingControlBar)
        assert win.centralWidget().layout().indexOf(win.control_bar) == -1
        assert win.control_bar.isVisible() is True
        assert not win.fs_controller.isVisible()
        assert win.control_bar.height() == 62
        assert win.fs_controller.height() == 62
        for w in (win.control_bar, win.fs_controller):
            assert bool(w.windowFlags() & Qt.WindowType.FramelessWindowHint)
            assert bool(w.windowFlags() & Qt.WindowType.Tool)
            assert bool(w.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
            assert w.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            assert w.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            for removed in (
                "btn_fback",
                "btn_ffwd",
                "btn_playlist",
                "btn_loop",
                "btn_shuffle",
                "btn_library",
                "btn_pip",
                "btn_speed",
            ):
                assert not hasattr(w, removed), f"{removed} should be removed from {type(w).__name__}"
        assert not hasattr(win, "btn_library")

        # Floating bar positioned centered at bottom of media_stack
        ms_tl = win.media_stack.mapToGlobal(QPoint(0, 0))
        cb_g = win.control_bar.geometry()
        assert abs((cb_g.x() + cb_g.width() // 2) - (ms_tl.x() + win.media_stack.width() // 2)) <= 2
        assert abs(cb_g.bottom() - (ms_tl.y() + win.media_stack.height() - 14)) <= 3

        # 2. Narrow-width clamping & LibraryView 78px bottom margin
        probe_bar = FloatingControlBar(fullscreen_mode=False)
        probe_bar.show()
        probe_bar.position_over_area(QRect(0, 0, 520, 400))
        app.processEvents()
        assert probe_bar.time_total_lbl.isVisible() is False
        assert probe_bar.vol_slider.width() == 88
        assert probe_bar.status_badge.geometry().right() < probe_bar.width()

        probe_bar.position_over_area(QRect(0, 0, 460, 400))
        app.processEvents()
        assert probe_bar.time_total_lbl.isVisible() is False
        assert probe_bar.vol_slider.width() == 48
        assert probe_bar.status_badge.geometry().right() < probe_bar.width()
        probe_bar.close()

        assert win.library_view.layout().getContentsMargins()[3] == 78

        # 3. Idle collapsed status badge (4 fields, no Dec:/Idle |) & engine error does not overwrite badge
        for bar in (win.control_bar, win.fs_controller):
            txt = bar.status_badge.text()
            assert "Dec:" not in txt
            assert "Idle |" not in txt
            assert txt == "No Media | SDR | - | -"
            assert len(txt.split(" | ")) == 4

        win._on_engine_error("Simulated decoder glitch")
        assert win.control_bar.status_badge.text() == "No Media | SDR | - | -"

        # 4. Trim marks sync across both bars
        win._position = 12.5
        win.set_trim_mark_in()
        assert win.control_bar.seek_slider._trim_in == 12.5
        assert win.fs_controller.seek_slider._trim_in == 12.5
        win._position = 25.0
        win.set_trim_mark_out()
        assert win.control_bar.seek_slider._trim_out == 25.0
        assert win.fs_controller.seek_slider._trim_out == 25.0
        win.clear_trim_marks()
        assert win.control_bar.seek_slider._trim_in is None
        assert win.fs_controller.seek_slider._trim_in is None

        # 5. Mouse tracking signals on IdleLogoView and AudioOnlyView
        assert win.idle_logo_view.hasMouseTracking() is True
        assert win.audio_view.hasMouseTracking() is True
        idle_moves: list[bool] = []
        audio_moves: list[bool] = []
        win.idle_logo_view.mouse_moved.connect(lambda: idle_moves.append(True))
        win.audio_view.mouse_moved.connect(lambda: audio_moves.append(True))
        win.idle_logo_view.mouseMoveEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(50, 50),
                QPointF(50, 50),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.audio_view.mouseMoveEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(50, 50),
                QPointF(50, 50),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        assert idle_moves and audio_moves

        # 6. Always on Top mirrors onto floating control_bar, stats_overlay, status_popup
        win._toggle_always_on_top()
        assert bool(win.control_bar.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        assert bool(win.stats_overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        assert bool(win.status_popup.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        win._toggle_always_on_top()
        assert not bool(win.control_bar.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

        # 7. EffectsDialog and PreferencesDialog include sdr_to_hdr
        eff = EffectsDialog(win.config, win.mpv, win)
        assert eff.cmb_hdr_mode.findData("sdr_to_hdr") >= 0
        eff.close()
        pref = PreferencesDialog(win.config, win.store, win.db, win.mpv, win)
        assert pref.cmb_hdr.findData("sdr_to_hdr") >= 0
        pref.close()
    finally:
        win.close()
        app.processEvents()
        win.db.close()


def test_r1_r3_r4_stats_for_nerds_hotkeys_hdr_cycle_and_badge_popup_live(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = store.load()
    cfg.interface.remember_window = False
    cfg.interface.private_mode = True

    # Build a small 2s MKV with EAC3 5.1 48kHz audio so collapsed & expanded badge/stats are deterministic
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    assert Path(ffmpeg).is_file()
    sample_mkv = tmp_path / "hdr_test_clip.mkv"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=1280x720:r=24:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:d=3",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "eac3",
            "-ac:a",
            "6",
            "-b:a",
            "384k",
            "-ar:a",
            "48000",
            str(sample_mkv),
        ],
        check=True,
        capture_output=True,
    )

    win = MainWindow(store, cfg)
    try:
        win.resize(1024, 620)
        win.show()
        win.activateWindow()
        _pump(app, 0.08)

        # 1. Tools menu has checkable "Stats for Nerds (Ctrl+Shift+I)" and Playback has W/E labels
        tools_menus = [a.menu() for a in win._menu_bar.actions() if "Tools" in a.text()]
        assert tools_menus
        tools_texts = [a.text() for a in tools_menus[0].actions() if a.text()]
        assert "Stats for Nerds (Ctrl+Shift+I)" in tools_texts
        assert "Toggle Stats Overlay" not in tools_texts
        assert win.act_stats.isCheckable()

        play_menus = [a.menu() for a in win._menu_bar.actions() if "Playback" in a.text()]
        assert play_menus
        play_texts = [a.text() for a in play_menus[0].actions() if a.text()]
        assert "Frame Step Forward (W)" in play_texts
        assert "Frame Step Backward (E)" in play_texts

        # 2. Stats for Nerds opens via Tools menu & Ctrl+Shift+I even in Idle state
        assert isinstance(win.stats_overlay, StatsOverlayWidget)
        assert not win.stats_overlay.isVisible()
        win.act_stats.trigger()
        _pump(app, 0.05)
        assert win.mpv.stats_visible is True
        assert win.act_stats.isChecked() is True
        assert win.stats_overlay.isVisible() is True
        assert "No Media" in win.stats_overlay._fields["resolution"].text()
        assert "Unavailable" in win.stats_overlay._fields["audio_rate"].text() or "kbps" in win.stats_overlay._fields["audio_out"].text()

        # Shortcut Ctrl+Shift+I toggles it off and back on
        win.activateWindow()
        win.idle_logo_view.setFocus()
        app.processEvents()
        QTest.keyClick(win.idle_logo_view, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        _pump(app, 0.05)
        assert win.mpv.stats_visible is False
        assert win.stats_overlay.isVisible() is False

        # 3. Play video clip and wait for video-params + ffprobe stream metadata
        win.open_external_targets([str(sample_mkv)], replace=True)
        win.mpv.set_prop("loop-file", "inf")
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            app.processEvents()
            snap = win.mpv.get_stats_snapshot()
            if (
                not snap["idle"]
                and snap["width"] == 1280
                and snap["track_sample_rate_hz"] == 48000
                and str(sample_mkv) in win.mpv._stream_probe_cache
            ):
                break
            time.sleep(0.02)

        win._refresh_telemetry_ui()
        snap = win.mpv.get_stats_snapshot()
        assert snap["width"] == 1280 and snap["height"] == 720
        assert snap["track_bitrate_bps"] > 0
        assert snap["track_sample_rate_hz"] == 48000

        # Collapsed badge on BOTH bars: 720p | SDR | EAC3 5.1 | 48 kHz
        for bar in (win.control_bar, win.fs_controller):
            badge = bar.status_badge.text()
            assert "Dec:" not in badge
            assert badge == "720p | SDR | EAC3 5.1 | 48 kHz", f"Unexpected badge: {badge!r}"

        # Open Stats for Nerds via Ctrl+Shift+I during video playback & paused state
        win.activateWindow()
        win.video_surface.setFocus()
        app.processEvents()
        QTest.keyClick(win.video_surface, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        _pump(app, 0.06)
        assert win.stats_overlay.isVisible() is True
        assert "1280x720 (720p)" in win.stats_overlay._fields["resolution"].text()
        assert "SDR" in win.stats_overlay._fields["hdr_state"].text()
        assert "kbps" in win.stats_overlay._fields["audio_rate"].text()
        assert "48000 Hz" in win.stats_overlay._fields["audio_rate"].text()
        assert "kbps" in win.stats_overlay._fields["audio_out"].text() or win.stats_overlay._fields["audio_out"].text() == "Unavailable"

        # Verify paused state still keeps Stats for Nerds visible and updating
        win.mpv.set_paused(True)
        _pump(app, 0.1)
        win.mpv._render_stats_overlay()
        _pump(app, 0.05)
        assert win.stats_overlay.isVisible() is True

        # 4. W and E hotkeys call frame_step / frame_back_step
        calls: list[str] = []
        orig_fs = win.mpv.frame_step
        orig_fb = win.mpv.frame_back_step
        win.mpv.frame_step = lambda: calls.append("step_fwd")  # type: ignore[method-assign]
        win.mpv.frame_back_step = lambda: calls.append("step_back")  # type: ignore[method-assign]
        QTest.keyClick(win.video_surface, Qt.Key.Key_W)
        QTest.keyClick(win.video_surface, Qt.Key.Key_E)
        app.processEvents()
        assert calls == ["step_fwd", "step_back"]
        win.mpv.frame_step = orig_fs  # type: ignore[method-assign]
        win.mpv.frame_back_step = orig_fb  # type: ignore[method-assign]

        # 5. Shift+H on an SDR screen: every press is a visible step, HDR look -> SDR to HDR -> SDR
        assert win.config.video.hdr_mode == "auto"
        QTest.keyClick(win.video_surface, Qt.Key.Key_H, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        assert win.config.video.hdr_mode == "passthrough"
        assert "HDR look" in win.control_bar.status_badge.text()
        QTest.keyClick(win.video_surface, Qt.Key.Key_H, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        assert win.config.video.hdr_mode == "sdr_to_hdr"
        assert "SDR to HDR" in win.control_bar.status_badge.text()
        assert "SDR to HDR" in win.fs_controller.status_badge.text()
        assert "SDR to HDR" in win.stats_overlay._fields["hdr_state"].text()

        # HDR banner is suppressed when hdr_mode == "sdr_to_hdr" even on HDR content w/ Windows HDR OFF
        win._current_vparams = {"gamma": "pq", "primaries": "bt.2020"}
        win._check_hdr_banner()
        assert win.hdr_banner.isVisible() is False

        QTest.keyClick(win.video_surface, Qt.Key.Key_H, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        assert win.config.video.hdr_mode == "tonemap"

        # HDR content cycling from "auto" when Windows HDR is ON -> "tonemap" vs OFF -> "passthrough"
        win.config.video.hdr_mode = "auto"
        orig_snap_fn = win.mpv.get_stats_snapshot
        win.mpv.get_stats_snapshot = lambda: {**orig_snap_fn(), "is_hdr_content": True, "windows_hdr_enabled": True}  # type: ignore[method-assign]
        win._cycle_hdr_mode()
        assert win.config.video.hdr_mode == "tonemap"

        win.config.video.hdr_mode = "auto"
        win.mpv.get_stats_snapshot = lambda: {**orig_snap_fn(), "is_hdr_content": True, "windows_hdr_enabled": False}  # type: ignore[method-assign]
        win._cycle_hdr_mode()
        assert win.config.video.hdr_mode == "passthrough"
        win.mpv.get_stats_snapshot = orig_snap_fn  # type: ignore[method-assign]

        # 6. Click status_badge to open StatusBadgeDetailPopup + Esc / outside click dismisses + _select_audio_device refreshes
        assert not win.status_popup.isVisible()
        win.control_bar.status_badge.click()
        _pump(app, 0.05)
        assert isinstance(win.status_popup, StatusBadgeDetailPopup)
        assert win.status_popup.isVisible() is True
        assert "1280x720 (720p)" in win.status_popup.lbl_video.text()
        assert "kbps" in win.status_popup.lbl_track_metrics.text()
        assert "48000 Hz" in win.status_popup.lbl_track_metrics.text()
        assert "Device Mix:" in win.status_popup.lbl_device_metrics.text() or "Bitrate:" in win.status_popup.lbl_device_metrics.text()

        # Outside click dismisses popup
        outside_pt = win.media_stack.mapToGlobal(QPoint(30, 30))
        win.eventFilter(
            win.video_surface,
            QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(30, 30),
                QPointF(outside_pt),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        _pump(app, 0.04)
        assert not win.status_popup.isVisible()

        # Clicking status_badge opens and clicking again toggles it closed
        win.control_bar.status_badge.click()
        _pump(app, 0.04)
        assert win.status_popup.isVisible() is True
        win.control_bar.status_badge.click()
        _pump(app, 0.04)
        assert not win.status_popup.isVisible()

        # Re-open and press Esc -> dismisses
        win.control_bar.status_badge.click()
        _pump(app, 0.04)
        assert win.status_popup.isVisible() is True
        QTest.keyClick(win.video_surface, Qt.Key.Key_Escape)
        _pump(app, 0.04)
        assert not win.status_popup.isVisible()

        # Re-open via fs_controller in fullscreen -> is_pointer_busy() stays True while open
        win._is_fullscreen = True
        win.fs_controller.show()
        win.fs_controller.status_badge.click()
        _pump(app, 0.04)
        assert win.status_popup.isVisible() is True
        assert win.fs_controller.is_pointer_busy() is True
        win._dismiss_status_popup()
        win.fs_controller.hide_immediately()
        win._is_fullscreen = False

        # _select_audio_device refreshes endpoint info & UI immediately
        new_ep = AudioEndpointInfo(
            device_id="usb-dac-96",
            friendly_name="USB Reference DAC",
            sample_rate=96000,
            channels=2,
            bits_per_sample=24,
            avg_bytes_per_sec=576000,
            period_ms=10.0,
        )
        win.mpv._endpoint_timer.stop()
        win.mpv._endpoint_poll_in_flight = False
        monkeypatch.setattr("rvl.engine.mpv_controller.query_active_audio_endpoint_info", lambda _dev="": new_ep)
        monkeypatch.setattr(win.mpv, "_on_audio_endpoint_polled", lambda _ep: None)
        monkeypatch.setattr(win.mpv, "get_audio_endpoint_info", lambda: setattr(win.mpv, "_audio_endpoint_info", new_ep) or new_ep)
        win.control_bar.status_badge.click()
        _pump(app, 0.04)
        win._select_audio_device("auto")
        _pump(app, 0.04)
        assert "USB Reference DAC" in win.status_popup.lbl_device.text()
        assert "4608 kbps" in win.status_popup.lbl_device_metrics.text()
        assert "96 kHz" in win.status_popup.lbl_device_metrics.text()
        assert "kbps" in win.stats_overlay._fields["audio_out"].text()  # reads "0 kbps (Paused)" while paused
        win._dismiss_status_popup()

        # 7. Audio-only FLAC 24/96 shows AudioOnlyView + Stats for Nerds + "Audio | ... | 24-bit | 96 kHz"
        flac_sample = TEST_MEDIA / "sample_lossless_24_96.flac"
        if flac_sample.is_file():
            win.config.video.hdr_mode = "auto"
            win.open_external_targets([str(flac_sample)], replace=True)
            dl_a = time.monotonic() + 6.0
            while time.monotonic() < dl_a:
                app.processEvents()
                s_a = win.mpv.get_stats_snapshot()
                if not s_a["idle"] and s_a["is_audio_only"] and s_a["track_sample_rate_hz"] == 96000 and str(flac_sample) in win.mpv._stream_probe_cache:
                    break
                time.sleep(0.02)
            win._refresh_telemetry_ui()
            assert win.media_stack.currentWidget() is win.audio_view
            assert win.control_bar.isVisible() is False
            assert win.stats_overlay.isVisible() is True
            assert win.control_bar.status_badge.text() == "Audio | SDR | 24-bit | 96 kHz"
            assert "96000 Hz" in win.stats_overlay._fields["audio_rate"].text()

            # Verify Music UI Dual-Mode + Mini Card toggle + Deduplicated Ctrl+Shift+I Shortcut
            win.toggle_music_mini_card()
            assert win.music_mini_card.isVisible() is True
            win.toggle_music_mini_card()
            assert win.music_mini_card.isVisible() is False

            # Switching back to video surface restores floating control_bar cleanly
            sample_vid = TEST_MEDIA / "sample_testsrc.mp4"
            if sample_vid.is_file():
                win.open_external_targets([str(sample_vid)], replace=True)
                _pump(app, 0.2)
                assert win.media_stack.currentWidget() is win.video_surface
                assert win.control_bar.isVisible() is True
    finally:
        win.close()
        app.processEvents()
        win.db.close()
