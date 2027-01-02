"""Pure mapping from AppConfig to verified libmpv options, audio/video filters, and shader chains."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from rvl.config.profiles import QUALITY_PROFILES
from rvl.config.settings import HDR_GRADE_RANGES, AppConfig, hdr_grade_values, settle_video_look
from rvl.engine.audiophile import build_audiophile_filters, dsd_direct_wanted, is_audiophile_active
from rvl.engine.dll_loader import get_resource_path

EQ_BAND_FREQUENCIES: tuple[int, ...] = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
VLC_EQ_BAND_FREQUENCIES: tuple[int, ...] = (60, 170, 310, 600, 1000, 3000, 6000, 12000, 14000, 16000)
EQ_BAND_FREQUENCIES_20: tuple[int, ...] = (
    31, 44, 62, 88, 125, 177, 250, 355, 500, 710,
    1000, 1400, 2000, 2800, 4000, 5600, 8000, 11300, 16000, 20000,
)

# Clean +41% baseline loudness (+3.00 dB): offsets the level the effects chain removes; the limiter guards peaks
BASELINE_LOUDNESS_GAIN_DB: float = 3.00


def eq_frequencies_for_mode(count: int, freq_mode: str = "iso") -> tuple[int, ...]:
    """Return the exact band center frequencies for 10-band ISO/VLC or 20-band ISO EQ."""
    if int(count) == 20:
        return EQ_BAND_FREQUENCIES_20
    if str(freq_mode) == "vlc":
        return VLC_EQ_BAND_FREQUENCIES
    return EQ_BAND_FREQUENCIES


def interpolate_eq_bands_log(
    src_freqs: tuple[int, ...] | list[int],
    src_gains: list[float] | tuple[float, ...],
    dst_freqs: tuple[int, ...] | list[int],
) -> list[float]:
    """Interpolate EQ gains across frequency tables linearly in log10(freq) space."""
    if not dst_freqs:
        return []
    n = min(len(src_freqs), len(src_gains))
    if n <= 0:
        return [0.0] * len(dst_freqs)
    pts = sorted(
        (math.log10(max(1.0, float(src_freqs[i]))), max(-12.0, min(12.0, float(src_gains[i]))))
        for i in range(n)
    )
    if len(pts) == 1:
        return [round(pts[0][1], 1)] * len(dst_freqs)
    out: list[float] = []
    for df in dst_freqs:
        x = math.log10(max(1.0, float(df)))
        if x <= pts[0][0]:
            g = pts[0][1]
        elif x >= pts[-1][0]:
            g = pts[-1][1]
        else:
            g = pts[-1][1]
            for j in range(len(pts) - 1):
                x0, y0 = pts[j]
                x1, y1 = pts[j + 1]
                if x0 <= x <= x1:
                    t = (x - x0) / max(1e-9, x1 - x0)
                    g = y0 + (y1 - y0) * t
                    break
        out.append(round(max(-12.0, min(12.0, g)), 1))
    return out


_RVK_20: list[float] = [
    3.0, 3.5, 4.0, 2.5, 1.0, 0.0, -0.5, -0.5, 0.0, 0.5,
    1.0, 1.5, 2.0, 2.5, 2.5, 1.5, 2.0, 2.0, 1.5, 0.5,
]
_VLC_RVK_10: list[float] = [3.5, 2.5, 0.5, -0.5, 0.5, 1.5, 2.5, 2.0, 1.5, 1.0]

# Built-in EQ Presets (Research-backed DOCX 20-band audiophile curves + RVK Cinema)
BUILTIN_EQ_PRESETS_20: dict[str, list[float]] = {
    "Flat": [0.0] * 20,
    "Reference / Balanced Audiophile": [
        1.5, 2.0, 1.5, 1.0, 0.5, 0.0, -0.5, -0.5, 0.0, 0.0,
        0.0, 0.0, 0.5, 0.5, 0.5, -0.5, 0.0, 0.5, 1.0, 0.0,
    ],
    "Clean Bass / Controlled V-Shape": [
        3.5, 4.0, 3.5, 2.0, 0.5, -1.0, -1.5, -1.0, -0.5, -0.5,
        0.0, 0.5, 1.0, 1.5, 1.5, 0.0, 1.5, 2.0, 1.5, 0.0,
    ],
    "Vocal & Acoustic Clarity": [
        -1.5, -1.0, -0.5, 0.0, -0.5, -1.5, -1.5, -1.0, 0.5, 0.5,
        1.0, 1.0, 1.5, 2.0, 1.0, -1.0, -1.0, 0.5, 1.0, 0.0,
    ],
    "Warm & Fatigue-Free": [
        1.5, 2.0, 1.5, 1.5, 1.0, 0.5, 0.0, 0.0, 0.0, 0.0,
        -0.5, -0.5, -1.0, -1.5, -2.0, -2.5, -2.5, -2.0, -1.5, -0.5,
    ],
    "Immersive Detail & Soundstage": [
        2.0, 2.0, 1.5, 0.5, -0.5, -1.5, -2.0, -1.5, -0.5, 0.0,
        -0.5, -1.5, -1.5, 0.5, 1.5, -0.5, 1.5, 2.0, 1.5, 0.0,
    ],
    "RVK Cinema": list(_RVK_20),
    "RVK": list(_RVK_20),
    "Bass Boost": [6.5, 6.0, 5.5, 4.5, 3.5, 2.5, 1.5, 0.5, 0.0] + [0.0] * 11,
    "Vocal": [-2.0, -1.5, -1.0, -0.5, 0.0, 1.0, 2.0, 3.0, 4.0, 4.5, 4.5, 4.0, 3.0, 2.0, 1.0, 0.5, 0.0, -0.5, -1.0, -1.5],
    "Rock": [4.5, 4.0, 3.5, 2.5, 1.5, 0.0, -1.0, -1.5, -1.5, -0.5, 0.5, 1.5, 2.5, 3.5, 4.0, 4.5, 4.5, 4.0, 3.5, 3.0],
    "Pop": [-1.0, -0.5, 0.5, 1.5, 2.5, 3.5, 3.5, 2.5, 1.0, 0.0, -0.5, -0.5, 0.5, 1.5, 2.5, 3.0, 3.0, 2.5, 2.0, 1.5],
    "Jazz": [2.5, 2.0, 1.5, 1.0, 0.5, 0.0, -1.0, -1.5, -1.0, 0.0, 1.0, 2.0, 2.5, 2.5, 2.0, 1.5, 2.0, 2.5, 3.0, 2.5],
    "Classical": [3.0, 2.5, 2.0, 1.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 3.5, 3.0],
    "Movie": [4.0, 3.5, 3.0, 2.0, 1.0, 0.5, 0.0, -0.5, -0.5, 0.5, 1.5, 2.0, 2.5, 3.0, 3.5, 3.0, 2.5, 2.0, 1.5, 1.0],
    "Night mode": [-4.0, -3.5, -3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 3.5, 3.5, 3.0, 2.0, 1.0, 0.0, -1.0, -2.0, -2.5, -3.0, -3.5],
}

BUILTIN_EQ_PREAMPS_FIR: dict[str, float] = {
    "Flat": 0.0,
    "Reference / Balanced Audiophile": -2.5,
    "Clean Bass / Controlled V-Shape": -4.5,
    "Vocal & Acoustic Clarity": -2.5,
    "Warm & Fatigue-Free": -2.5,
    "Immersive Detail & Soundstage": -2.5,
    "RVK Cinema": -3.5,
    "RVK": -3.5,
    "Bass Boost": -6.5,
    "Vocal": -4.5,
    "Rock": -4.5,
    "Pop": -3.5,
    "Jazz": -3.0,
    "Classical": -3.5,
    "Movie": -4.0,
    "Night mode": -3.5,
}

BUILTIN_EQ_PREAMPS_IIR: dict[str, float] = {
    "Flat": 0.0,
    "Reference / Balanced Audiophile": -3.5,
    "Clean Bass / Controlled V-Shape": -6.0,
    "Vocal & Acoustic Clarity": -3.0,
    "Warm & Fatigue-Free": -3.5,
    "Immersive Detail & Soundstage": -3.5,
    "RVK Cinema": -4.0,
    "RVK": -4.0,
    "Bass Boost": -8.0,
    "Vocal": -5.5,
    "Rock": -6.0,
    "Pop": -4.5,
    "Jazz": -4.0,
    "Classical": -4.5,
    "Movie": -5.0,
    "Night mode": -4.5,
}


def recommended_preamp_for_preset(
    preset_name: str,
    eq_engine: str = "iir",
    eq_bands: list[float] | tuple[float, ...] | None = None,
) -> float:
    """Return engine-matched negative preamp gain (dB) preventing inter-band overshoot and clipping."""
    table = BUILTIN_EQ_PREAMPS_FIR if str(eq_engine) == "fir" else BUILTIN_EQ_PREAMPS_IIR
    if preset_name in table:
        full_cut = float(table[preset_name])
        bands = BUILTIN_EQ_PRESETS_20.get(preset_name)
        if not bands or full_cut >= 0.0 or preset_name in ("RVK", "RVK Cinema"):
            return full_cut
        # Match loudness instead of the worst-case peak: the chain is 32-bit float and ends in a true-peak
        # limiter, so cutting 3-8 dB for a preset that adds ~1 dB only made playback quieter.
        audible = bands[2:]
        avg_boost = 10.0 * math.log10(sum(10.0 ** (g / 10.0) for g in audible) / len(audible))
        return max(full_cut, min(-0.5, -round(2.0 * (avg_boost + 0.5)) / 2.0))
    if eq_bands:
        max_pos = max((max(0.0, float(x)) for x in eq_bands), default=0.0)
        if max_pos > 0.05:
            scale = 1.0 if str(eq_engine) == "fir" else 1.25
            return round(-min(12.0, max_pos * scale), 1)
    return 0.0


def parse_autoeq_txt(raw_text: str) -> tuple[float, list[float]]:
    """Parse Equalizer APO / AutoEq (.txt) GraphicEQ or Peaking (PK) filters onto RVL's 20-band ISO grid."""
    import re

    preamp = 0.0
    m_pre = re.search(r"Preamp:\s*([+-]?\d+(?:\.\d+)?)\s*dB", raw_text, re.IGNORECASE)
    if m_pre:
        preamp = max(-20.0, min(20.0, float(m_pre.group(1))))

    # Case 1: GraphicEQ: f1 g1; f2 g2; ...
    m_gfx = re.search(r"GraphicEQ:\s*(.+)", raw_text, re.IGNORECASE)
    if m_gfx:
        src_f: list[int] = []
        src_g: list[float] = []
        for pair in m_gfx.group(1).split(";"):
            parts = pair.strip().split()
            if len(parts) >= 2:
                try:
                    src_f.append(int(round(float(parts[0]))))
                    src_g.append(float(parts[1]))
                except ValueError:
                    continue
        if src_f:
            mapped = interpolate_eq_bands_log(src_f, src_g, EQ_BAND_FREQUENCIES_20)
            if preamp == 0.0:
                preamp = recommended_preamp_for_preset("", eq_engine="fir", eq_bands=mapped)
            return round(preamp, 1), mapped

    # Case 2: Parametric filters (`Filter N: ON PK Fc <hz> Hz Gain <db> dB Q <q>`)
    pk_filters: list[tuple[float, float, float]] = []
    for line in raw_text.splitlines():
        m_pk = re.search(
            r"Filter\s+\d+:\s*ON\s+PK\s+Fc\s+(\d+(?:\.\d+)?)\s*Hz\s+Gain\s+([+-]?\d+(?:\.\d+)?)\s*dB\s+Q\s+(\d+(?:\.\d+)?)",
            line,
            re.IGNORECASE,
        )
        if m_pk:
            fc = max(10.0, float(m_pk.group(1)))
            gain_db = float(m_pk.group(2))
            q = max(0.1, float(m_pk.group(3)))
            pk_filters.append((fc, gain_db, q))

    if pk_filters:
        fs = 48000.0
        mapped_20: list[float] = []
        for target_f in EQ_BAND_FREQUENCIES_20:
            total_db = 0.0
            w = 2.0 * math.pi * float(target_f) / fs
            cos_w = math.cos(w)
            sin_w = math.sin(w)
            for fc, gain_db, q in pk_filters:
                A = 10.0 ** (gain_db / 40.0)
                w0 = 2.0 * math.pi * min(fs * 0.45, fc) / fs
                alpha = math.sin(w0) / (2.0 * q)
                c0 = math.cos(w0)
                b0 = 1.0 + alpha * A
                b1 = -2.0 * c0
                b2 = 1.0 - alpha * A
                a0 = 1.0 + alpha / A
                a1 = -2.0 * c0
                a2 = 1.0 - alpha / A
                # Complex transfer evaluation H(e^jw)
                zr1 = cos_w
                zi1 = -sin_w
                zr2 = cos_w * cos_w - sin_w * sin_w
                zi2 = -2.0 * cos_w * sin_w
                nr = b0 + b1 * zr1 + b2 * zr2
                ni = b1 * zi1 + b2 * zi2
                dr = a0 + a1 * zr1 + a2 * zr2
                di = a1 * zi1 + a2 * zi2
                mag2 = (nr * nr + ni * ni) / max(1e-18, dr * dr + di * di)
                total_db += 10.0 * math.log10(max(1e-18, mag2))
            mapped_20.append(round(max(-12.0, min(12.0, total_db)), 1))
        if preamp == 0.0:
            preamp = recommended_preamp_for_preset("", eq_engine="fir", eq_bands=mapped_20)
        return round(preamp, 1), mapped_20

    raise ValueError("No valid Equalizer APO GraphicEQ or Filter PK lines found.")

