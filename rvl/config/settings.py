"""Persistent JSON v2 configuration with v1 migration, portable ./data, and custom data_dir."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from rvl.config.hotkeys import (
    default_hotkey_bindings,
    default_mouse_bindings,
    normalize_key_combo,
)
from rvl.engine.dll_loader import get_portable_data_dir, is_portable_mode

CURRENT_SCHEMA_VERSION = 3

# (ratio, display_name) — named entries format as "Name (ratio)"; empty name formats as bare "ratio".
CROP_PRESETS: tuple[tuple[str, str], ...] = (
    ("2.76:1", "Ultra Panavision 70"),
    ("2.55:1", "Original CinemaScope"),
    ("2.39:1", "Anamorphic Scope"),
    ("2.35:1", "CinemaScope"),
    ("2.21:1", ""),
    ("2.20:1", "70mm Todd-AO"),
    ("2.00:1", "Univisium"),
    ("1.9:1", "IMAX"),
    ("1.85:1", "Flat"),
    ("16:9", "Widescreen"),
    ("1.66:1", "European Widescreen"),
    ("16:10", ""),
    ("3:2", ""),
    ("1.43:1", "IMAX Film"),
    ("4:3", "Academy"),
    ("5:4", ""),
    ("1:1", "Square"),
    ("4:5", ""),
    ("9:16", "Vertical"),
    ("21:9", "UltraWide"),
    ("32:9", "Super UltraWide"),
)

_CROP_NAMES: dict[str, str] = {r: n for r, n in CROP_PRESETS}

DEFAULT_ENABLED_CROPS: tuple[str, ...] = (
    "2.35:1",
    "1.85:1",
    "1.9:1",
    "2.21:1",
    "1.43:1",
    "16:9",
    "4:3",
    "1:1",
)

_CROP_RATIO_RE = re.compile(r"^\d+(?:\.\d+)?:\d+(?:\.\d+)?$")


def normalize_crop_ratio(raw: str) -> str:
    """Validate and trim a W:H crop aspect ratio string; return '' if invalid."""
    s = str(raw or "").strip().replace(" ", "")
    if not _CROP_RATIO_RE.match(s):
        return ""
    a_s, b_s = s.split(":", 1)
    try:
        a, b = float(a_s), float(b_s)
    except ValueError:
        return ""
    if a <= 0.0 or b <= 0.0:
        return ""
    return s


def format_crop_label(ratio: str) -> str:
    """Format crop ratio as 'Name (ratio)' when named, or bare 'ratio' when unnamed."""
    r = str(ratio or "").strip()
    if not r:
        return "None"
    name = _CROP_NAMES.get(r, "")
    return f"{name} ({r})" if name else r


def rvk_audio_profile_dict() -> dict[str, Any]:
    """Return headroom-safe built-in 'RVK' 20-Band Cinema Audio Effects bundle (zero clipping)."""
    return {
        "eq_enabled": True,
        "eq_2pass": False,
        "eq_freq_mode": "iso",
        "eq_bands_count": 20,
        "eq_engine": "iir",
        "preamp_db": -4.0,
        "eq_bands": [
            3.0, 3.5, 4.0, 2.5, 1.0, 0.0, -0.5, -0.5, 0.0, 0.5,
            1.0, 1.5, 2.0, 2.5, 2.5, 1.5, 2.0, 2.0, 1.5, 0.5,
        ],
        "eq_preset_name": "RVK",
        "compressor_enabled": True,
        "comp_rms_peak": 0.70,
        "comp_attack_ms": 22.0,
        "comp_release_ms": 180.0,
        "comp_threshold_db": -16.0,
        "comp_ratio": 2.2,
        "comp_knee_db": 6.0,
        "comp_makeup_db": 1.5,
        "stereo_widener_enabled": True,
        "widener_mode": "ms",
        "widener_delay_ms": 0.0,
        "widener_feedback": 0.12,
        "widener_crossfeed": 0.25,
        "widener_dry_mix": 1.00,
    }


def music_hifi_profile_dict(preset_name: str = "Clean Bass / Controlled V-Shape") -> dict[str, Any]:
    """Return studio-clean, headroom-safe Music Hi-Fi Audio Effects bundle."""
    from rvl.engine.option_mapper import BUILTIN_EQ_PRESETS_20, recommended_preamp_for_preset

    bands = list(BUILTIN_EQ_PRESETS_20.get(preset_name, BUILTIN_EQ_PRESETS_20["Clean Bass / Controlled V-Shape"]))
    pre = recommended_preamp_for_preset(preset_name, eq_engine="fir", eq_bands=bands)
    return {
        "eq_enabled": True,
        "eq_2pass": False,
        "eq_freq_mode": "iso",
        "eq_bands_count": 20,
        "eq_engine": "auto",
        "preamp_db": pre,
        "eq_bands": bands,
        "eq_preset_name": preset_name,
        "compressor_enabled": False,
        "comp_rms_peak": 0.75,
        "comp_attack_ms": 25.0,
        "comp_release_ms": 200.0,
        "comp_threshold_db": -18.0,
        "comp_ratio": 1.8,
        "comp_knee_db": 6.0,
        "comp_makeup_db": 0.0,
        "stereo_widener_enabled": False,
        "widener_mode": "bs2b",
        "widener_delay_ms": 0.0,
        "widener_feedback": 0.08,
        "widener_crossfeed": 0.20,
        "widener_dry_mix": 1.00,
    }


def regular_video_profile_dict(preset_name: str = "Vocal & Acoustic Clarity") -> dict[str, Any]:
    """Return speech-clear, non-booming Audio Effects bundle for tutorials, anime & clips."""
    from rvl.engine.option_mapper import BUILTIN_EQ_PRESETS_20, recommended_preamp_for_preset

    bands = list(BUILTIN_EQ_PRESETS_20.get(preset_name, BUILTIN_EQ_PRESETS_20["Vocal & Acoustic Clarity"]))
    pre = recommended_preamp_for_preset(preset_name, eq_engine="iir", eq_bands=bands)
    return {
        "eq_enabled": True,
        "eq_2pass": False,
        "eq_freq_mode": "iso",
        "eq_bands_count": 20,
        "eq_engine": "iir",
        "preamp_db": pre,
        "eq_bands": bands,
        "eq_preset_name": preset_name,
        "compressor_enabled": False,
        "comp_rms_peak": 0.75,
        "comp_attack_ms": 20.0,
        "comp_release_ms": 180.0,
        "comp_threshold_db": -18.0,
        "comp_ratio": 2.0,
        "comp_knee_db": 6.0,
        "comp_makeup_db": 0.0,
        "stereo_widener_enabled": False,
        "widener_mode": "ms",
        "widener_delay_ms": 0.0,
        "widener_feedback": 0.0,
        "widener_crossfeed": 0.0,
        "widener_dry_mix": 1.00,
    }


def apply_audio_profile_to_config(
    audio_cfg: "AudioConfig",
    profile_name: str,
    *,
    is_audio_only: bool = False,
) -> bool:
    """Apply a named Audio Effects bundle or built-in EQ preset safely onto *audio_cfg*."""
    from rvl.engine.option_mapper import BUILTIN_EQ_PRESETS_20, recommended_preamp_for_preset

    prof = audio_cfg.custom_audio_profiles.get(profile_name)
    if prof is None and profile_name in ("RVK", "RVK Cinema"):
        prof = rvk_audio_profile_dict()
        audio_cfg.custom_audio_profiles["RVK"] = dict(prof)
    elif prof is None and profile_name == "Music Hi-Fi":
        prof = music_hifi_profile_dict()
        audio_cfg.custom_audio_profiles["Music Hi-Fi"] = dict(prof)
    elif prof is None and profile_name == "Regular Video":
        prof = regular_video_profile_dict()
        audio_cfg.custom_audio_profiles["Regular Video"] = dict(prof)

    if isinstance(prof, dict):
        _merge_dataclass(audio_cfg, prof)
        audio_cfg.eq_preset_name = profile_name
        if "eq_bands" in prof and isinstance(prof["eq_bands"], list):
            bands = [float(x) for x in prof["eq_bands"][:20]]
            if len(bands) < 20:
                bands.extend([0.0] * (20 - len(bands)))
            audio_cfg.eq_bands = bands
        return True

    if profile_name in BUILTIN_EQ_PRESETS_20:
        bands = list(BUILTIN_EQ_PRESETS_20[profile_name])
        eng = audio_cfg.eq_engine
        eff_eng = eng if eng in ("fir", "iir") else ("fir" if is_audio_only else "iir")
        audio_cfg.eq_enabled = True
        audio_cfg.eq_2pass = False
        audio_cfg.eq_bands_count = 20
        audio_cfg.eq_freq_mode = "iso"
        audio_cfg.eq_preset_name = profile_name
        audio_cfg.eq_bands = bands
        audio_cfg.preamp_db = recommended_preamp_for_preset(profile_name, eq_engine=eff_eng, eq_bands=bands)
        if profile_name == "RVK Cinema":
            audio_cfg.compressor_enabled = True
            audio_cfg.stereo_widener_enabled = True
        else:
            audio_cfg.compressor_enabled = False
            audio_cfg.stereo_widener_enabled = False
        return True
    return False


def default_output_profiles() -> dict[str, dict[str, Any]]:
    """Default endpoint-aware audio DSP profiles for Headphones (BT/AUX) vs External Speakers."""
    return {
        "headphones": {
            "audio_output_mode": "hrtf_51",
            "audio_channels": "auto-safe",
            "hrtf_gain_db": 13.5,
            "lfe_mix": 0.45,
            "subsonic_hpf_hz": 28.0,
            "drc_dialogue_clarity": False,
        },
        "speakers": {
            "audio_output_mode": "normalized_stereo",
            "hrtf_gain_db": 13.5,
            "lfe_mix": 0.35,
            "subsonic_hpf_hz": 40.0,
            "drc_dialogue_clarity": True,
        },
    }


def apply_output_profile_to_audio(audio_cfg: "AudioConfig", profile_key: str) -> bool:
    """Apply 'headphones' or 'speakers' output preset onto *audio_cfg*."""
    key = "headphones" if profile_key == "headphones" else "speakers"
    defaults = default_output_profiles()
    if key not in audio_cfg.output_profiles or not isinstance(audio_cfg.output_profiles.get(key), dict):
        audio_cfg.output_profiles[key] = dict(defaults[key])
    prof = audio_cfg.output_profiles[key]
    _merge_dataclass(audio_cfg, prof)
    audio_cfg.active_output_profile = key
    return True


def save_current_to_output_profile(audio_cfg: "AudioConfig", profile_key: str | None = None) -> None:
    """Persist current spatial/LFE/HPF/DRC settings under *profile_key* (defaults to active_output_profile)."""
    key = profile_key or audio_cfg.active_output_profile
    key = "headphones" if key == "headphones" else "speakers"
    audio_cfg.output_profiles[key] = {
        "audio_output_mode": audio_cfg.audio_output_mode,
        "hrtf_gain_db": float(audio_cfg.hrtf_gain_db),
        "lfe_mix": float(audio_cfg.lfe_mix),
        "subsonic_hpf_hz": float(audio_cfg.subsonic_hpf_hz),
        "drc_dialogue_clarity": bool(audio_cfg.drc_dialogue_clarity),
    }


BUILTIN_VIDEO_COLOR_PROFILES: dict[str, dict[str, Any]] = {
    "Default": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 0.0,
        "saturation": 0.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.0,
        "deband": False,
        "hdr_contrast_recovery": 0.0,
        "hdr_shadow_lift": 0.0,
        "hdr_bright_boost": 0.0,
        "hdr_tone_trc": "auto",
        "target_peak": "auto",
        "exposure_boost": 0.0,
        "filmic_contrast": 0.0,
        "vibrance": 0.0,
        "adaptive_dr": 0.0,
        "lut_path": "",
    },
    "Original / Reference": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 0.0,
        "saturation": 0.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.0,
        "deband": False,
        "hdr_contrast_recovery": 0.0,
        "hdr_shadow_lift": 0.0,
        "hdr_bright_boost": 0.0,
        "hdr_tone_trc": "auto",
        "target_peak": "auto",
        "exposure_boost": 0.0,
        "filmic_contrast": 0.0,
        "vibrance": 0.0,
        "adaptive_dr": 0.0,
        "lut_path": "",
    },
    "Cinema HDR Boost": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 1.0,
        "saturation": 2.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.18,
        "deband": True,
        "hdr_contrast_recovery": 0.35,
        "hdr_shadow_lift": 0.35,
        "hdr_bright_boost": 0.40,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "160",
        "exposure_boost": 0.04,
        "filmic_contrast": 0.14,
        "vibrance": 0.10,
        "adaptive_dr": 0.16,
        "lut_path": "",
    },
    "Vivid / Punchy": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 3.0,
        "saturation": 4.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.28,
        "deband": True,
        "hdr_contrast_recovery": 0.40,
        "hdr_shadow_lift": 0.30,
        "hdr_bright_boost": 0.45,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "140",
        "exposure_boost": 0.06,
        "filmic_contrast": 0.22,
        "vibrance": 0.24,
        "adaptive_dr": 0.24,
        "lut_path": "",
    },
    "Bright Room": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.06,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 2.0,
        "saturation": 2.0,
        "gamma": 3.0,
        "hue": 0.0,
        "sharpen": 0.22,
        "deband": True,
        "hdr_contrast_recovery": 0.45,
        "hdr_shadow_lift": 0.65,
        "hdr_bright_boost": 0.50,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "130",
        "exposure_boost": 0.18,
        "filmic_contrast": 0.18,
        "vibrance": 0.12,
        "adaptive_dr": 0.32,
        "lut_path": "",
    },
    "Vivid HDR": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.04,
        "brightness": 0.0,
        "contrast": 3.0,
        "saturation": 5.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.22,
        "deband": True,
        "hdr_contrast_recovery": 0.50,
        "hdr_shadow_lift": 0.42,
        "hdr_bright_boost": 0.60,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "140",
        "exposure_boost": 0.06,
        "filmic_contrast": 0.20,
        "vibrance": 0.20,
        "adaptive_dr": 0.26,
        "lut_path": "",
    },
    "Cinema Warm": {
        "color_temp": 0.08,
        "color_tint": -0.01,
        "gain_r": 1.02,
        "gain_g": 1.0,
        "gain_b": 0.97,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 2.0,
        "saturation": 2.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.14,
        "deband": True,
        "hdr_contrast_recovery": 0.30,
        "hdr_shadow_lift": 0.28,
        "hdr_bright_boost": 0.30,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "auto",
        "exposure_boost": 0.02,
        "filmic_contrast": 0.16,
        "vibrance": 0.08,
        "adaptive_dr": 0.14,
        "lut_path": "",
    },
    "Crisp Night": {
        "color_temp": 0.03,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.04,
        "highlights": -0.05,
        "brightness": 0.0,
        "contrast": 1.0,
        "saturation": 1.0,
        "gamma": 1.0,
        "hue": 0.0,
        "sharpen": 0.26,
        "deband": True,
        "hdr_contrast_recovery": 0.35,
        "hdr_shadow_lift": 0.55,
        "hdr_bright_boost": 0.20,
        "hdr_tone_trc": "gamma2.4",
        "target_peak": "180",
        "exposure_boost": 0.08,
        "filmic_contrast": 0.14,
        "vibrance": 0.08,
        "adaptive_dr": 0.24,
        "lut_path": "",
    },
    "IPS Clarity Cinema": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 1.0,
        "saturation": 1.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.18,
        "deband": True,
        "hdr_contrast_recovery": 0.40,
        "hdr_shadow_lift": 0.25,
        "hdr_bright_boost": 0.20,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "auto",
        "exposure_boost": 0.05,
        "filmic_contrast": 0.14,
        "vibrance": 0.18,
        "adaptive_dr": 0.18,
        "lut_path": "",
    },
    "VA Deep Contrast": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 0.0,
        "saturation": 1.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.20,
        "deband": True,
        "hdr_contrast_recovery": 0.18,
        "hdr_shadow_lift": 0.20,
        "hdr_bright_boost": 0.25,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "auto",
        "exposure_boost": 0.02,
        "filmic_contrast": 0.10,
        "vibrance": 0.06,
        "adaptive_dr": 0.12,
        "lut_path": "",
    },
    "OLED Pure Cinema": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "brightness": 0.0,
        "contrast": 0.0,
        "saturation": 0.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.12,
        "deband": True,
        "hdr_contrast_recovery": 0.0,
        "hdr_shadow_lift": 0.0,
        "hdr_bright_boost": 0.12,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "auto",
        "exposure_boost": 0.0,
        "filmic_contrast": 0.06,
        "vibrance": 0.02,
        "adaptive_dr": 0.08,
        "lut_path": "",
    },
    "Mini-LED Halo-Safe": {
        "color_temp": 0.0,
        "color_tint": 0.0,
        "gain_r": 1.0,
        "gain_g": 1.0,
        "gain_b": 1.0,
        "shadows": 0.0,
        "highlights": -0.02,
        "brightness": 0.0,
        "contrast": 0.0,
        "saturation": 0.0,
        "gamma": 0.0,
        "hue": 0.0,
        "sharpen": 0.14,
        "deband": True,
        "hdr_contrast_recovery": 0.10,
        "hdr_shadow_lift": 0.08,
        "hdr_bright_boost": 0.15,
        "hdr_tone_trc": "gamma2.2",
        "target_peak": "auto",
        "exposure_boost": 0.0,
        "filmic_contrast": 0.08,
        "vibrance": 0.04,
        "adaptive_dr": 0.10,
        "lut_path": "",
    },
}


HDR_GRADE_RANGES: dict[str, tuple[float, float]] = {
    "exposure": (-2.0, 2.0),
    "contrast": (-0.5, 0.5),
    "shadows": (-1.0, 1.0),
    "midtones": (-1.0, 1.0),
    "highlights": (-1.0, 1.0),
    "saturation": (-1.0, 1.0),
}
# exposure, contrast, shadows, midtones, highlights, saturation
HDR_GRADE_PRESETS: dict[str, tuple[float, ...]] = {
    "Neutral": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    "Brighter": (0.55, 0.0, 0.15, 0.10, -0.10, 0.0),
    "Dark scenes": (0.15, -0.06, 0.55, 0.15, 0.0, 0.04),
    "Bright room": (0.80, -0.10, 0.45, 0.25, -0.20, 0.08),
    "Deep cinema": (-0.05, 0.14, -0.15, 0.0, 0.10, 0.04),
    "Vivid": (0.20, 0.10, 0.0, 0.10, 0.20, 0.22),
}


def hdr_grade_values(video_cfg: "VideoConfig") -> tuple[float, ...]:
    return tuple(float(getattr(video_cfg, f"hdr_grade_{k}")) for k in HDR_GRADE_RANGES)


def hdr_grade_preset_name(video_cfg: "VideoConfig") -> str:
    """Name of the preset the sliders match, or "" when they were set by hand."""
    cur = hdr_grade_values(video_cfg)
    for name, vals in HDR_GRADE_PRESETS.items():
        if all(abs(a - b) < 0.005 for a, b in zip(cur, vals)):
            return name
    return ""


def apply_hdr_grade_preset(video_cfg: "VideoConfig", name: str) -> bool:
    vals = HDR_GRADE_PRESETS.get(name)
    if vals is None:
        return False
    for key, val in zip(HDR_GRADE_RANGES, vals):
        setattr(video_cfg, f"hdr_grade_{key}", val)
    return True


def apply_color_profile_to_config(video_cfg: "VideoConfig", profile_name: str) -> bool:
    """Apply a saved or built-in Video Color Correction & HDR profile onto *video_cfg*."""
    prof = video_cfg.saved_looks.get(profile_name) or BUILTIN_VIDEO_COLOR_PROFILES.get(profile_name)
    if not isinstance(prof, dict):
        return False
    video_cfg.hdr_grade = False  # a profile saved with HDR grading switches it back on below
    _merge_dataclass(video_cfg, prof)
    video_cfg.color_profile_name = profile_name
    return True


def get_appdata_dir() -> Path:
    """Return portable ./data if portable.txt exists, else %APPDATA%\\RVL (migrating legacy LumenPlayer)."""
    if is_portable_mode():
        return get_portable_data_dir()
    appdata = os.environ.get("APPDATA")
    if appdata:
        rvl_dir = Path(appdata) / "RVL"
        legacy_dir = Path(appdata) / "LumenPlayer"
        if legacy_dir.is_dir() and not rvl_dir.exists():
            try:
                shutil.copytree(legacy_dir, rvl_dir, dirs_exist_ok=True)
            except Exception:
                pass
        return rvl_dir
    return Path.home() / ".rvl_player"


def resolve_data_dir(config_base_dir: Path | None = None, configured_data_dir: str = "") -> Path:
    """Resolve effective storage directory for DB, thumbnails, sprites, and AI models."""
    if is_portable_mode():
        return get_portable_data_dir()
    if configured_data_dir and configured_data_dir.strip():
        return Path(configured_data_dir.strip())
    return config_base_dir or get_appdata_dir()


@dataclass
class InterfaceConfig:
    theme: str = "dark"  # dark-only
    win11_backdrop: str = "acrylic"  # mica | acrylic | frost
    last_open_dir: str = ""  # folder of the last file/folder opened via the Open dialogs
    remember_window: bool = True
    window_x: int = -1
    window_y: int = -1
    window_width: int = 1180
    window_height: int = 720
    window_maximized: bool = False
    playlist_visible: bool = False
    playlist_width: int = 310
    library_visible: bool = False
    resume_playback: str = "always"  # always | ask | never
    auto_hide_cursor_ms: int = 1400
    osd_enabled: bool = True
    osd_duration_ms: int = 1500
    single_instance: bool = True
    single_instance_mode: str = "reuse"  # reuse | new_window
    auto_pause_other_windows: bool = False
    auto_mute_other_windows: bool = False
    inhibit_sleep: bool = True
    touch_mode: bool = False
    private_mode: bool = False
    toast_notifications: bool = True
    fullscreen_monitor: str = "current"  # current or monitor name/index
    data_dir: str = ""
    pip_geometry: list[int] = field(default_factory=list)
    pip_opacity: float = 1.0
    music_ui_mode: str = "auto"  # auto | always | video
    music_cover_style: str = "art"  # art | vinyl
    music_right_tab: str = "lyrics"  # lyrics | queue | eq
    music_sidebar_collapsed: bool = True
    lyrics_sync_offset_sec: float = 0.0
    app_style: str = "windows"  # windows | ios
    appearance_preset: str = "auto"  # auto | aurora | lagoon | sunset_vice
    reduce_transparency: bool = False
    force_transparency: bool = False  # keep glass while Windows 'Transparency effects' is off
    reduce_motion: bool = False
    accent_color: str = ""  # "" = RVL's own blue | "windows" = follow Windows | "#RRGGBB"
    glass_solidity: int = 30  # 0 = clearest glass .. 100 = almost solid; 30 is the designed look
    ask_default_player: bool = False
    start_fullscreen: bool = True
    start_maximized: bool = False
    start_view: str = "home"  # home | library | last (the last video or song)
    start_speed: float = 1.0
    start_setup: str = ""  # name of the saved setup RVL opens with; "" = everything the way it was left
    setups: dict[str, dict[str, Any]] = field(default_factory=dict)
    skip_seconds: int = 10  # left / right arrow and the skip buttons
    volume_step: int = 5  # up / down arrow and the mouse wheel
    auto_check_updates: bool = False
    recent_files: list[str] = field(default_factory=list)


@dataclass
class VideoConfig:
    profile: str = "high_quality"  # low_power | balanced | high_quality | ultra | bit_perfect
    gpu_api: str = "d3d11"  # d3d11 | vulkan
    gpu_adapter: str = ""  # "" = Auto
    hwdec: str = "auto-safe"  # auto-safe | d3d11va | nvdec | auto-copy | no
    hdr_mode: str = "auto"  # auto | passthrough | tonemap | sdr_to_hdr
    tone_mapping: str = "bt.2390"
    tone_mapping_param: float = 0.0
    hdr_compute_peak: str = "auto"  # auto | yes | no
    gamut_mapping_mode: str = "auto"
    target_peak: str = "auto"
    hdr_reference_white: str = "auto"
    hdr_contrast_recovery: float = 0.0
    hdr_shadow_lift: float = 0.0
    hdr_bright_boost: float = 0.0
    hdr_tone_trc: str = "auto"
    hdr_grade: bool = False  # grade HDR video in real light on the GPU; every control below is 0 when neutral
    hdr_grade_exposure: float = 0.0  # stops, -2 .. 2
    hdr_grade_contrast: float = 0.0  # -0.5 .. 0.5
    hdr_grade_shadows: float = 0.0  # -1 .. 1
    hdr_grade_midtones: float = 0.0
    hdr_grade_highlights: float = 0.0
    hdr_grade_saturation: float = 0.0
    driver_upscale: bool = False  # NVIDIA RTX / Intel Video Super Resolution, picked from the active GPU
    rtx_video_hdr: bool = False  # NVIDIA RTX Video HDR for the "SDR to HDR" mode
    color_range_mode: str = "auto"  # auto | limited | full
    dither_algo: str = "error-diffusion"  # error-diffusion | fruit | ordered | no
    exposure_boost: float = 0.0  # -0.5 .. 0.8
    filmic_contrast: float = 0.0  # 0.0 .. 1.0
    vibrance: float = 0.0  # -0.5 .. 1.0
    adaptive_dr: float = 0.0  # 0.0 .. 1.0
    hw_screen_brightness: int = -1  # -1 = OS default, 5..100 = playback hardware backlight %
    icc_profile_auto: bool = False
    icc_profile_path: str = ""
    scale: str = "ewa_lanczossharp"
    cscale: str = "ewa_lanczos"
    dscale: str = "mitchell"
    upscale_preset: str = "high"
    keep_smooth: bool = True  # use a lighter upscaler when this PC cannot draw the frames in time
    custom_shaders: list[str] = field(default_factory=list)
    custom_shader_folder: str = ""
    deband: bool = False
    deband_iterations: int = 2
    deband_threshold: float = 35.0
    deband_range: float = 16.0
    deband_grain: float = 12.0
    sharpen: float = 0.0
    deinterlace: str = "auto"  # auto | no | yes
    interpolation: bool = False
    noise_reduction: str = "off"  # off | low | medium | high
    noise_reduction_mode: str = "gpu_shader"  # gpu_shader | hqdn3d_cpu
    color_temp: float = 0.0  # -1.0 .. 1.0
    color_tint: float = 0.0  # -1.0 .. 1.0
    gain_r: float = 1.0  # 0.2 .. 2.0
    gain_g: float = 1.0
    gain_b: float = 1.0
    shadows: float = 0.0  # -1.0 .. 1.0
    highlights: float = 0.0  # -1.0 .. 1.0
    lut_path: str = ""
    target_lut_path: str = ""
    display_tuning_mode: str = "accurate"  # off | accurate | cinema
    display_panel_override: str = "auto"  # auto | ips_budget | ips_standard | ips_p3 | va | miniled | oled
    display_peak_nits_override: int = 0  # 0 = auto, 80..4000
    display_contrast_override: int = 0  # 0 = auto, -1 = inf, 100..1000000
    viewing_room: str = "normal"  # dark | normal | bright
    per_monitor_display_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    cinema_motion_mode: str = "off"  # off | smooth_24p
    film_grain_safe_deband: bool = False
    saved_looks: dict[str, dict[str, Any]] = field(default_factory=dict)
    color_profile_name: str = "Original / Reference"
    default_color_profile: str = ""
    brightness: float = 0.0
    contrast: float = 0.0
    saturation: float = 0.0
    gamma: float = 0.0
    hue: float = 0.0
    aspect_override: str = "auto"
    crop: str = ""
    panscan: float = 0.0  # 0.0 = fit, 1.0 = fill window / zoom out baked-in black bars
    enabled_crops: list[str] = field(default_factory=lambda: list(DEFAULT_ENABLED_CROPS))
    rotate: int = 0
    hflip: bool = False
    vflip: bool = False
    unscaled: bool = False
    auto_refresh_rate: bool = False
    max_speed: float = 4.0  # 4.0 or 16.0
    per_file_settings_enabled: bool = True
    hdr_popup_shown_count: int = 0
    snapshot_dir: str = ""
    snapshot_format: str = "png"


@dataclass
class AudioConfig:
    device: str = "auto"
    bit_perfect: bool = False
    wasapi_exclusive: bool = False
    hdmi_passthrough: bool = False
    spdif_codecs: str = "ac3,eac3,dts,dts-hd,truehd"
    stereo_mode: str = "auto"  # auto | stereo | mono | left | right | reverse
    audio_channels: str = "auto-safe"  # auto-safe | stereo | 5.1 | 7.1
    downmix_to_stereo: bool = False
    audio_output_mode: str = "hrtf_51"  # hrtf_51 | normalized_stereo | passthrough
    hrtf_sofa_path: str = ""  # "" = bundled MIT KEMAR; custom .sofa BRIR/HRTF
    hrtf_gain_db: float = 13.5
    cinema_room_ext: float = 0.0  # 0.0..1.0 subtle symmetric early reflections on anechoic HRTF
    cinema_dynamic_mode: str = "theatrical"  # theatrical | laptop_cinema | night_whisper
    dialogue_boost_db: float = 0.0  # 0.0..6.0 dB
    virtual_bass_mode: str = "off"  # off | headphones | laptop_speakers
    lfe_mix: float = 0.45
    subsonic_hpf_hz: float = 28.0
    drc_dialogue_clarity: bool = False
    limiter_ceiling_db: float = -0.8
    resample_quality: str = "soxr"  # soxr | auto
    auto_switch_output_profile: bool = True
    force_headphones_override: bool = False
    active_output_profile: str = "headphones"  # headphones | speakers
    output_profiles: dict[str, dict[str, Any]] = field(default_factory=default_output_profiles)
    volume: float = 100.0
    start_volume: int = -1  # -1 = same as last time, 0..200 = always open at this volume
    muted: bool = False
    link_windows_volume: bool = False
    gapless: str = "weak"  # weak | yes | no
    replaygain: str = "track"  # no | track | album
    replaygain_preamp: float = 0.0
    bass_db: float = 0.0
    treble_db: float = 0.0
    balance: float = 0.0  # -1.0 (left) .. 1.0 (right)
    preamp_db: float = 0.0  # -20.0 .. 20.0 dB
    eq_enabled: bool = False
    eq_2pass: bool = False
    eq_freq_mode: str = "iso"  # iso | vlc
    eq_engine: str = "auto"  # auto | fir | iir
    eq_bands_count: int = 20  # 10 or 20
    eq_bands: list[float] = field(default_factory=lambda: [0.0] * 20)
    eq_preset_name: str = "Flat"
    custom_eq_presets: dict[str, list[float]] = field(
        default_factory=lambda: {"RVK": rvk_audio_profile_dict()["eq_bands"]}
    )
    compressor_enabled: bool = False
    comp_rms_peak: float = 0.70
    comp_attack_ms: float = 22.0
    comp_release_ms: float = 180.0
    comp_threshold_db: float = -16.0
    comp_ratio: float = 2.2
    comp_knee_db: float = 6.0
    comp_makeup_db: float = 1.5
    stereo_widener_enabled: bool = False
    widener_mode: str = "ms"  # ms | bs2b
    widener_delay_ms: float = 0.0
    widener_feedback: float = 0.12
    widener_crossfeed: float = 0.25
    widener_dry_mix: float = 1.00
    auto_headroom_guard: bool = False
    content_auto_mode: bool = True
    user_tuned: bool = False  # True once the user hand-edits EQ/preamp/comp/widener: keep it across files & restarts
    music_audio_profile: str = "Clean Bass / Controlled V-Shape"
    movie_audio_profile: str = "RVK"
    regular_audio_profile: str = "Vocal & Acoustic Clarity"
    fletcher_munson_contour: bool = False
    crossfade_sec: float = 0.0
    lufs_target: float = -16.0
    custom_audio_profiles: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {
            "RVK": rvk_audio_profile_dict(),
            "Music Hi-Fi": music_hifi_profile_dict(),
            "Regular Video": regular_video_profile_dict(),
        }
    )
    default_audio_profile: str = "RVK"
    start_profile_always: bool = False  # open with default_audio_profile even after the sound was hand-tuned
    normalizer_enabled: bool = False
    # Audiophile Mode (optional, off by default): neutral chain, exclusive output, parametric EQ, DSD direct
    audiophile_mode: bool = False
    audiophile_scope: str = "music"  # music | all
    audiophile_exclusive: bool = True
    audiophile_dsd: str = "pcm"  # pcm | dop
    audiophile_replaygain: str = "no"  # no | track | album
    peq_enabled: bool = False
    peq_auto_headroom: bool = True
    peq_preamp_db: float = 0.0
    peq_name: str = ""
    peq_bands: list[dict[str, Any]] = field(default_factory=list)
    audio_delay: float = 0.0
    visualization: str = "none"  # none | spectrum | waveform | vectorscope | cqt
    preferred_audio_langs: list[str] = field(default_factory=lambda: ["eng", "en"])


@dataclass
class SubtitleConfig:
    auto_load: str = "fuzzy"  # no | exact | fuzzy | all
    visibility: bool = True
    font: str = "Segoe UI"
    font_size: float = 42.0
    sub_scale: float = 1.0  # scales image subtitles (PGS/VobSub) as well as text subs
    color: str = "#FFFFF59D"  # Light Yellow (#AARRGGBB)
    border_color: str = "#FF000000"
    border_size: float = 2.0
    back_color: str = "#00000000"
    shadow_offset: float = 0.0
    shadow_color: str = "#AF000000"
    pos_y: float = 100.0
    margin_x: int = 19
    margin_y: int = 34
    delay: float = 0.0
    dual_enabled: bool = False
    secondary_sid: str = "no"
    secondary_pos_y: float = 0.0
    secondary_scale: float = 0.85
    secondary_delay: float = 0.0
    hdr_peak_nits: int = 203  # 100..400 nits -> sub-hdr-peak & image-subs-hdr-peak
    place_in_black_bars: bool = False
    preferred_sub_langs: list[str] = field(default_factory=lambda: ["eng", "en"])
    auto_detect_encoding: bool = True


@dataclass
class PlaylistConfig:
    repeat_mode: str = "off"  # off | one | all
    shuffle: bool = False
    auto_advance: bool = True
    network_folders: bool = False  # open files on a NAS or another PC
    recursive_folder: bool = True


@dataclass
class AIConfig:
    enabled: bool = True
    whisper_model: str = "base"  # tiny | base | base.en | small | small.en | medium | large-v3-turbo | large-v3
    device: str = "cpu"  # cpu | cuda
    model_dir: str = ""
    nllb_model: str = "nllb-200-distilled-600M"
    cpu_threads: int = 0  # 0 = Auto (half logical cores, capped at 12)
    beam_size: int = 5  # 1..10
    auto_load_generated_subs: bool = True
    auto_tidy_generated_subs: bool = True
    auto_sync_imported_subs: bool = True
    preferred_online_lang: str = "eng"
    opensubtitles_api_key: str = ""


@dataclass
class AdvancedConfig:
    raw_mpv_options: str = ""


@dataclass
class AppConfig:
    schema_version: int = CURRENT_SCHEMA_VERSION
    ui_revision: int = 5
    interface: InterfaceConfig = field(default_factory=InterfaceConfig)
    video: VideoConfig = field(default_factory=VideoConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    subtitles: SubtitleConfig = field(default_factory=SubtitleConfig)
    playlist: PlaylistConfig = field(default_factory=PlaylistConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    advanced: AdvancedConfig = field(default_factory=AdvancedConfig)
    hotkeys: dict[str, str] = field(default_factory=default_hotkey_bindings)
    mouse_bindings: dict[str, str] = field(default_factory=default_mouse_bindings)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        migrated = migrate_config_dict(data)
        cfg = cls()
        cfg.ui_revision = int(migrated.get("ui_revision") or 5)
        _merge_dataclass(cfg.interface, migrated.get("interface"))
        _merge_dataclass(cfg.video, migrated.get("video"))
        _merge_dataclass(cfg.audio, migrated.get("audio"))
        _merge_dataclass(cfg.subtitles, migrated.get("subtitles"))
        _merge_dataclass(cfg.playlist, migrated.get("playlist"))
        _merge_dataclass(cfg.ai, migrated.get("ai"))
        _merge_dataclass(cfg.advanced, migrated.get("advanced"))

        raw_hotkeys = migrated.get("hotkeys")
        if isinstance(raw_hotkeys, dict):
            merged = default_hotkey_bindings()
            for k, v in raw_hotkeys.items():
                if k in merged and isinstance(v, str):
                    merged[k] = v
            cfg.hotkeys = merged

        raw_mouse = migrated.get("mouse_bindings")
        if isinstance(raw_mouse, dict):
            merged_m = default_mouse_bindings()
            for k, v in raw_mouse.items():
                if k in merged_m and isinstance(v, str):
                    merged_m[k] = v
            cfg.mouse_bindings = merged_m

        # Keep single_instance and single_instance_mode consistent
        cfg.interface.single_instance = cfg.interface.single_instance_mode == "reuse"
        cfg.interface.pip_opacity = max(0.25, min(1.0, float(cfg.interface.pip_opacity)))

        # Clamp sane ranges
        cfg.audio.volume = max(0.0, min(200.0, float(cfg.audio.volume)))
        cfg.audio.balance = max(-1.0, min(1.0, float(cfg.audio.balance)))
        cfg.audio.preamp_db = max(-20.0, min(20.0, float(cfg.audio.preamp_db)))
        cfg.audio.eq_bands_count = 20 if int(cfg.audio.eq_bands_count) == 20 else 10
        cfg.audio.eq_freq_mode = "vlc" if cfg.audio.eq_freq_mode == "vlc" else "iso"
        if cfg.audio.eq_engine not in ("auto", "fir", "iir"):
            cfg.audio.eq_engine = "auto"
        if cfg.audio.widener_mode not in ("ms", "bs2b"):
            cfg.audio.widener_mode = "ms"
        from rvl.engine.audiophile import normalize_peq_bands

        cfg.audio.peq_bands = normalize_peq_bands(cfg.audio.peq_bands)
        cfg.audio.peq_preamp_db = max(-20.0, min(6.0, float(cfg.audio.peq_preamp_db)))
        if cfg.audio.audiophile_scope not in ("music", "all"):
            cfg.audio.audiophile_scope = "music"
        if cfg.audio.audiophile_dsd not in ("pcm", "dop"):
            cfg.audio.audiophile_dsd = "pcm"
        if cfg.audio.audiophile_replaygain not in ("no", "track", "album"):
            cfg.audio.audiophile_replaygain = "no"
        cfg.audio.crossfade_sec = max(0.0, min(8.0, float(cfg.audio.crossfade_sec)))
        cfg.audio.lufs_target = max(-24.0, min(-10.0, float(cfg.audio.lufs_target)))
        if cfg.interface.music_ui_mode not in ("auto", "always", "video"):
            cfg.interface.music_ui_mode = "auto"
        if cfg.interface.music_cover_style not in ("art", "vinyl"):
            cfg.interface.music_cover_style = "art"
        if cfg.interface.music_right_tab not in ("lyrics", "queue", "eq"):
            cfg.interface.music_right_tab = "lyrics"
        cfg.interface.lyrics_sync_offset_sec = max(-10.0, min(10.0, float(cfg.interface.lyrics_sync_offset_sec)))
        cfg.ai.cpu_threads = max(0, min(64, int(cfg.ai.cpu_threads or 0)))
        cfg.ai.beam_size = max(1, min(10, int(cfg.ai.beam_size or 5)))
        if getattr(cfg.interface, "app_style", "windows") not in ("windows", "ios"):
            cfg.interface.app_style = "windows"
        cfg.interface.theme = "dark"
        if cfg.interface.win11_backdrop not in ("mica", "acrylic", "frost"):
            # "none" was the old Solid choice, which Frosted Glass replaced (Reduce Transparency is the solid look)
            cfg.interface.win11_backdrop = "frost" if cfg.interface.win11_backdrop == "none" else "acrylic"
        if cfg.interface.appearance_preset not in ("auto", "aurora", "lagoon", "sunset_vice"):
            cfg.interface.appearance_preset = "auto"
        cfg.interface.reduce_transparency = bool(cfg.interface.reduce_transparency)
        cfg.interface.reduce_motion = bool(cfg.interface.reduce_motion)
        cfg.interface.ask_default_player = bool(getattr(cfg.interface, "ask_default_player", False))
        cfg.interface.start_fullscreen = bool(getattr(cfg.interface, "start_fullscreen", True))
        cfg.interface.auto_check_updates = bool(getattr(cfg.interface, "auto_check_updates", False))
        ic = cfg.interface
        if ic.accent_color != "windows" and not re.fullmatch(r"#[0-9A-Fa-f]{6}", ic.accent_color):
            ic.accent_color = ""
        ic.glass_solidity = max(0, min(100, int(ic.glass_solidity)))
        if ic.start_view not in ("home", "library", "last"):
            ic.start_view = "home"
        ic.start_speed = max(0.25, min(4.0, float(ic.start_speed or 1.0)))
        ic.skip_seconds = max(1, min(120, int(ic.skip_seconds)))
        ic.volume_step = max(1, min(20, int(ic.volume_step)))
        ic.setups = {str(k): v for k, v in ic.setups.items() if str(k).strip() and isinstance(v, dict)}
        if ic.start_setup not in ic.setups:
            ic.start_setup = ""
        cfg.audio.start_volume = max(-1, min(200, int(cfg.audio.start_volume)))
        cfg.audio.comp_rms_peak = max(0.0, min(1.0, float(cfg.audio.comp_rms_peak)))
        cfg.audio.comp_attack_ms = max(0.1, min(2000.0, float(cfg.audio.comp_attack_ms)))
        cfg.audio.comp_release_ms = max(1.0, min(9000.0, float(cfg.audio.comp_release_ms)))
        cfg.audio.comp_threshold_db = max(-60.0, min(0.0, float(cfg.audio.comp_threshold_db)))
        cfg.audio.comp_ratio = max(1.0, min(20.0, float(cfg.audio.comp_ratio)))
        cfg.audio.comp_knee_db = max(0.0, min(18.0, float(cfg.audio.comp_knee_db)))
        cfg.audio.comp_makeup_db = max(0.0, min(24.0, float(cfg.audio.comp_makeup_db)))
        cfg.audio.widener_delay_ms = max(0.0, min(20.0, float(cfg.audio.widener_delay_ms)))
        cfg.audio.widener_feedback = max(0.0, min(1.0, float(cfg.audio.widener_feedback)))
        cfg.audio.widener_crossfeed = max(0.0, min(1.0, float(cfg.audio.widener_crossfeed)))
        cfg.audio.widener_dry_mix = max(0.0, min(1.0, float(cfg.audio.widener_dry_mix)))
        if cfg.video.hdr_mode not in ("auto", "passthrough", "tonemap", "sdr_to_hdr"):
            cfg.video.hdr_mode = "auto"
        for key, (lo, hi) in HDR_GRADE_RANGES.items():
            setattr(cfg.video, f"hdr_grade_{key}", max(lo, min(hi, float(getattr(cfg.video, f"hdr_grade_{key}")))))
        cfg.video.hdr_contrast_recovery = max(0.0, min(1.0, float(cfg.video.hdr_contrast_recovery)))
        cfg.video.hdr_shadow_lift = max(0.0, min(2.0, float(cfg.video.hdr_shadow_lift)))
        cfg.video.hdr_bright_boost = max(0.0, min(2.0, float(cfg.video.hdr_bright_boost)))
        if cfg.video.hdr_tone_trc not in ("auto", "gamma2.2", "gamma2.4", "srgb", "bt.1886"):
            cfg.video.hdr_tone_trc = "gamma2.2"
        if cfg.video.color_range_mode not in ("auto", "limited", "full"):
            cfg.video.color_range_mode = "auto"
        if cfg.video.dither_algo not in ("error-diffusion", "fruit", "ordered", "no"):
            cfg.video.dither_algo = "error-diffusion"
        if cfg.video.display_tuning_mode not in ("off", "accurate", "cinema"):
            cfg.video.display_tuning_mode = "accurate"
        if cfg.video.display_panel_override not in (
            "auto", "ips_budget", "ips_standard", "ips_p3", "va", "miniled", "oled"
        ):
            cfg.video.display_panel_override = "auto"
        p_ov = int(cfg.video.display_peak_nits_override or 0)
        cfg.video.display_peak_nits_override = 0 if p_ov <= 0 else max(80, min(4000, p_ov))
        c_ov = int(cfg.video.display_contrast_override or 0)
        cfg.video.display_contrast_override = -1 if c_ov < 0 else (0 if c_ov == 0 else max(100, min(1000000, c_ov)))
        if cfg.video.viewing_room not in ("dark", "normal", "bright"):
            cfg.video.viewing_room = "normal"
        if cfg.video.cinema_motion_mode not in ("off", "smooth_24p"):
            cfg.video.cinema_motion_mode = "off"
        cfg.video.film_grain_safe_deband = bool(cfg.video.film_grain_safe_deband)
        cfg.subtitles.hdr_peak_nits = max(100, min(400, int(cfg.subtitles.hdr_peak_nits or 203)))
        cfg.subtitles.sub_scale = max(0.3, min(3.0, float(getattr(cfg.subtitles, "sub_scale", 1.0) or 1.0)))
        cfg.subtitles.place_in_black_bars = bool(cfg.subtitles.place_in_black_bars)
        cfg.audio.cinema_room_ext = max(0.0, min(1.0, float(cfg.audio.cinema_room_ext or 0.0)))
        if cfg.audio.cinema_dynamic_mode not in ("theatrical", "laptop_cinema", "night_whisper"):
            cfg.audio.cinema_dynamic_mode = "theatrical"
        cfg.audio.dialogue_boost_db = max(0.0, min(6.0, float(cfg.audio.dialogue_boost_db or 0.0)))
        if cfg.audio.virtual_bass_mode not in ("off", "headphones", "laptop_speakers"):
            cfg.audio.virtual_bass_mode = "off"
        if isinstance(cfg.video.enabled_crops, list):
            seen_crops: set[str] = set()
            valid_crops: list[str] = []
            for raw_c in cfg.video.enabled_crops:
                norm_c = normalize_crop_ratio(str(raw_c))
                if norm_c and norm_c not in seen_crops:
                    seen_crops.add(norm_c)
                    valid_crops.append(norm_c)
            cfg.video.enabled_crops = valid_crops
        else:
            cfg.video.enabled_crops = list(DEFAULT_ENABLED_CROPS)
        cfg.video.panscan = max(0.0, min(1.0, float(getattr(cfg.video, "panscan", 0.0) or 0.0)))
        cfg.video.exposure_boost = max(-0.5, min(0.8, float(cfg.video.exposure_boost)))
        cfg.video.filmic_contrast = max(0.0, min(1.0, float(cfg.video.filmic_contrast)))
        cfg.video.vibrance = max(-0.5, min(1.0, float(cfg.video.vibrance)))
        cfg.video.adaptive_dr = max(0.0, min(1.0, float(cfg.video.adaptive_dr)))
        hb = int(cfg.video.hw_screen_brightness)
        cfg.video.hw_screen_brightness = -1 if hb < 0 else max(5, min(100, hb))
        if cfg.audio.audio_output_mode not in ("hrtf_51", "normalized_stereo", "passthrough"):
            cfg.audio.audio_output_mode = "hrtf_51"
        cfg.audio.hrtf_gain_db = max(0.0, min(20.0, float(cfg.audio.hrtf_gain_db)))
        cfg.audio.lfe_mix = max(0.0, min(1.0, float(cfg.audio.lfe_mix)))
        hpf = float(cfg.audio.subsonic_hpf_hz)
        cfg.audio.subsonic_hpf_hz = 0.0 if hpf <= 0.0 else max(15.0, min(60.0, hpf))
        cfg.audio.limiter_ceiling_db = max(-6.0, min(-0.1, float(cfg.audio.limiter_ceiling_db)))
        if cfg.audio.resample_quality not in ("soxr", "auto"):
            cfg.audio.resample_quality = "soxr"
        if cfg.audio.active_output_profile not in ("headphones", "speakers"):
            cfg.audio.active_output_profile = "headphones"
        def_op = default_output_profiles()
        for k, v in def_op.items():
            if k not in cfg.audio.output_profiles or not isinstance(cfg.audio.output_profiles.get(k), dict):
                cfg.audio.output_profiles[k] = dict(v)
        if "RVK" not in cfg.audio.custom_audio_profiles:
            cfg.audio.custom_audio_profiles["RVK"] = rvk_audio_profile_dict()
        if "Music Hi-Fi" not in cfg.audio.custom_audio_profiles:
            cfg.audio.custom_audio_profiles["Music Hi-Fi"] = music_hifi_profile_dict()
        if "Regular Video" not in cfg.audio.custom_audio_profiles:
            cfg.audio.custom_audio_profiles["Regular Video"] = regular_video_profile_dict()
        if "RVK" not in cfg.audio.custom_eq_presets:
            cfg.audio.custom_eq_presets["RVK"] = list(rvk_audio_profile_dict()["eq_bands"])
        bands = [float(x) for x in cfg.audio.eq_bands if isinstance(x, (int, float))]
        if len(bands) < 20:
            bands.extend([0.0] * (20 - len(bands)))
        cfg.audio.eq_bands = bands[:20]

        cfg.interface.recent_files = [
            p for p in cfg.interface.recent_files if isinstance(p, str)
        ][:20]
        return cfg


def migrate_config_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate older config.json versions (v1/v2) up to schema v3."""
    out = dict(data)
    ver = int(out.get("schema_version") or 1)
    if ver < 2:
        iface = dict(out.get("interface") or {})
        if "single_instance" in iface and "single_instance_mode" not in iface:
            iface["single_instance_mode"] = "reuse" if iface["single_instance"] else "new_window"
        out["interface"] = iface

        audio = dict(out.get("audio") or {})
        raw_eq = audio.get("eq_bands")
        if isinstance(raw_eq, list) and len(raw_eq) == 10:
            # Expand 10-band v1 EQ into 20-band storage keeping 10-band active count
            expanded: list[float] = []
            for val in raw_eq:
                expanded.extend([float(val), float(val)])
            audio["eq_bands"] = expanded
            audio.setdefault("eq_bands_count", 10)
        out["audio"] = audio
        out["schema_version"] = 2

    if ver < 3:
        # Update default hotkeys ('a' -> cycle audio track, Shift+A -> aspect) & disable left click pause
        hk = dict(out.get("hotkeys") or {})
        if hk.get("cycle_audio") == "B":
            hk["cycle_audio"] = "A"
        if hk.get("cycle_aspect") == "A":
            hk["cycle_aspect"] = "Shift+A"
        if hk:
            out["hotkeys"] = hk

        mb = dict(out.get("mouse_bindings") or {})
        if mb.get("MBTN_LEFT") == "play_pause":
            mb["MBTN_LEFT"] = "none"
        if mb:
            out["mouse_bindings"] = mb

        # Install and activate RVK default Audio Effects bundle
        audio = dict(out.get("audio") or {})
        rvk = rvk_audio_profile_dict()
        profs = dict(audio.get("custom_audio_profiles") or {})
        profs.setdefault("RVK", rvk)
        audio["custom_audio_profiles"] = profs
        eq_presets = dict(audio.get("custom_eq_presets") or {})
        eq_presets.setdefault("RVK", list(rvk["eq_bands"]))
        audio["custom_eq_presets"] = eq_presets
        audio["default_audio_profile"] = audio.get("default_audio_profile") or "RVK"
        if audio.get("eq_preset_name") in (None, "", "Flat", "RVK") and not audio.get("eq_enabled"):
            had_2pass = audio["eq_two_pass"] if "eq_two_pass" in audio else audio.get("eq_2pass")
            audio.update(rvk)
            if had_2pass is not None:
                audio["eq_2pass"] = bool(had_2pass)
        out["audio"] = audio
        out["schema_version"] = CURRENT_SCHEMA_VERSION
    aud_norm = out.get("audio")
    if isinstance(aud_norm, dict) and "eq_two_pass" in aud_norm and "eq_2pass" not in aud_norm:
        aud_norm = dict(aud_norm)
        aud_norm["eq_2pass"] = bool(aud_norm["eq_two_pass"])
        out["audio"] = aud_norm

    # One-time v0.2.2 UI/Subtitle/Headphone upgrade for older configs (runs once when ui_revision < 1)
    if int(out.get("ui_revision") or 0) < 1 and bool(data):
        hk = dict(out.get("hotkeys") or {})
        hk_changed = False
        if hk.get("cycle_subtitle") in ("V", "", None):
            hk["cycle_subtitle"] = "S"
            hk_changed = True
            if hk.get("stop") == "S":
                hk["stop"] = "X"
        if hk_changed:
            out["hotkeys"] = hk

        mb = dict(out.get("mouse_bindings") or {})
        mb_changed = False
        if mb.get("Ctrl+WHEEL_UP") == "seek_fwd_short":
            mb["Ctrl+WHEEL_UP"] = "sub_size_up"
            mb_changed = True
        if mb.get("Ctrl+WHEEL_DOWN") == "seek_back_short":
            mb["Ctrl+WHEEL_DOWN"] = "sub_size_down"
            mb_changed = True
        if mb_changed:
            out["mouse_bindings"] = mb

        sub = dict(out.get("subtitles") or {})
        changed_sub = False
        if str(sub.get("color") or "").strip().upper() in ("", "#FFFFFFFF"):
            sub["color"] = "#FFFFF59D"
            changed_sub = True
        if sub.get("font") == "Segoe Fluent Icons":
            sub["font"] = "Segoe UI"
            changed_sub = True
        if changed_sub:
            out["subtitles"] = sub

        aud_fix = dict(out.get("audio") or {})
        if aud_fix.get("active_output_profile") == "headphones" and aud_fix.get("audio_channels") == "5.1" and aud_fix.get("audio_output_mode") != "passthrough":
            aud_fix["audio_channels"] = "auto-safe"
            out["audio"] = aud_fix
        out["ui_revision"] = 1

    # v0.2.3 upgrade (ui_revision < 2): promote 20-Band ISO EQ & refined RVK surround tuning as default
    if int(out.get("ui_revision") or 0) < 2 and bool(data):
        aud_v2 = dict(out.get("audio") or {})
        rvk = rvk_audio_profile_dict()
        profs = dict(aud_v2.get("custom_audio_profiles") or {})
        profs["RVK"] = rvk
        aud_v2["custom_audio_profiles"] = profs
        eq_presets = dict(aud_v2.get("custom_eq_presets") or {})
        eq_presets["RVK"] = list(rvk["eq_bands"])
        aud_v2["custom_eq_presets"] = eq_presets
        is_custom_unnamed_10 = (
            bool(aud_v2.get("eq_enabled"))
            and aud_v2.get("eq_preset_name") in (None, "")
            and isinstance(aud_v2.get("eq_bands"), list)
            and any(abs(float(x)) > 0.01 for x in aud_v2.get("eq_bands", [])[:10])
        )
        if not is_custom_unnamed_10 and aud_v2.get("eq_preset_name") in (None, "", "Flat", "RVK"):
            aud_v2["eq_bands_count"] = 20
            aud_v2["eq_freq_mode"] = "iso"
            if aud_v2.get("eq_preset_name") == "RVK":
                had_v2_2pass = aud_v2["eq_two_pass"] if "eq_two_pass" in aud_v2 else aud_v2.get("eq_2pass")
                aud_v2.update(rvk)
                if had_v2_2pass is not None:
                    aud_v2["eq_2pass"] = bool(had_v2_2pass)
        out["audio"] = aud_v2
        out["ui_revision"] = 2

    # v0.2.4 upgrade (ui_revision < 3): rebind frame step -> W/E, add Shift+H HDR cycle & Ctrl+Shift+I Stats
    if int(out.get("ui_revision") or 0) < 3 and bool(data):
        hk = dict(out.get("hotkeys") or {})
        used_other = {
            normalize_key_combo(v)
            for k, v in hk.items()
            if k not in ("frame_step", "frame_step_back") and isinstance(v, str) and v.strip()
        }
        if hk.get("frame_step") in ("E", "", None) and hk.get("frame_step_back") in ("Shift+E", "", None):
            if "W" not in used_other:
                hk["frame_step"] = "W"
                hk["frame_step_back"] = "E"
        all_used = {
            normalize_key_combo(v)
            for v in hk.values()
            if isinstance(v, str) and v.strip()
        }
        if "cycle_hdr_mode" not in hk and "Shift+H" not in all_used:
            hk["cycle_hdr_mode"] = "Shift+H"
        if "toggle_stats" not in hk and "Ctrl+Shift+I" not in all_used:
            hk["toggle_stats"] = "Ctrl+Shift+I"
        if hk:
            out["hotkeys"] = hk
        out["ui_revision"] = 3

    # v0.3.0 upgrade (ui_revision < 4): repair conflicting toggle_stats='I', upgrade clipping RVK, install Music/Regular defaults
    if int(out.get("ui_revision") or 0) < 4 and bool(data):
        hk4 = dict(out.get("hotkeys") or {})
        if hk4:
            stats_key = normalize_key_combo(str(hk4.get("toggle_stats", "")))
            mark_key = normalize_key_combo(str(hk4.get("mark_in", "")))
            used_sans_stats = {
                normalize_key_combo(v)
                for k, v in hk4.items()
                if k != "toggle_stats" and isinstance(v, str) and v.strip()
            }
            if not stats_key or stats_key == mark_key or stats_key == "I":
                if "Ctrl+Shift+I" not in used_sans_stats:
                    hk4["toggle_stats"] = "Ctrl+Shift+I"
            all_used4 = {normalize_key_combo(v) for v in hk4.values() if isinstance(v, str) and v.strip()}
            if "toggle_music_mini" not in hk4 and "Ctrl+Shift+M" not in all_used4:
                hk4["toggle_music_mini"] = "Ctrl+Shift+M"
            if "command_palette" not in hk4 and "Ctrl+K" not in all_used4:
                hk4["command_palette"] = "Ctrl+K"
            out["hotkeys"] = hk4
        else:
            out["hotkeys"] = {"toggle_music_mini": "Ctrl+Shift+M", "command_palette": "Ctrl+K"}

        aud4 = dict(out.get("audio") or {})
        rvk_safe = rvk_audio_profile_dict()
        profs4 = dict(aud4.get("custom_audio_profiles") or {})
        profs4["RVK"] = rvk_safe
        profs4.setdefault("Music Hi-Fi", music_hifi_profile_dict())
        profs4.setdefault("Regular Video", regular_video_profile_dict())
        aud4["custom_audio_profiles"] = profs4
        eqp4 = dict(aud4.get("custom_eq_presets") or {})
        eqp4["RVK"] = list(rvk_safe["eq_bands"])
        aud4["custom_eq_presets"] = eqp4
        # If user was on legacy clipping RVK defaults (+8 dB preamp + 2-pass), upgrade to headroom-safe RVK cleanly
        if aud4.get("eq_preset_name") == "RVK" and float(aud4.get("preamp_db", 0.0) or 0.0) >= 4.0:
            aud4.update(rvk_safe)
        if aud4.get("replaygain") in (None, "", "no"):
            aud4["replaygain"] = "track"
        aud4.setdefault("auto_headroom_guard", True)
        aud4.setdefault("content_auto_mode", True)
        aud4.setdefault("eq_engine", "auto")
        aud4.setdefault("widener_mode", "ms")
        aud4.setdefault("music_audio_profile", "Clean Bass / Controlled V-Shape")
        aud4.setdefault("movie_audio_profile", "RVK")
        aud4.setdefault("regular_audio_profile", "Vocal & Acoustic Clarity")
        out["audio"] = aud4
        out["ui_revision"] = 4

    # v0.10.1 (ui_revision < 5): the old "startup defaults" copy was put back at every start, so a newly chosen
    # app style or backdrop never lasted. Looks are now simply remembered; the other saved parts become a setup.
    if int(out.get("ui_revision") or 0) < 5 and bool(data):
        iface5 = dict(out.get("interface") or {})
        old = iface5.pop("startup_defaults", None)
        auto = bool(iface5.pop("apply_startup_defaults", True))
        if isinstance(old, dict):
            parts = {
                new: {k: v for k, v in old[key].items() if k not in _SETUP_SKIP.get(new, ())}
                for key, new in (
                    ("video", "picture"),
                    ("video_geometry", "shape"),
                    ("audio", "sound"),
                    ("subtitles", "subtitles"),
                    ("playback", "playback"),
                )
                if isinstance(old.get(key), dict)
            }
            if isinstance(old.get("audio_eq"), dict):
                parts["sound"] = {**parts.get("sound", {}), **old["audio_eq"]}
            if parts:
                iface5["setups"] = {**(iface5.get("setups") or {}), OLD_DEFAULTS_SETUP: parts}
                if auto:
                    iface5["start_setup"] = OLD_DEFAULTS_SETUP
        out["interface"] = iface5
        out["ui_revision"] = 5
    return out


