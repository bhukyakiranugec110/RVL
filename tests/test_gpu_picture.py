"""Graphics-card upscaling (RTX / Intel), HDR grading and Frosted Glass."""

from __future__ import annotations

from pathlib import Path

import pytest

from rvl.config.settings import (
    HDR_GRADE_PRESETS,
    HDR_GRADE_RANGES,
    AppConfig,
    apply_color_profile_to_config,
    apply_hdr_grade_preset,
    hdr_grade_preset_name,
)
from rvl.engine.option_mapper import build_mpv_options, build_video_filter_list, scale_crop_rect
from rvl.engine.win32_display import GpuAdapterInfo, driver_upscaler_of

SHADERS = Path(__file__).resolve().parents[1] / "shaders"


def _opts(cfg: AppConfig, **kw):
    kw.setdefault("source_size", (960, 540))
    kw.setdefault("display_size", (1920, 1080))
    kw.setdefault("driver_vendor", "nvidia")
    return build_mpv_options(cfg, shaders_dir=SHADERS, **kw)


@pytest.mark.parametrize(
    ("name", "vendor_id", "want"),
    [
        ("NVIDIA GeForce RTX 4060 Laptop GPU", 0x10DE, "nvidia"),
        ("NVIDIA GeForce GTX 1650", 0x10DE, ""),
        ("Intel(R) Iris(R) Xe Graphics", 0x8086, "intel"),
        ("Intel(R) Arc(TM) A770 Graphics", 0, "intel"),
        ("AMD Radeon RX 7800 XT", 0x1002, ""),
    ],
)
def test_only_rtx_and_intel_offer_driver_upscaling(name, vendor_id, want):
    assert driver_upscaler_of(GpuAdapterInfo(0, name, 4096, False, vendor_id)) == want
    assert driver_upscaler_of(None) == ""


def test_driver_upscaling_is_off_until_asked_and_picks_the_right_mode():
    cfg = AppConfig()
    assert _opts(cfg)["vf"] == []
    cfg.video.driver_upscale = True
    assert _opts(cfg)["vf"] == ["d3d11vpp=scale=2.00000:scaling-mode=nvidia"]
    assert _opts(cfg, driver_vendor="intel")["vf"] == ["d3d11vpp=scale=2.00000:scaling-mode=intel"]
    shaders = [Path(s).name for s in _opts(cfg)["glsl-shaders"]]
    assert "FSRCNNX_x2_8-0-4-1.glsl" not in shaders, "two upscalers must not run on top of each other"


@pytest.mark.parametrize(
    "change",
    [
        {"driver_vendor": ""},
        {"source_size": (1920, 1080)},
        {"source_size": (3840, 2160)},
        {"source_size": (0, 0)},
        {"is_audio_only": True},
    ],
)
def test_driver_upscaling_stays_out_when_it_cannot_help(change):
    cfg = AppConfig()
    cfg.video.driver_upscale = True
    assert _opts(cfg, **change)["vf"] == []


@pytest.mark.parametrize(("key", "val"), [("profile", "bit_perfect"), ("gpu_api", "vulkan"), ("unscaled", True)])
def test_driver_upscaling_respects_other_modes(key, val):
    cfg = AppConfig()
    cfg.video.driver_upscale = True
    setattr(cfg.video, key, val)
    assert _opts(cfg)["vf"] == []


def test_crop_follows_the_enlarged_picture():
    cfg = AppConfig()
    cfg.video.driver_upscale = True
    cfg.video.crop = "auto_bars"
    assert _opts(cfg, active_rect=(0, 70, 960, 400))["video-crop"] == "1920x800+0+140"
    assert scale_crop_rect("", 2.0, (960, 540)) == ""
    assert scale_crop_rect("960x400+0+70", 0.0, (960, 540)) == "960x400+0+70"
    # Uneven scales round inwards: no sliver of black bar at the top, nothing past the edge
    w, rest = scale_crop_rect("720x304+0+52", 2.66667, (720, 408)).split("x")
    h, x, y = (int(v) for v in rest.split("+"))
    assert int(w) + x <= 1920 and y >= 52 * 2.66667 and y + h <= 356 * 2.66667


def test_rtx_video_hdr_replaces_rvls_own_expansion_only_when_it_can_run():
    cfg = AppConfig()
    cfg.video.hdr_mode = "sdr_to_hdr"
    cfg.video.rtx_video_hdr = True
    on = _opts(cfg, rtx_hdr_ok=True, windows_hdr_enabled=True)
    assert on["vf"] == ["d3d11vpp=nvidia-true-hdr=yes"] and on["inverse-tone-mapping"] is False
    for kw in ({"rtx_hdr_ok": False}, {"windows_hdr_enabled": False}, {"is_hdr_content": True}):
        off = _opts(cfg, **{"rtx_hdr_ok": True, "windows_hdr_enabled": True, **kw})
        assert off["vf"] == []
    assert _opts(cfg, windows_hdr_enabled=True)["inverse-tone-mapping"] is True