BUILTIN_EQ_PRESETS_10: dict[str, list[float]] = {
    name: [vals[i] for i in range(0, 20, 2)] for name, vals in BUILTIN_EQ_PRESETS_20.items()
}
BUILTIN_EQ_PRESETS_10["RVK"] = list(_VLC_RVK_10)
BUILTIN_EQ_PRESETS_10["RVK Cinema"] = list(_VLC_RVK_10)

# Relative shader paths inside shaders/
PRESET_SHADER_MAP: dict[str, list[str]] = {
    "off": [],
    "balanced": [
        "FSR.glsl",
        "SSimDownscaler.glsl",
    ],
    "high": [
        "FSRCNNX_x2_8-0-4-1.glsl",
        "KrigBilateral.glsl",
        "SSimDownscaler.glsl",
    ],
    "ultra": [
        "ArtCNN_C4F16.glsl",
        "KrigBilateral.glsl",
        "SSimDownscaler.glsl",
    ],
    "anime": [
        "Anime4K_Clamp_Highlights.glsl",
        "Anime4K_Restore_CNN_M.glsl",
        "Anime4K_Upscale_CNN_x2_M.glsl",
        "Anime4K_AutoDownscalePre_x2.glsl",
        "Anime4K_Upscale_CNN_x2_S.glsl",
        "KrigBilateral.glsl",
    ],
    "anime_b": [
        "Anime4K_Clamp_Highlights.glsl",
        "Anime4K_Restore_CNN_Soft_M.glsl",
        "Anime4K_Upscale_CNN_x2_M.glsl",
        "Anime4K_AutoDownscalePre_x2.glsl",
        "Anime4K_Upscale_CNN_x2_S.glsl",
    ],
    "anime_c": [
        "Anime4K_Clamp_Highlights.glsl",
        "Anime4K_Upscale_Denoise_CNN_x2_M.glsl",
        "Anime4K_AutoDownscalePre_x2.glsl",
        "Anime4K_Upscale_CNN_x2_S.glsl",
    ],
    "nis": [
        "NVScaler.glsl",
        "SSimDownscaler.glsl",
    ],
}

NR_SHADER_STRENGTHS: dict[str, float] = {
    "off": 0.0,
    "low": 0.30,
    "medium": 0.60,
    "high": 0.92,
}

NR_HQDN3D_PARAMS: dict[str, str] = {
    "low": "2.0:1.5:3.0:2.5",
    "medium": "4.0:3.0:6.0:4.5",
    "high": "7.0:5.0:9.0:7.0",
}

VALID_SCALERS: tuple[str, ...] = (
    "bilinear",
    "bicubic",
    "bicubic_fast",
    "spline16",
    "spline36",
    "spline64",
    "lanczos",
    "mitchell",
    "catmull_rom",
    "ewa_lanczos",
    "ewa_lanczossharp",
    "ewa_lanczos4sharpest",
    "ewa_robidoux",
    "ewa_robidouxsharp",
)

HDR_MODE_LABELS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (best for this screen)"),
    ("tonemap", "SDR"),
    ("passthrough", "HDR"),
    ("sdr_to_hdr", "SDR to HDR"),
)

VALID_TONE_MAPPINGS: tuple[str, ...] = (
    "bt.2390",
    "spline",
    "reinhard",
    "mobius",
    "hable",
    "bt.2446a",
    "st2094-40",
    "st2094-10",
    "clip",
    "gamma",
    "linear",
    "auto",
)

TONE_MAPPING_LABELS: dict[str, str] = {
    "bt.2390": "bt.2390 — Broadcast standard, natural highlight roll-off",
    "spline": "spline — Smooth S-curve, punchy contrast & highlights",
    "reinhard": "reinhard — Classic soft roll-off, avoids harsh clipping",
    "mobius": "mobius — Linear mids, gentle highlight compression",
    "hable": "hable — Filmic curve, soft warm highlights",
    "bt.2446a": "bt.2446a — Best for dim SDR/IPS screens (brighter mids)",
    "st2094-40": "st2094-40 — HDR10+ dynamic curve for bright HDR/Mini-LED",
    "st2094-10": "st2094-10 — Dolby-style perceptual roll-off, rich shadows",
    "clip": "clip — Hard-clips peaks above display max nits",
    "gamma": "gamma — Simple power-law curve, stronger mid contrast",
    "linear": "linear — Uncompressed linear scale (clips bright peaks)",
    "auto": "auto — Recommended (libplacebo picks best for display)",
}

VALID_GAMUT_MODES: tuple[str, ...] = (
    "auto",
    "perceptual",
    "relative",
    "saturation",
    "clip",
    "desaturate",
    "darken",
    "absolute",
    "warn",
    "linear",
)


def apply_quality_profile_to_config(cfg: AppConfig, profile_id: str) -> None:
    """Apply a named QualityProfile onto *cfg* in-place."""
    prof = QUALITY_PROFILES.get(profile_id)
    if prof is None:
        return
    cfg.video.profile = prof.id
    cfg.video.hwdec = prof.hwdec
    cfg.video.scale = prof.scale
    cfg.video.cscale = prof.cscale
    cfg.video.dscale = prof.dscale
    cfg.video.upscale_preset = prof.upscale_preset
    cfg.video.deband = prof.deband
    cfg.video.interpolation = prof.interpolation
    cfg.video.unscaled = prof.unscaled_1to1
    if prof.disable_color_tweaks:
        cfg.video.brightness = 0.0
        cfg.video.contrast = 0.0
        cfg.video.saturation = 0.0
        cfg.video.gamma = 0.0
        cfg.video.hue = 0.0
        cfg.video.sharpen = 0.0
        cfg.video.noise_reduction = "off"
        cfg.video.color_temp = 0.0
        cfg.video.color_tint = 0.0
        cfg.video.gain_r = 1.0
        cfg.video.gain_g = 1.0
        cfg.video.gain_b = 1.0
        cfg.video.shadows = 0.0
        cfg.video.highlights = 0.0
        cfg.video.lut_path = ""
    if prof.bit_perfect_audio:
        cfg.audio.bit_perfect = True
        cfg.audio.wasapi_exclusive = True
    else:
        cfg.audio.bit_perfect = False
        if not cfg.audio.hdmi_passthrough:
            cfg.audio.wasapi_exclusive = False
        settle_video_look(cfg.video)


def discover_available_shaders(shaders_dir: Path | None, user_folder: str = "") -> list[Path]:
    """List built-in and user-folder .glsl shaders (excluding internal rvl_* helpers)."""
    out: list[Path] = []
    seen: set[str] = set()
    for base in (shaders_dir, Path(user_folder) if user_folder else None):
        if base is None or not base.is_dir():
            continue
        for fp in sorted(base.glob("*.glsl"), key=lambda p: p.name.lower()):
            if fp.name.startswith(("rvl_", "lumen_")):
                continue
            key = str(fp.resolve())
            if key not in seen:
                seen.add(key)
                out.append(fp)
    return out


def _build_hrtf_sofalizer_chain(
    hrtf_sofa_path: Path,
    hrtf_gain: float,
    *,
    is_custom_sofa: bool = False,
    cinema_room_ext: float = 0.0,
) -> list[str]:
    """Return SOFAlizer binaural chain.

    For the bundled anechoic 1994 MIT KEMAR SOFA, applies diffuse-field compensation EQ
    and optional subtle strictly-symmetric early room reflections to externalize dialogue.
    For user-provided custom .sofa datasets (e.g. Neumann KU100 / SADIE II / TH Koln BRIR),
    skips KEMAR-specific EQ and room reflections so the custom measurement stays uncolored.
    """
    sofa_esc = str(hrtf_sofa_path.resolve()).replace("\\", "/").replace(":", "\\:")
    chain = [
        (
            f"sofalizer=sofa='{sofa_esc}':gain={hrtf_gain:.2f}:lfegain=0:type=freq:normalize=1:"
            "speakers='FL 30|FR -30|FC 0|SL 110|SR -110|BL 135|BR -135'"
        )
    ]
    if is_custom_sofa:
        return chain
    chain.extend(
        [
            "bass=g=4.60:f=92:t=q:w=0.68",
            "equalizer=f=2150:t=q:w=1.15:g=-12.50",
            "equalizer=f=3600:t=q:w=1.25:g=-13.00",
            "equalizer=f=8000:t=q:w=1.55:g=6.20",
            "equalizer=f=13200:t=q:w=1.15:g=-7.20",
            "volume=9.50dB",
            "crossfeed=strength=0.06:range=0.35:slope=0.4",
        ]
    )
    ext = max(0.0, min(1.0, float(cinema_room_ext or 0.0)))
    if ext >= 0.02:
        # Strictly symmetric L/R early room reflections (identical delays/decays -> 0.00 dB center delta)
        w1 = 0.090 * ext
        w2 = 0.060 * ext
        w3 = 0.035 * ext
        chain.append(f"aecho=0.92:0.35:13|23|37:{w1:.3f}|{w2:.3f}|{w3:.3f}")
    return chain


def resolve_hrtf_sofa_path(
    shaders_dir: Path | None = None,
    custom_sofa_path: str = "",
) -> Path | None:
    """Locate custom .sofa BRIR/HRTF if configured & present, else bundled MIT KEMAR SOFA."""
    if custom_sofa_path and str(custom_sofa_path).strip():
        cp = Path(str(custom_sofa_path).strip())
        if cp.is_file() and cp.suffix.lower() == ".sofa":
            return cp
    candidates: list[Path] = []
    if shaders_dir is not None:
        candidates.append(shaders_dir.parent / "assets" / "hrtf" / "mit_kemar_normal_pinna.sofa")
    candidates.append(get_resource_path("assets", "hrtf", "mit_kemar_normal_pinna.sofa"))
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def is_custom_hrtf_sofa(sofa_path: Path | None, custom_sofa_path: str = "") -> bool:
    """Return True when *sofa_path* is a user-supplied custom .sofa rather than bundled KEMAR."""
    if sofa_path is None or not custom_sofa_path:
        return False
    try:
        return sofa_path.resolve() == Path(custom_sofa_path).resolve()
    except Exception:
        return False


def _has_color_correction(cfg: AppConfig) -> bool:
    v = cfg.video
    return any(
        (
            abs(v.color_temp) >= 0.005,
            abs(v.color_tint) >= 0.005,
            abs(v.gain_r - 1.0) >= 0.005,
            abs(v.gain_g - 1.0) >= 0.005,
            abs(v.gain_b - 1.0) >= 0.005,
            abs(v.shadows) >= 0.005,
            abs(v.highlights) >= 0.005,
        )
    )


def _sanitize_nits_option(raw: str, default: str = "auto") -> str:
    """Return 'auto' or a valid numeric nit string in [10, 10000] accepted by libmpv."""
    s = str(raw or "").strip().lower()
    if not s or s == "auto":
        return default
    try:
        val = float(s)
    except ValueError:
        return default
    if not (10.0 <= val <= 10000.0):
        return default
    return str(int(round(val))) if abs(val - round(val)) < 1e-4 else f"{val:.1f}"


