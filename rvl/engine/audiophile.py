"""Audiophile Mode: neutral playback chain, parametric EQ maths, and the live sound-path description.

Pure Python (no Qt, no COM) so every rule here can be unit-tested.
"""

from __future__ import annotations

import cmath
from dataclasses import dataclass, field
import math
import re
from typing import Any

MAX_PEQ_BANDS = 20
PEQ_TYPES: tuple[tuple[str, str], ...] = (
    ("peak", "Peak"),
    ("lowshelf", "Low shelf"),
    ("highshelf", "High shelf"),
    ("highpass", "High-pass"),
    ("lowpass", "Low-pass"),
    ("notch", "Notch"),
)
PEQ_GAIN_TYPES = ("peak", "lowshelf", "highshelf")
_FFMPEG_NAMES = {
    "peak": "equalizer",
    "lowshelf": "lowshelf",
    "highshelf": "highshelf",
    "highpass": "highpass",
    "lowpass": "lowpass",
    "notch": "bandreject",
}
# Equalizer APO / AutoEq filter codes <-> RVL types
_APO_IN = {
    "PK": "peak", "PEQ": "peak", "MODAL": "peak",
    "LSC": "lowshelf", "LS": "lowshelf", "LSQ": "lowshelf",
    "HSC": "highshelf", "HS": "highshelf", "HSQ": "highshelf",
    "HP": "highpass", "HPQ": "highpass",
    "LP": "lowpass", "LPQ": "lowpass",
    "NO": "notch",
}  # fmt: skip
_APO_OUT = {"peak": "PK", "lowshelf": "LSC", "highshelf": "HSC", "highpass": "HPQ", "lowpass": "LPQ", "notch": "NO"}

DSD_CODEC_PREFIXES = ("dsd", "dst")
VOLUME_LABEL = "apvol"


# ---------------------------------------------------------------- mode rules


def is_audiophile_active(cfg: Any, is_audio_only: bool) -> bool:
    """True when the neutral chain replaces RVL's normal sound for the current file."""
    a = cfg.audio
    if not a.audiophile_mode or a.bit_perfect or cfg.video.profile == "bit_perfect":
        return False
    # HDMI passthrough keeps handling film soundtracks
    return bool(is_audio_only) or (a.audiophile_scope == "all" and not a.hdmi_passthrough)


def set_audiophile_mode(cfg: Any, on: bool) -> None:
    """Audiophile Mode and the strict Bit-Perfect lock replace each other, so only one can be on."""
    cfg.audio.audiophile_mode = bool(on)
    if on:
        if cfg.audio.bit_perfect and not cfg.audio.hdmi_passthrough:
            cfg.audio.wasapi_exclusive = False
        cfg.audio.bit_perfect = False
        if cfg.video.profile == "bit_perfect":
            from rvl.engine.option_mapper import apply_quality_profile_to_config

            apply_quality_profile_to_config(cfg, "high_quality")


def volume_gain_db(volume: float, windows_gain_db: float = 0.0) -> float:
    """Loudness change of RVL's slider (same cubic curve as mpv) plus the Windows slider, in dB."""
    v = max(0.0, min(100.0, float(volume)))
    if v <= 0.0:
        return -math.inf
    return 60.0 * math.log10(v / 100.0) + min(0.0, float(windows_gain_db))


def gain_to_linear(gain_db: float) -> float:
    return 0.0 if gain_db == -math.inf else 10.0 ** (gain_db / 20.0)


def is_unity(gain_db: float) -> bool:
    return gain_db > -0.005


def dsd_direct_wanted(cfg: Any, is_audio_only: bool, windows_gain_db: float = 0.0) -> bool:
    """DSD can only go out untouched: no EQ, no volume change, exclusive output."""
    a = cfg.audio
    return bool(
        is_audiophile_active(cfg, is_audio_only)
        and a.audiophile_dsd == "dop"
        and a.audiophile_exclusive
        and not a.muted
        and not peq_is_active(a)
        and is_unity(volume_gain_db(a.volume, windows_gain_db))
    )


