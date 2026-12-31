"""Quality profiles and upscaler presets for RVL."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class QualityProfile:
    id: str
    name: str
    description: str
    hwdec: str
    scale: str
    cscale: str
    dscale: str
    upscale_preset: str
    deband: bool
    interpolation: bool
    bit_perfect_audio: bool
    unscaled_1to1: bool
    disable_color_tweaks: bool


QUALITY_PROFILES: dict[str, QualityProfile] = {
    "low_power": QualityProfile(
        id="low_power",
        name="Low-Power",
        description="Minimal GPU load for battery life and older GPUs.",
        hwdec="auto-safe",
        scale="bilinear",
        cscale="bilinear",
        dscale="bilinear",
        upscale_preset="off",
        deband=False,
        interpolation=False,
        bit_perfect_audio=False,
        unscaled_1to1=False,
        disable_color_tweaks=False,
    ),
    "balanced": QualityProfile(
        id="balanced",
        name="Balanced",
        description="Sharp spline/ewa scaling with hardware decode and zero dropped frames.",
        hwdec="auto-safe",
        scale="spline36",
        cscale="spline36",
        dscale="hermite",
        upscale_preset="balanced",
        deband=False,
        interpolation=False,
        bit_perfect_audio=False,
        unscaled_1to1=False,
        disable_color_tweaks=False,
    ),
    "high_quality": QualityProfile(
        id="high_quality",
        name="High-Quality (Default)",
        description="EWA Lanczos Sharp, FSRCNNX/KrigBilateral/SSimDownscaler, iGPU-friendly 4K/8K.",
        hwdec="auto-safe",
        scale="ewa_lanczossharp",
        cscale="ewa_lanczos",
        dscale="mitchell",
        upscale_preset="high",
        deband=True,
        interpolation=False,
        bit_perfect_audio=False,
        unscaled_1to1=False,
        disable_color_tweaks=False,
    ),
    "ultra": QualityProfile(
        id="ultra",
        name="Ultra",
        description="ArtCNN C4F16 neural upscaler + KrigBilateral + SSimDownscaler.",
        hwdec="auto-safe",
        scale="ewa_lanczossharp",
        cscale="ewa_lanczos",
        dscale="mitchell",
        upscale_preset="ultra",
        deband=True,
        interpolation=False,
        bit_perfect_audio=False,
        unscaled_1to1=False,
        disable_color_tweaks=False,
    ),
    "bit_perfect": QualityProfile(
        id="bit_perfect",
        name="Bit-Perfect",
        description="1:1 native video, zero shaders/color tweaks, WASAPI exclusive bit-exact audio.",
        hwdec="no",
        scale="bilinear",
        cscale="bilinear",
        dscale="bilinear",
        upscale_preset="off",
        deband=False,
        interpolation=False,
        bit_perfect_audio=True,
        unscaled_1to1=True,
        disable_color_tweaks=True,
    ),
}


UPSCALE_PRESET_LABELS: dict[str, str] = {
    "off": "Off (Built-in scaler only)",
    "balanced": "Balanced (FSR + SSimDownscaler)",
    "high": "High (FSRCNNX + KrigBilateral + SSimDownscaler)",
    "ultra": "Ultra (ArtCNN + KrigBilateral + SSimDownscaler)",
    "anime": "Anime (Anime4K Mode A + KrigBilateral)",
    "anime_b": "Anime B (Anime4K Mode B — 720p/1080p)",
    "anime_c": "Anime C (Anime4K Mode C — Upscale + Denoise)",
    "nis": "NVIDIA Image Scaling (NIS)",
    "custom": "Custom Shader Selection",
}