_PICTURE_RANGES: dict[str, tuple[float, float]] = {
    "hdr_shadow_lift": (0.0, 2.0),
    "hdr_bright_boost": (0.0, 2.0),
    "local_contrast": (0.0, 1.0),
    "exposure_boost": (-0.5, 0.8),
    "filmic_contrast": (0.0, 1.0),
    "vibrance": (-0.5, 1.0),
    "adaptive_dr": (0.0, 1.0),
    "sharpen": (0.0, 2.0),
    "room_gamma": (0.0, 0.2),  # not a slider: films look right a little darker in a dark room
}
_PICTURE_SETTINGS = {"local_contrast": "hdr_contrast_recovery"}
# The panel's tuning, the room and the HDR look add less the closer the picture already is to these strengths.
# A slider can go further, but effects piled on each other no longer turn faces orange or wash out bright clouds.
_PICTURE_CAPS: dict[str, float] = {
    "hdr_shadow_lift": 1.1,
    "hdr_bright_boost": 1.3,
    "local_contrast": 0.6,
    "exposure_boost": 0.35,
    "filmic_contrast": 0.42,
    "vibrance": 0.6,
    "adaptive_dr": 0.4,
    "sharpen": 0.6,
    "room_gamma": 0.2,
}
# How strong the HDR look is on a screen that gets no HDR signal: {HDR video?: {mode: strength}}
HDR_LOOK_STRENGTH: dict[bool, dict[str, float]] = {
    False: {"passthrough": 0.5, "sdr_to_hdr": 1.0},
    True: {"passthrough": 0.8, "sdr_to_hdr": 1.4},
}


def picture_look(cfg: AppConfig, is_hdr_content: bool = False, colorspace_hint: str = "no", display_caps: Any = None) -> dict[str, float]:
    """What the picture shader should do: the user's sliders, plus the panel's tuning, the room and the HDR look."""
    from rvl.engine.display_profiler import BRIGHT_ROOM_BOOST, PANEL_TUNING_PRESETS

    v = cfg.video
    look = {k: float(getattr(v, _PICTURE_SETTINGS.get(k, k), 0.0)) for k in _PICTURE_RANGES}
    if v.profile == "bit_perfect":
        return dict.fromkeys(look, 0.0)
    preset = PANEL_TUNING_PRESETS.get(str(getattr(display_caps, "panel_class", "")), PANEL_TUNING_PRESETS["ips_standard"])
    extra: list[dict[str, float]] = []
    if v.profile != "low_power":
        tuning = str(getattr(v, "display_tuning_mode", "accurate")) if display_caps is not None else "off"
        if tuning == "cinema":
            extra.append(preset["cinema_shader"])
        if tuning != "off" and v.viewing_room == "bright":
            extra.append(BRIGHT_ROOM_BOOST)
        elif tuning != "off" and v.viewing_room == "dark" and colorspace_hint == "no":
            extra.append({"room_gamma": 0.07})
        # Without an HDR signal, "HDR" and "SDR to HDR" are two strengths of a look made for this panel.
        strength = HDR_LOOK_STRENGTH[bool(is_hdr_content)].get(v.hdr_mode, 0.0) if colorspace_hint == "no" else 0.0
        if strength:
            extra.append({k: x * strength for k, x in preset["hdr_look"].items()})
    for add in extra:
        for k, x in add.items():
            x = float(x)
            look[k] += x * max(0.0, 1.0 - max(0.0, look[k]) / _PICTURE_CAPS[k]) if x > 0.0 else x
    return {k: max(lo, min(hi, look[k])) for k, (lo, hi) in _PICTURE_RANGES.items()}


def _picture_shader_needed(look: dict[str, float]) -> bool:
    return any(abs(x) >= 0.005 for k, x in look.items() if k != "sharpen")


UPSCALER_SHADER_NAMES: frozenset[str] = frozenset(
    {
        "FSR.glsl",
        "FSRCNNX_x2_8-0-4-1.glsl",
        "ArtCNN_C4F16.glsl",
        "NVScaler.glsl",
        "SSimSuperRes.glsl",
    }
)


def is_upscaling_shader_name(name: str) -> bool:
    """Return True if *name* is a resolution-upscaling shader that should bypass when source >= display."""
    return name in UPSCALER_SHADER_NAMES or (
        name.startswith("Anime4K_") and name != "Anime4K_Clamp_Highlights.glsl"
    )


def is_4k_uhd_source(source_size: tuple[int, int] = (0, 0)) -> bool:
    """Return True when source dimensions are 4K UHD (>= 3600px wide or >= 2000px tall)."""
    sw, sh = int(source_size[0] or 0), int(source_size[1] or 0)
    return sw >= 3600 or sh >= 2000


def plan_driver_upscale(
    cfg: AppConfig,
    vendor: str,
    source_size: tuple[int, int] = (0, 0),
    display_size: tuple[int, int] = (0, 0),
) -> float:
    """How much the graphics driver should enlarge the picture to fill the screen; 0 = leave it to RVL's scalers."""
    v = cfg.video
    sw, sh = source_size
    dw, dh = display_size
    if int(v.rotate) in (90, 270):
        dw, dh = dh, dw
    if not (v.driver_upscale and vendor) or v.unscaled or v.profile == "bit_perfect" or v.gpu_api == "vulkan":
        return 0.0
    if min(sw, sh, dw, dh) <= 0:
        return 0.0
    scale = min(dw / sw, dh / sh, 4.0)
    return scale if scale >= 1.1 else 0.0


def wants_rtx_video_hdr(cfg: AppConfig, vendor: str, windows_hdr_enabled: bool, is_hdr_content: bool) -> bool:
    v = cfg.video
    return bool(
        v.rtx_video_hdr
        and v.hdr_mode == "sdr_to_hdr"
        and vendor == "nvidia"
        and windows_hdr_enabled
        and not is_hdr_content
        and v.profile != "bit_perfect"
        and v.gpu_api != "vulkan"
    )


def scale_crop_rect(rect: str, scale: float, source_size: tuple[int, int]) -> str:
    """Move a crop measured on the file onto the picture the graphics driver already enlarged."""
    m = re.fullmatch(r"(\d+)x(\d+)\+(\d+)\+(\d+)", rect or "")
    if not m or scale <= 0.0:
        return rect
    w, h, x, y = (int(g) for g in m.groups())
    max_w, max_h = int(source_size[0] * scale) & ~1, int(source_size[1] * scale) & ~1
    # Round inwards, so a sliver of black bar never comes back at the edge.
    nx, ny = math.ceil(x * scale), math.ceil(y * scale)
    nw = min(math.floor((x + w) * scale), max_w) - nx
    nh = min(math.floor((y + h) * scale), max_h) - ny
    return f"{nw}x{nh}+{nx}+{ny}" if nw >= 2 and nh >= 2 else rect


def hdr_grade_active(cfg: AppConfig, is_hdr_content: bool) -> bool:
    v = cfg.video
    return bool(
        v.hdr_grade and is_hdr_content and v.profile != "bit_perfect" and any(abs(x) >= 0.005 for x in hdr_grade_values(v))
    )


def should_bypass_upscaling_shaders(
    source_size: tuple[int, int] = (0, 0),
    display_size: tuple[int, int] = (0, 0),
) -> bool:
    """Return True when source video dimensions match or exceed the physical display resolution."""
    sw, sh = int(source_size[0] or 0), int(source_size[1] or 0)
    dw, dh = int(display_size[0] or 0), int(display_size[1] or 0)
    return sw > 0 and sh > 0 and dw > 0 and dh > 0 and sw >= dw and sh >= dh


# Most source megapixels per second each preset can draw on built-in graphics (measured on Intel Iris Xe).
_IGPU_PRESET_LIMITS = {"ultra": 6.0, "anime": 5.0, "anime_b": 5.0, "high": 17.0}
_IGPU_LIGHT_LIMIT = 60.0  # FSR
_IGPU_CHROMA_LIMIT = 30.0  # KrigBilateral with no upscaling needed


def playback_load_level(
    cfg: AppConfig,
    source_size: tuple[int, int],
    display_size: tuple[int, int],
    source_fps: float,
    is_integrated_gpu: bool,
    driver_upscaled: bool = False,
    measured: int = 0,
) -> int:
    """How far to lighten the picture work so frames arrive in time: 0 as chosen, 1 light upscaler, 2 none.

    *measured* is what frame drops on this PC already showed. Built-in graphics also get a prediction,
    so a video does not have to stutter first. A custom shader chain is the user's own and stays.
    """
    v = cfg.video
    if v.profile == "bit_perfect" or not v.keep_smooth or v.upscale_preset == "custom":
        return 0
    level = max(0, min(2, int(measured)))
    w, h = int(source_size[0] or 0), int(source_size[1] or 0)
    if not is_integrated_gpu or w <= 0 or h <= 0 or v.upscale_preset == "off" or is_4k_uhd_source(source_size):
        return level
    rate = w * h * (float(source_fps) if source_fps > 1.0 else 30.0) / 1e6
    upscaling = not (driver_upscaled or should_bypass_upscaling_shaders(source_size, display_size))
    if not upscaling:
        heavy = "KrigBilateral.glsl" in PRESET_SHADER_MAP.get(v.upscale_preset, []) and rate > _IGPU_CHROMA_LIMIT
        return max(level, 1 if heavy else 0)
    if rate > _IGPU_LIGHT_LIMIT:
        return 2
    return max(level, 1 if rate > _IGPU_PRESET_LIMITS.get(v.upscale_preset, _IGPU_LIGHT_LIMIT) else 0)


def resolve_shader_paths(
    cfg: AppConfig,
    shaders_dir: Path | None,
    is_hdr_content: bool = False,
    colorspace_hint: str = "no",
    source_size: tuple[int, int] = (0, 0),
    display_size: tuple[int, int] = (0, 0),
    is_integrated_gpu: bool = False,
    display_caps: Any = None,
    driver_upscaled: bool = False,
    load_level: int = 0,
) -> list[str]:
    """Return ordered list of existing GLSL shader paths including GPU NR, Sharpen, Color, & HDR Boost hooks."""
    if cfg.video.profile == "bit_perfect":
        return []

    resolved: list[str] = []
    user_dir = Path(cfg.video.custom_shader_folder) if cfg.video.custom_shader_folder else None
    bypass_upscalers = driver_upscaled or should_bypass_upscaling_shaders(source_size, display_size)
    uhd_igpu_fast = bool(is_integrated_gpu) and is_4k_uhd_source(source_size)
    look = picture_look(cfg, is_hdr_content, colorspace_hint, display_caps)
    eff_sharpen = look["sharpen"]

    # 0. HDR grade runs first, at the film's own resolution
    if hdr_grade_active(cfg, is_hdr_content) and shaders_dir is not None:
        grade_shader = shaders_dir / "rvl_hdr_grade.glsl"
        if grade_shader.is_file():
            resolved.append(str(grade_shader))

    # 1. GPU Noise Reduction (nlmeans shader runs first on LUMA before scaling; bypassed on 4K iGPU)
    if (
        not uhd_igpu_fast
        and load_level < 2
        and cfg.video.noise_reduction != "off"
        and cfg.video.noise_reduction_mode == "gpu_shader"
        and shaders_dir is not None
    ):
        nr_shader = shaders_dir / "rvl_nlmeans.glsl"
        if nr_shader.is_file():
            resolved.append(str(nr_shader))

    # 2. Upscaling preset / custom chain (auto-bypass upscalers when src >= disp, & preset heavy shaders on 4K iGPU)
    preset = cfg.video.upscale_preset
    names = list(cfg.video.custom_shaders) if preset == "custom" else PRESET_SHADER_MAP.get(preset, [])
    if load_level > 0:
        names = ["FSR.glsl"] if load_level == 1 and names else []
    if (not uhd_igpu_fast) or preset == "custom":
        for item in names:
            item_name = Path(item).name
            if bypass_upscalers and preset != "custom" and is_upscaling_shader_name(item_name):
                continue
            p = Path(item)
            if not p.is_absolute():
                if user_dir and (user_dir / item).is_file():
                    p = user_dir / item
                elif shaders_dir is not None:
                    p = shaders_dir / item
            if p.is_file():
                resolved.append(str(p))

    # 3. GPU LUMA Sharpening (bypassed on 4K iGPU where native UHD pixel density is already sharp)
    if not uhd_igpu_fast and eff_sharpen >= 0.005 and shaders_dir is not None:
        sharpen_shader = shaders_dir / "rvl_sharpen.glsl"
        if sharpen_shader.is_file():
            resolved.append(str(sharpen_shader))

    # 4. GPU Color Correction hook
    if _has_color_correction(cfg) and shaders_dir is not None:
        col_shader = shaders_dir / "rvl_color.glsl"
        if col_shader.is_file():
            resolved.append(str(col_shader))

    # 5. Picture shader (dark lift, highlights, contrast recovery, exposure, filmic curve, vibrance)
    if _picture_shader_needed(look) and shaders_dir is not None:
        hdr_shader = shaders_dir / "rvl_hdr_boost.glsl"
        if hdr_shader.is_file():
            resolved.append(str(hdr_shader))

    return resolved


