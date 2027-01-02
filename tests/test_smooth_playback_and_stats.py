from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from rvl.config.settings import AppConfig
from rvl.engine.option_mapper import playback_load_level
from rvl.ui.stats_overlay import StatsOverlayWidget, assess_playback

SCREEN = (1920, 1200)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _level(size, fps, *, igpu=True, measured=0, **video) -> int:
    cfg = AppConfig()
    for key, value in video.items():
        setattr(cfg.video, key, value)
    return playback_load_level(cfg, size, SCREEN, fps, igpu, False, measured)


def test_built_in_graphics_get_a_lighter_upscaler_only_when_needed() -> None:
    assert _level((960, 540), 24) == 0
    assert _level((1280, 720), 60) == 1
    assert _level((1280, 720), 60, igpu=False) == 0
    assert _level((1280, 720), 60, igpu=False, measured=2) == 2


def test_choices_the_user_made_are_never_lightened() -> None:
    for video in ({"keep_smooth": False}, {"profile": "bit_perfect"}, {"upscale_preset": "custom"}):
        assert _level((1280, 720), 60, measured=2, **video) == 0


def test_stats_verdict_matches_what_is_happening() -> None:
    playing = {"idle": False, "fps": 60.0, "container_fps": 60.0, "gpu_frame_ms": 4.0, "hwdec": "d3d11va"}
    assert assess_playback({"idle": True}, 0, 0)[0] == "idle"
    assert assess_playback({**playing, "paused": True}, 50, 20)[0] == "idle"
    assert assess_playback(playing, 0, 20)[0] == "good"
    level, headline, _advice = assess_playback(playing, 40, 20)
    assert level == "bad" and "40" in headline


def test_stats_close_button_and_tabs_work(app) -> None:
    panel = StatsOverlayWidget()
    closed: list[bool] = []
    panel.close_requested.connect(lambda: closed.append(True))
    panel.update_snapshot({"idle": True})
    for i in range(4):
        panel.show_page(i)
    from PySide6.QtWidgets import QAbstractButton

    close = [b for b in panel.findChildren(QAbstractButton) if "close" in (b.toolTip() + b.accessibleName() + b.text()).lower()]
    assert close
    close[0].click()
    assert closed == [True]
    panel.deleteLater()


def test_effects_buttons_are_grey_until_they_can_do_something(app) -> None:
    from rvl.engine.win32_display import AudioEndpointInfo
    from rvl.ui.dialogs.effects_dialog import EffectsDialog

    ctrl = SimpleNamespace(
        driver_upscaler_name=lambda: "", driver_upscale_status=lambda: "", load_level=lambda: 0,
        has_rtx=lambda: False, is_hdr_video=lambda: False, is_video_loaded=lambda: False,
        picture_mode_text=lambda: "", get_stats_snapshot=lambda: {},
        wid=0, query_hardware_brightness=lambda: (-1, ""),
        get_audio_endpoint_info=lambda: AudioEndpointInfo(
            device_id="test", friendly_name="Test", is_bluetooth=False, is_headphones=True,
            sample_rate=48000, bits_per_sample=32, period_ms=10.0,
        ),
        sync_bluetooth_av_delay=lambda enable=None: (0.0, None),
    )
    cfg = AppConfig()
    dlg = EffectsDialog(cfg, ctrl)  # type: ignore[arg-type]
    assert not dlg.btn_lut_clr.isEnabled()
    cfg.video.lut_path = "C:/looks/film.cube"
    dlg.refresh_from_config()
    assert dlg.btn_lut_clr.isEnabled()
    dlg.release() if hasattr(dlg, "release") else dlg.deleteLater()
