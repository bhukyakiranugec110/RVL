from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from rvl.config.settings import ConfigStore
from rvl.engine.frame_preview import FramePreviewCache
from rvl.engine.mpv_controller import MpvController
from rvl.storage.database import RvlDatabase
from rvl.ui.dialogs.effects_dialog import EffectsDialog
from rvl.ui.dialogs.preferences_dialog import PreferencesDialog
from rvl.ui.ios_effects_sheet import IosEffectsSheet
from rvl.ui.main_window import MainWindow
from rvl.ui.tokens import clean_video_title, resolve_video_style_tokens


def test_video_style_tokens_and_accessibility_fallbacks() -> None:
    w_tok = resolve_video_style_tokens("windows", os_transparency=True, os_reduced_motion=False)
    assert w_tok.app_style == "windows"
    assert w_tok.effective_transparency is True
    assert w_tok.effective_motion is True
    assert w_tok.bar_radius == 8
    assert w_tok.menu_radius == 8
    # Translucent panels: clear per-pixel tint (DWM blur samples the mpv video surface as black)
    assert w_tok.dwm_bar_mode == "clear"
    assert w_tok.text_primary == "#FFFFFF"

    # App is dark-only: asking for light still yields the dark translucent glass with white ink
    w_light = resolve_video_style_tokens("windows", is_light=True, os_transparency=True)
    assert w_light.text_primary == "#FFFFFF"
    assert w_light.bar_bg == w_tok.bar_bg
    i_light = resolve_video_style_tokens("ios", is_light=True, os_transparency=True)
    assert i_light.text_primary == "#FFFFFF"
    assert int(i_light.bar_bg.rstrip(")").split(",")[-1]) < 200

    w_solid = resolve_video_style_tokens("windows", reduce_transparency=True, reduce_motion=True)
    assert w_solid.effective_transparency is False
    assert w_solid.effective_motion is False
    assert w_solid.dwm_bar_mode == "none"
    assert w_solid.bar_bg == "rgba(22, 24, 32, 244)"

    # OS Transparency effects OFF must trigger solid fallback even if reduce_transparency is False
    w_os_off = resolve_video_style_tokens("ios", os_transparency=False, os_reduced_motion=True)
    assert w_os_off.effective_transparency is False
    assert w_os_off.effective_motion is False
    assert w_os_off.dialog_bg == "rgba(22, 24, 32, 244)"

    i_tok = resolve_video_style_tokens("ios", os_transparency=True, os_reduced_motion=False)
    assert i_tok.app_style == "ios"
    assert i_tok.bar_radius == 30
    assert i_tok.menu_radius == 22
    assert i_tok.dialog_radius == 34
    assert i_tok.accent == "#4FA3FF"


def test_clean_video_title_strips_noise_tokens() -> None:
    assert clean_video_title("Dune.Part.Two.2024.2160p.WEB-DL.mkv") == "Dune Part Two"
    assert clean_video_title("Inception_1080p_BluRay_x265.mp4") == "Inception"
    assert clean_video_title("Oppenheimer (2160p) HDR10.mkv") == "Oppenheimer"


def test_frame_preview_cache_buckets_lru_and_graceful_failure(tmp_path: Path) -> None:
    _ = QApplication.instance() or QApplication([])
    cache = FramePreviewCache()

    # Network streams and missing files must return None without error
    assert cache.request_frame("https://example.com/live.m3u8", 12.0) is None
    assert cache.request_frame(str(tmp_path / "missing.mkv"), 4.0) is None

    # 2-second bucket rounding & LRU cap (<= 200 frames)
    sample_img = QImage(160, 90, QImage.Format.Format_RGBA8888)
    sample_img.fill(0xFF112233)
    for idx in range(215):
        cache.put_cached_image("demo.mkv", float(idx * 2), sample_img)
    assert cache.cache_size("demo.mkv") == 200
    assert cache.get_cached("demo.mkv", 0.5) is None  # evicted oldest bucket 0
    assert cache.get_cached("demo.mkv", 428.5) is not None  # newest bucket present

    # Optional real keyframe decode when ffmpeg is present
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        vid = tmp_path / "tiny.mp4"
        proc = subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x180:rate=25", "-g", "25", "-c:v", "libx264", str(vid)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0
        from rvl.engine.frame_preview import _FrameExtractWorker

        got: list[object] = []
        w = _FrameExtractWorker(1, str(vid), 1.0, 0, lambda _rid: False)
        w.signals.ready.connect(lambda _r, _p, _b, im: got.append(im))
        w.run()
        assert len(got) == 1 and isinstance(got[0], QImage) and not got[0].isNull()


def test_mainwindow_live_dual_style_switch_and_preferences_persistence(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = store.load()
    cfg.interface.remember_window = False
    cfg.interface.playlist_visible = False

    win = MainWindow(store, cfg)
    try:
        win.resize(1280, 720)
        win.show()
        app.processEvents()
        # Simulate loaded video surface after mpv's initial idle startup event settles
        win._idle = False
        win.media_stack.setCurrentWidget(win.video_surface)
        win._sync_app_style(apply_qss=True)
        app.processEvents()

        # Part A: Windows mode preserves exact bar height & control bar layout
        assert cfg.interface.app_style == "windows"
        assert win._menubar_host.isVisible() is True
        assert win.control_bar.height() == 62
        assert win.control_bar.isVisible() is True
        assert win.ios_dock.isVisible() is False

        # Live switch to Part B: iOS Liquid Glass (keep video surface active across style switch)
        win._set_app_style("ios")
        win._idle = False
        win.media_stack.setCurrentWidget(win.video_surface)
        win._sync_floating_control_bar_visibility()
        app.processEvents()
        assert cfg.interface.app_style == "ios"
        assert win._menubar_host.isVisible() is False
        assert win.control_bar.isVisible() is False
        assert win.ios_top_bar.isVisible() is True
        assert win.ios_dock.isVisible() is True
        # No fake Cast button; Output Device switcher exists instead
        assert not hasattr(win.ios_top_bar, "btn_cast")
        assert hasattr(win.ios_top_bar, "btn_output")

        # Open EffectsDialog in iOS mode -> must render IosEffectsSheet with all 4 tabs
        win.open_effects_dialog(0)
        assert isinstance(win._effects_dialog, IosEffectsSheet)
        assert win._effects_dialog.stack.count() == 4
        # Live switch back to Windows mode must swap dialog cleanly to EffectsDialog
        win._set_app_style("windows")
        app.processEvents()
        assert isinstance(win._effects_dialog, EffectsDialog)
        assert win._menubar_host.isVisible() is True
        assert win.ios_dock.isVisible() is False
        win._effects_dialog.close()

        # Preferences persistence for app_style
        pref = PreferencesDialog(cfg, store, win.db, win.mpv)
        idx = pref.cmb_app_style.findData("ios")
        assert idx >= 0
        pref.cmb_app_style.setCurrentIndex(idx)
        pref._save_and_accept()
        assert cfg.interface.app_style == "ios"
        store.save(cfg)
        reloaded = store.load()
        assert reloaded.interface.app_style == "ios"
    finally:
        win.close()
        win.db.close()