# ---------------------------------------------------------------- parametric EQ


def _num(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        out = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, out)) if math.isfinite(out) else default


def normalize_peq_bands(raw: Any) -> list[dict[str, Any]]:
    """Clean bands from disk, an import, or the UI into known-safe values."""
    out: list[dict[str, Any]] = []
    for b in raw if isinstance(raw, (list, tuple)) else []:
        if not isinstance(b, dict):
            continue
        kind = b.get("type") if b.get("type") in _FFMPEG_NAMES else "peak"
        out.append(
            {
                "on": bool(b.get("on", True)),
                "type": kind,
                "freq": round(_num(b.get("freq"), 1000.0, 20.0, 20000.0), 1),
                "gain": round(_num(b.get("gain"), 0.0, -20.0, 20.0), 1) if kind in PEQ_GAIN_TYPES else 0.0,
                "q": round(_num(b.get("q"), 0.71, 0.1, 20.0), 3),
            }
        )
        if len(out) >= MAX_PEQ_BANDS:
            break
    return out


def _band_does_something(b: dict[str, Any]) -> bool:
    return bool(b["on"]) and (b["type"] not in PEQ_GAIN_TYPES or abs(b["gain"]) >= 0.05)


def peq_is_active(a: Any) -> bool:
    if not a.peq_enabled:
        return False
    return any(_band_does_something(b) for b in normalize_peq_bands(a.peq_bands))


def _biquad(b: dict[str, Any], fs: float) -> tuple[float, float, float, float, float, float]:
    """RBJ Audio-EQ-Cookbook coefficients, the same formulas FFmpeg's biquad filters use."""
    w0 = 2.0 * math.pi * min(float(b["freq"]), fs * 0.499) / fs
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2.0 * float(b["q"]))
    amp = 10.0 ** (float(b["gain"]) / 40.0)
    kind = b["type"]
    if kind == "peak":
        return 1 + alpha * amp, -2 * cw, 1 - alpha * amp, 1 + alpha / amp, -2 * cw, 1 - alpha / amp
    if kind in ("lowshelf", "highshelf"):
        s = 1.0 if kind == "lowshelf" else -1.0
        r = 2.0 * math.sqrt(amp) * alpha
        return (
            amp * ((amp + 1) - s * (amp - 1) * cw + r),
            s * 2 * amp * ((amp - 1) - s * (amp + 1) * cw),
            amp * ((amp + 1) - s * (amp - 1) * cw - r),
            (amp + 1) + s * (amp - 1) * cw + r,
            -s * 2 * ((amp - 1) + s * (amp + 1) * cw),
            (amp + 1) + s * (amp - 1) * cw - r,
        )
    if kind == "lowpass":
        return (1 - cw) / 2, 1 - cw, (1 - cw) / 2, 1 + alpha, -2 * cw, 1 - alpha
    if kind == "highpass":
        return (1 + cw) / 2, -(1 + cw), (1 + cw) / 2, 1 + alpha, -2 * cw, 1 - alpha
    return 1.0, -2 * cw, 1.0, 1 + alpha, -2 * cw, 1 - alpha


def peq_response_db(bands: list[dict[str, Any]], freqs: list[float], fs: float = 48000.0) -> list[float]:
    """Combined gain in dB of every switched-on band at each frequency."""
    coeffs = [_biquad(b, fs) for b in bands if _band_does_something(b)]
    out: list[float] = []
    for f in freqs:
        z = cmath.exp(-2j * math.pi * min(f, fs * 0.499) / fs)
        total = 0.0
        for b0, b1, b2, a0, a1, a2 in coeffs:
            h = abs((b0 + b1 * z + b2 * z * z) / (a0 + a1 * z + a2 * z * z))
            total += 20.0 * math.log10(max(h, 1e-6))
        out.append(total)
    return out