def _merge_dataclass(target: Any, raw: Any) -> None:
    if not isinstance(raw, dict):
        return
    for key, val in raw.items():
        if hasattr(target, key):
            current = getattr(target, key)
            if isinstance(current, bool):
                setattr(target, key, bool(val))
            elif isinstance(current, int) and not isinstance(current, bool):
                try:
                    setattr(target, key, int(val))
                except (TypeError, ValueError):
                    pass
            elif isinstance(current, float):
                try:
                    setattr(target, key, float(val))
                except (TypeError, ValueError):
                    pass
            elif isinstance(current, list) and isinstance(val, list):
                setattr(target, key, list(val))
            elif isinstance(current, dict) and isinstance(val, dict):
                setattr(target, key, dict(val))
            elif isinstance(current, str) and isinstance(val, str):
                setattr(target, key, val)


class ConfigStore:
    """Handles loading and saving AppConfig and resume positions in %APPDATA% or ./data."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or get_appdata_dir()
        self.config_path = self.base_dir / "config.json"
        self.resume_path = self.base_dir / "resume.json"

    def data_dir_for(self, config: AppConfig) -> Path:
        return resolve_data_dir(self.base_dir, config.interface.data_dir)

    def load(self) -> AppConfig:
        if not self.config_path.is_file():
            cfg = AppConfig()
            if cfg.audio.default_audio_profile:
                apply_audio_profile_to_config(cfg.audio, cfg.audio.default_audio_profile)
            if cfg.video.default_color_profile and cfg.video.profile != "bit_perfect":
                apply_color_profile_to_config(cfg.video, cfg.video.default_color_profile)
            return cfg
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                needs_migration_persist = int(data.get("ui_revision") or 0) < 5
                cfg = AppConfig.from_dict(data)
                cfg.video.crop = ""
                cfg.video.panscan = 0.0
                keep_sound = cfg.audio.user_tuned and not cfg.audio.start_profile_always
                if cfg.audio.default_audio_profile and not keep_sound and not (cfg.audio.bit_perfect or cfg.video.profile == "bit_perfect"):
                    apply_audio_profile_to_config(cfg.audio, cfg.audio.default_audio_profile)
                if cfg.video.default_color_profile and cfg.video.profile != "bit_perfect":
                    apply_color_profile_to_config(cfg.video, cfg.video.default_color_profile)
                if cfg.interface.start_setup:
                    apply_setup(cfg, cfg.interface.start_setup, SETUP_START_PARTS)
                if cfg.audio.start_volume >= 0 and not cfg.audio.bit_perfect:
                    cfg.audio.volume = float(cfg.audio.start_volume)
                if needs_migration_persist:
                    cfg.ui_revision = 5
                    try:
                        self.save(cfg)
                    except Exception:
                        pass
                return cfg
        except Exception:
            pass
        cfg = AppConfig()
        if cfg.audio.default_audio_profile:
            apply_audio_profile_to_config(cfg.audio, cfg.audio.default_audio_profile)
        if cfg.video.default_color_profile and cfg.video.profile != "bit_perfect":
            apply_color_profile_to_config(cfg.video, cfg.video.default_color_profile)
        return cfg

    def save(self, config: AppConfig) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(self.config_path)

    def load_resume_map(self) -> dict[str, float]:
        if not self.resume_path.is_file():
            return {}
        try:
            data = json.loads(self.resume_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    str(k): float(v)
                    for k, v in data.items()
                    if isinstance(v, (int, float)) and v >= 0
                }
        except Exception:
            pass
        return {}

    def save_resume_map(self, positions: dict[str, float]) -> None:
        items = list(positions.items())[-1000:]
        payload = json.dumps(dict(items), indent=2)
        # Avoid rewriting an identical file (and the disk flush that comes with it).
        # The mtime check keeps this correct if another window/process rewrote the file.
        last = getattr(self, "_last_resume_write", None)
        if last is not None and last[0] == str(self.resume_path) and last[1] == payload:
            try:
                if self.resume_path.stat().st_mtime_ns == last[2]:
                    return
            except OSError:
                pass
        self.base_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.resume_path.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(self.resume_path)
        try:
            self._last_resume_write = (str(self.resume_path), payload, self.resume_path.stat().st_mtime_ns)
        except OSError:
            self._last_resume_write = None


# --- Saved setups: named copies of the user's settings that can be put back with one click ---

OLD_DEFAULTS_SETUP = "My saved defaults"  # name given to "startup defaults" saved by RVL 0.10.0 and older

SETUP_PARTS: tuple[tuple[str, str], ...] = (
    ("picture", "Picture and color"),
    ("shape", "Crop, zoom and rotation"),
    ("sound", "Sound and equalizer"),
    ("subtitles", "Subtitle style"),
    ("playback", "Speed, repeat and shuffle"),
    ("look", "App style, backdrop and colors"),
)
# A setup never changes the look by itself at startup: style and backdrop always stay the way they were left.
SETUP_START_PARTS = ("picture", "shape", "sound", "subtitles", "playback")

_SHAPE_KEYS = ("crop", "aspect_override", "panscan", "rotate", "hflip", "vflip", "unscaled")
_LOOK_KEYS = (
    "app_style",
    "win11_backdrop",
    "appearance_preset",
    "accent_color",
    "glass_solidity",
    "reduce_transparency",
    "reduce_motion",
)
# Things that belong to this PC or to the user's own collections, which an older copy must not put back.
_SETUP_SKIP: dict[str, tuple[str, ...]] = {
    "picture": _SHAPE_KEYS
    + (
        "saved_looks",
        "default_color_profile",
        "per_monitor_display_overrides",
        "enabled_crops",
        "gpu_api",
        "gpu_adapter",
        "hw_screen_brightness",
        "hdr_popup_shown_count",
        "max_speed",
        "per_file_settings_enabled",
        "snapshot_dir",
        "snapshot_format",
    ),
    "sound": (
        "device",
        "custom_eq_presets",
        "custom_audio_profiles",
        "default_audio_profile",
        "start_profile_always",
        "start_volume",
        "active_output_profile",
        "audio_delay",
        "preferred_audio_langs",
    ),
    "subtitles": ("delay", "secondary_delay", "secondary_sid", "preferred_sub_langs"),
}


def capture_setup(
    config: AppConfig, playback: dict[str, Any] | None = None, parts: tuple[str, ...] | list[str] | None = None
) -> dict[str, Any]:
    """Copy the wanted parts of the current settings. ``playback`` comes from the player (speed, pitch, repeat, shuffle)."""
    want = set(parts) if parts is not None else {p for p, _ in SETUP_PARTS}
    out: dict[str, Any] = {}
    for part, section in (("picture", config.video), ("sound", config.audio), ("subtitles", config.subtitles)):
        if part in want:
            out[part] = {k: v for k, v in asdict(section).items() if k not in _SETUP_SKIP[part]}
    if "shape" in want:
        out["shape"] = {k: getattr(config.video, k) for k in _SHAPE_KEYS}
    if "look" in want:
        out["look"] = {k: getattr(config.interface, k) for k in _LOOK_KEYS}
    if "playback" in want and playback:
        out["playback"] = dict(playback)
    return out


def apply_setup(config: AppConfig, name: str, parts: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """Put a saved setup back onto *config*; returns the parts used (the caller applies "playback" to the player)."""
    setup = config.interface.setups.get(name)
    if not isinstance(setup, dict):
        return []
    targets = {
        "picture": config.video,
        "shape": config.video,
        "sound": config.audio,
        "subtitles": config.subtitles,
        "look": config.interface,
    }
    used: list[str] = []
    for part, _label in SETUP_PARTS:
        data = setup.get(part)
        if not isinstance(data, dict) or (parts is not None and part not in parts):
            continue
        if part in targets:
            allowed = {"shape": _SHAPE_KEYS, "look": _LOOK_KEYS}.get(part)
            skip = _SETUP_SKIP.get(part, ())
            keep = {k: v for k, v in data.items() if (allowed is None or k in allowed) and k not in skip}
            _merge_dataclass(targets[part], copy.deepcopy(keep))
        used.append(part)
    return used


def clean_setup_name(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:40]


RESET_AREAS: tuple[tuple[str, str, str], ...] = (
    ("picture", "Picture", "Color, HDR, upscaling, crop and zoom. Your saved looks stay."),
    ("sound", "Sound", "Volume, equalizer, surround and effects. Your own presets stay."),
    ("subtitles", "Subtitles", "Font, size, color and position."),
    ("look", "Look", "App style, backdrop, colors and glass."),
    ("controls", "Keyboard and mouse", "Every shortcut, mouse button and skip length."),
    ("opening", "Opening and playing", "Everything on the first two pages of this window."),
)
_OPENING_KEYS = (
    "start_fullscreen",
    "start_maximized",
    "remember_window",
    "start_view",
    "start_speed",
    "start_setup",
    "single_instance",
    "single_instance_mode",
    "resume_playback",
    "auto_check_updates",
    "inhibit_sleep",
)


def reset_area(config: AppConfig, area: str) -> None:
    """Return one area to RVL's original settings without touching the user's own collections."""
    fresh = AppConfig()
    if fresh.audio.default_audio_profile:
        apply_audio_profile_to_config(fresh.audio, fresh.audio.default_audio_profile)

    def take(name: str, keys: Any) -> None:
        src, dst = getattr(fresh, name), getattr(config, name)
        for k in keys:
            setattr(dst, k, copy.deepcopy(getattr(src, k)))

    if area == "picture":
        keep = ("saved_looks", "enabled_crops", "gpu_api", "gpu_adapter", "hdr_popup_shown_count", "snapshot_dir",
                "snapshot_format", "max_speed", "per_file_settings_enabled")
        take("video", [k for k in asdict(fresh.video) if k not in keep])
    elif area == "sound":
        keep = ("device", "custom_eq_presets", "custom_audio_profiles", "active_output_profile", "preferred_audio_langs")
        take("audio", [k for k in asdict(fresh.audio) if k not in keep])
    elif area == "subtitles":
        take("subtitles", [k for k in asdict(fresh.subtitles) if k != "preferred_sub_langs"])
    elif area == "look":
        take("interface", _LOOK_KEYS)
    elif area == "controls":
        config.hotkeys, config.mouse_bindings = default_hotkey_bindings(), default_mouse_bindings()
        take("interface", ("skip_seconds", "volume_step", "auto_hide_cursor_ms", "touch_mode"))
    elif area == "opening":
        take("interface", _OPENING_KEYS)
        take("audio", ("start_volume", "preferred_audio_langs"))
        take("subtitles", ("preferred_sub_langs",))
        take("playlist", ("repeat_mode", "shuffle", "auto_advance"))
        take("video", ("per_file_settings_enabled",))