def build_shader_opts(
    cfg: AppConfig,
    is_hdr_content: bool = False,
    colorspace_hint: str = "no",
    display_caps: Any = None,
    hdr_source: tuple[bool, float] = (False, 1000.0),
    hdr_out_peak: float = 0.0,
) -> dict[str, str]:
    """*hdr_out_peak* is the screen's brightest level in nits when it is sent real HDR, else 0.

    Build `glsl-shader-opts` parameter map for rvl_nlmeans, rvl_sharpen, rvl_color, and rvl_hdr_boost."""
    if cfg.video.profile == "bit_perfect":
        return {}
    opts: dict[str, str] = {}
    if hdr_grade_active(cfg, is_hdr_content):
        for key, val in zip(HDR_GRADE_RANGES, hdr_grade_values(cfg.video)):
            opts[f"hg_{key}"] = f"{val:.3f}"
        opts["hg_hlg"] = "1" if hdr_source[0] else "0"
        opts["hg_peak"] = f"{max(100.0, min(10000.0, hdr_source[1])):.0f}"
    look = picture_look(cfg, is_hdr_content, colorspace_hint, display_caps)
    eff_sharpen = look["sharpen"]
    if cfg.video.noise_reduction != "off" and cfg.video.noise_reduction_mode == "gpu_shader":
        strength = NR_SHADER_STRENGTHS.get(cfg.video.noise_reduction, 0.0)
        opts["nr_strength"] = f"{strength:.3f}"
    if eff_sharpen >= 0.005:
        opts["sharpen_amount"] = f"{max(0.0, min(2.0, eff_sharpen)):.3f}"
    if _has_color_correction(cfg):
        v = cfg.video
        opts["temp"] = f"{max(-1.0, min(1.0, v.color_temp)):.3f}"
        opts["tint"] = f"{max(-1.0, min(1.0, v.color_tint)):.3f}"
        opts["gain_r"] = f"{max(0.2, min(2.0, v.gain_r)):.3f}"
        opts["gain_g"] = f"{max(0.2, min(2.0, v.gain_g)):.3f}"
        opts["gain_b"] = f"{max(0.2, min(2.0, v.gain_b)):.3f}"
        opts["shadows"] = f"{max(-1.0, min(1.0, v.shadows)):.3f}"
        opts["highlights"] = f"{max(-1.0, min(1.0, v.highlights)):.3f}"
    if _picture_shader_needed(look):
        opts.update({k: f"{x:.3f}" for k, x in look.items() if k != "sharpen"})
    if _picture_shader_needed(look) or _has_color_correction(cfg):
        opts["out_pq"] = "1" if hdr_out_peak > 0.0 else "0"
        opts["out_peak"] = f"{max(100.0, min(10000.0, hdr_out_peak or 203.0)):.0f}"
    return opts


def resolve_active_eq_engine(cfg: AppConfig, is_audio_only: bool = False) -> str:
    """Resolve effective EQ engine: linear-phase FIR for music audio, zero-latency Q=2.871 IIR for video."""
    mode = str(getattr(cfg.audio, "eq_engine", "auto") or "auto").lower()
    if mode in ("fir", "iir"):
        return mode
    return "fir" if is_audio_only else "iir"


