"""The picture effects must be visible, go the right way, and never dim a normal video."""
import os
import subprocess
import time
from pathlib import Path

import pytest

from rvl.config.settings import BUILTIN_VIDEO_COLOR_PROFILES, AppConfig, apply_color_profile_to_config
from rvl.engine.display_profiler import PANEL_TUNING_PRESETS, DisplayCapabilities
from rvl.engine.option_mapper import HDR_LOOK_STRENGTH, build_mpv_options, picture_look

ROOT = Path(__file__).resolve().parent.parent
SHADERS = ROOT / "shaders"
PANELS = sorted(PANEL_TUNING_PRESETS)
MODES = ("auto", "tonemap", "passthrough", "sdr_to_hdr")


def _opts(cfg: AppConfig, panel: str = "ips_budget", *, hdr_video: bool = False, windows_hdr: bool = False, peak: int = 300) -> dict:
    caps = DisplayCapabilities(
        panel_class=panel, peak_nits=peak, hdr_capable=windows_hdr, hdr_enabled=windows_hdr, effective_target_peak=peak,
        room_lighting=cfg.video.viewing_room,
    )
    return build_mpv_options(cfg, SHADERS, windows_hdr_enabled=windows_hdr, is_hdr_content=hdr_video, display_caps=caps)


@pytest.mark.parametrize("panel", PANELS)
@pytest.mark.parametrize("mode", MODES)
def test_sdr_video_is_never_dimmed(panel: str, mode: str) -> None:
    cfg = AppConfig()
    cfg.video.hdr_mode = mode
    for room in ("dark", "normal", "bright"):
        cfg.video.viewing_room = room
        o = _opts(cfg, panel)
        assert (o["target-peak"], o["target-contrast"], o["target-trc"]) == ("auto", "auto", "auto")


@pytest.mark.parametrize("panel", PANELS)
def test_every_panel_gets_its_own_hdr_fit(panel: str) -> None:
    cfg = AppConfig()
    assert _opts(cfg, panel, hdr_video=True)["target-peak"] != "auto"
    preset = PANEL_TUNING_PRESETS[panel]
    # A lower target makes a brighter picture, so a bright room must ask for less than a dark one.
    assert preset["peak_bright"] < preset["peak_normal"] < preset["peak_dark"]
    assert 200 <= preset["peak_bright"] and preset["peak_dark"] <= 320


@pytest.mark.parametrize("hdr_video", [False, True])
def test_sdr_hdr_and_sdr_to_hdr_look_different(hdr_video: bool) -> None:
    cfg = AppConfig()
    boosts = []
    for mode in ("tonemap", "passthrough", "sdr_to_hdr"):
        cfg.video.hdr_mode = mode
        opts = _opts(cfg, hdr_video=hdr_video)["glsl-shader-opts"]
        boosts.append(float(opts.get("hdr_bright_boost", 0.0)))
    assert boosts[0] == 0.0 and boosts[1] > 0.3 and boosts[2] > boosts[1] + 0.3
    assert HDR_LOOK_STRENGTH[hdr_video]["sdr_to_hdr"] > HDR_LOOK_STRENGTH[hdr_video]["passthrough"]


@pytest.mark.parametrize("hdr_video", [False, True])
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("setting", "param"),
    [("hdr_shadow_lift", "hdr_shadow_lift"), ("hdr_bright_boost", "hdr_bright_boost"), ("hdr_contrast_recovery", "local_contrast")],
)
def test_picture_sliders_work_in_every_mode(hdr_video: bool, mode: str, setting: str, param: str) -> None:
    cfg = AppConfig()
    cfg.video.hdr_mode = mode
    before = float(_opts(cfg, hdr_video=hdr_video)["glsl-shader-opts"].get(param, 0.0))
    setattr(cfg.video, setting, 0.4)
    for tuning in ("off", "accurate", "cinema"):
        cfg.video.display_tuning_mode = tuning
        o = _opts(cfg, hdr_video=hdr_video)
        assert any(p.endswith("rvl_hdr_boost.glsl") for p in o["glsl-shaders"])
        assert float(o["glsl-shader-opts"][param]) >= min(before, 0.4)
        assert float(o["glsl-shader-opts"][param]) >= 0.4


def test_cinema_tuning_adds_to_the_sliders_and_stays_in_range() -> None:
    cfg = AppConfig()
    cfg.video.hdr_shadow_lift = 0.5
    caps = DisplayCapabilities(panel_class="ips_budget")
    plain = picture_look(cfg, display_caps=caps)["hdr_shadow_lift"]
    cfg.video.display_tuning_mode = "cinema"
    assert picture_look(cfg, display_caps=caps)["hdr_shadow_lift"] > plain
    cfg.video.hdr_shadow_lift = 2.0
    cfg.video.viewing_room, cfg.video.hdr_mode = "bright", "sdr_to_hdr"
    assert picture_look(cfg, display_caps=caps)["hdr_shadow_lift"] == 2.0