def test_flip_copies_frames_out_of_graphics_memory():
    cfg = AppConfig()
    cfg.video.hflip = True
    opts = _opts(cfg)
    assert opts["hwdec"] == "auto-copy" and opts["vf"] == ["hflip"]
    assert build_video_filter_list(cfg, 2.0, "intel")[-1].startswith("d3d11vpp"), "the driver upscaler goes last"


def test_hdr_grade_only_touches_hdr_video():
    cfg = AppConfig()
    cfg.video.hdr_grade = True
    apply_hdr_grade_preset(cfg.video, "Vivid")

    def names(**kw):
        return [Path(s).name for s in _opts(cfg, **kw)["glsl-shaders"]]

    assert names(is_hdr_content=True)[0] == "rvl_hdr_grade.glsl"
    assert "rvl_hdr_grade.glsl" not in names(is_hdr_content=False)
    # Unlike the older HDR sliders it also works when the HDR signal goes straight to an HDR screen
    assert "rvl_hdr_grade.glsl" in names(is_hdr_content=True, windows_hdr_enabled=True)
    hlg = _opts(cfg, is_hdr_content=True, hdr_source=(True, 1000.0))["glsl-shader-opts"]
    assert hlg["hg_hlg"] == "1" and hlg["hg_saturation"] == "0.220"
    apply_hdr_grade_preset(cfg.video, "Neutral")
    assert "rvl_hdr_grade.glsl" not in names(is_hdr_content=True)


def test_hdr_grade_presets_settings_and_looks():
    cfg = AppConfig()
    for name, vals in HDR_GRADE_PRESETS.items():
        assert all(lo <= v <= hi for v, (lo, hi) in zip(vals, HDR_GRADE_RANGES.values(), strict=True))
        assert apply_hdr_grade_preset(cfg.video, name) and hdr_grade_preset_name(cfg.video) == name
    cfg.video.hdr_grade_shadows = 0.33
    assert hdr_grade_preset_name(cfg.video) == ""
    cfg.video.hdr_grade = True
    assert apply_color_profile_to_config(cfg.video, "Original / Reference") and not cfg.video.hdr_grade
    loaded = AppConfig.from_dict({"video": {"hdr_grade_exposure": 99, "hdr_grade_contrast": -9}})
    assert loaded.video.hdr_grade_exposure == 2.0 and loaded.video.hdr_grade_contrast == -0.5


def test_shader_parameters_match_the_options():
    grade = (SHADERS / "rvl_hdr_grade.glsl").read_text(encoding="utf-8")
    for key in (*HDR_GRADE_RANGES, "hlg", "peak"):
        assert f"//!PARAM hg_{key}\n" in grade
    frost = (SHADERS / "rvl_frost.glsl").read_text(encoding="utf-8")
    assert all(f"//!PARAM fg{i}_{k}\n" in frost for i in range(8) for k in "xywhr")


def test_solid_backdrop_became_frosted_glass():
    assert AppConfig.from_dict({"interface": {"win11_backdrop": "none"}}).interface.win11_backdrop == "frost"
    assert AppConfig.from_dict({"interface": {"win11_backdrop": "mica"}}).interface.win11_backdrop == "mica"
    assert AppConfig.from_dict({"interface": {"win11_backdrop": "junk"}}).interface.win11_backdrop == "acrylic"


@pytest.mark.parametrize("grey", [0, 128, 255])
def test_frosted_background_keeps_white_text_readable(grey):
    from PySide6.QtGui import QColor, QImage

    from rvl.ui.material import render_material

    wall = QImage(64, 36, QImage.Format.Format_RGB32)
    wall.fill(QColor(grey, grey, grey))
    c = render_material(wall, 640, 360, "frost").pixelColor(80, 45)
    lin = [(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) for v in (c.redF(), c.greenF(), c.blueF())]
    contrast = 1.05 / (0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2] + 0.05)
    assert contrast >= 4.5


def test_snapshots_leave_out_the_frosting():
    from unittest.mock import MagicMock

    from rvl.engine.mpv_controller import MpvController

    calls: list = []
    c = MagicMock(_frost_on=True, _frost_opts={"fg_count": "2"}, _last_applied_opts={"glsl-shader-opts": {"fg_count": "2"}})
    c.set_prop = lambda _name, v: calls.append(v["fg_count"])
    c.player.command = lambda *a: calls.append(a[0])
    MpvController._clean_screenshot(c, "screenshot", "video")
    assert calls == ["0", "screenshot", "2"]


def test_crop_dropped_by_mpv_is_set_again_once_the_new_size_shows():
    from unittest.mock import MagicMock

    from rvl.engine.mpv_controller import MpvController

    live = {"video-out-params": {"w": 960}, "video-crop": ""}
    c = MagicMock(_is_shutdown=False, _crop_checks=40, _video_width=960, _driver_scale=2.0)
    c._last_applied_opts = {"video-crop": "1064x800+428+140"}
    c.get_prop = lambda name, default=None: live.get(name, default)
    c.set_prop.side_effect = live.__setitem__
    MpvController._check_crop(c)
    assert live["video-crop"] == "", "too early: mpv would drop it again"
    live["video-out-params"] = {"w": 1920}
    MpvController._check_crop(c)
    assert live["video-crop"] == "1064x800+428+140"
    MpvController._check_crop(c)
    c._crop_timer.stop.assert_called_once()