def build_audio_filter_list(
    cfg: AppConfig,
    hrtf_sofa_path: Path | None = None,
    input_channels: int = 0,
    target_samplerate: int = 0,
    include_peak_meter: bool = False,
    is_audio_only: bool = False,
    is_bluetooth_endpoint: bool = False,
    static_lufs_trim_db: float = 0.0,
    windows_gain_db: float = 0.0,
) -> list[str]:
    """Build strict 32-bit float audio DSP chain with zero intermediate clipping:
    [Float32 + 28 Hz Butterworth HPF + 110 Hz LFE LPF] -> [Spatializer (HRTF 5.1/7.1 or Normalized Stereo) + Stereo Mode]
    -> [Clean RMS Compressor or gentle DRC] -> [Headroom Guard + Static R128 Trim]
    -> [Balance / Tone + Quiet Contour / Linear-Phase FIR or Q=2.871 IIR EQ] -> [Non-Clipping M-S or BS2B Widener]
    -> [Dialogue Presence / Normalizer / Master Preamp / >100% Boost / SOXR] -> [True-Peak Limiter (-0.8 or -1.2 dBTP BT)] -> [Peak HUD].
    """
    if is_audiophile_active(cfg, is_audio_only):
        return build_audiophile_filters(cfg, windows_gain_db)
    if cfg.audio.bit_perfect or cfg.video.profile == "bit_perfect" or cfg.audio.hdmi_passthrough:
        return []

    filters: list[str] = []
    a = cfg.audio
    sm = a.stereo_mode
    out_mode = a.audio_output_mode if a.audio_output_mode in ("hrtf_51", "normalized_stereo", "passthrough") else "hrtf_51"
    hpf_hz = 0.0 if float(a.subsonic_hpf_hz) <= 0.0 else max(15.0, min(120.0, float(a.subsonic_hpf_hz)))
    vb_mode = str(getattr(a, "virtual_bass_mode", "off") or "off")
    dlg_boost_db = max(0.0, min(6.0, float(getattr(a, "dialogue_boost_db", 0.0) or 0.0)))
    is_custom_sofa = is_custom_hrtf_sofa(hrtf_sofa_path, str(getattr(a, "hrtf_sofa_path", "") or ""))
    cinema_ext = float(getattr(a, "cinema_room_ext", 0.0) or 0.0)
    lfe_mix = max(0.0, min(1.0, float(a.lfe_mix)))
    hrtf_gain = max(0.0, min(20.0, float(a.hrtf_gain_db)))
    allow_spatial_downmix = not (
        out_mode == "passthrough"
        and a.audio_channels in ("5.1", "7.1")
        and not a.downmix_to_stereo
        and sm == "auto"
    )
    multi_out_requested = a.audio_channels in ("5.1", "7.1") and not a.downmix_to_stereo and out_mode == "passthrough"

    # Stage 1: Float32 decode enforcement + Subsonic HPF + LFE 110Hz LPF + Discrete FC lift + Spatializer + Stereo Mode
    pre_parts: list[str] = []
    fc_extra = f",volume={dlg_boost_db:.2f}dB" if (dlg_boost_db >= 0.1 and not is_audio_only) else ""
    if input_channels >= 6 and allow_spatial_downmix:
        if input_channels == 6:
            pre_parts.extend(
                [
                    "aformat=sample_fmts=fltp",
                    "pan=5.1(side)|c0=c0|c1=c1|c2=c2|c3=c3|c4=c4|c5=c5",
                    "channelsplit=channel_layout=5.1(side)[fl][fr][fc][lfe][sl][sr]",
                ]
            )
            if hpf_hz >= 15.0:
                hpf_f = f"highpass=f={hpf_hz:.0f}:p=2"
                pre_parts.extend(
                    [
                        f"[lfe]{hpf_f},lowpass=f=110:p=2,volume={lfe_mix:.2f}[lfec]",
                        f"[fl]{hpf_f}[flc];[fr]{hpf_f}[frc];[fc]{hpf_f}{fc_extra}[fcc];[sl]{hpf_f}[slc];[sr]{hpf_f}[src]",
                        "[flc][frc][fcc][lfec][slc][src]join=inputs=6:channel_layout=5.1(side)",
                    ]
                )
            else:
                if fc_extra:
                    pre_parts.extend(
                        [
                            f"[lfe]lowpass=f=110:p=2,volume={lfe_mix:.2f}[lfec]",
                            f"[fc]{fc_extra.lstrip(',')}[fcc]",
                            "[fl][fr][fcc][lfec][sl][sr]join=inputs=6:channel_layout=5.1(side)",
                        ]
                    )
                else:
                    pre_parts.extend(
                        [
                            f"[lfe]lowpass=f=110:p=2,volume={lfe_mix:.2f}[lfec]",
                            "[fl][fr][fc][lfec][sl][sr]join=inputs=6:channel_layout=5.1(side)",
                        ]
                    )
        else:
            ch71_map = (
                "c0=c0|c1=c1|c2=c2|c3=c3|c4=c4|c5=c5|c6=c6|c7=c6"
                if input_channels == 7
                else "c0=c0|c1=c1|c2=c2|c3=c3|c4=c4|c5=c5|c6=c6|c7=c7"
            )
            pre_parts.extend(
                [
                    "aformat=sample_fmts=fltp",
                    f"pan=7.1|{ch71_map}",
                    "channelsplit=channel_layout=7.1[fl][fr][fc][lfe][bl][br][sl][sr]",
                ]
            )
            if hpf_hz >= 15.0:
                hpf_f = f"highpass=f={hpf_hz:.0f}:p=2"
                pre_parts.extend(
                    [
                        f"[lfe]{hpf_f},lowpass=f=110:p=2,volume={lfe_mix:.2f}[lfec]",
                        f"[fl]{hpf_f}[flc];[fr]{hpf_f}[frc];[fc]{hpf_f}{fc_extra}[fcc];"
                        f"[bl]{hpf_f}[blc];[br]{hpf_f}[brc];[sl]{hpf_f}[slc];[sr]{hpf_f}[src]",
                        "[flc][frc][fcc][lfec][blc][brc][slc][src]join=inputs=8:channel_layout=7.1",
                    ]
                )
            else:
                if fc_extra:
                    pre_parts.extend(
                        [
                            f"[lfe]lowpass=f=110:p=2,volume={lfe_mix:.2f}[lfec]",
                            f"[fc]{fc_extra.lstrip(',')}[fcc]",
                            "[fl][fr][fcc][lfec][bl][br][sl][sr]join=inputs=8:channel_layout=7.1",
                        ]
                    )
                else:
                    pre_parts.extend(
                        [
                            f"[lfe]lowpass=f=110:p=2,volume={lfe_mix:.2f}[lfec]",
                            "[fl][fr][fc][lfec][bl][br][sl][sr]join=inputs=8:channel_layout=7.1",
                        ]
                    )

        if out_mode == "hrtf_51" and hrtf_sofa_path is not None and hrtf_sofa_path.is_file():
            pre_parts.extend(
                _build_hrtf_sofalizer_chain(
                    hrtf_sofa_path,
                    hrtf_gain,
                    is_custom_sofa=is_custom_sofa,
                    cinema_room_ext=cinema_ext,
                )
            )
        else:
            if input_channels == 6:
                pre_parts.append(
                    "pan=stereo|c0<1.0*c0+0.707*c2+0.707*c3+0.707*c4+0.35*c5|"
                    "c1<1.0*c1+0.707*c2+0.707*c3+0.35*c4+0.707*c5"
                )
            else:
                pre_parts.append(
                    "pan=stereo|c0<1.0*c0+0.707*c2+0.707*c3+0.707*c4+0.707*c6+0.35*c5+0.35*c7|"
                    "c1<1.0*c1+0.707*c2+0.707*c3+0.707*c5+0.707*c7+0.35*c4+0.35*c6"
                )
    else:
        pre_parts.append("aformat=sample_fmts=fltp")
        if hpf_hz >= 15.0 and not multi_out_requested:
            pre_parts.append(f"highpass=f={hpf_hz:.0f}:p=2")
        if input_channels in (3, 4, 5) and allow_spatial_downmix and out_mode == "hrtf_51" and hrtf_sofa_path is not None and hrtf_sofa_path.is_file():
            pre_parts.extend(
                _build_hrtf_sofalizer_chain(
                    hrtf_sofa_path,
                    hrtf_gain,
                    is_custom_sofa=is_custom_sofa,
                    cinema_room_ext=cinema_ext,
                )
            )
        elif dlg_boost_db >= 0.1 and not multi_out_requested and not is_audio_only:
            # Stereo dialogue enhance (original=0 isolates speech delta into FC); mix at 0.25 matches ~1:1 dB
            enh = max(0.2, min(3.0, dlg_boost_db * 0.50))
            pre_parts.append(
                f"aformat=channel_layouts=stereo,dialoguenhance=original=0:enhance={enh:.2f}:voice=3,"
                "pan=stereo|c0=1.0*c0+0.25*c2|c1=1.0*c1+0.25*c2"
            )

    if vb_mode in ("headphones", "laptop_speakers") and not multi_out_requested and not is_audio_only and sm not in ("mono", "left", "right"):
        if vb_mode == "laptop_speakers":
            # Synthesize low-end warmth, apply 4th-order 85 Hz excursion protection to stop driver rattle,
            # and gently reinforce the 135 Hz missing-fundamental upper-bass band that small speakers can play.
            pre_parts.append(
                "aformat=channel_layouts=stereo,virtualbass=cutoff=220:strength=2.60,"
                "pan=stereo|c0=1.0*c0+0.55*c2|c1=1.0*c1+0.55*c2,"
                "highpass=f=85:p=2,highpass=f=85:p=2,"
                "equalizer=f=135:t=q:w=1.10:g=2.80"
            )
        else:
            # Headphones: subtle missing-fundamental harmonic warmth without rolling off real sub-bass
            pre_parts.append(
                "aformat=channel_layouts=stereo,virtualbass=cutoff=160:strength=1.80,"
                "pan=stereo|c0=1.0*c0+0.42*c2|c1=1.0*c1+0.42*c2"
            )

    if sm == "stereo":
        if input_channels < 6 or not allow_spatial_downmix:
            pre_parts.append("aformat=channel_layouts=stereo")
    elif sm == "mono":
        if input_channels < 6 or not allow_spatial_downmix:
            pre_parts.append("aformat=channel_layouts=stereo")
        pre_parts.append("pan=mono|c0=0.5*c0+0.5*c1")
    elif sm == "left":
        if input_channels < 6 or not allow_spatial_downmix:
            pre_parts.append("aformat=channel_layouts=stereo")
        pre_parts.append("pan=stereo|c0=c0|c1=c0")
    elif sm == "right":
        if input_channels < 6 or not allow_spatial_downmix:
            pre_parts.append("aformat=channel_layouts=stereo")
        pre_parts.append("pan=stereo|c0=c1|c1=c1")
    elif sm == "reverse":
        if input_channels < 6 or not allow_spatial_downmix:
            pre_parts.append("aformat=channel_layouts=stereo")
        pre_parts.append("pan=stereo|c0=c1|c1=c0")

    if pre_parts:
        filters.append(f"lavfi=[{','.join(pre_parts)}]")

    # Stage 2-Pre: Always honor user Preamp (-20..+20 dB) whether EQ is ON or OFF (no silent 0.25x nerf).
    raw_pre = max(-20.0, min(20.0, float(a.preamp_db)))
    eff_pre = raw_pre
    max_eq_band_boost = 0.0
    count = 20 if int(a.eq_bands_count) == 20 else 10
    eff_engine = resolve_active_eq_engine(cfg, is_audio_only=is_audio_only)
    if a.eq_enabled:
        pass_mult = 2.0 if a.eq_2pass else 1.0
        for idx in range(count):
            g = float(a.eq_bands[idx]) if idx < len(a.eq_bands) else 0.0
            eff_g = max(-12.0, min(12.0, g)) * pass_mult
            if eff_g > max_eq_band_boost:
                max_eq_band_boost = eff_g

    # >100% volume boost: +7.0 dB at 150%, +12.0 dB at 200% (clearly louder, without the old +18 dB
    # that slammed everything flat into the limiter and hid EQ / compressor / widener changes).
    user_boost_db = (
        min(12.05, 40.0 * math.log10(min(2.0, float(a.volume) / 100.0)))
        if float(a.volume) > 100.5
        else 0.0
    )
    total_post_boost_db = BASELINE_LOUDNESS_GAIN_DB + user_boost_db

    # Optional gentle headroom guard: end-to-end fltp + final alimiter already prevents clipping.
    # It gives back only HALF of any EQ/tone boost above +8 dB (max 4 dB) and never looks at a positive
    # Preamp, so pushing a slider further always changes the sound instead of being cancelled 1:1.
    iir_overlap_boost = max_eq_band_boost * (1.15 if (eff_engine == "iir" and count == 20) else 1.0)
    comp_makeup = max(0.0, float(a.comp_makeup_db)) if a.compressor_enabled else 0.0
    worst_case_peak_db = (
        min(0.0, eff_pre)
        + iir_overlap_boost
        + max(0.0, float(a.bass_db))
        + max(0.0, float(a.treble_db)) * 0.5
        + comp_makeup
    )
    early_guard_db = float(static_lufs_trim_db)
    if getattr(a, "auto_headroom_guard", False) and worst_case_peak_db > 8.0:
        early_guard_db -= min(4.0, 0.5 * (worst_case_peak_db - 8.0))

    # Stage 2-Comp: Compressor (or the gentle DRC one). It runs BEFORE tone/EQ/preamp: behind them it
    # squashed whatever the user had just boosted, so moving an EQ band barely changed the sound.
    if a.compressor_enabled:
        thresh_db = max(-60.0, min(0.0, float(a.comp_threshold_db)))
        thresh_lin = max(0.001, min(1.0, 10.0 ** (thresh_db / 20.0)))
        ratio = max(1.0, min(20.0, float(a.comp_ratio)))
        attack = max(0.01, min(2000.0, float(a.comp_attack_ms)))
        release = max(0.01, min(9000.0, float(a.comp_release_ms)))
        knee_lin = max(1.0, min(8.0, 10.0 ** (max(0.0, float(a.comp_knee_db)) / 20.0)))
        makeup_db = max(0.0, float(a.comp_makeup_db))
        makeup_lin = max(1.0, min(64.0, 10.0 ** (makeup_db / 20.0)))
        det_mode = "rms" if float(a.comp_rms_peak) >= 0.5 else "peak"
        filters.append(
            "lavfi=[acompressor="
            f"threshold={thresh_lin:.4f}:ratio={ratio:.2f}:attack={attack:.2f}:"
            f"release={release:.2f}:knee={knee_lin:.3f}:makeup={makeup_lin:.4f}:detection={det_mode}]"
        )
    elif a.drc_dialogue_clarity:
        filters.append(
            "lavfi=[acompressor=threshold=0.1413:ratio=2.00:attack=14.00:release=180.00:knee=4.000:makeup=1.0000:detection=rms]"
        )
    elif not is_audio_only and str(getattr(a, "cinema_dynamic_mode", "theatrical")) == "laptop_cinema":
        filters.append(
            "lavfi=[acompressor=threshold=0.1778:ratio=1.80:attack=18.00:release=220.00:knee=5.000:makeup=1.1885:detection=rms]"
        )
    elif not is_audio_only and str(getattr(a, "cinema_dynamic_mode", "theatrical")) == "night_whisper":
        filters.append(
            "lavfi=[acompressor=threshold=0.1000:ratio=3.20:attack=10.00:release=180.00:knee=6.000:makeup=1.7783:detection=rms]"
        )

    if abs(early_guard_db) >= 0.05:
        filters.append(f"lavfi=[volume={early_guard_db:.2f}dB]")

    # Stage 2a: L/R Balance via stereotools=balance_out
    if abs(a.balance) >= 0.01:
        bal = max(-1.0, min(1.0, float(a.balance)))
        filters.append(f"lavfi=[stereotools=balance_out={bal:.3f}]")

    # Stage 2b: Bass & Treble tone controls + Optional Quiet Listening Fletcher-Munson Contour
    tone_parts: list[str] = []
    fm_bass = 0.0
    fm_treble = 0.0
    if getattr(a, "fletcher_munson_contour", False) and 1.0 <= float(a.volume) < 50.0:
        atten_ratio = max(0.0, min(1.0, (50.0 - float(a.volume)) / 40.0))
        fm_bass = 3.2 * atten_ratio
        fm_treble = 1.6 * atten_ratio
    eff_bass = max(-15.0, min(15.0, float(a.bass_db) + fm_bass))
    eff_treble = max(-15.0, min(15.0, float(a.treble_db) + fm_treble))
    if abs(eff_bass) >= 0.1:
        tone_parts.append(f"bass=g={eff_bass:.2f}:f=95:t=q:w=0.7")
    if abs(eff_treble) >= 0.1:
        tone_parts.append(f"treble=g={eff_treble:.2f}:f=10000:t=q:w=0.7")
    if tone_parts:
        filters.append(f"lavfi=[{','.join(tone_parts)}]")

    # Stage 2c: 10-band (ISO or VLC) or 20-band Equalizer (Linear-Phase FIR firequalizer OR Q=2.871 Cascaded IIR)
    if a.eq_enabled:
        freqs = eq_frequencies_for_mode(count, a.eq_freq_mode)
        eq_parts: list[str] = []
        has_active_eq = any(abs(float(a.eq_bands[idx] if idx < len(a.eq_bands) else 0.0)) >= 0.05 for idx in range(count))
        if eff_engine == "fir" and has_active_eq:
            fir_mult = 2.0 if a.eq_2pass else 1.0
            pairs = [
                (int(freq), max(-24.0, min(24.0, float(a.eq_bands[idx] if idx < len(a.eq_bands) else 0.0) * fir_mult)))
                for idx, freq in enumerate(freqs)
            ]
            # Anchor 0 Hz and 20 kHz so FFmpeg firequalizer linlin interpolation covers every band cleanly
            if pairs[0][0] > 0:
                pairs.insert(0, (0, pairs[0][1]))
            if pairs[-1][0] < 20000:
                pairs.append((20000, pairs[-1][1]))
            entries = ";".join(f"entry({f},{g:.2f})" for f, g in pairs)
            eq_parts.append(f"firequalizer=gain_entry='{entries}':delay=0.10:wfunc=blackman")
        else:
            if count == 20:
                w = 2.871
            elif a.eq_freq_mode == "vlc":
                w = 2.4
            else:
                w = 1.4
            if a.eq_2pass:
                # Two full passes: every band's boost/cut is really applied twice
                for _pass in range(2):
                    for idx, freq in enumerate(freqs):
                        gain = a.eq_bands[idx] if idx < len(a.eq_bands) else 0.0
                        g = max(-12.0, min(12.0, float(gain)))
                        if abs(g) >= 0.05:
                            eq_parts.append(f"equalizer=f={freq}:t=q:w={w}:g={g:.2f}")
            else:
                for idx, freq in enumerate(freqs):
                    gain = a.eq_bands[idx] if idx < len(a.eq_bands) else 0.0
                    g = max(-12.0, min(12.0, float(gain)))
                    if abs(g) >= 0.05:
                        eq_parts.append(f"equalizer=f={freq}:t=q:w={w}:g={g:.2f}")
        if eq_parts:
            filters.append(f"lavfi=[{','.join(eq_parts)}]")

    # Stage 2e: Zero-Clipping Symmetric M/S Widener OR BS2B Headphone Crossfeed (NO softclip=1, NO aecho comb!)
    if (
        a.stereo_widener_enabled
        and sm not in ("mono", "left", "right")
        and not (a.audio_channels in ("5.1", "7.1") and not a.downmix_to_stereo)
        and not (out_mode == "hrtf_51" and input_channels >= 3)
    ):
        if str(getattr(a, "widener_mode", "ms") or "ms") == "bs2b":
            # 'Crossfeed' slider: 0% = barely blended, 25% = Jan Meier preset (9.5 dB), 100% = strongest blend.
            # +1.2 dB restores the level the crossfeed network removes, so toggling it is not just "quieter".
            cf = max(0.0, min(1.0, float(a.widener_crossfeed)))
            feed = 150.0 - 220.0 * cf if cf <= 0.25 else 95.0 - (cf - 0.25) / 0.75 * 85.0
            filters.append(
                f"lavfi=[aformat=channel_layouts=stereo,bs2b=fcut=650:feed={int(round(feed))},volume=1.20dB]"
            )
        else:
            fb = max(0.0, min(1.0, float(a.widener_feedback)))
            cf = max(0.0, min(1.0, float(a.widener_crossfeed)))
            # Dry mix 0..100% -> centre (mid) level -6..0 dB, active across the whole slider
            mlev = max(0.50, min(1.25, 0.5 + 0.5 * float(a.widener_dry_mix)))
            width_raw = float(a.widener_delay_ms)
            if width_raw > 0.05:
                # Slider 'M/S width' (0..20.0 -> 0..200%) directly controls stereo side gain
                slev = max(0.0, min(2.40, (width_raw / 10.0) + fb * 0.20 + cf * 0.25))
            else:
                # Legacy saved profiles with widener_delay_ms == 0 still widen cleanly
                slev = max(0.50, min(2.20, 1.08 + fb * 0.50 + cf * 0.60))
            filters.append(f"lavfi=[aformat=channel_layouts=stereo,stereotools=mlev={mlev:.2f}:slev={slev:.2f}]")

    # Stage 3: DRC & Dialogue Clarity -> Optional Normalizer -> Loudness Boost -> SOXR -> True-Peak Limiter
    post_parts: list[str] = []

    if a.drc_dialogue_clarity:
        post_parts.append("equalizer=f=2400:t=q:w=0.9:g=2.50")

    if a.normalizer_enabled or a.eq_preset_name == "Night mode":
        post_parts.append("dynaudnorm=f=150:g=15")

    # Master Preamp (-20..+20 dB), independent of EQ state. It sits AFTER every compressor/normalizer:
    # in front of them it was mostly absorbed (10 dB of slider travel changed the output by ~3 dB).
    if abs(eff_pre) >= 0.05:
        post_parts.append(f"volume={eff_pre:.2f}dB")

    if total_post_boost_db >= 0.05:
        post_parts.append(f"volume={total_post_boost_db:.2f}dB")

    has_pre_dsp = (
        bool(post_parts)
        or abs(early_guard_db) >= 0.05
        or bool(a.compressor_enabled)
        or bool(a.stereo_widener_enabled)
        or (not is_audio_only and str(getattr(a, "cinema_dynamic_mode", "theatrical")) in ("laptop_cinema", "night_whisper"))
        or (not is_audio_only and float(getattr(a, "dialogue_boost_db", 0.0) or 0.0) >= 0.1)
        or (not is_audio_only and str(getattr(a, "virtual_bass_mode", "off")) in ("headphones", "laptop_speakers"))
        or (bool(a.eq_enabled) and (bool(a.eq_2pass) or abs(eff_pre) > 0.05 or max_eq_band_boost > 0.0))
        or (hrtf_sofa_path is not None)
        or input_channels >= 3
        or (a.normalizer_enabled or a.eq_preset_name == "Night mode")
    )
    if a.resample_quality == "soxr" and (
        has_pre_dsp or target_samplerate >= 44100 or hrtf_sofa_path is not None or input_channels >= 3
    ):
        if target_samplerate >= 44100:
            post_parts.append(f"aresample={int(target_samplerate)}:resampler=soxr:precision=28:osf=fltp")
        else:
            post_parts.append("aresample=resampler=soxr:precision=28:osf=fltp")

    if has_pre_dsp or bool(post_parts):
        ceil_db = max(-6.0, min(-0.1, float(a.limiter_ceiling_db)))
        if is_bluetooth_endpoint:
            # Extra headroom prevents Windows BT AAC/SBC transform coding overshoot
            ceil_db = min(ceil_db, -1.2)
        ceil_lin = 10.0 ** (ceil_db / 20.0)
        post_parts.append(f"alimiter=limit={ceil_lin:.3f}:attack=5:release=60:asc=1:level=disabled")

    if post_parts:
        filters.append(f"lavfi=[{','.join(post_parts)}]")

    if include_peak_meter:
        filters.append("@peak:lavfi=[astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level+RMS_level]")

    return filters


