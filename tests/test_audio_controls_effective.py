"""Every audio control must audibly change the output, and hand-made settings must stick."""

from __future__ import annotations

import re
import subprocess

import pytest

from rvl.config.settings import AppConfig, ConfigStore, apply_audio_profile_to_config
from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.engine.option_mapper import build_audio_filter_list


def _cfg(**kw) -> AppConfig:
    cfg = AppConfig()
    apply_audio_profile_to_config(cfg.audio, "Flat")
    cfg.audio.eq_enabled = False
    cfg.audio.drc_dialogue_clarity = False
    for k, v in kw.items():
        setattr(cfg.audio, k, v)
    return cfg


def _rms(cfg: AppConfig, tail: str = "anull", amp: float = 0.12) -> float:
    af = ",".join(x[7:-1] for x in build_audio_filter_list(cfg, input_channels=2, target_samplerate=48000))
    src = (
        f"anoisesrc=c=pink:r=48000:d=2:a={amp}:seed=1[a];anoisesrc=c=pink:r=48000:d=2:a={amp}:seed=2[b];"
        f"[a][b]join=inputs=2:channel_layout=stereo,{af},{tail},astats"
    )
    out = subprocess.run(
        [find_ffmpeg_executable("ffmpeg.exe"), "-hide_banner", "-nostats", "-f", "lavfi", "-i", src, "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    ).stderr
    return float(re.findall(r"RMS level dB:\s*([-\d.]+)", out)[-1])


BAND_1K = "bandpass=f=1000:t=q:w=3"
SIDE = "pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c0-0.5*c1"
_EQ = [0.0] * 20
_EQ[10] = 6.0


@pytest.mark.parametrize("comp", [False, True])
def test_preamp_and_eq_are_not_absorbed(comp: bool) -> None:
    base = _rms(_cfg(compressor_enabled=comp))
    assert _rms(_cfg(compressor_enabled=comp, preamp_db=-10.0)) - base == pytest.approx(-10.0, abs=0.5)
    flat = _rms(_cfg(compressor_enabled=comp), BAND_1K)
    one = _rms(_cfg(compressor_enabled=comp, eq_enabled=True, eq_bands=_EQ, eq_engine="iir"), BAND_1K)
    two = _rms(_cfg(compressor_enabled=comp, eq_enabled=True, eq_bands=_EQ, eq_engine="iir", eq_2pass=True), BAND_1K)
    assert one - flat > 3.0
    assert two - one > 3.0


def test_compressor_widener_and_sliders_change_output() -> None:
    assert abs(_rms(_cfg(compressor_enabled=True), amp=0.5) - _rms(_cfg(), amp=0.5)) > 0.5
    off = _rms(_cfg(), SIDE)
    ms = {"stereo_widener_enabled": True, "widener_mode": "ms"}
    assert _rms(_cfg(**ms, widener_delay_ms=16.0), SIDE) - off > 2.5
    assert _rms(_cfg(**ms, widener_delay_ms=4.0), SIDE) - off < -3.0
    bs = {"stereo_widener_enabled": True, "widener_mode": "bs2b"}
    assert _rms(_cfg(**bs, widener_crossfeed=0.9), SIDE) < _rms(_cfg(**bs, widener_crossfeed=0.1), SIDE) - 2.0


def test_headroom_guard_never_cancels_a_boost() -> None:
    def total(gain: float) -> float:
        cfg = _cfg(auto_headroom_guard=True, eq_enabled=True, eq_engine="iir", eq_bands=[gain] * 20)
        af = build_audio_filter_list(cfg)
        return gain + sum(float(m) for n in af[:-1] for m in re.findall(r"volume=(-[\d.]+)dB", n))

    assert total(12.0) > total(10.0) > total(8.0) > total(6.0)


def test_user_tuned_audio_survives_restart(tmp_path) -> None:
    store = ConfigStore(base_dir=tmp_path)
    cfg = store.load()
    cfg.audio.preamp_db, cfg.audio.eq_2pass, cfg.audio.user_tuned = 3.5, True, True
    store.save(cfg)
    again = store.load().audio
    assert again.preamp_db == 3.5 and again.eq_2pass is True