def log_freqs(n: int = 240, lo: float = 20.0, hi: float = 20000.0) -> list[float]:
    step = math.log(hi / lo) / (n - 1)
    return [lo * math.exp(step * i) for i in range(n)]


def auto_headroom_db(bands: list[dict[str, Any]]) -> float:
    """Preamp that keeps the loudest boost at or below the original level (0 when nothing is boosted)."""
    active = [b for b in bands if _band_does_something(b)]
    if not active:
        return 0.0
    grid = log_freqs(300) + [float(b["freq"]) for b in active]
    peak = max(max(peq_response_db(active, grid, fs)) for fs in (44100.0, 96000.0))
    return -math.ceil(peak * 10.0 - 1e-6) / 10.0 if peak > 0.02 else 0.0


def effective_peq_preamp(a: Any) -> float:
    if a.peq_auto_headroom:
        return auto_headroom_db(normalize_peq_bands(a.peq_bands))
    return max(-20.0, min(6.0, float(a.peq_preamp_db)))


def parse_parametric_eq(text: str) -> tuple[float | None, list[dict[str, Any]], int]:
    """Read AutoEq / Equalizer APO parametric text exactly. Returns (preamp, bands, unreadable filter count)."""
    pre: float | None = None
    m = re.search(r"^\s*Preamp:\s*([+-]?\d+(?:\.\d+)?)\s*dB", text, re.IGNORECASE | re.MULTILINE)
    if m:
        pre = max(-20.0, min(6.0, float(m.group(1))))
    bands: list[dict[str, Any]] = []
    skipped = 0
    for line in text.splitlines():
        m = re.match(r"^\s*Filter(?:\s+\d+)?\s*:\s*(ON|OFF)\s+([A-Z]+)\b(.*)$", line, re.IGNORECASE)
        if not m:
            continue
        state, code, rest = m.group(1).upper(), m.group(2).upper(), m.group(3)
        if code == "NONE":
            continue
        kind = _APO_IN.get(code)
        fc = re.search(r"Fc\s+(\d+(?:\.\d+)?)", rest, re.IGNORECASE)
        gain = re.search(r"Gain\s+([+-]?\d+(?:\.\d+)?)", rest, re.IGNORECASE)
        q = re.search(r"\bQ\s+(\d+(?:\.\d+)?)", rest, re.IGNORECASE)
        if kind is None or fc is None or (kind == "peak" and q is None) or len(bands) >= MAX_PEQ_BANDS:
            skipped += 1
            continue
        bands.append(
            {
                "on": state == "ON",
                "type": kind,
                "freq": float(fc.group(1)),
                "gain": float(gain.group(1)) if gain else 0.0,
                "q": float(q.group(1)) if q else 0.7071,
            }
        )
    return pre, normalize_peq_bands(bands), skipped


