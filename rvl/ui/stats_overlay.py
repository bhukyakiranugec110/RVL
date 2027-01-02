"""Stats for Nerds: a readable panel with a plain verdict, live graphs and every measured detail."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.ui.icons import line_icon
from rvl.ui.tokens import os_prefers_transparency, small_text, surface, ui_font

Snap = dict[str, Any]

_WIDTH = 520
_MARGIN = 12
_SAMPLE_GAP_S = 0.4  # the panel can be refreshed from several places; the graphs take one sample per tick
_HISTORY = 120  # samples kept, about one minute
_RECENT_S = 10.0

_INK = "#F2F6FC"
_INK_2 = "#A9B4C4"
_LINE = "#5AA9F8"
_GOOD = "#4ADE80"
_WARN = "#FBBF24"
_BAD = "#F87171"
_MUTED = "#94A3B8"
_LEVEL_COLORS = {"good": _GOOD, "warn": _WARN, "bad": _BAD, "idle": _MUTED}


# --- Formatting ---------------------------------------------------------------------------------


def _num(snap: Snap, key: str, default: float = 0.0) -> float:
    try:
        return float(snap.get(key) if snap.get(key) is not None else default)
    except (TypeError, ValueError):
        return default


def _txt(snap: Snap, key: str) -> str:
    val = snap.get(key)
    text = "" if val is None else str(val).strip()
    return "" if text in ("-", "None", "none", "N/A") else text


def _bitrate(bps: float) -> str:
    if bps <= 0.0:
        return ""
    return f"{bps / 1e6:.1f} Mbps" if bps >= 1e6 else f"{max(1, round(bps / 1000.0))} kbps"


def _bytes(num: float) -> str:
    for unit, size in (("GB", 1024.0**3), ("MB", 1024.0**2), ("KB", 1024.0)):
        if num >= size:
            return f"{num / size:.1f} {unit}"
    return f"{int(num)} B" if num > 0 else ""


def _clock(seconds: float) -> str:
    h, rem = divmod(max(0, int(seconds)), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _join(*parts: str) -> str:
    return " · ".join(p for p in parts if p)


def _on(flag: Any) -> str:
    return "On" if flag else "Off"


_PRIMARIES = {"bt.709": "Rec. 709", "bt.2020": "Rec. 2020", "display-p3": "Display P3", "dci-p3": "DCI-P3", "bt.601-525": "Rec. 601", "bt.601-625": "Rec. 601"}
_TRANSFER = {"bt.1886": "SDR gamma (BT.1886)", "srgb": "sRGB", "pq": "HDR (PQ)", "hlg": "HDR (HLG)", "gamma2.2": "gamma 2.2"}
_AUDIO_MODES = {"hrtf_51": "Headphone surround", "normalized_stereo": "Stereo mix", "passthrough": "Unchanged"}
_SHADER_NAMES = (
    ("fsrcnnx", "FSRCNNX"),
    ("artcnn", "ArtCNN"),
    ("anime4k", "Anime4K"),
    ("ravu", "RAVU"),
    ("nnedi3", "NNEDI3"),
    ("fsr", "AMD FSR"),
    ("cas", "AMD CAS"),
    ("nis", "NVIDIA Image Scaling"),
)


def _colour(primaries: str, transfer: str) -> str:
    return _join(_PRIMARIES.get(primaries, primaries), _TRANSFER.get(transfer, transfer))


def _r_upscaler(s: Snap) -> str:
    return _join(_upscaler(s), "lighter than chosen, to stay smooth" if int(_num(s, "load_level")) else "")


def _upscaler(s: Snap) -> str:
    """What makes a small video fit a larger screen right now."""
    if _txt(s, "driver_upscale_active"):
        return _txt(s, "driver_upscale_active")
    for name in s.get("shaders") or []:
        low = str(name).lower()
        for needle, label in _SHADER_NAMES:
            if needle in low:
                return f"{label} (AI)" if label in ("FSRCNNX", "ArtCNN", "Anime4K", "NNEDI3") else label
    return _txt(s, "scalers").split("/")[0]


# --- Rows: (key, label, value). An empty value hides the row ---------------------------------------


def _r_resolution(s: Snap) -> str:
    size = str(s.get("resolution_str") or "No Media")
    if s.get("idle", True) or s.get("is_audio_only"):
        return size
    return _join(size, f"{_num(s, 'container_fps') or _num(s, 'fps'):.3f}".rstrip("0").rstrip(".") + " fps")


def _r_codec(s: Snap) -> str:
    if s.get("idle", True) or s.get("is_audio_only"):
        return ""
    codec = (_txt(s, "video_codec").split("(")[0].split(" / ")[0]).strip()
    rate = _bitrate(_num(s, "video_bitrate_bps"))
    return _join(codec, rate + (" average" if rate and s.get("video_bitrate_source") != "live" else ""))


def _r_decoder(s: Snap) -> str:
    if s.get("idle", True) or s.get("is_audio_only"):
        return ""
    hw = str(s.get("hwdec") or "no")
    return "Processor (software)" if hw in ("no", "none", "sw", "") else f"Graphics card ({hw})"


def _r_position(s: Snap) -> str:
    if s.get("idle", True):
        return ""
    speed = _num(s, "speed", 1.0)
    return _join(
        f"{_clock(_num(s, 'time_pos_s'))} of {_clock(_num(s, 'duration_s'))}",
        f"{speed:g}x speed" if abs(speed - 1.0) > 0.005 else "",
    )


def _r_audio_rate(s: Snap) -> str:
    rate = str(s.get("track_bitrate_str") or "Unavailable")
    hz = str(s.get("track_sample_rate_str") or "Unavailable")
    if rate == hz == "Unavailable":
        return "Unavailable"
    return _join(rate, hz)


def _r_audio_out(s: Snap) -> str:
    if s.get("is_bluetooth"):
        if not s.get("output_codec_known"):
            return "Bluetooth, codec not read yet (see Sound)"
        return _join(_txt(s, "output_codec"), _txt(s, "output_rate_str"), "Bluetooth")
    real, rate = _txt(s, "output_rate_str"), str(s.get("device_bitrate_str") or "Unavailable")
    if real and real != rate:
        return _join(real, _txt(s, "output_codec").replace(" (not compressed)", ""))
    if rate == "Unavailable":
        return rate
    bits = int(_num(s, "device_bits_per_sample"))
    return _join(rate, str(s.get("device_sample_rate_str") or ""), f"{int(_num(s, 'device_channels'))} ch", f"{bits}-bit" if bits else "")


def _r_sync(s: Snap) -> str:
    if s.get("idle", True) or s.get("is_audio_only"):
        return ""
    ms = _num(s, "avsync_ms")
    if abs(ms) < 1.0:
        return "Exact (under 1 ms)"
    return f"{abs(ms):.0f} ms, picture {'late' if ms < 0 else 'early'}"


def _r_subs(s: Snap) -> str:
    if str(s.get("sub_id") or "off") == "off":
        return "Off"
    return _join(
        _txt(s, "sub_title") or _txt(s, "sub_lang") or f"Track {s.get('sub_id')}",
        _txt(s, "sub_codec"),
        "separate file" if s.get("sub_external") else "",
        "" if s.get("sub_visibility") else "hidden",
    )


def _r_drops(s: Snap) -> str:
    if s.get("idle", True) or s.get("is_audio_only"):
        return ""
    return f"{int(_num(s, 'vo_drops'))} while drawing, {int(_num(s, 'drops'))} while decoding"


def _r_gpu_time(s: Snap) -> str:
    ms, budget = _num(s, "gpu_frame_ms"), _frame_budget_ms(s)
    if ms <= 0.0 or budget <= 0.0:
        return ""
    return f"{ms:.1f} ms of {budget:.1f} ms available ({ms / budget * 100.0:.0f}%)"


def _frame_budget_ms(s: Snap) -> float:
    """Time the graphics card has for one frame before the next one is due."""
    fps = _num(s, "display_fps") if s.get("interpolation") else (_num(s, "container_fps") or _num(s, "fps")) * max(0.01, _num(s, "speed", 1.0))
    return 1000.0 / fps if fps > 1.0 else 0.0


def _r_crop(s: Snap) -> str:
    parts = [f"Crop {_txt(s, 'video_crop')}" if _txt(s, "video_crop") else ""]
    if abs(_num(s, "zoom")) > 0.005:
        parts.append(f"zoom {2 ** _num(s, 'zoom') * 100:.0f}%")
    if int(_num(s, "rotate")):
        parts.append(f"turned {int(_num(s, 'rotate'))}°")
    if s.get("hflip") or s.get("vflip"):
        parts.append("mirrored")
    if s.get("deinterlace_active"):
        parts.append("deinterlaced")
    return _join(*parts) or "Unchanged"


def _r_hdr_light(s: Snap) -> str:
    cll, fall = int(_num(s, "max_cll")), int(_num(s, "max_fall"))
    peak = _num(s, "max_luma")
    if not s.get("is_hdr_content"):
        return ""
    return _join(f"Mastered to {peak:.0f} nits" if peak > 0 else "", f"brightest spot {cll} nits" if cll else "", f"brightest frame {fall} nits" if fall else "") or "Not stated in the file"


def _r_tonemap(s: Snap) -> str:
    if not s.get("is_hdr_content"):
        return ""
    return _join(str(s.get("tone_mapping") or "-"), f"target {s.get('target_peak')} nits" if str(s.get("target_peak")) != "auto" else "automatic target")


def _r_adjust(s: Snap) -> str:
    names = (
        ("brightness", "brightness"),
        ("contrast", "contrast"),
        ("saturation", "saturation"),
        ("gamma", "gamma"),
        ("hue", "hue"),
        ("shadows", "shadows"),
        ("highlights", "highlights"),
        ("exposure_boost", "exposure"),
        ("filmic_contrast", "film contrast"),
        ("vibrance", "vibrance"),
        ("adaptive_dr", "adaptive range"),
        ("sharpen", "sharpen"),
    )
    return _join(*(f"{label} {_num(s, key):+.2g}" for key, label in names if abs(_num(s, key)) > 0.005)) or "None"


def _r_eq(s: Snap) -> str:
    if not s.get("eq_enabled"):
        return "Off"
    return _join(
        str(s.get("eq_preset_name") or "Custom"),
        f"{int(_num(s, 'eq_bands_count'))} bands" + (", 2-pass" if s.get("eq_2pass") else ""),
        f"preamp {_num(s, 'preamp_db'):+.1f} dB",
    )


def _r_widener(s: Snap) -> str:
    if s.get("stereo_widener_enabled") and s.get("audio_output_mode") == "hrtf_51" and _num(s, "track_channels") >= 3:
        return "Paused, headphone surround is on"
    return _on(s.get("stereo_widener_enabled"))


def _r_levels(s: Snap) -> str:
    peak, rms = s.get("peak_db"), s.get("rms_db")
    if peak is None:
        return ""
    return _join(f"peak {float(peak):.1f} dB", f"average {float(rms):.1f} dB" if rms is not None else "", str(s.get("clip_status") or "").lower())


def _r_screen_spec(s: Snap) -> str:
    bits = int(_num(s, "display_bits_per_color"))
    contrast = int(_num(s, "display_contrast_ratio"))
    return _join(
        f"{int(_num(s, 'display_peak_nits'))} nits" if _num(s, "display_peak_nits") else "",
        "infinite contrast" if contrast < 0 else (f"{contrast}:1 contrast" if contrast else ""),
        ("6-bit + dithering" if bits == 6 else f"{bits}-bit colour") if bits else "",
    )


def _r_win_colour(s: Snap) -> str:
    if s.get("display_hdr_enabled"):
        return "HDR is on"
    return "HDR is off, this screen supports it" if s.get("display_hdr_capable") else "SDR (this screen has no HDR)"


def _r_buffer(s: Snap) -> str:
    if s.get("idle", True):
        return ""
    return _join(f"{_num(s, 'demuxer_cache_duration_s'):.0f} s ahead", _bytes(_num(s, "demuxer_fw_bytes")), "whole rest of file" if s.get("demuxer_eof") else "")


Row = tuple[str, str, Callable[[Snap], str]]
_PAGES: list[tuple[str, list[tuple[str, list[Row]]]]] = [
    (
        "Overview",
        [
            (
                "",
                [
                    ("resolution", "Video", _r_resolution),
                    ("video_codec", "Format", _r_codec),
                    ("decoder", "Decoded by", _r_decoder),
                    ("hdr_state", "Colour", lambda s: str(s.get("hdr_detail") or "SDR")),
                    ("avsync", "Lip sync", _r_sync),
                    ("audio_track", "Sound", lambda s: _txt(s, "track_compact_label") or ("" if s.get("idle", True) else "No sound track")),
                    ("audio_rate", "Sound in file", _r_audio_rate),
                    ("audio_out", "Sent to device", _r_audio_out),
                    ("sub_track", "Subtitles", _r_subs),
                ],
            )
        ],
    ),
    (
        "Picture",
        [
            (
                "Playback",
                [
                    ("gpu_time", "Graphics time", _r_gpu_time),
                    ("drops", "Dropped frames", _r_drops),
                    ("fps", "Frame rate now", lambda s: f"{_num(s, 'fps'):.2f} fps" if _num(s, "fps") > 0 else ""),
                    ("mistimed", "Late frames", lambda s: str(int(_num(s, "mistimed_frames"))) if s.get("video_sync_mode") != "audio" else ""),
                ],
            ),
            (
                "Drawing",
                [
                    ("upscaler", "Upscaler", _r_upscaler),
                    ("shown_size", "Drawn from", lambda s: f"{int(_num(s, 'dwidth'))}x{int(_num(s, 'dheight'))}" if _num(s, "dwidth") else ""),
                    ("geometry", "Framing", _r_crop),
                    ("interpolation", "Smooth motion", lambda s: _on(s.get("interpolation"))),
                    ("dither_deband", "Banding removal", lambda s: str(s.get("deband_summary") or "Off").capitalize()),
                    ("noise", "Noise reduction", lambda s: str(s.get("noise_reduction") or "off").capitalize()),
                    ("picture_adj", "Adjustments", _r_adjust),
                    ("shaders", "Shaders", lambda s: ", ".join(str(x).removesuffix(".glsl") for x in (s.get("shaders") or [])) or "None"),
                ],
            ),
            (
                "Colour",
                [
                    ("color_in", "In the file", lambda s: _join(_colour(_txt(s, "src_primaries"), _txt(s, "src_gamma")), _txt(s, "pixel_format"))),
                    ("hdr_meta", "HDR light levels", _r_hdr_light),
                    ("tonemap", "HDR to screen", _r_tonemap),
                    ("lut", "LUT", lambda s: _join(_txt(s, "lut_name"), _txt(s, "target_lut_name"))),
                ],
            ),
        ],
    ),
    (
        "Sound",
        [
            (
                "Track",
                [
                    ("audio_full", "Playing", lambda s: _txt(s, "track_full_label").replace("  •  ", " · ").replace(" • ", " · ")),
                    ("audio_fmt", "Kind", lambda s: _join("Lossless" if s.get("is_lossless_audio") else "Lossy", _txt(s, "track_channel_layout"), f"{int(_num(s, 'track_bit_depth'))}-bit" if _num(s, "track_bit_depth") else "") if s.get("has_audio_track") else ""),
                    ("audio_delay", "Delay", lambda s: f"{_num(s, 'audio_delay_s') * 1000:+.0f} ms" if abs(_num(s, "audio_delay_s")) > 0.0005 else ""),
                ],
            ),
            (
                "Output",
                [
                    ("audio_device", "Device", lambda s: _txt(s, "device_name")),
                    ("audio_mode", "Connection", lambda s: _join("Exclusive" if s.get("is_exclusive") else "Shared with other apps", "Bluetooth" if s.get("is_bluetooth") else "", f"{_num(s, 'period_ms'):.0f} ms steps" if _num(s, "period_ms") else "")),
                    ("out_rate", "Output bitrate", lambda s: _join(_txt(s, "output_rate_str"), "over Bluetooth" if s.get("is_bluetooth") else "")),
                    ("out_codec", "Output codec", lambda s: _txt(s, "output_codec")),
                    ("out_limit", "Bluetooth limit", lambda s: _txt(s, "output_limit_str")),
                    ("out_supports", "Device supports", lambda s: _txt(s, "output_supports")),
                    ("audio_mix", "Windows format", lambda s: _txt(s, "device_mix_str")),
                    ("volume", "Volume", lambda s: f"{_num(s, 'volume'):.0f}%" + (" (muted)" if s.get("muted") else "")),
                ],
            ),
            (
                "Effects",
                [
                    ("meters", "Level", _r_levels),
                    ("spatial", "Surround", lambda s: _AUDIO_MODES.get(str(s.get("audio_output_mode")), "") if _num(s, "track_channels") >= 3 else ""),
                    ("eq_state", "Equalizer", _r_eq),
                    ("compressor", "Compressor", lambda s: _on(s.get("compressor_enabled"))),
                    ("widener", "Stereo widener", _r_widener),
                    ("dsp_flags", "All active", lambda s: _txt(s, "dsp_summary").replace(" | ", " · ") or "None, sound is unchanged"),
                ],
            ),
        ],
    ),
    (
        "System",
        [
            (
                "Screen",
                [
                    ("disp_panel", "Screen", lambda s: _join(_txt(s, "display_model_name"), _txt(s, "display_panel_label"), f"{_num(s, 'display_diagonal_in'):.1f} in" if _num(s, "display_diagonal_in") else "")),
                    ("disp_mode", "Running at", lambda s: f"{int(_num(s, 'display_width'))}x{int(_num(s, 'display_height'))}, {_num(s, 'display_refresh_hz'):.0f} Hz"),
                    ("disp_spec", "Abilities", _r_screen_spec),
                    ("disp_gamut", "Colour range", lambda s: f"{_num(s, 'display_gamut_srgb_pct'):.0f}% of sRGB, {_num(s, 'display_gamut_p3_pct'):.0f}% of P3" if _num(s, "display_gamut_srgb_pct") else ""),
                    ("disp_win", "Windows colour", _r_win_colour),
                ],
            ),
            (
                "File",
                [
                    ("file", "Name", lambda s: _txt(s, "media_filename")),
                    ("container", "Type and size", lambda s: _join(_txt(s, "file_format").split(",")[0].upper(), _bytes(_num(s, "file_size_bytes")))),
                    ("position", "Position", _r_position),
                    ("cache", "Loaded ahead", _r_buffer),
                ],
            ),
            (
                "Computer",
                [
                    ("gpu", "Graphics card", lambda s: _txt(s, "gpu_name")),
                    ("renderer", "Drawn with", lambda s: _join(_txt(s, "vo"), _txt(s, "gpu_api"))),
                    ("proc_cpu", "RVL processor use", lambda s: f"{_num(s, 'proc_cpu_pct'):.1f}%"),
                    ("proc_mem", "RVL memory", lambda s: f"{_num(s, 'proc_ws_mb'):.0f} MB (highest {_num(s, 'proc_peak_ws_mb'):.0f} MB)"),
                    ("sys_mem", "Computer memory", lambda s: f"{_num(s, 'sys_ram_used_gb'):.1f} of {_num(s, 'sys_ram_total_gb'):.1f} GB in use"),
                    ("engines", "Versions", lambda s: _join(f"RVL {s.get('rvl_version') or '-'}", f"mpv {_txt(s, 'mpv_version').split('-')[0]}")),
                ],
            ),
        ],
    ),
]


# --- Verdict --------------------------------------------------------------------------------------


def assess_playback(snap: Snap, recent_drops: int, watched_s: float) -> tuple[str, str, str]:
    """(level, headline, advice) in plain words. *recent_drops* fell in the last 10 seconds."""
    if snap.get("idle", True):
        return "idle", "Nothing is playing", "Open a file to see live numbers."
    if snap.get("paused_for_cache"):
        return "warn", "Waiting for data", "The drive or network is slower than this file needs."
    if snap.get("paused"):
        return "idle", "Paused", "Numbers continue when you press play."
    audio_only = bool(snap.get("is_audio_only"))
    ms, budget = _num(snap, "gpu_frame_ms"), _frame_budget_ms(snap)
    gpu_busy = budget > 0.0 and ms > budget * 0.85
    software = str(snap.get("hwdec") or "no") in ("no", "none", "sw", "")
    if not audio_only and recent_drops >= 3:
        if gpu_busy:
            advice = "The graphics card can't keep up. Pick a lighter upscaling preset in Effects."
        elif software:
            advice = "The processor is decoding this video. Turn on hardware decoding in Preferences."
        else:
            advice = "Another program may be using the graphics card or the drive."
        return "bad", f"Dropped {recent_drops} frames in the last {_RECENT_S:.0f} seconds", advice
    if str(snap.get("clip_status")) == "CLIP":
        return "warn", "The sound is too loud and distorts", "Lower the preamp or the boosted equalizer bands."
    if not audio_only and watched_s > 3.0 and abs(_num(snap, "avsync_ms")) > 80.0:
        return "warn", f"Picture and sound are {abs(_num(snap, 'avsync_ms')):.0f} ms apart", "This often settles in a moment. If not, pause and play again."
    if not audio_only and gpu_busy:
        return "warn", "Playing, but close to the limit", f"The graphics card uses {ms / budget * 100.0:.0f}% of the time it has for each frame."
    if audio_only:
        return "good", "Playing normally", "Sound is reaching the device without gaps."
    if recent_drops:
        return "good", "Playing smoothly", f"{recent_drops} frame{'s' if recent_drops > 1 else ''} dropped in the last {_RECENT_S:.0f} seconds, too few to notice."
    return "good", "Playing smoothly", "No dropped frames just now."


# --- Widgets --------------------------------------------------------------------------------------


class _Graph(QWidget):
    """One small live graph: name, current value and the last minute. Hover reads any point."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(66)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.title = ""
        self.fmt: Callable[[float], str] = lambda v: f"{v:.1f}"
        self.limit = 0.0
        self.limit_text = ""
        self.floor_top = 1.0
        self.bars = False
        self.values: deque[float | None] = deque(maxlen=_HISTORY)
        self._hover_x: float | None = None

    def push(self, value: float | None) -> None:
        self.values.append(value)
        self.update()

    def clear(self) -> None:
        self.values.clear()
        self.update()

    def _plot(self) -> QRectF:
        return QRectF(9, 27, self.width() - 18, self.height() - 34)

    def _x(self, index: int, plot: QRectF) -> float:
        """Newest sample at the right edge."""
        back = len(self.values) - 1 - index
        return plot.right() - back * plot.width() / (_HISTORY - 1)

    def hover_index(self) -> int | None:
        if self._hover_x is None or not self.values:
            return None
        plot = self._plot()
        back = round((plot.right() - self._hover_x) / (plot.width() / (_HISTORY - 1)))
        return max(0, min(len(self.values) - 1, len(self.values) - 1 - back))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 13))
        p.drawRoundedRect(QRectF(self.rect()), 9, 9)

        plot = self._plot()
        hover = self.hover_index()
        known = [v for v in self.values if v is not None]
        shown = self.values[hover] if hover is not None else (self.values[-1] if self.values else None)
        label = self.title
        if hover is not None and hover != len(self.values) - 1:
            label = f"{round((len(self.values) - 1 - hover) * 0.5)} s ago"
        p.setFont(ui_font(11))
        p.setPen(QColor(_INK_2))
        p.drawText(QRectF(9, 5, self.width() - 18, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
        p.setFont(ui_font(12, 600, tabular=True))
        p.setPen(QColor(_INK))
        p.drawText(QRectF(9, 5, self.width() - 18, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "–" if shown is None else self.fmt(shown))
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())
        if not known:
            return

        top = max(self.floor_top, max(known) * 1.15, self.limit * 1.1)

        def y_of(v: float) -> float:
            return plot.bottom() - max(0.0, min(1.0, v / top)) * plot.height()

        if self.limit > 0.0:
            y = y_of(self.limit)
            pen = QPen(QColor(_WARN), 1, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setFont(ui_font(9))
            p.setPen(QColor(_INK_2))
            p.drawText(QRectF(plot.left(), y + 1, plot.width(), 12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self.limit_text)

        if self.bars:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(_BAD))
            for i, v in enumerate(self.values):
                if v:
                    x = self._x(i, plot)
                    p.drawRoundedRect(QRectF(x - 1.5, y_of(v), 3, plot.bottom() - y_of(v)), 1.5, 1.5)
        else:
            path, pen_down = QPainterPath(), False
            for i, v in enumerate(self.values):
                if v is None:
                    pen_down = False
                    continue
                pt = QPointF(self._x(i, plot), y_of(v))
                path.lineTo(pt) if pen_down else path.moveTo(pt)
                pen_down = True
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(small_text(_LINE)), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
        if hover is not None:
            x = self._x(hover, plot)
            p.setPen(QPen(QColor(255, 255, 255, 90), 1))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            if shown is not None and not self.bars:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(_INK))
                p.drawEllipse(QPointF(x, y_of(shown)), 3.5, 3.5)

    def mouseMoveEvent(self, event) -> None:
        self._hover_x = event.position().x()
        self.update()

    def leaveEvent(self, _event) -> None:
        self._hover_x = None
        self.update()


class _Page(QWidget):
    """Rows of one tab. Rows with nothing to say are hidden."""

    def __init__(self, sections: list[tuple[str, list[Row]]], fields: dict[str, QLabel]) -> None:
        super().__init__()
        self._rows: list[tuple[QLabel, QLabel, Callable[[Snap], str]]] = []
        self._sections: list[tuple[QLabel, list[QLabel]]] = []
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(8)
        grid = QGridLayout()
        grid.setContentsMargins(4, 0, 4, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        grid.setColumnMinimumWidth(0, 112)
        grid.setColumnStretch(1, 1)
        line = 0
        for title, rows in sections:
            values: list[QLabel] = []
            if title:
                head = QLabel(title)
                head.setObjectName("StatsSection")
                head.setContentsMargins(0, 8 if line else 0, 0, 1)
                grid.addWidget(head, line, 0, 1, 2)
                self._sections.append((head, values))
                line += 1
            for key, label, getter in rows:
                k, v = QLabel(label), QLabel("")
                k.setObjectName("StatsKey")
                v.setObjectName("StatsValue")
                v.setWordWrap(True)
                v.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                grid.addWidget(k, line, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(v, line, 1, Qt.AlignmentFlag.AlignTop)
                fields[key] = v
                values.append(v)
                self._rows.append((k, v, getter))
                line += 1
        self.box.addLayout(grid)
        self.box.addStretch(1)

    def refresh(self, snap: Snap) -> bool:
        """Update the texts. True when the height may have changed."""
        changed = False
        for k, v, getter in self._rows:
            try:
                text = getter(snap)
            except Exception:
                text = ""
            if text != v.text():
                changed = changed or len(text) > 40 or len(v.text()) > 40
                v.setText(text)
            if k.isHidden() != (not text):
                k.setVisible(bool(text))
                v.setVisible(bool(text))
                changed = True
        for head, values in self._sections:
            head.setVisible(any(not v.isHidden() for v in values))
        return changed

    def as_text(self) -> list[str]:
        return [f"{k.text()}: {v.text()}" for k, v, _ in self._rows if v.text()]


class StatsOverlayWidget(QWidget):
    """Movable panel over the video. Clicking it never takes the keyboard away from the player."""

    close_requested = Signal()
    codec_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._last_snapshot: Snap = {}
        self._last_area: QRect | None = None
        self._always_on_top = False
        self._offset = QPoint(_MARGIN, _MARGIN)  # where the user dragged the panel, from the video's corner
        self._drag_from: QPoint | None = None
        self._last_sample = 0.0
        self._media = ""
        self._started = 0.0
        self._last_drops = 0
        self._drops: deque[tuple[float, int]] = deque()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame()
        self.card.setObjectName("StatsOverlayCard")
        self.restyle()
        root.addWidget(self.card)
        col = QVBoxLayout(self.card)
        col.setContentsMargins(14, 11, 14, 12)
        col.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(9)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self.lbl_verdict = QLabel("")
        self.lbl_verdict.setObjectName("StatsHead")
        self.btn_copy = QPushButton("Copy")
        self.btn_copy.setToolTip("Copy all the numbers as text")
        self.btn_copy.clicked.connect(self.copy_all)
        self.btn_close = QPushButton()
        self.btn_close.setIcon(line_icon("close", 14, _INK_2))
        self.btn_close.setToolTip("Close (Ctrl+Shift+I)")
        self.btn_close.setAccessibleName("Close Stats for Nerds")
        self.btn_close.clicked.connect(self.close_requested)
        head.addWidget(self.dot)
        head.addWidget(self.lbl_verdict, 1)
        head.addWidget(self.btn_copy)
        head.addWidget(self.btn_close)
        col.addLayout(head)
        self.lbl_advice = QLabel("")
        self.lbl_advice.setObjectName("StatsAdvice")
        self.lbl_advice.setWordWrap(True)
        col.addWidget(self.lbl_advice)

        tabs = QHBoxLayout()
        tabs.setSpacing(3)
        self.tab_buttons: list[QPushButton] = []
        self.pages = QStackedWidget()
        self._fields: dict[str, QLabel] = {}
        self._pages: list[_Page] = []
        for i, (name, sections) in enumerate(_PAGES):
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.clicked.connect(lambda _c=False, n=i: self.show_page(n))
            tabs.addWidget(btn)
            self.tab_buttons.append(btn)
            page = _Page(sections, self._fields)
            page.setObjectName("StatsBody")
            self._pages.append(page)
            self.pages.addWidget(page)
        tabs.addStretch(1)
        col.addLayout(tabs)

        graph_box = QWidget()
        grid = QGridLayout(graph_box)
        grid.setContentsMargins(0, 0, 0, 2)
        grid.setSpacing(7)
        self.graphs = [_Graph() for _ in range(4)]
        for i, g in enumerate(self.graphs):
            grid.addWidget(g, i // 2, i % 2)
        self._pages[0].box.insertWidget(0, graph_box)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(self.pages)
        col.addWidget(self.scroll, 1)
        self.btn_codec = QPushButton("Detect Bluetooth codec")
        self.btn_codec.setObjectName("StatsAction")
        self.btn_codec.setToolTip("Ask Windows which codec and bitrate your Bluetooth device uses")
        self.btn_codec.clicked.connect(self.codec_requested)
        sound = self._pages[[name for name, _ in _PAGES].index("Sound")]
        sound.box.insertWidget(1, self.btn_codec, 0, Qt.AlignmentFlag.AlignLeft)
        for w in (self, *self.findChildren(QPushButton)):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tab_buttons[0].setChecked(True)
        self._setup_graphs(False)
        self.update_snapshot({})
        self.show_page(0)

    # --- Graphs ---

    def _setup_graphs(self, audio_only: bool) -> None:
        self._graphs_audio = audio_only
        a, b, c, d = self.graphs
        for g in self.graphs:
            g.clear()
            g.limit, g.bars = 0.0, False
        if audio_only:
            a.title, a.fmt, a.floor_top = "Sound data", lambda v: _bitrate(v * 1000.0) or "0 kbps", 64.0
            b.title, b.fmt, b.floor_top = "Loaded ahead", lambda v: f"{v:.0f} s", 10.0
        else:
            a.title, a.fmt, a.floor_top = "Graphics time per frame", lambda v: f"{v:.1f} ms", 4.0
            b.title, b.fmt, b.floor_top, b.bars = "Dropped frames", lambda v: f"{v:.0f}", 3.0, True
        c.title, c.fmt, c.floor_top = ("RVL memory", lambda v: f"{v:.0f} MB", 400.0) if audio_only else ("Video data", lambda v: _bitrate(v * 1e6) or "0 kbps", 1.0)
        d.title, d.fmt, d.floor_top = "Processor use", lambda v: f"{v:.0f}%", 20.0

    def _sample(self, snap: Snap) -> None:
        """Feed the graphs and the count of recent drops, once per tick and only while playing."""
        now = time.monotonic()
        audio_only = bool(snap.get("is_audio_only"))
        media = str(snap.get("media_path") or "")
        drops = int(_num(snap, "drops") + _num(snap, "vo_drops"))
        if media != self._media or audio_only != self._graphs_audio:
            self._media, self._started, self._last_drops = media, now, drops
            self._drops.clear()
            self._setup_graphs(audio_only)
        if snap.get("idle", True) or now - self._last_sample < _SAMPLE_GAP_S:
            return
        self._last_sample = now
        # Seeking and the first second throw frames away on purpose.
        new = 0 if (snap.get("seeking") or now - self._started < 1.5) else max(0, drops - self._last_drops)
        self._last_drops = drops
        if snap.get("paused"):
            return
        self._drops.append((now, new))
        while self._drops and now - self._drops[0][0] > _RECENT_S:
            self._drops.popleft()
        a, b, c, d = self.graphs
        if audio_only:
            a.push(_num(snap, "track_bitrate_bps") / 1000.0 or None)
            b.push(_num(snap, "demuxer_cache_duration_s"))
            c.push(_num(snap, "proc_ws_mb") or None)
        else:
            a.limit = _frame_budget_ms(snap)
            a.limit_text = f"limit {a.limit:.0f} ms"
            a.push(_num(snap, "gpu_frame_ms") or None)
            b.push(float(new))
            c.push(_num(snap, "video_bitrate_bps") / 1e6 or None)
        d.push(_num(snap, "proc_cpu_pct"))

    # --- Content ---

    def show_page(self, index: int) -> None:
        self.tab_buttons[index].setChecked(True)
        self.pages.setCurrentIndex(index)
        self.scroll.verticalScrollBar().setValue(0)
        self._reflow()

    def restyle(self) -> None:
        """Card colours of the colour palette in use; the good / warning / bad colours never change."""
        self.card.setStyleSheet(
            f"""
            QFrame#StatsOverlayCard {{ background-color: {surface("rgba(13, 15, 21, 214)", over_video=True)}; border: none; border-radius: 14px; }}
            QLabel {{ background: transparent; border: none; color: {_INK}; font-size: 12px; }}
            QLabel#StatsHead {{ font-size: 14px; font-weight: 600; }}
            QLabel#StatsAdvice, QLabel#StatsKey {{ color: {_INK_2}; }}
            QLabel#StatsSection {{ font-weight: 600; }}
            QPushButton {{ background: transparent; border: none; border-radius: 8px; color: {_INK_2}; font-size: 12px; padding: 5px 11px; min-height: 0; }}
            QPushButton:hover {{ background: rgba(255,255,255,24); color: {_INK}; }}
            QPushButton#StatsAction {{ background: rgba(255,255,255,26); color: {_INK}; }}
            QPushButton#StatsAction:hover {{ background: rgba(255,255,255,44); }}
            QPushButton:checked {{ background: rgba(255,255,255,34); color: {_INK}; font-weight: 600; }}
            QScrollArea, QStackedWidget, QWidget#StatsBody {{ background: transparent; border: none; }}
            """
        )
        self.update()

    def update_snapshot(self, snap: Snap) -> None:
        snap = dict(snap or {})
        self._last_snapshot = snap
        self._sample(snap)
        now = time.monotonic()
        recent = sum(n for t, n in self._drops if now - t <= _RECENT_S)
        level, headline, advice = assess_playback(snap, recent, now - self._started)
        if headline != self.lbl_verdict.text() or advice != self.lbl_advice.text():
            self.lbl_verdict.setText(headline)
            self.lbl_advice.setText(advice)
            self.dot.setStyleSheet(f"background: {_LEVEL_COLORS[level]}; border-radius: 5px;")
        show_codec = bool(snap.get("is_bluetooth"))
        label = "Read the codec again" if snap.get("output_codec_known") else "Detect Bluetooth codec"
        if self.btn_codec.text() != label:
            self.btn_codec.setText(label)
        if self.btn_codec.isHidden() == show_codec:
            self.btn_codec.setVisible(show_codec)
            self._reflow()
        changed = [page.refresh(snap) for page in self._pages]
        if changed[self.pages.currentIndex()]:
            self._reflow()

    def as_text(self) -> str:
        lines = ["RVL Stats for Nerds", f"{self.lbl_verdict.text()}. {self.lbl_advice.text()}"]
        for (name, _), page in zip(_PAGES, self._pages, strict=True):
            lines += ["", name, *page.as_text()]
        return "\n".join(lines)

    def copy_all(self) -> None:
        QGuiApplication.clipboard().setText(self.as_text())
        self.btn_copy.setText("Copied")

    # --- Window ---

    def set_always_on_top(self, ontop: bool) -> None:
        want = bool(ontop)
        if want == self._always_on_top:
            return
        self._always_on_top = want
        was_vis = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, want)
        if was_vis:
            self.show()

    def position_over_area(self, area_global: QRect) -> None:
        if area_global.width() > 0 and area_global.height() > 0 and area_global != self._last_area:
            self._last_area = QRect(area_global)
            self._reflow()

    def _reflow(self) -> None:
        area = self._last_area or QRect(0, 0, 1280, 720)
        width = max(320, min(_WIDTH, area.width() - 2 * _MARGIN))
        inner = width - 28
        page = self._pages[self.pages.currentIndex()]
        page.box.invalidate()
        body = max(page.box.heightForWidth(inner) if page.box.hasHeightForWidth() else 0, page.box.minimumSize().height())
        self.pages.setFixedHeight(body)  # or the tallest tab makes every tab scroll
        self.lbl_advice.setFixedHeight(self.lbl_advice.heightForWidth(inner))
        rows = self.card.layout()
        chrome = sum(rows.itemAt(i).sizeHint().height() for i in (0, 2)) + self.lbl_advice.height() + 3 * rows.spacing() + 23
        height = min(chrome + body + 2, max(160, area.height() - 2 * _MARGIN))
        x = max(0, min(self._offset.x(), area.width() - width))
        y = max(0, min(self._offset.y(), area.height() - height))
        target = QRect(area.x() + x, area.y() + y, width, height)
        if self.geometry() != target:
            self.setFixedSize(target.size())
            self.move(target.topLeft())

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_from = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_from is not None and self._last_area is not None:
            self._offset = event.globalPosition().toPoint() - self._drag_from - self._last_area.topLeft()
            self._reflow()

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_from = None
        self._offset = self.pos() - self._last_area.topLeft() if self._last_area is not None else self._offset

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.btn_copy.setText("Copy")
        apply_overlay_dwm_backdrop(
            int(self.winId()),
            dark=True,
            mode="acrylic",
            corner="round",
            tint_abgr=0x3C101218,
            enabled=os_prefers_transparency(),
            extend_frame=False,
        )
        self._reflow()
        apply_rounded_window_region(int(self.winId()), self.width(), self.height(), 14.0, self.devicePixelRatioF())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), 14.0, self.devicePixelRatioF())
