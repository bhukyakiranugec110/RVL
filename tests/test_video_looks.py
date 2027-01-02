"""The video profiles: None, the looks for movies, series, anime and shorts, and the automatic choice."""
from pathlib import Path

import pytest

from rvl.config.settings import (
    AppConfig,
    ConfigStore,
    apply_color_profile_to_config,
    apply_content_look,
    look_is_untouched,
    pick_video_look,
    settle_video_look,
)
from rvl.config.video_looks import BUILTIN_VIDEO_COLOR_PROFILES, CONTENT_LOOKS, NEUTRAL_LOOK, NO_EFFECTS, OWN_LOOK, REFERENCE
from rvl.engine.display_profiler import DisplayCapabilities
from rvl.engine.option_mapper import _PICTURE_CAPS, _PICTURE_RANGES, apply_quality_profile_to_config, build_mpv_options, picture_look

SHADERS = Path(__file__).resolve().parent.parent / "shaders"
CAPS = DisplayCapabilities(panel_class="ips_standard", peak_nits=300, effective_target_peak=300, room_lighting="bright")


def _busy() -> AppConfig:
    cfg = AppConfig()
    v = cfg.video
    v.profile, v.upscale_preset = "ultra", "ultra"
    v.hdr_mode, v.display_tuning_mode, v.viewing_room = "sdr_to_hdr", "cinema", "bright"
    v.noise_reduction, v.noise_reduction_mode, v.hdr_grade, v.hdr_grade_exposure = "high", "hqdn3d_cpu", True, 0.5
    v.interpolation, v.cinema_motion_mode, v.driver_upscale = True, "smooth_24p", True
    v.vibrance, v.sharpen, v.contrast, v.lut_path = 0.5, 0.6, 12.0, "x.cube"
    return cfg


def _opts(cfg: AppConfig, hdr: bool = False) -> dict:
    return build_mpv_options(
        cfg, SHADERS, is_hdr_content=hdr, display_caps=CAPS, source_size=(1280, 720), display_size=(1920, 1080), source_fps=24.0
    )


@pytest.mark.parametrize("hdr", [False, True])
def test_none_removes_every_video_effect(hdr: bool) -> None:
    cfg = _busy()
    sound = cfg.to_dict()["audio"]
    assert pick_video_look(cfg.video, NO_EFFECTS)
    o = _opts(cfg, hdr)
    assert o["glsl-shaders"] == [] and o["vf"] == [] and o["image-lut"] == ""
    assert not o["deband"] and not o["interpolation"] and not o["sharpen"]
    assert all(o[k] == 0.0 for k in ("brightness", "contrast", "saturation", "gamma", "hue"))
    assert all(x == 0.0 for x in picture_look(cfg, hdr, display_caps=CAPS).values())
    assert cfg.to_dict()["audio"] == sound  # the sound is not touched
    assert look_is_untouched(cfg.video) and not cfg.video.auto_look


def test_effects_come_back_after_none() -> None:
    cfg = _busy()
    pick_video_look(cfg.video, NO_EFFECTS)
    pick_video_look(cfg.video, "Movie")
    v = cfg.video
    assert (v.hdr_mode, v.display_tuning_mode, v.noise_reduction) == ("sdr_to_hdr", "cinema", "high")
    assert (v.upscale_preset, v.interpolation, v.cinema_motion_mode, v.driver_upscale) == ("ultra", True, "smooth_24p", True)
    assert v.look_switched == {}


def test_one_effect_switched_on_during_none_stays_alone() -> None:
    cfg = _busy()
    pick_video_look(cfg.video, NO_EFFECTS)
    cfg.video.noise_reduction = "low"
    settle_video_look(cfg.video)
    assert cfg.video.color_profile_name == OWN_LOOK
    assert cfg.video.upscale_preset == "off" and cfg.video.hdr_mode == "auto"
    pick_video_look(cfg.video, REFERENCE)
    assert cfg.video.noise_reduction == "low"  # chosen by hand, so it stays
    assert cfg.video.upscale_preset == "ultra"


@pytest.mark.parametrize(("kind", "look"), [*CONTENT_LOOKS.items(), ("", REFERENCE)])
def test_each_kind_gets_its_look(kind: str, look: str) -> None:
    cfg = AppConfig()
    cfg.video.vibrance = 0.33 if look == REFERENCE else 0.0
    assert apply_content_look(cfg.video, kind)
    assert cfg.video.color_profile_name == look and cfg.video.auto_look
    assert not apply_content_look(cfg.video, kind)  # a second time changes nothing


