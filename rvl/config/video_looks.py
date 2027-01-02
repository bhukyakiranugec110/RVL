"""The built-in video looks, and which one suits a movie, a series, anime or a short video.

Tuned on a colour chart drawn by the real video engine (see tests/test_video_looks.py):
- colour comes from vibrance, which leaves skin and strong colours alone, never from plain saturation;
- contrast comes from a film-like curve that keeps black black and white white, never from plain contrast, which clips;
- the HDR brightness target is left to the panel's own tuning, so a look cannot dim or wash out a screen.
"""

from __future__ import annotations

from typing import Any

NEUTRAL_LOOK: dict[str, Any] = {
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
}


def _look(shadow: float, shine: float, recovery: float, film: float, color: float, depth: float, sharp: float, **more: Any) -> dict[str, Any]:
    return {
        **NEUTRAL_LOOK,
        "deband": True,
        "hdr_shadow_lift": shadow,
        "hdr_bright_boost": shine,
        "hdr_contrast_recovery": recovery,
        "filmic_contrast": film,
        "vibrance": color,
        "adaptive_dr": depth,
        "sharpen": sharp,
        **more,
    }


NO_EFFECTS = "None"
REFERENCE = "Original / Reference"

BUILTIN_VIDEO_COLOR_PROFILES: dict[str, dict[str, Any]] = {
    NO_EFFECTS: dict(NEUTRAL_LOOK),  # picking it also switches the other video effects off (see settings.py)
    #                      shadows shine recov. film  color depth sharp
    "Movie": _look(0.18, 0.35, 0.22, 0.20, 0.24, 0.14, 0.12, color_temp=0.06),
    "TV Series": _look(0.20, 0.22, 0.18, 0.14, 0.16, 0.14, 0.18),
    "Anime": _look(0.06, 0.25, 0.10, 0.12, 0.42, 0.06, 0.42),
    "Short Video": dict(NEUTRAL_LOOK),
    REFERENCE: dict(NEUTRAL_LOOK),
    "Default": dict(NEUTRAL_LOOK),
    "Cinema HDR Boost": _look(0.30, 0.55, 0.32, 0.24, 0.26, 0.18, 0.16),
    "Cinema Warm": _look(0.20, 0.30, 0.24, 0.20, 0.20, 0.14, 0.12, color_temp=0.11),
    "Vivid / Punchy": _look(0.15, 0.40, 0.32, 0.30, 0.50, 0.22, 0.26),
    "Vivid HDR": _look(0.28, 0.75, 0.42, 0.30, 0.44, 0.24, 0.20),
    "Bright Room": _look(0.55, 0.40, 0.38, 0.16, 0.26, 0.28, 0.20, exposure_boost=0.18, target_peak="200"),
    "Crisp Night": _look(0.45, 0.10, 0.30, 0.14, 0.14, 0.22, 0.24, color_temp=0.04, hdr_tone_trc="gamma2.4"),
    "IPS Clarity Cinema": _look(0.15, 0.25, 0.35, 0.24, 0.26, 0.18, 0.18),
    "VA Deep Contrast": _look(0.30, 0.25, 0.16, 0.10, 0.14, 0.12, 0.18),
    "OLED Pure Cinema": _look(0.08, 0.15, 0.06, 0.08, 0.08, 0.08, 0.12),
    "Mini-LED Halo-Safe": _look(0.08, 0.15, 0.08, 0.10, 0.10, 0.10, 0.14),
}

# Settings outside the look itself that a built-in look also switches. What was there before comes back with the next look.
LOOK_SWITCHES: dict[str, dict[str, Any]] = {
    NO_EFFECTS: {
        "deband": False,
        "noise_reduction": "off",
        "upscale_preset": "off",
        "hdr_mode": "auto",
        "display_tuning_mode": "off",
        "hdr_grade": False,
        "interpolation": False,
        "cinema_motion_mode": "off",
        "driver_upscale": False,
        "rtx_video_hdr": False,
    },
    "Short Video": {"noise_reduction": "off", "hdr_mode": "auto", "display_tuning_mode": "accurate"},
    "Anime": {"upscale_preset": "anime"},
}

OWN_LOOK = "My own settings"  # shown once a slider was moved away from the chosen look
AUTO_LOOK_TEXT = "Automatic: fits what is playing"

# What is playing -> its look. Anything else (music videos, lectures, games) is shown as it is, like a short video.
CONTENT_LOOKS: dict[str, str] = {"movie": "Movie", "series": "TV Series", "anime": "Anime", "short": "Short Video"}
CONTENT_LABELS: dict[str, str] = {"movie": "Movie", "series": "TV series", "anime": "Anime", "short": "Short video"}