def build_audio_visualization_filter(cfg: AppConfig, is_audio_only: bool) -> str:
    """Build `lavfi-complex` visualization graph for audio-only files (bypassed in Bit-Perfect)."""
    if is_audiophile_active(cfg, is_audio_only):
        return ""
    if not is_audio_only or cfg.audio.bit_perfect or cfg.video.profile == "bit_perfect" or cfg.audio.hdmi_passthrough:
        return ""
    vis = cfg.audio.visualization
    if vis == "spectrum":
        return "[aid1]asplit[ao][a];[a]showspectrum=s=1280x720:mode=combined:color=intensity:scale=sqrt,format=yuv420p[vo]"
    if vis == "waveform":
        return "[aid1]asplit[ao][a];[a]showwaves=s=1280x720:mode=cline:colors=0x38BDF8|0xF59E0B,format=yuv420p[vo]"
    if vis == "vectorscope":
        return "[aid1]asplit[ao][a];[a]avectorscope=s=960x960:mode=lissajous:draw=line:zoom=1.5,format=yuv420p[vo]"
    if vis == "cqt":
        return "[aid1]asplit[ao][a];[a]showcqt=s=1280x720,format=yuv420p[vo]"
    return ""


def build_video_filter_list(
    cfg: AppConfig, driver_scale: float = 0.0, driver_vendor: str = "", rtx_hdr: bool = False
) -> list[str]:
    """Build verified mpv `vf` filter chain (flips, CPU hqdn3d, then the graphics driver's upscaler / RTX HDR)."""
    if cfg.video.profile == "bit_perfect":
        return []
    filters: list[str] = []
    if cfg.video.hflip:
        filters.append("hflip")
    if cfg.video.vflip:
        filters.append("vflip")
    if cfg.video.noise_reduction != "off" and cfg.video.noise_reduction_mode == "hqdn3d_cpu":
        params = NR_HQDN3D_PARAMS.get(cfg.video.noise_reduction)
        if params:
            filters.append(f"hqdn3d={params}")
    vpp: list[str] = []
    if driver_scale > 0.0:
        vpp += [f"scale={driver_scale:.5f}", f"scaling-mode={driver_vendor}"]
    if rtx_hdr:
        vpp.append("nvidia-true-hdr=yes")
    if vpp:
        filters.append("d3d11vpp=" + ":".join(vpp))
    return filters


def parse_raw_mpv_options(raw_text: str) -> dict[str, str]:
    """Parse multiline key=value overrides from Advanced Preferences."""
    out: dict[str, str] = {}
    if not raw_text:
        return out
    blocked_keys = {
        "ytdl",
        "load-scripts",
        "scripts",
        "script",
        "config",
        "demuxer-lavf-o",
        "stream-lavf-o",
        "http-proxy",
    }
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("--"):
            line = line[2:]
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip().lower()
            if key and key not in blocked_keys:
                out[key] = v.strip()
        else:
            key = line.strip().lower()
            if key and key not in blocked_keys:
                out[key] = "yes"
    return out


_CROP_PIXEL_RE = re.compile(r"^\d+x\d+(?:\+\d+\+\d+)?$")
_CROP_RATIO_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)$")


def _sanitize_active_rect(
    source_size: tuple[int, int],
    active_rect: tuple[int, int, int, int] | None,
) -> tuple[int, int, int, int, bool]:
    """Return clamped even-aligned (ax, ay, aw, ah, has_bars) inside source_size."""
    src_w, src_h = int(source_size[0] or 0), int(source_size[1] or 0)
    if active_rect is not None and len(active_rect) == 4:
        ax, ay, aw, ah = (int(active_rect[0]), int(active_rect[1]), int(active_rect[2]), int(active_rect[3]))
        if aw >= 2 and ah >= 2 and ax >= 0 and ay >= 0:
            if src_w >= 2 and src_h >= 2:
                ax = min(ax, src_w - 2)
                ay = min(ay, src_h - 2)
                aw = max(2, min(aw, src_w - ax))
                ah = max(2, min(ah, src_h - ay))
            else:
                src_w = ax + aw
                src_h = ay + ah
            ax &= ~1
            ay &= ~1
            aw = max(2, aw & ~1)
            ah = max(2, ah & ~1)
            if src_w >= 2 and ax + aw > src_w:
                aw = max(2, (src_w - ax) & ~1)
            if src_h >= 2 and ay + ah > src_h:
                ah = max(2, (src_h - ay) & ~1)
            has_bars = (ax > 0 or ay > 0 or (src_w >= 2 and aw < src_w) or (src_h >= 2 and ah < src_h))
            return ax, ay, aw, ah, has_bars
    return 0, 0, src_w, src_h, False


def is_crop_ratio_matching_shape(
    crop_spec: str,
    source_size: tuple[int, int] = (0, 0),
    source_par: float = 1.0,
    active_rect: tuple[int, int, int, int] | None = None,
    tol: float = 0.02,
) -> bool:
    """Return True when aspect-ratio *crop_spec* is within *tol* (default 2%) of the real picture shape."""
    raw = str(crop_spec or "").strip().lower()
    if not raw or raw in ("none", "auto", "off", "auto_bars") or _CROP_PIXEL_RE.match(raw):
        return False
    m = _CROP_RATIO_RE.match(raw)
    if not m:
        return False
    try:
        rw, rh = float(m.group(1)), float(m.group(2))
    except ValueError:
        return False
    if rw <= 0.0 or rh <= 0.0:
        return False
    _ax, _ay, aw, ah, _has_bars = _sanitize_active_rect(source_size, active_rect)
    if aw < 2 or ah < 2:
        return False
    par = float(source_par) if (0.2 <= float(source_par or 0.0) <= 5.0) else 1.0
    active_dar = (aw * par) / ah
    target_ar = rw / rh
    return (abs(target_ar - active_dar) / max(target_ar, active_dar)) <= float(tol)


