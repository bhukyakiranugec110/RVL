"""Audio/stream metadata probing (non-blocking ffprobe) & rich channel/bitrate/sample-rate labels."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.engine.dll_loader import find_ffmpeg_executable

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_DOLBY_CODECS = {"ac3", "eac3", "truehd"}
_LOSSLESS_CODECS = {"flac", "alac", "truehd", "wavpack", "wv", "ape", "tta", "wmalossless"}

_PCM_FORMAT_BITS: dict[str, int] = {
    "u8": 8,
    "u8p": 8,
    "s16": 16,
    "s16p": 16,
    "s16le": 16,
    "s16be": 16,
    "s24": 24,
    "s24p": 24,
    "s24le": 24,
    "s24be": 24,
    "s32": 32,
    "s32p": 32,
    "s32le": 32,
    "s32be": 32,
}


def _probe_streams_pyav(path: str) -> dict[int, dict[str, Any]]:
    """Fast in-process stream metadata prober using PyAV (avoids spawning ffprobe.exe)."""
    import av  # type: ignore

    out: dict[int, dict[str, Any]] = {}
    audio_streams: list[dict[str, Any]] = []
    non_art_video_streams: list[dict[str, Any]] = []
    with av.open(path) as container:
        for st in container.streams:
            idx = int(getattr(st, "index", -1))
            if idx < 0:
                continue
            cc = st.codec_context
            ctype = str(getattr(st, "type", "") or "")
            codec_name = str(getattr(cc, "name", "") or "").lower()
            profile = str(getattr(st, "profile", "") or getattr(cc, "profile", "") or "")
            tags = dict(st.metadata or {}) if getattr(st, "metadata", None) else {}
            disp_obj = getattr(st, "disposition", None)
            attached_pic = bool(getattr(disp_obj, "attached_pic", False))
            d: dict[str, Any] = {
                "index": idx,
                "codec_type": ctype,
                "codec_name": codec_name,
                "profile": profile,
                "bit_rate": str(getattr(cc, "bit_rate", 0) or "") if int(getattr(cc, "bit_rate", 0) or 0) > 0 else "",
                "disposition": {"attached_pic": 1 if attached_pic else 0},
                "tags": tags,
            }
            if ctype == "audio":
                ch = int(getattr(cc, "channels", 0) or 0)
                lay_obj = getattr(cc, "layout", None)
                lay_name = str(getattr(lay_obj, "name", "") or "")
                sr = int(getattr(cc, "sample_rate", 0) or 0)
                fmt_obj = getattr(cc, "format", None)
                sfmt = str(getattr(fmt_obj, "name", "") or "")
                bprs = int(getattr(cc, "bits_per_raw_sample", 0) or 0)
                bps = int(getattr(cc, "bits_per_coded_sample", 0) or 0)
                d.update(
                    {
                        "channels": ch,
                        "channel_layout": lay_name,
                        "sample_rate": str(sr) if sr > 0 else "",
                        "sample_fmt": sfmt,
                        "bits_per_raw_sample": str(bprs) if bprs > 0 else "",
                        "bits_per_sample": str(bps) if bps > 0 else "",
                    }
                )
                audio_streams.append(d)
            elif ctype == "video":
                d["width"] = int(getattr(cc, "width", 0) or 0)
                d["height"] = int(getattr(cc, "height", 0) or 0)
                if not attached_pic:
                    non_art_video_streams.append(d)
            out[idx] = d
        fmt_br = int(getattr(container, "bit_rate", 0) or 0)
        if len(audio_streams) == 1 and not non_art_video_streams and fmt_br > 0:
            st0 = audio_streams[0]
            if not st0.get("bit_rate"):
                st0["bit_rate"] = str(fmt_br)
                st0["_from_container_bitrate"] = True
    return out


def probe_streams_detailed(path: str) -> dict[int, dict[str, Any]]:
    """Probe stream metadata via fast in-process PyAV (falling back to ffprobe if available)."""
    p = Path(path)
    if not path or not p.is_file():
        return {}
    try:
        res = _probe_streams_pyav(str(p))
        if res:
            return res
    except Exception:
        pass

    ffprobe = find_ffmpeg_executable("ffprobe.exe")
    if not ffprobe or not (Path(ffprobe).is_file()):
        import shutil

        alt = shutil.which("ffprobe")
        if not alt:
            return {}
        ffprobe = alt
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_streams", "-show_format", str(p)],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0 or not proc.stdout:
            return {}
        data = json.loads(proc.stdout)
        out: dict[int, dict[str, Any]] = {}
        audio_streams: list[dict[str, Any]] = []
        non_art_video_streams: list[dict[str, Any]] = []
        for st in data.get("streams") or []:
            idx = st.get("index")
            if isinstance(idx, int):
                out[idx] = st
                ctype = st.get("codec_type")
                if ctype == "audio":
                    audio_streams.append(st)
                elif ctype == "video" and not (st.get("disposition") or {}).get("attached_pic"):
                    non_art_video_streams.append(st)
        fmt_bit_rate = (data.get("format") or {}).get("bit_rate")
        if len(audio_streams) == 1 and not non_art_video_streams and fmt_bit_rate:
            st0 = audio_streams[0]
            if not st0.get("bit_rate"):
                st0["bit_rate"] = fmt_bit_rate
                st0["_from_container_bitrate"] = True
        return out
    except Exception:
        return {}


class _StreamProbeSignals(QObject):
    ready = Signal(str, object)  # media_path, {stream_index: stream_dict}


class StreamProbeWorker(QRunnable):
    """Background worker to fetch detailed audio/video stream metadata for menu display."""

    def __init__(self, media_path: str) -> None:
        super().__init__()
        self.media_path = media_path
        self.signals = _StreamProbeSignals()

    def run(self) -> None:
        streams = probe_streams_detailed(self.media_path)
        self.signals.ready.emit(self.media_path, streams)


def _codec_display_name(codec: str, profile: str = "") -> str:
    c = (codec or "").strip().lower()
    prof = (profile or "").strip()
    pl = prof.lower()
    if c == "ac3":
        return "Dolby Digital"
    if c == "eac3":
        return "Dolby Digital Plus Atmos" if ("atmos" in pl or "joc" in pl) else "Dolby Digital Plus"
    if c == "truehd":
        return "Dolby TrueHD Atmos" if "atmos" in pl else "Dolby TrueHD"
    if c in ("dts", "dca"):
        if "ma" in pl:
            return "DTS-HD MA"
        if "hra" in pl:
            return "DTS-HD HRA"
        if "dts:x" in pl or "dtsx" in pl:
            return "DTS:X"
        if "es" in pl:
            return "DTS-ES"
        return "DTS"
    mapping = {
        "aac": "AAC",
        "flac": "FLAC",
        "opus": "Opus",
        "vorbis": "Vorbis",
        "mp3": "MP3",
        "mp2": "MP2",
        "alac": "ALAC",
        "ape": "APE",
        "wv": "WavPack",
        "wavpack": "WavPack",
        "tta": "TTA",
        "wmalossless": "WMA Lossless",
        "wmav2": "WMA",
        "wmapro": "WMA Pro",
        "mlp": "MLP",
        "dsd_lsbf": "DSD",
        "dsd_msbf": "DSD",
    }
    if c in mapping:
        return mapping[c]
    if c.startswith("pcm_"):
        return "PCM"
    return c.upper() if c else ""


def _channel_layout_label(
    channel_layout: str = "",
    channels: int = 0,
) -> str:
    lay = (channel_layout or "").strip().lower()
    if lay:
        if "7.1" in lay or lay == "unknown8":
            return "7.1"
        if "6.1" in lay or lay == "unknown7":
            return "6.1"
        if "5.1" in lay or lay == "unknown6":
            return "5.1"
        if "2.1" in lay:
            return "2.1"
        if "quad" in lay or "4.0" in lay:
            return "4.0"
        if "stereo" in lay or "downmix" in lay:
            return "Stereo"
        if "mono" in lay:
            return "Mono"
        if not lay.startswith("unknown"):
            return lay.split("(")[0].strip()

    if channels == 1:
        return "Mono"
    if channels == 2:
        return "Stereo"
    if channels == 3:
        return "2.1"
    if channels == 6:
        return "5.1"
    if channels == 7:
        return "6.1"
    if channels == 8:
        return "7.1"
    if channels > 0:
        return f"{channels}ch"
    return ""


def _extract_bps(track: dict[str, Any], ff_stream: dict[str, Any] | None) -> int:
    candidates: list[Any] = []
    if ff_stream:
        candidates.append(ff_stream.get("bit_rate"))
        tags = ff_stream.get("tags") or {}
        if isinstance(tags, dict):
            for k, v in tags.items():
                ku = str(k).upper()
                if ku == "BPS" or ku.startswith("BPS-"):
                    candidates.append(v)
    candidates.append(track.get("demux-bitrate"))
    meta = track.get("metadata") or {}
    if isinstance(meta, dict):
        for k, v in meta.items():
            ku = str(k).upper()
            if ku == "BPS" or ku.startswith("BPS-") or ku == "BITRATE":
                candidates.append(v)
    for val in candidates:
        if val is None or val == "":
            continue
        try:
            n = int(float(val))
            if n > 0:
                return n
        except (TypeError, ValueError):
            pass
    return 0


def _extract_sample_rate(track: dict[str, Any], ff_stream: dict[str, Any] | None) -> int:
    for val in (
        (ff_stream or {}).get("sample_rate"),
        track.get("demux-samplerate"),
    ):
        if val is None or val == "":
            continue
        try:
            n = int(float(val))
            if n > 0:
                return n
        except (TypeError, ValueError):
            pass
    return 0


def format_audio_track_label(
    track: dict[str, Any],
    ff_stream: dict[str, Any] | None = None,
) -> str:
    """Format audio track label showing title/lang, Dolby/channel layout, bitrate, and kHz."""
    tid = track.get("id", "?")
    lang = str(track.get("lang") or "").strip()
    title = str(track.get("title") or "").strip()

    codec = str(
        (ff_stream or {}).get("codec_name")
        or track.get("codec")
        or ""
    ).strip().lower()
    profile = str(
        (ff_stream or {}).get("profile")
        or track.get("decoder-desc")
        or ""
    ).strip()

    channels = int(
        (ff_stream or {}).get("channels")
        or track.get("demux-channel-count")
        or track.get("audio-channels")
        or 0
    )
    layout_raw = str(
        (ff_stream or {}).get("channel_layout")
        or track.get("demux-channels")
        or ""
    )

    codec_label = _codec_display_name(codec, profile)
    ch_label = _channel_layout_label(layout_raw, channels)
    bps = _extract_bps(track, ff_stream)
    sr = _extract_sample_rate(track, ff_stream)

    head = f"Track {tid}"
    if lang:
        head += f" [{lang}]"
    if title:
        head += f" — {title}"

    fmt_parts: list[str] = []
    if codec_label and ch_label:
        fmt_parts.append(f"{codec_label} {ch_label}")
    elif codec_label:
        fmt_parts.append(codec_label)
    elif ch_label:
        fmt_parts.append(ch_label)

    if bps > 0:
        kbps = max(1, int(round(bps / 1000.0)))
        fmt_parts.append(f"{kbps} kbps")
    elif codec in _LOSSLESS_CODECS or codec.startswith("pcm_"):
        fmt_parts.append("Lossless")

    if sr > 0:
        khz = sr / 1000.0
        sr_str = f"{khz:.1f}".rstrip("0").rstrip(".")
        fmt_parts.append(f"{sr_str} kHz")

    if fmt_parts:
        return f"{head}  •  {' • '.join(fmt_parts)}"
    return head


def is_lossless_audio_codec(codec: str) -> bool:
    """Return True only for PCM or lossless audio codecs (never lossy codecs like AAC/EAC3/Opus)."""
    c = (codec or "").strip().lower()
    return bool(c) and (c in _LOSSLESS_CODECS or c.startswith("pcm_"))


def resolve_hdr_display_state(
    cfg: Any,
    is_hdr_content: bool,
    windows_hdr_enabled: bool,
) -> tuple[str, str]:
    """Resolve effective HDR/SDR display state as (short_label, detailed_label)."""
    hdr_mode = (
        cfg
        if isinstance(cfg, str)
        else str(getattr(getattr(cfg, "video", cfg), "hdr_mode", "auto") or "auto")
    )
    if windows_hdr_enabled and hdr_mode != "tonemap":
        if is_hdr_content:
            return ("HDR", "HDR (Native Passthrough)")
        if hdr_mode == "sdr_to_hdr":
            return ("SDR to HDR", "SDR to HDR (Expanded to Real HDR)")
        return ("SDR", "SDR")
    # No HDR signal reaches the screen from here on, so the label must not claim real HDR.
    if hdr_mode == "sdr_to_hdr":
        return ("SDR to HDR", "SDR to HDR (HDR Look on an SDR Signal)")
    if hdr_mode == "passthrough":
        return ("HDR look", "HDR Look on an SDR Signal")
    if is_hdr_content:
        return ("SDR", "SDR (HDR Tone-Mapped)")
    return ("SDR", "SDR")


def format_resolution_bucket(
    width: int,
    height: int,
    is_audio_only: bool = False,
    is_idle: bool = False,
) -> str:
    """Format resolution bucket label for collapsed status badge."""
    if is_idle:
        return "No Media"
    if is_audio_only:
        return "Audio"
    w = int(width or 0)
    h = int(height or 0)
    if w <= 0 or h <= 0:
        return "No Media"
    if w >= 7600 or h >= 4200:
        return "8k"
    if w >= 3800 or h >= 2100:
        return "4k"
    if w >= 2500 or h >= 1400:
        return "1440p"
    if w >= 1900 or h >= 1060:
        return "1080p"
    if w >= 1260 or h >= 700:
        return "720p"
    if h >= 460 and w >= 640:
        return "480p"
    return f"{h}p"


def format_sample_rate_khz(sample_rate_hz: int) -> str:
    """Format sampling frequency as e.g. '48 kHz' or '44.1 kHz', or '-' when unavailable."""
    sr = int(sample_rate_hz or 0)
    if sr <= 0:
        return "-"
    khz = sr / 1000.0
    return f"{khz:.1f}".rstrip("0").rstrip(".") + " kHz"


def extract_audio_bit_depth(
    track: dict[str, Any] | None,
    ff_stream: dict[str, Any] | None = None,
    audio_params: dict[str, Any] | None = None,
) -> int:
    """Return integer bit depth ONLY for PCM/lossless codecs; returns 0 for lossy codecs."""
    codec = str(
        (ff_stream or {}).get("codec_name")
        or (track or {}).get("codec")
        or ""
    ).strip().lower()
    if not is_lossless_audio_codec(codec):
        return 0

    for raw in (
        (ff_stream or {}).get("bits_per_raw_sample"),
        (ff_stream or {}).get("bits_per_sample"),
    ):
        if raw is None or raw == "":
            continue
        try:
            val = int(float(raw))
            if val in (8, 16, 20, 24, 32, 64):
                return val
        except (TypeError, ValueError):
            pass

    if codec.startswith("pcm_"):
        for token, bits in (("u8", 8), ("s16", 16), ("s24", 24), ("s32", 32), ("f32", 32), ("f64", 64)):
            if token in codec:
                return bits
        for fmt in (
            (track or {}).get("format-name"),
            (ff_stream or {}).get("sample_fmt"),
            (audio_params or {}).get("format"),
        ):
            f = str(fmt or "").strip().lower()
            if f in _PCM_FORMAT_BITS:
                return _PCM_FORMAT_BITS[f]
        return 0

    # For compressed lossless (FLAC, ALAC, APE, etc.), NEVER treat post-decode/DSP floatp or padded s32 as 32-bit.
    # Only trust genuine integer sample_fmt from ffprobe stream/track header if bits_per_raw_sample was missing.
    for fmt in (
        (track or {}).get("format-name"),
        (ff_stream or {}).get("sample_fmt"),
    ):
        f = str(fmt or "").strip().lower()
        if f in ("u8", "u8p"):
            return 8
        if f in ("s16", "s16p", "s16le", "s16be"):
            return 16
        if f in ("s24", "s24p", "s24le", "s24be"):
            return 24

    return 0


def _compact_codec_name(codec: str, profile: str = "") -> str:
    c = (codec or "").strip().lower()
    pl = (profile or "").strip().lower()
    if c == "eac3":
        return "EAC3 Atmos" if ("atmos" in pl or "joc" in pl) else "EAC3"
    if c == "ac3":
        return "AC3"
    if c == "truehd":
        return "TrueHD Atmos" if "atmos" in pl else "TrueHD"
    if c in ("dts", "dca"):
        if "ma" in pl:
            return "DTS-HD MA"
        if "hra" in pl:
            return "DTS-HD HRA"
        if "dts:x" in pl or "dtsx" in pl:
            return "DTS:X"
        return "DTS"
    short_map = {
        "aac": "AAC",
        "flac": "FLAC",
        "opus": "Opus",
        "vorbis": "Vorbis",
        "mp3": "MP3",
        "mp2": "MP2",
        "alac": "ALAC",
        "ape": "APE",
        "wv": "WavPack",
        "wavpack": "WavPack",
        "tta": "TTA",
        "wmalossless": "WMA Lossless",
        "wmav2": "WMA",
        "wmapro": "WMA Pro",
        "mlp": "MLP",
    }
    if c in short_map:
        return short_map[c]
    if c.startswith("pcm_"):
        return "PCM"
    return c.upper() if c else ""


def format_compact_audio_track_badge(
    track: dict[str, Any] | None,
    ff_stream: dict[str, Any] | None = None,
    audio_params: dict[str, Any] | None = None,
    is_idle: bool = False,
) -> str:
    """Format field 3 of collapsed status badge: N-bit (lossless/PCM only) or compact track label."""
    if is_idle and not track:
        return "-"
    if not track:
        return "No Audio"

    bits = extract_audio_bit_depth(track, ff_stream, audio_params)
    if bits > 0:
        return f"{bits}-bit"

    codec = str(
        (ff_stream or {}).get("codec_name")
        or track.get("codec")
        or ""
    ).strip().lower()
    profile = str(
        (ff_stream or {}).get("profile")
        or track.get("decoder-desc")
        or ""
    ).strip()
    channels = int(
        (ff_stream or {}).get("channels")
        or track.get("demux-channel-count")
        or track.get("audio-channels")
        or (audio_params or {}).get("channel-count")
        or 0
    )
    layout_raw = str(
        (ff_stream or {}).get("channel_layout")
        or track.get("demux-channels")
        or (audio_params or {}).get("channels")
        or ""
    )
    short_codec = _compact_codec_name(codec, profile)
    ch_label = _channel_layout_label(layout_raw, channels)
    if short_codec and ch_label:
        return f"{short_codec} {ch_label}"
    if short_codec:
        return short_codec
    title = str(track.get("title") or "").strip()
    if title:
        return title[:18]
    lang = str(track.get("lang") or "").strip()
    if lang:
        return lang.upper()
    if ch_label:
        return ch_label
    return "Audio"


def format_collapsed_status_badge(
    resolution_bucket: str,
    hdr_short: str,
    audio_badge: str,
    sample_rate_hz: int,
    has_audio: bool = True,
    is_idle: bool = False,
) -> str:
    """Strictly format the 4-field collapsed badge:
    <Resolution> | <HDR or SDR or SDR to HDR> | <24-bit or 16-bit or selected audio track> | <sampling freq>.
    """
    res = (resolution_bucket or "No Media").replace("|", "/").strip()
    hdr = hdr_short if hdr_short in ("HDR", "HDR look", "SDR", "SDR to HDR") else "SDR"
    aud = (audio_badge or ("-" if is_idle else "No Audio")).replace("|", "/").strip()
    sr = format_sample_rate_khz(sample_rate_hz) if (has_audio and not is_idle) else "-"
    return f"{res} | {hdr} | {aud} | {sr}"


def format_expanded_status_details(snapshot: dict[str, Any]) -> dict[str, str]:
    """Build cleanly separated, live & accurate display lines for the expanded status badge popup."""
    idle = bool(snapshot.get("idle", True))
    dev_name = str(snapshot.get("device_name") or "Default")
    dev_mode = str(snapshot.get("device_mode") or "WASAPI Shared")
    mix_str = str(snapshot.get("device_mix_str") or "")
    is_bt = bool(snapshot.get("is_bluetooth", False))
    bt_note = "  •  before Bluetooth" if is_bt else ""

    if idle:
        hdr_short = str(snapshot.get("hdr_short") or "SDR")
        dev_metrics = "Level: Idle (0 kbps)"
        if mix_str:
            dev_metrics += f"\nDevice Mix: {mix_str}{bt_note}"
        if is_bt:
            dev_metrics += f"\nBluetooth codec: {snapshot.get('output_codec') or 'Unknown'}"
        return {
            "video_line": f"No media loaded  •  HDR Mode: {hdr_short}",
            "video_metrics_line": "Output Bitrate: —",
            "track_line": "No media loaded",
            "track_metrics_line": "Bitrate: —  •  Sample Rate: —",
            "device_line": f"{dev_name} [{dev_mode}]",
            "device_metrics_line": dev_metrics,
        }

    res_str = str(snapshot.get("resolution_str") or snapshot.get("resolution_bucket") or "N/A")
    hdr_detail = str(snapshot.get("hdr_detail") or snapshot.get("hdr_short") or "SDR")
    vcodec_raw = str(snapshot.get("video_codec") or "N/A")
    vcodec_parts = [p.strip() for p in vcodec_raw.split(" / ") if p.strip()]
    vcodec_short = " / ".join(vcodec_parts[:2]) if len(vcodec_parts) >= 2 else vcodec_raw
    fps = float(snapshot.get("fps") or 0.0)
    fps_str = f"  •  {fps:.2f} fps" if fps > 0 else ""
    video_line = f"{res_str}  •  {hdr_detail}" + (f"  •  {vcodec_short}{fps_str}" if not snapshot.get("is_audio_only") else "")
    vbr_bps = float(snapshot.get("video_bitrate_bps") or 0.0)
    vbr_src = str(snapshot.get("video_bitrate_source") or "")
    if snapshot.get("is_audio_only"):
        video_metrics_line = "Output Bitrate: Audio-Only"
    elif vbr_bps > 0.0:
        vbr_txt = f"{vbr_bps / 1_000_000.0:.2f} Mbps" if vbr_bps >= 1_000_000.0 else f"{max(1, int(round(vbr_bps / 1000.0)))} kbps"
        src_tag = f" ({vbr_src})" if vbr_src else ""
        hw_cur = str(snapshot.get("hwdec") or "sw")
        video_metrics_line = f"Output Bitrate: {vbr_txt}{src_tag}  •  Decoder: {hw_cur}"
    else:
        hw_cur = str(snapshot.get("hwdec") or "sw")
        video_metrics_line = f"Output Bitrate: Unavailable  •  Decoder: {hw_cur}"

    track_lbl = str(snapshot.get("track_full_label") or snapshot.get("track_compact_label") or "No audio track")
    track_br = str(snapshot.get("track_bitrate_str") or "Unavailable")
    live_tag = " (live)" if snapshot.get("track_bitrate_is_live") else ""
    track_sr = str(snapshot.get("track_sample_rate_str") or "Unavailable")
    bits = int(snapshot.get("track_bit_depth") or 0)
    depth_str = f"{bits}-bit" if bits > 0 else ("Lossy" if snapshot.get("has_audio_track") else "N/A")
    track_metrics_line = f"Bitrate: {track_br}{live_tag}  •  {track_sr}  •  {depth_str}"

    dev_br = str(snapshot.get("device_bitrate_str") or "Unavailable")
    dev_sr = str(snapshot.get("device_sample_rate_str") or "Unavailable")
    dev_ch = int(snapshot.get("device_channels") or 0)
    dev_bits = int(snapshot.get("device_bits_per_sample") or 0)
    out_fmt = str(snapshot.get("device_out_format") or "").strip()
    fmt_lbl = f"{out_fmt}" if out_fmt and out_fmt != "-" else (f"{dev_bits}-bit" if dev_bits > 0 else "")
    ch_fmt = f"  •  {dev_ch}ch {fmt_lbl}".rstrip() if dev_ch > 0 else ""
    output_active = bool(snapshot.get("output_active", False))
    pk_str = str(snapshot.get("peak_db_str") or "-")
    rms_str = str(snapshot.get("rms_db_str") or "-")
    if output_active and (pk_str != "-" or rms_str != "-"):
        lvl_line = f"Live Level: Peak {pk_str}  •  RMS {rms_str}"
    elif output_active:
        lvl_line = "Live Level: Measuring…"
    elif bool(snapshot.get("paused", False)):
        lvl_line = "Live Level: Paused (0 kbps)"
    else:
        lvl_line = "Live Level: Idle (0 kbps)"

    if is_bt:
        codec = str(snapshot.get("output_codec") or "Unknown")
        lines = [
            lvl_line,
            f"Audio Output Bitrate: {snapshot.get('output_rate_str') or 'Unknown'}",
            f"Bluetooth Codec: {codec}",
            f"RVL to Windows: {dev_br}  •  {dev_sr}{ch_fmt}",
        ]
    else:
        real = str(snapshot.get("output_rate_str") or dev_br)
        if real == dev_br:
            lines = [lvl_line, f"Audio Output Bitrate: {dev_br}  •  {dev_sr}{ch_fmt}"]
        else:
            lines = [lvl_line, f"Audio Output Bitrate: {real}", f"RVL to Windows: {dev_br}  •  {dev_sr}{ch_fmt}"]
        if snapshot.get("output_codec") and output_active:
            lines.append(f"Output Codec: {snapshot['output_codec']}")
    mix_sr = int(snapshot.get("device_mix_rate_hz") or 0)
    dev_sr_hz = int(snapshot.get("device_sample_rate_hz") or 0)
    mix_ch = int(snapshot.get("device_mix_channels") or 0)
    mix_bits = int(snapshot.get("device_mix_bits") or 0)
    mix_differs = (mix_sr > 0 and mix_sr != dev_sr_hz) or (mix_ch > 0 and mix_ch != dev_ch) or (mix_bits > 0 and mix_bits != dev_bits)
    if mix_str and (mix_differs or is_bt or not output_active):
        lines.append(f"Device Mix: {mix_str}{bt_note}")
    dsp = str(snapshot.get("dsp_summary") or "").strip()
    af_n = int(snapshot.get("af_count") or 0)
    if dsp:
        dsp_short = dsp if len(dsp) <= 200 else (dsp[:197] + "…")
        lines.append(f"Active DSP ({af_n}): {dsp_short}")

    return {
        "video_line": video_line,
        "video_metrics_line": video_metrics_line,
        "track_line": track_lbl,
        "track_metrics_line": track_metrics_line,
        "device_line": f"{dev_name} [{dev_mode}]",
        "device_metrics_line": "\n".join(lines),
    }