def test_hdr_signal_is_only_sent_when_windows_hdr_is_on() -> None:
    cfg = AppConfig()
    for mode in MODES:
        cfg.video.hdr_mode = mode
        for hdr_video in (False, True):
            o = _opts(cfg, hdr_video=hdr_video)
            assert o["target-colorspace-hint"] == "no" and o["d3d11-output-csp"] == "auto"
            assert o["inverse-tone-mapping"] is False


def test_sdr_to_hdr_really_expands_on_an_hdr_screen() -> None:
    cfg = AppConfig()
    cfg.video.hdr_mode = "sdr_to_hdr"
    o = _opts(cfg, "oled", windows_hdr=True, peak=800)
    assert o["inverse-tone-mapping"] is True
    assert o["tone-mapping"] in ("spline", "bt.2446a", "linear")  # the other curves can only darken
    assert 400 <= float(o["target-peak"]) <= 600
    assert o["d3d11-output-csp"] == "pq"
    cfg.video.hdr_shadow_lift = 0.5
    assert _opts(cfg, "oled", windows_hdr=True, peak=800)["glsl-shader-opts"]["out_pq"] == "1"


@pytest.mark.parametrize("look", sorted(BUILTIN_VIDEO_COLOR_PROFILES))
def test_looks_never_cut_a_real_hdr_screen_down(look: str) -> None:
    cfg = AppConfig()
    apply_color_profile_to_config(cfg.video, look)
    peak = _opts(cfg, "oled", hdr_video=True, windows_hdr=True, peak=900)["target-peak"]
    # None also leaves the panel tuning out, so the video engine asks the screen itself
    assert peak == "auto" if look == "None" else float(peak) == 900


def test_limited_range_does_not_use_the_black_picture_setting() -> None:
    cfg = AppConfig()
    assert _opts(cfg)["dither-depth"] == "auto"
    cfg.video.color_range_mode = "limited"
    assert _opts(cfg)["dither-depth"] == "8"


@pytest.mark.skipif(bool(os.environ.get("CI")), reason="needs a graphics card")
def test_effects_on_real_frames(tmp_path: Path) -> None:
    """Draw a grey ramp through the real shaders and read the picture back."""
    import rvl.engine.mpv_controller  # noqa: F401  (puts libmpv on the search path)
    import mpv

    ramp = tmp_path / "ramp.mkv"
    source = ["-f", "lavfi", "-i", "gradients=size=640x360:c0=black:c1=white:x0=0:y0=0:x1=639:y1=0:speed=0.00001:duration=2:rate=10"]
    encode = ["-vf", "format=yuv420p", "-c:v", "mpeg4", "-q:v", "1", str(ramp)]
    subprocess.run([str(ROOT / "bin" / "ffmpeg.exe"), "-y", "-v", "error", *source, *encode], check=True)
    player = mpv.MPV(vo="gpu-next", gpu_api="d3d11", ao="null", pause=True, geometry="640x360", border="no")
    try:
        player.play(str(ramp))
        player.wait_for_property("video-params", lambda p: bool(p and p.get("w")), timeout=8)

        def levels(**settings: object) -> list[int]:
            cfg = AppConfig()
            cfg.video.profile = "balanced"
            for key, value in settings.items():
                setattr(cfg.video, key, value)
            o = _opts(cfg)
            for key in ("glsl-shaders", "glsl-shader-opts", "video-output-levels", "dither-depth", "target-trc", "target-peak"):
                player[key] = o[key]
            time.sleep(0.5)
            raw = player.command("screenshot-raw", "window")
            row = (raw["h"] // 2) * raw["stride"]
            return [raw["data"][row + int(raw["w"] * i / 20) * 4 + 1] for i in range(1, 20)]

        base = levels()
        assert base[0] < 30 and base[-1] > 225
        lift, shine = levels(hdr_shadow_lift=1.0), levels(hdr_bright_boost=1.5)
        assert lift[2] > base[2] + 8 and abs(lift[-1] - base[-1]) <= 3
        assert shine[14] > base[14] + 6 and abs(shine[1] - base[1]) <= 3
        for result in (lift, shine):
            assert all(b >= a - 2 for a, b in zip(result, result[1:]))  # brighter stays brighter
        limited = levels(color_range_mode="limited")
        assert limited[9] > 90
    finally:
        player.terminate()