def test_short_videos_look_the_way_they_were_filmed() -> None:
    cfg = _busy()
    cfg.video.viewing_room = "normal"
    apply_content_look(cfg.video, "short")
    assert not any(picture_look(cfg, display_caps=CAPS).values())
    apply_content_look(cfg.video, "movie")
    assert cfg.video.hdr_mode == "sdr_to_hdr" and cfg.video.hdr_grade


def test_anime_is_more_vibrant_and_sharper_than_a_movie() -> None:
    movie, anime, series = (BUILTIN_VIDEO_COLOR_PROFILES[n] for n in ("Movie", "Anime", "TV Series"))
    assert anime["vibrance"] > movie["vibrance"] > series["vibrance"] > 0
    assert anime["sharpen"] > series["sharpen"] and anime["deband"]
    assert movie["color_temp"] > 0 and movie["hdr_bright_boost"] > series["hdr_bright_boost"]


def test_a_hand_tuned_picture_is_never_replaced() -> None:
    cfg = AppConfig()
    apply_content_look(cfg.video, "movie")
    settle_video_look(cfg.video)
    assert cfg.video.auto_look and cfg.video.color_profile_name == "Movie"
    cfg.video.vibrance = 0.8
    settle_video_look(cfg.video)
    assert not cfg.video.auto_look and cfg.video.color_profile_name == OWN_LOOK
    apply_quality_profile_to_config(cfg, "ultra")
    assert cfg.video.vibrance == 0.8


@pytest.mark.parametrize(
    ("video", "auto"),
    [
        ({"color_profile_name": "Original / Reference"}, True),
        ({"color_profile_name": "Original / Reference", "vibrance": 0.2}, False),
        ({"color_profile_name": "Vivid HDR", "vibrance": 0.2}, False),
        ({"color_profile_name": "Original / Reference", "default_color_profile": "Cinema Warm"}, False),
        ({"color_profile_name": "Original / Reference", "auto_look": False}, False),
    ],
)
def test_older_settings_keep_a_chosen_look(video: dict, auto: bool) -> None:
    assert AppConfig.from_dict({"video": video}).video.auto_look is auto


def test_choices_survive_a_restart(tmp_path: Path) -> None:
    cfg = _busy()
    pick_video_look(cfg.video, NO_EFFECTS)
    ConfigStore(base_dir=tmp_path).save(cfg)
    again = ConfigStore(base_dir=tmp_path).load()
    assert again.video.color_profile_name == NO_EFFECTS and not again.video.auto_look and look_is_untouched(again.video)
    pick_video_look(again.video, REFERENCE)
    assert again.video.hdr_mode == "sdr_to_hdr" and again.video.noise_reduction == "high"


def test_a_saved_look_called_none_is_the_users_own() -> None:
    cfg = _busy()
    cfg.video.saved_looks[NO_EFFECTS] = {"vibrance": 0.4}
    pick_video_look(cfg.video, NO_EFFECTS)
    assert cfg.video.vibrance == 0.4 and cfg.video.hdr_mode == "sdr_to_hdr"


@pytest.mark.parametrize("name", sorted(BUILTIN_VIDEO_COLOR_PROFILES))
def test_looks_are_complete_and_leave_plain_sliders_alone(name: str) -> None:
    look = BUILTIN_VIDEO_COLOR_PROFILES[name]
    assert set(look) == set(NEUTRAL_LOOK)
    # Plain contrast and saturation clip clouds and turn faces orange; the looks use the gentler tools instead.
    assert all(look[k] == 0.0 for k in ("brightness", "contrast", "saturation", "gamma", "hue"))


@pytest.mark.parametrize("name", sorted(BUILTIN_VIDEO_COLOR_PROFILES))
def test_stacked_effects_stay_within_reason(name: str) -> None:
    cfg = _busy()
    apply_color_profile_to_config(cfg.video, name)
    look = picture_look(cfg, display_caps=CAPS)
    for key, cap in _PICTURE_CAPS.items():
        assert look[key] <= max(cap, float(cfg.video.__dict__.get(key, 0.0) or 0.0)) + 1e-6
        assert _PICTURE_RANGES[key][0] <= look[key] <= _PICTURE_RANGES[key][1]
