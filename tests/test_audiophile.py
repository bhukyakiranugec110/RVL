"""Audiophile Mode: neutral chain, volume, parametric EQ, AutoEq files and the honest sound path."""

import math

import pytest

from rvl.config.settings import AppConfig
from rvl.engine.audiophile import (
    MAX_PEQ_BANDS,
    auto_headroom_db,
    build_audiophile_filters,
    build_sound_path,
    dsd_direct_wanted,
    export_parametric_eq,
    is_audiophile_active,
    normalize_peq_bands,
    parse_parametric_eq,
    peq_is_active,
    peq_response_db,
    set_audiophile_mode,
    volume_gain_db,
)
from rvl.engine.option_mapper import build_audio_filter_list, build_mpv_options


@pytest.fixture
def cfg() -> AppConfig:
    c = AppConfig()
    c.audio.audiophile_mode = True
    c.audio.volume = 100
    return c


def _band(**kw):
    return dict({"on": True, "type": "peak", "freq": 1000.0, "gain": 6.0, "q": 1.0}, **kw)


def _live(**kw):
    base = dict(
        playing=True, mode="audiophile", codec="flac", lossless=True, is_dsd=False, src_bits=24, src_rate=96000,
        dec_format="s32", dec_rate=96000, in_channels=2, out_format="s32", out_rate=96000, out_channels=2,
        ao="wasapi", exclusive=True, speed=1.0, gain_db=0.0, device="DAC",
    )
    return dict(base, **kw)


def test_off_by_default_and_old_sound_kept():
    c = AppConfig()
    assert not c.audio.audiophile_mode
    assert not is_audiophile_active(c, True)
    assert build_audio_filter_list(c, is_audio_only=True)


def test_untouched_at_full_volume(cfg):
    assert build_audiophile_filters(cfg, 0.0) == []
    assert build_audio_filter_list(cfg, is_audio_only=True) == []


def test_movies_keep_their_sound_unless_asked(cfg):
    plain = AppConfig()
    plain.audio.volume = 100
    assert build_audio_filter_list(cfg, is_audio_only=False) == build_audio_filter_list(plain, is_audio_only=False)
    cfg.audio.audiophile_scope = "all"
    assert build_audio_filter_list(cfg, is_audio_only=False) == []


def test_tracks_reopen_the_dac_at_their_own_rate(cfg):
    opts = build_mpv_options(cfg, is_audio_only=True)
    assert opts["gapless-audio"] == "weak"
    strict = AppConfig()
    strict.audio.bit_perfect = True
    assert build_mpv_options(strict, is_audio_only=True)["gapless-audio"] == "weak"


def test_volume_matches_mpv_curve_and_adds_windows_level():
    assert volume_gain_db(100) == 0.0
    assert volume_gain_db(50) == pytest.approx(60 * math.log10(0.5))
    assert volume_gain_db(50, -10.0) == pytest.approx(60 * math.log10(0.5) - 10.0)
    assert volume_gain_db(0) == -math.inf


def test_dsd_direct_only_when_nothing_touches_it(cfg):
    cfg.audio.audiophile_dsd = "dop"
    assert dsd_direct_wanted(cfg, True, 0.0)
    assert not dsd_direct_wanted(cfg, True, -20.0)
    cfg.audio.volume = 80
    assert not dsd_direct_wanted(cfg, True, 0.0)
    cfg.audio.volume = 100
    cfg.audio.peq_enabled, cfg.audio.peq_bands = True, [_band()]
    assert not dsd_direct_wanted(cfg, True, 0.0)


def test_modes_replace_each_other(cfg):
    cfg.audio.audiophile_mode = False
    cfg.audio.bit_perfect = cfg.audio.wasapi_exclusive = True
    set_audiophile_mode(cfg, True)
    assert cfg.audio.audiophile_mode and not cfg.audio.bit_perfect and not cfg.audio.wasapi_exclusive


def test_eq_curve_and_headroom():
    bands = normalize_peq_bands([_band()])
    at_centre, far = peq_response_db(bands, [1000.0, 30.0])
    assert at_centre == pytest.approx(6.0, abs=0.01)
    assert abs(far) < 0.1
    assert auto_headroom_db(bands) <= -6.0
    assert auto_headroom_db(normalize_peq_bands([_band(gain=-6.0)])) == pytest.approx(0.0, abs=0.01)


def test_leftover_preamp_without_bands_is_not_an_eq(cfg):
    a = cfg.audio
    a.peq_enabled, a.peq_auto_headroom, a.peq_preamp_db, a.peq_bands = True, False, -6.1, []
    assert not peq_is_active(a)
    assert build_audiophile_filters(cfg, 0.0) == []


def test_broken_bands_are_cleaned():
    raw = [_band(freq=float("nan")), "junk", _band(type="??"), _band(gain=900, q=0)] + [_band()] * 50
    bands = normalize_peq_bands(raw)
    assert len(bands) <= MAX_PEQ_BANDS
    assert all(20 <= b["freq"] <= 20000 and abs(b["gain"]) <= 30 and b["q"] > 0 for b in bands)


def test_autoeq_round_trip():
    text = "Preamp: -6.1 dB\nFilter 1: ON LSC Fc 105 Hz Gain 5.2 dB Q 0.70\nFilter 2: OFF PK Fc 182.3 Hz Gain -2.3 dB Q 0.55\n"
    preamp, bands, skipped = parse_parametric_eq(text)
    assert (preamp, len(bands), skipped) == (-6.1, 2, 0)
    assert bands[1]["freq"] == 182.3 and not bands[1]["on"]
    again = parse_parametric_eq(export_parametric_eq(preamp, bands))
    assert again == (preamp, bands, 0)


def test_settings_survive_saving(cfg):
    cfg.audio.audiophile_dsd, cfg.audio.peq_enabled, cfg.audio.peq_bands = "dop", True, normalize_peq_bands([_band()])
    back = AppConfig.from_dict(cfg.to_dict())
    assert back.audio == cfg.audio


def test_bit_perfect_is_only_claimed_when_true():
    assert build_sound_path(_live()).verdict == "perfect"
    for change in (
        {"exclusive": False},
        {"ao": "null"},
        {"out_rate": 48000},
        {"out_format": "s16"},
        {"gain_db": -3.0},
        {"peq_on": True, "peq_bands": 1},
        {"speed": 1.5},
        {"muted": True},
        {"out_channels": 6},
        {"replaygain": "track"},
    ):
        assert build_sound_path(_live(**change)).verdict != "perfect", change


@pytest.mark.parametrize("fmt", ["dop", "spdif-dop"])
def test_dsd_direct_is_recognised(fmt):
    dsd = dict(codec="DSF", is_dsd=True, src_bits=1, src_rate=2822400, dec_format=fmt, dec_rate=176400, out_format=fmt, out_rate=176400)
    path = build_sound_path(_live(**dsd))
    assert path.verdict == "perfect"
    assert "DSD64" in path.stages[0].value and "DSD direct" in path.stages[-2].value
    pcm = build_sound_path(_live(**dict(dsd, dec_format="dsd", dec_rate=352800, out_format="s32", out_rate=352800)))
    assert pcm.verdict != "perfect" and "DSD converted to PCM" in pcm.explain