def export_parametric_eq(preamp_db: float, bands: list[dict[str, Any]]) -> str:
    """Write the same text format AutoEq and Equalizer APO use."""
    lines = [f"Preamp: {preamp_db:.1f} dB"]
    for i, b in enumerate(normalize_peq_bands(bands), 1):
        gain = f" Gain {b['gain']:.1f} dB" if b["type"] in PEQ_GAIN_TYPES else ""
        lines.append(f"Filter {i}: {'ON' if b['on'] else 'OFF'} {_APO_OUT[b['type']]} Fc {b['freq']:g} Hz{gain} Q {b['q']:g}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- filter chain


def build_audiophile_filters(cfg: Any, windows_gain_db: float = 0.0) -> list[str]:
    """Nothing at all when nothing is asked for; otherwise 64-bit EQ and volume, no limiter, no loudness gain."""
    a = cfg.audio
    filters: list[str] = []
    gain = volume_gain_db(a.volume, windows_gain_db)
    # 64-bit inside, then one conversion at the very end (an earlier one could clip EQ peaks the volume still lowers)
    if peq_is_active(a):
        parts = ["aformat=sample_fmts=dblp"]
        pre = effective_peq_preamp(a)
        if abs(pre) >= 0.05:
            parts.append(f"volume=volume={pre:.2f}dB:precision=double")
        for b in normalize_peq_bands(a.peq_bands):
            if not _band_does_something(b):
                continue
            g = f":g={b['gain']:.2f}" if b["type"] in PEQ_GAIN_TYPES else ""
            parts.append(f"{_FFMPEG_NAMES[b['type']]}=f={b['freq']:g}:t=q:w={b['q']:g}{g}")
        if is_unity(gain):
            parts.append("aformat=sample_fmts=s32")
        filters.append(f"lavfi=[{','.join(parts)}]")
    if not is_unity(gain):
        filters.append(
            f"@{VOLUME_LABEL}:lavfi=[aformat=sample_fmts=dblp,"
            f"volume=volume={gain_to_linear(gain):.8f}:precision=double,aformat=sample_fmts=s32]"
        )
    return filters


# ---------------------------------------------------------------- sound path


@dataclass
class PathStage:
    title: str
    value: str
    detail: str = ""
    state: str = "same"  # same | changed | lossy | warn


@dataclass
class SoundPath:
    verdict: str  # idle | perfect | untouched | enhanced | shared | standard | lossy_out
    label: str
    explain: str
    stages: list[PathStage] = field(default_factory=list)


def _khz(rate: int) -> str:
    return f"{rate / 1000:g} kHz" if rate else "?"


_FORMAT_BITS = {"u8": 8, "s16": 16, "s32": 24, "float": 24, "double": 24}


def build_sound_path(live: dict[str, Any]) -> SoundPath:
    """Describe what really happens between the file and the DAC, from live player state (not from settings)."""
    if not live.get("playing"):
        return SoundPath("idle", "Nothing playing", "Play a song to see its path to your DAC.")
    lossless, is_dsd = bool(live.get("lossless")), bool(live.get("is_dsd"))
    bits, rate = int(live.get("src_bits") or 0), int(live.get("src_rate") or 0)
    out_rate, dec_rate = int(live.get("out_rate") or 0), int(live.get("dec_rate") or 0)
    # Planar formats end in "p" (s16p, floatp), but DoP is "dop" / "spdif-dop" and must stay whole
    out_fmt, dec_fmt = (f if f.endswith("dop") else f.removesuffix("p") for f in (str(live.get(k) or "") for k in ("out_format", "dec_format")))
    dop = out_fmt in ("dop", "spdif-dop") or dec_fmt == "dop"
    bitstream = out_fmt.startswith("spdif-") and not dop
    exclusive = bool(live.get("exclusive")) and live.get("ao") == "wasapi"
    stages: list[PathStage] = []
    changes: list[str] = []

    codec = str(live.get("codec") or "Audio").upper()
    if is_dsd:
        src = f"{codec} · DSD{round(rate / 44100) if rate else ''}"
    else:
        src = " · ".join(x for x in (codec, f"{bits}-bit" if bits and lossless else "", _khz(rate)) if x)
    stages.append(PathStage("File", src, "Lossless" if lossless else "Lossy: some detail was removed when it was made", "same" if lossless else "lossy"))

    if is_dsd and not dop:
        stages.append(PathStage("Decoder", f"PCM · {_khz(dec_rate)}", "DSD converted to PCM", "changed"))
        changes.append("DSD converted to PCM")

    effects = int(live.get("effects") or 0)
    eq = int(live.get("peq_bands") or 0)
    mode = live.get("mode")
    if mode == "standard" and effects:
        stages.append(PathStage("RVL sound", f"{effects} filter{'s' if effects != 1 else ''}", "Loudness, limiter, EQ and effects", "changed"))
        changes.append("RVL's sound effects")
    elif mode == "audiophile" and live.get("peq_on"):
        pre = float(live.get("peq_preamp") or 0.0)
        stages.append(PathStage("Parametric EQ", f"{eq} band{'s' if eq != 1 else ''}", f"64-bit · {pre:+.1f} dB headroom" if pre else "64-bit", "changed"))
        changes.append("your EQ")
    if live.get("replaygain"):
        stages.append(PathStage("ReplayGain", str(live["replaygain"]).title(), "Levels matched between tracks", "changed"))
        changes.append("ReplayGain")
    speed = float(live.get("speed") or 1.0)
    if abs(speed - 1.0) > 0.001:
        stages.append(PathStage("Speed", f"{speed:.2f}×", "Time-stretched", "changed"))
        changes.append("playback speed")
    gain = float(live.get("gain_db") or 0.0)
    if live.get("muted"):
        stages.append(PathStage("Volume", "Muted", "", "changed"))
        changes.append("mute")
    elif not is_unity(gain):
        win = float(live.get("windows_gain_db") or 0.0)
        where = "RVL + Windows volume" if win < -0.005 else "RVL volume"
        stages.append(PathStage("Volume", "Silent" if gain == -math.inf else f"{gain:.1f} dB", where, "changed"))
        changes.append("volume below 100%" if win >= -0.005 else "RVL or Windows volume below 100%")
    else:
        stages.append(PathStage("Volume", "100%", "No change"))

    resampled = bool(out_rate and dec_rate and out_rate != dec_rate)
    remixed = bool(live.get("in_channels") and live.get("out_channels") and live["in_channels"] != live["out_channels"])
    out_bits = _FORMAT_BITS.get(out_fmt, 0)
    too_narrow = bool(lossless and not is_dsd and bits and out_bits and bits > out_bits)
    float_src = bool(lossless and not is_dsd and dec_fmt in ("float", "double"))
    if live.get("ao") == "null":
        stages.append(PathStage("Output", "No device", "The audio device could not be opened", "warn"))
        return SoundPath("shared", "No sound", "Another app may be using the device, or it was unplugged.", stages)
    if dop:
        out_txt = f"DSD direct · {_khz(out_rate or dec_rate)}"
    elif bitstream:
        out_txt = f"Bitstream · {_khz(out_rate)}"
    else:
        out_txt = " · ".join(x for x in (f"{out_bits}-bit" if out_bits else "", _khz(out_rate)) if x)
    if exclusive:
        note = f"Converted from {_khz(dec_rate)}: the DAC does not accept it" if resampled else "WASAPI Exclusive"
        stages.append(PathStage("Output", out_txt, note, "changed" if (resampled or remixed or too_narrow) else "same"))
    else:
        stages.append(PathStage("Output", out_txt, "Shared through the Windows mixer", "warn"))
    if resampled:
        changes.append("sample-rate conversion")
    if remixed:
        changes.append("channel mixing")
    if too_narrow or float_src:
        changes.append("bit-depth conversion")

    bt = bool(live.get("is_bluetooth"))
    stages.append(
        PathStage("Device", str(live.get("device") or "Default device"), "Bluetooth compresses the sound again" + (f" ({live['codec']})" if live.get("codec") else "") if bt else "", "warn" if bt else "same")
    )

    if bt:
        return SoundPath("lossy_out", "Bluetooth", "Bluetooth re-compresses audio, so it can't be bit-perfect. Use a wired connection.", stages)
    if mode == "standard" and changes:
        return SoundPath("standard", "RVL sound", "RVL is shaping the sound. Turn on Audiophile Mode for an untouched signal.", stages)
    if not exclusive:
        return SoundPath("shared", "Shared output", "Windows mixes this with other apps and may convert the sample rate.", stages)
    if changes:
        text = changes[0] if len(changes) == 1 else ", ".join(changes[:-1]) + " and " + changes[-1]
        return SoundPath("enhanced", "High quality", f"Not bit-perfect because of {text}.", stages)
    if not lossless:
        return SoundPath("untouched", "Untouched", "RVL changes nothing, but the file itself is lossy.", stages)
    return SoundPath("perfect", "Bit-perfect", "Every sample reaches the device driver exactly as it is in the file.", stages)