def compute_video_crop_rect(
    crop_spec: str,
    source_size: tuple[int, int] = (0, 0),
    source_par: float = 1.0,
    active_rect: tuple[int, int, int, int] | None = None,
) -> str:
    """Convert an aspect-ratio crop preset (e.g. '2.35:1', '16:9', or 'auto_bars') into a libmpv WxH+X+Y crop rect.

    When *active_rect* (x, y, w, h) from black-bar detection is supplied, ratios are calculated
    strictly inside that real picture area and its X/Y offset is preserved so encoded black bars
    never stay behind.
    """
    raw = str(crop_spec or "").strip().lower()
    if not raw or raw in ("none", "auto", "off"):
        return ""
    ax, ay, aw, ah, has_bars = _sanitize_active_rect(source_size, active_rect)
    if raw == "auto_bars":
        return f"{aw}x{ah}+{ax}+{ay}" if (has_bars and aw >= 2 and ah >= 2) else ""
    if _CROP_PIXEL_RE.match(raw):
        return raw
    m = _CROP_RATIO_RE.match(raw)
    if not m:
        return ""
    try:
        rw = float(m.group(1))
        rh = float(m.group(2))
    except ValueError:
        return ""
    if rw <= 0.0 or rh <= 0.0 or aw < 2 or ah < 2:
        return ""
    target_ar = rw / rh
    par = float(source_par) if (0.2 <= float(source_par or 0.0) <= 5.0) else 1.0
    active_dar = (aw * par) / ah
    rel_diff = abs(target_ar - active_dar) / max(target_ar, active_dar)
    if rel_diff <= 0.02:
        return f"{aw}x{ah}+{ax}+{ay}" if has_bars else ""
    if target_ar > active_dar:
        new_w = aw & ~1
        new_h = max(2, min(ah, int(round((aw * par) / target_ar)) & ~1))
        x = ax
        y = ay + (max(0, (ah - new_h) // 2) & ~1)
    else:
        new_h = ah & ~1
        new_w = max(2, min(aw, int(round((ah * target_ar) / par)) & ~1))
        y = ay
        x = ax + (max(0, (aw - new_w) // 2) & ~1)
    if x + new_w > ax + aw:
        x = max(ax, ax + aw - new_w)
    if y + new_h > ay + ah:
        y = max(ay, ay + ah - new_h)
    return f"{new_w}x{new_h}+{x}+{y}"


def build_mpv_options(
    cfg: AppConfig,
    shaders_dir: Path | None = None,
    windows_hdr_enabled: bool = False,
    is_audio_only: bool = False,
    is_hdr_content: bool = False,
    target_samplerate: int = 0,
    input_audio_channels: int = 0,
    include_peak_meter: bool = False,
    source_size: tuple[int, int] = (0, 0),
    display_size: tuple[int, int] = (0, 0),
    is_bluetooth_endpoint: bool = False,
    is_integrated_gpu: bool = False,
    static_lufs_trim_db: float = 0.0,
    source_par: float = 1.0,
    active_rect: tuple[int, int, int, int] | None = None,
    display_caps: Any = None,
    source_fps: float = 0.0,
    windows_gain_db: float = 0.0,
    exclusive_blocked: bool = False,
    dsd_direct_ok: bool = False,
    driver_vendor: str = "",
    rtx_hdr_ok: bool = False,
    hdr_source: tuple[bool, float] = (False, 1000.0),
    measured_load_level: int = 0,
) -> dict[str, Any]:
    """Map AppConfig into a dictionary of verified live libmpv options.

    *driver_vendor* is the driver upscaler that may be used ("nvidia" / "intel"), "" for none.
    *hdr_source* is (is HLG, mastering peak in nits) of the playing HDR video.
    """
    from rvl.engine.display_profiler import PANEL_TUNING_PRESETS

    is_bp_video = cfg.video.profile == "bit_perfect"
    is_bp_audio = is_bp_video or bool(cfg.audio.bit_perfect)
    is_bp = is_bp_video
    v = cfg.video
    a = cfg.audio
    s = cfg.subtitles
    uhd_igpu_fast = (not is_bp) and bool(is_integrated_gpu) and is_4k_uhd_source(source_size)
    dt_mode = str(getattr(v, "display_tuning_mode", "accurate") or "accurate")
    use_display_tuning = (not is_bp) and (dt_mode in ("accurate", "cinema")) and (display_caps is not None)
    panel_preset = PANEL_TUNING_PRESETS.get(str(getattr(display_caps, "panel_class", ""))) if use_display_tuning else None
    room = str(getattr(v, "viewing_room", "normal") or "normal")
    if room not in ("dark", "normal", "bright"):
        room = "normal"

    is_sdr_to_hdr = v.hdr_mode == "sdr_to_hdr"
    # True PQ inverse tone-mapping only works when Windows HDR swapchain is active;
    # when Windows HDR is OFF, stay in SDR colorspace and apply simulated dynamic-range boost.
    sdr_to_hdr_pq = is_sdr_to_hdr and bool(windows_hdr_enabled) and not is_hdr_content
    driver_scale = 0.0 if is_audio_only else plan_driver_upscale(cfg, driver_vendor, source_size, display_size)
    rtx_hdr = (not is_audio_only) and wants_rtx_video_hdr(
        cfg, "nvidia" if rtx_hdr_ok else "", bool(windows_hdr_enabled), is_hdr_content
    )
    # An HDR signal is only sent when Windows HDR is on: without it Windows would flatten the picture itself.
    colorspace_hint = "yes" if windows_hdr_enabled and v.hdr_mode != "tonemap" else "no"
    hdr_out = colorspace_hint == "yes" and (is_hdr_content or sdr_to_hdr_pq)
    tone_mapped = is_hdr_content and not hdr_out

    # Automatic copy-back hwdec if user chose CPU hqdn3d denoiser
    eff_hwdec = v.hwdec
    if is_bp:
        eff_hwdec = "no"
    elif v.noise_reduction != "off" and v.noise_reduction_mode == "hqdn3d_cpu":
        if eff_hwdec not in ("no", "auto-copy"):
            eff_hwdec = "auto-copy"
    elif (v.hflip or v.vflip) and eff_hwdec != "no":
        eff_hwdec = "auto-copy"  # mpv cannot mirror frames that stay in graphics memory

    # Speaker layout / downmix: never send 2ch HRTF/normalized downmix back out as a silent-center 5.1/7.1 stream
    out_mode = a.audio_output_mode if a.audio_output_mode in ("hrtf_51", "normalized_stereo", "passthrough") else "hrtf_51"
    # Audiophile Mode replaces RVL's normal sound for this file (see rvl/engine/audiophile.py)
    is_ap = is_audiophile_active(cfg, is_audio_only)
    ap_exclusive = is_ap and a.audiophile_exclusive and not exclusive_blocked and not is_bluetooth_endpoint
    dsd_direct = bool(ap_exclusive and dsd_direct_ok and dsd_direct_wanted(cfg, is_audio_only, windows_gain_db))
    if is_bp_audio or (is_ap and not a.downmix_to_stereo):
        eff_channels = "auto-safe"
    elif a.downmix_to_stereo or (
        out_mode in ("hrtf_51", "normalized_stereo")
        and (int(input_audio_channels) >= 3 or a.active_output_profile == "headphones")
    ):
        eff_channels = "stereo"
    else:
        eff_channels = a.audio_channels or "auto-safe"

    lut_file = ""
    if not is_bp and v.lut_path and Path(v.lut_path).is_file():
        lut_file = v.lut_path
    target_lut_file = ""
    t_lut = str(getattr(v, "target_lut_path", "") or "")
    if not is_bp and t_lut and Path(t_lut).is_file():
        target_lut_file = t_lut

    eff_gpu_api = v.gpu_api if v.gpu_api in ("d3d11", "vulkan") else "d3d11"
    # Peak, contrast and gamma describe how HDR is fitted to the screen. SDR video already fits: applying them dims it.
    eff_target_peak = _sanitize_nits_option(v.target_peak, "auto") if (is_hdr_content or sdr_to_hdr_pq) else "auto"
    if hdr_out and is_hdr_content and eff_target_peak != "auto" and float(eff_target_peak) < 203.0:
        eff_target_peak = "auto"  # the looks' SDR brightness targets would cut a real HDR screen down to that level
    display_peak = int(getattr(display_caps, "effective_target_peak", 0) or 0)
    if use_display_tuning and eff_target_peak == "auto" and is_hdr_content and display_peak >= 80:
        eff_target_peak = str(display_peak)
    eff_ref_white = _sanitize_nits_option(v.hdr_reference_white, "auto")
    eff_target_contrast = "auto"
    if use_display_tuning and is_hdr_content and not (colorspace_hint == "yes" and display_caps.panel_class != "oled"):
        eff_target_contrast = str(getattr(display_caps, "target_contrast_option", "auto") or "auto")
    eff_peak_pct = float(panel_preset["hdr_peak_percentile"]) if panel_preset else 99.995
    eff_contrast_smooth = float(panel_preset["hdr_contrast_smoothness"]) if panel_preset else 3.5
    eff_tm = v.tone_mapping if v.tone_mapping in VALID_TONE_MAPPINGS else "bt.2390"
    if panel_preset and (eff_tm == "auto" or (eff_tm == "bt.2390" and dt_mode == "cinema")):
        eff_tm = str(panel_preset["tone_mapping"])
    eff_gamut = v.gamut_mapping_mode if v.gamut_mapping_mode in VALID_GAMUT_MODES else "auto"
    if panel_preset and eff_gamut == "auto":
        eff_gamut = str(panel_preset["gamut_mapping_mode"])

    eff_compute_peak: Any = "no" if (is_bp or uhd_igpu_fast) else v.hdr_compute_peak
    eff_contrast_recovery = 0.0
    eff_target_trc = "auto"
    eff_target_prim = "auto"
    if sdr_to_hdr_pq:
        # Normal white grows to what the screen can do, up to 600 nits: more would glare on a mostly white picture.
        try:
            wanted = float(eff_target_peak)
        except ValueError:
            wanted = 0.0
        if wanted < 250.0:
            reported = display_peak if getattr(display_caps, "hdr_enabled", False) else 0
            eff_target_peak = str(max(400, min(600, reported)))
        if eff_tm not in ("spline", "bt.2446a", "linear"):
            # The other curves can only darken, so nothing would happen. This one grows highlights and leaves faces alone.
            eff_tm = "bt.2446a"
        eff_compute_peak = False
        eff_target_trc = "pq"
        eff_target_prim = "bt.2020"
    elif tone_mapped and not is_bp:
        eff_compute_peak = "no" if uhd_igpu_fast else ("yes" if v.hdr_compute_peak in ("auto", "yes") else "no")
        user_cr = max(0.0, min(1.0, float(v.hdr_contrast_recovery)))
        eff_contrast_recovery = max(user_cr, float(panel_preset["hdr_contrast_recovery"])) if panel_preset else user_cr
        if v.hdr_tone_trc in ("gamma2.2", "gamma2.4", "srgb", "bt.1886"):
            eff_target_trc = v.hdr_tone_trc
        elif panel_preset is not None:
            eff_target_trc = "gamma2.2"  # how computer screens really behave
        # A wide-colour panel that Windows does not manage shows HDR films in their own, wider colours.
        wide = float(getattr(display_caps, "gamut_p3_pct", 0.0) or 0.0) >= 88.0 and not getattr(display_caps, "active_color_mode", 0)
        if panel_preset is not None and wide and not v.icc_profile_auto and not v.icc_profile_path:
            eff_target_prim = "display-p3"

    # Windows 11 ACM / WCG double-color-management guard: never stack icc-profile-auto with
    # target-colorspace-hint=yes when Windows is already managing WCG/HDR output.
    eff_icc_auto = False if is_bp else bool(v.icc_profile_auto)
    if use_display_tuning and display_caps is not None:
        acm_mode = int(getattr(display_caps, "active_color_mode", 0) or 0)
        if acm_mode in (1, 2) and colorspace_hint == "yes":
            eff_icc_auto = False

    if is_bp:
        eff_dither = "fruit"
        eff_scale = "bilinear"
        eff_cscale = "bilinear"
        eff_dscale = "bilinear"
        eff_deband = False
        eff_db_iter, eff_db_thr, eff_db_rng, eff_db_grain = 2, 35.0, 16.0, 12.0
    elif uhd_igpu_fast:
        eff_dither = "no" if v.dither_algo == "no" else "fruit"
        eff_scale = v.scale if v.scale in ("bilinear", "bicubic", "bicubic_fast", "spline36") else "spline36"
        eff_cscale = v.cscale if v.cscale in ("bilinear", "nearest") else "bilinear"
        eff_dscale = v.dscale if v.dscale in ("bilinear", "bicubic", "bicubic_fast", "mitchell", "spline36") else "mitchell"
        eff_deband = False
        eff_db_iter, eff_db_thr, eff_db_rng, eff_db_grain = int(v.deband_iterations), float(v.deband_threshold), float(v.deband_range), float(v.deband_grain)
    else:
        eff_dither = v.dither_algo if v.dither_algo in ("error-diffusion", "fruit", "ordered", "no") else "error-diffusion"
        if is_integrated_gpu and eff_dither == "error-diffusion":
            eff_dither = "fruit"  # error diffusion alone takes 13-22 ms a frame on built-in graphics at 1080p
        eff_scale = v.scale
        eff_cscale = v.cscale
        eff_dscale = v.dscale
        eff_deband = bool(v.deband) or (dt_mode == "cinema" and panel_preset is not None)
        if panel_preset is not None and (dt_mode == "cinema" or (v.deband and int(v.deband_iterations) == 2 and abs(float(v.deband_threshold) - 35.0) < 0.1)):
            eff_db_iter, eff_db_thr, eff_db_rng, eff_db_grain = panel_preset["deband"]
        else:
            eff_db_iter = int(v.deband_iterations)
            eff_db_thr = float(v.deband_threshold)
            eff_db_rng = float(v.deband_range)
            eff_db_grain = float(v.deband_grain)
        if bool(getattr(v, "film_grain_safe_deband", False)):
            eff_db_thr = min(eff_db_thr, 18.0)
            eff_db_grain = min(eff_db_grain, 4.0)

    load_level = 0 if is_audio_only else playback_load_level(
        cfg, source_size, display_size, source_fps, is_integrated_gpu, driver_scale > 0.0, measured_load_level
    )
    if load_level >= 1:
        eff_cscale = "bilinear"
    if load_level >= 2:
        eff_scale = v.scale if v.scale in ("bilinear", "bicubic", "bicubic_fast", "spline36") else "spline36"
        eff_dscale = v.dscale if v.dscale in ("bilinear", "bicubic", "bicubic_fast", "mitchell", "spline36") else "mitchell"
        eff_dither = "no" if eff_dither == "no" else "fruit"
        eff_deband = False

    disp_hz = float(getattr(display_caps, "refresh_hz", 60.0) or 60.0) if display_caps is not None else 60.0
    src_fps = float(source_fps or 0.0)
    # Non-integer cadence (e.g. 24p on 60 Hz = 2.5x, 165 Hz = 6.875x, 180 Hz = 7.5x) produces pull-down judder;
    # exact integer multiples (24p on 120 Hz = 5x, 144 Hz = 6x, 240 Hz = 10x) stay crisp without interpolation.
    ratio_hz = (disp_hz / src_fps) if src_fps >= 18.0 else 0.0
    is_non_integer_cadence = ratio_hz > 0.0 and abs(ratio_hz - round(ratio_hz)) > 0.04
    auto_smooth_24p = (
        not is_bp
        and not is_audio_only
        and str(getattr(v, "cinema_motion_mode", "off")) == "smooth_24p"
        and 22.0 <= src_fps <= 25.5
        and (is_non_integer_cadence or disp_hz <= 65.0)
    )
    eff_interp = (not is_bp) and (bool(v.interpolation) or auto_smooth_24p)
    eff_swapchain_depth = 4 if disp_hz >= 110.0 else 3

    resolved_shaders = resolve_shader_paths(
        cfg,
        shaders_dir,
        is_hdr_content=is_hdr_content,
        colorspace_hint=colorspace_hint,
        source_size=source_size,
        display_size=display_size,
        is_integrated_gpu=is_integrated_gpu,
        display_caps=display_caps,
        driver_upscaled=driver_scale > 0.0,
        load_level=load_level,
    )
    has_rvl_sharpen = any(Path(s_path).name == "rvl_sharpen.glsl" for s_path in resolved_shaders)
    icc_file = v.icc_profile_path if (not is_bp and v.icc_profile_path and Path(v.icc_profile_path).is_file()) else ""
    eff_sub_hdr_peak = max(100, min(400, int(getattr(s, "hdr_peak_nits", 203) or 203)))

    opts: dict[str, Any] = {
        "vo": "gpu-next",
        "gpu-api": eff_gpu_api,
        "hwdec": eff_hwdec,
        "vd-lavc-dr": "yes",
        "d3d11-flip": True,
        "d3d11-sync-interval": 1,
        "swapchain-depth": eff_swapchain_depth,
        "gpu-shader-cache": True,
        "cache": "yes",
        "demuxer-max-bytes": "256MiB",
        "demuxer-max-back-bytes": "64MiB",
        "demuxer-readahead-secs": 20,
        # HDR & Color management
        "inverse-tone-mapping": bool(sdr_to_hdr_pq and not rtx_hdr),
        "target-colorspace-hint": True if sdr_to_hdr_pq else colorspace_hint,
        "tone-mapping": eff_tm,
        "tone-mapping-param": "default" if abs(v.tone_mapping_param) < 1e-4 else float(v.tone_mapping_param),
        "hdr-compute-peak": eff_compute_peak,
        "hdr-peak-percentile": eff_peak_pct,
        "hdr-contrast-recovery": eff_contrast_recovery,
        "hdr-contrast-smoothness": eff_contrast_smooth,
        "gamut-mapping-mode": eff_gamut,
        "target-peak": eff_target_peak,
        "target-contrast": eff_target_contrast,
        "target-prim": eff_target_prim,
        "target-trc": eff_target_trc,
        "video-output-levels": "auto" if is_bp else (v.color_range_mode if v.color_range_mode in ("auto", "limited", "full") else "auto"),
        "dither": eff_dither,
        # With limited range, "auto" makes this version of the video engine draw a black picture.
        "dither-depth": "8" if v.color_range_mode == "limited" and not is_bp else "auto",
        "hdr-reference-white": eff_ref_white,
        "icc-profile-auto": eff_icc_auto,
        "icc-profile": icc_file,
        "image-lut": lut_file,
        "target-lut": target_lut_file,
        # Scaling & shaders
        "scale": eff_scale,
        "cscale": eff_cscale,
        "dscale": eff_dscale,
        "glsl-shaders": resolved_shaders,
        "glsl-shader-opts": build_shader_opts(
            cfg,
            is_hdr_content=is_hdr_content,
            colorspace_hint=colorspace_hint,
            display_caps=display_caps,
            hdr_source=hdr_source,
            hdr_out_peak=(float(eff_target_peak) if eff_target_peak != "auto" else 1000.0) if hdr_out else 0.0,
        ),
        # Video enhancements
        "deband": eff_deband,
        "deband-iterations": int(eff_db_iter),
        "deband-threshold": float(eff_db_thr),
        "deband-range": float(eff_db_rng),
        "deband-grain": float(eff_db_grain),
        # Avoid double-sharpening when rvl_sharpen.glsl is already active
        "sharpen": 0.0 if (is_bp or has_rvl_sharpen) else float(v.sharpen),
        "deinterlace": "no" if is_bp else v.deinterlace,
        "video-sync": "display-resample" if eff_interp else "audio",
        "interpolation": eff_interp,
        "tscale": "oversample" if eff_interp else "mitchell",
        # Picture adjustments
        "brightness": 0.0 if is_bp else float(v.brightness),
        "contrast": 0.0 if is_bp else float(v.contrast),
        "saturation": 0.0 if is_bp else float(v.saturation),
        "gamma": 0.0 if is_bp else float(v.gamma),
        "hue": 0.0 if is_bp else float(v.hue),
        # Geometry
        "video-unscaled": "yes" if (is_bp_video or v.unscaled) else "no",
        "video-aspect-override": "no" if v.aspect_override in ("", "auto") else v.aspect_override,
        "video-crop": "" if is_bp_video else scale_crop_rect(
            compute_video_crop_rect(v.crop or "", source_size, source_par, active_rect=active_rect), driver_scale, source_size
        ),
        "panscan": 0.0 if is_bp_video else max(0.0, min(1.0, float(getattr(v, "panscan", 0.0) or 0.0))),
        "video-rotate": int(v.rotate) if int(v.rotate) in (0, 90, 180, 270) else 0,
        "vf": build_video_filter_list(cfg, driver_scale, driver_vendor, rtx_hdr),
        # Snapshots
        "screenshot-format": v.snapshot_format or "png",
        "screenshot-tag-colorspace": False,  # HDR-coded pictures look washed out in most viewers
        # Audio
        "ao": "wasapi",
        "audio-buffer": 0.35 if is_bluetooth_endpoint else 0.20,
        "audio-device": a.device or "auto",
        "audio-exclusive": bool(ap_exclusive if is_ap else (a.wasapi_exclusive or is_bp_audio)),
        "audio-spdif": "dsd" if dsd_direct else (a.spdif_codecs if (a.hdmi_passthrough and not is_ap) else ""),
        # Only used when the DAC refuses the file's own rate: best-quality conversion instead of the default
        "audio-swresample-o": {"resampler": "soxr", "precision": "28"} if is_ap else {},
        "audio-channels": eff_channels,
        "audio-normalize-downmix": False if is_bp_audio else True,
        "audio-fallback-to-null": True,
        "audio-pitch-correction": False if is_bp_audio else True,
        # "yes" would keep the first track's rate and resample later ones, so it is not bit-perfect
        "gapless-audio": "weak" if (is_bp_audio or is_ap) else (a.gapless if a.gapless in ("no", "yes", "weak") else "weak"),
        "replaygain": "no" if is_bp_audio else (a.audiophile_replaygain if is_ap else a.replaygain),
        "replaygain-preamp": 0.0 if (is_bp_audio or is_ap) else float(a.replaygain_preamp),
        "af": build_audio_filter_list(
            cfg,
            hrtf_sofa_path=None if is_bp_audio else resolve_hrtf_sofa_path(shaders_dir, str(getattr(a, "hrtf_sofa_path", "") or "")),
            input_channels=int(input_audio_channels),
            target_samplerate=int(target_samplerate),
            include_peak_meter=bool(include_peak_meter and not is_bp_audio),
            is_audio_only=is_audio_only,
            is_bluetooth_endpoint=is_bluetooth_endpoint,
            static_lufs_trim_db=0.0 if is_bp_audio else float(static_lufs_trim_db),
            windows_gain_db=float(windows_gain_db) if ap_exclusive else 0.0,
        ),
        "lavfi-complex": build_audio_visualization_filter(cfg, is_audio_only),
        "audio-delay": 0.0 if is_bp_audio else float(a.audio_delay),
        "alang": [x.strip() for x in a.preferred_audio_langs if x.strip()],
        "volume-max": 200.0,
        # Audiophile Mode changes volume in its own 64-bit filter (mpv's integer volume has coarse steps)
        "volume": 100.0 if (is_bp_audio or is_ap) else min(100.0, max(0.0, float(a.volume))),
        "mute": False if is_bp_audio else bool(a.muted),
        # Subtitles (primary + dual secondary + styling + HDR luminance + margins)
        "sub-auto": s.auto_load,
        "sub-visibility": bool(s.visibility),
        "sub-ass-override": "yes",
        "sub-use-margins": bool(getattr(s, "place_in_black_bars", False)),
        "sub-hdr-peak": eff_sub_hdr_peak,
        "image-subs-hdr-peak": eff_sub_hdr_peak,
        "sub-font": s.font or "Segoe UI",
        "sub-font-size": float(s.font_size),
        "sub-scale": max(0.3, min(3.0, float(getattr(s, "sub_scale", 1.0) or 1.0))),
        "sub-color": s.color or "#FFFFF59D",
        "sub-border-color": s.border_color or "#FF000000",
        "sub-border-size": float(s.border_size),
        "sub-back-color": s.back_color or "#00000000",
        "sub-shadow-offset": float(s.shadow_offset),
        "sub-shadow-color": s.shadow_color or "#AF000000",
        "sub-pos": max(0.0, min(150.0, float(s.pos_y))),
        "sub-margin-x": max(0, int(s.margin_x)),
        "sub-margin-y": max(0, int(s.margin_y)),
        "sub-delay": float(s.delay),
        "slang": [x.strip() for x in s.preferred_sub_langs if x.strip()],
        "secondary-sub-visibility": bool(s.dual_enabled),
        "secondary-sub-pos": max(0.0, min(150.0, float(s.secondary_pos_y))),
        "secondary-sub-scale": max(0.2, min(3.0, float(s.secondary_scale))),
        "secondary-sub-delay": float(s.secondary_delay),
    }

    if eff_gpu_api == "d3d11" and v.gpu_adapter:
        opts["d3d11-adapter"] = v.gpu_adapter
    elif eff_gpu_api == "vulkan" and v.gpu_adapter:
        opts["vulkan-device"] = v.gpu_adapter

    if sdr_to_hdr_pq:
        opts["target-colorspace-hint-mode"] = "target"
        opts["target-colorspace-hint-strict"] = False
        if eff_gpu_api == "d3d11":
            opts["d3d11-output-csp"] = "pq"
            opts["d3d11-output-format"] = "rgb10_a2"
    elif colorspace_hint == "yes":
        opts["target-colorspace-hint-mode"] = "source-dynamic"
        opts["target-colorspace-hint-strict"] = True
        if v.hdr_mode in ("passthrough", "sdr_to_hdr") and eff_gpu_api == "d3d11":
            opts["d3d11-output-csp"] = "pq"
            opts["d3d11-output-format"] = "rgb10_a2"
        elif eff_gpu_api == "d3d11":
            opts["d3d11-output-csp"] = "auto"
            opts["d3d11-output-format"] = "auto"
    else:
        opts["target-colorspace-hint-mode"] = "source"
        opts["target-colorspace-hint-strict"] = False
        if eff_gpu_api == "d3d11":
            opts["d3d11-output-csp"] = "auto"
            opts["d3d11-output-format"] = "auto"

    if v.snapshot_dir:
        opts["screenshot-directory"] = v.snapshot_dir

    opts.update(parse_raw_mpv_options(cfg.advanced.raw_mpv_options))
    return opts
