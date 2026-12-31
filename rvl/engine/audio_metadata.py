"""In-process PyAV metadata, cover art, dominant palette, waveform/spectrum, and LRC/USLT lyrics engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
import re
from typing import Any

_COVER_FILENAMES = (
    "cover.jpg",
    "cover.png",
    "cover.webp",
    "folder.jpg",
    "folder.png",
    "front.jpg",
    "front.png",
    "album.jpg",
    "album.png",
)

_LRC_LINE_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_WORD_TAG_RE = re.compile(r"<(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?>")
_META_TAG_RE = re.compile(r"^\[([a-zA-Z]+):(.*?)\]\s*$")
_DUET_TAG_RE = re.compile(
    r"^\s*(?:"
    r"[\[{](?:v|voice|agent)\s*([12]|bg)[\]}]"
    r"|<(?:v|voice)\s*([^>]+)>"
    r"|(?:v|voice|agent)\s*([12]|bg)\s*[:\-]"
    r")\s*",
    re.IGNORECASE,
)


def _strip_duet_tag(text: str, speaker_map: dict[str, str]) -> tuple[str, str, str]:
    """Extract voice agent ('v1'|'v2'|'bg'|'') and optional singer label while stripping prefix cleanly."""
    clean = text or ""
    voice = ""
    singer = ""
    for _ in range(3):
        m = _DUET_TAG_RE.match(clean)
        if not m:
            break
        num_g = m.group(1) or m.group(3)
        named_g = m.group(2)
        if num_g:
            tok = num_g.strip().lower()
            voice = "bg" if tok == "bg" else f"v{tok}"
        elif named_g:
            raw_s = named_g.strip()
            low_s = raw_s.lower()
            if low_s in ("1", "v1", "voice 1", "agent 1"):
                voice = voice or "v1"
            elif low_s in ("2", "v2", "voice 2", "agent 2"):
                voice = voice or "v2"
            elif low_s in ("bg", "backing", "chorus"):
                voice = voice or "bg"
            else:
                if raw_s not in speaker_map:
                    # Preserve an explicit v1/v2 tag from the same line (e.g. 'v2: <v SZA>')
                    speaker_map[raw_s] = voice if voice in ("v1", "v2", "bg") else ("v1" if len(speaker_map) % 2 == 0 else "v2")
                voice = speaker_map[raw_s]
                singer = raw_s
        clean = clean[m.end() :]
    return clean.strip(), voice, singer


@dataclass(frozen=True)
class LyricLine:
    time_sec: float
    text: str
    sub_text: str = ""
    words: tuple[tuple[float, str], ...] = ()
    voice: str = ""
    singer_label: str = ""


@dataclass
class ParsedLyrics:
    is_synced: bool = False
    lines: list[LyricLine] = field(default_factory=list)
    plain_text: str = ""
    source: str = ""  # "embedded" | "sidecar" | ""


@dataclass
class AudioDetails:
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    date: str = ""
    genre: str = ""
    track_num: str = ""
    isrc: str = ""
    duration_sec: float = 0.0
    bitrate_bps: int = 0
    sample_rate: int = 0
    bits_per_sample: int = 0
    channels: int = 0
    codec: str = ""
    cover_bytes: bytes | None = None
    lyrics: ParsedLyrics = field(default_factory=ParsedLyrics)
    replaygain_track_db: float | None = None


def _parse_ts(minutes: str, seconds: str, frac: str | None) -> float:
    ms = int(frac.ljust(3, "0")[:3]) if frac else 0
    return int(minutes) * 60.0 + int(seconds) + (ms / 1000.0)


def parse_lyrics(raw_text: str, source: str = "embedded") -> ParsedLyrics:
    """Parse LRC (standard & enhanced <mm:ss.xx>) or plain unsynced lyrics cleanly."""
    clean_raw = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean_raw:
        return ParsedLyrics()

    offset_sec = 0.0
    timed_entries: list[tuple[float, str, tuple[tuple[float, str], ...], str, str]] = []
    plain_fallback: list[tuple[str, str, str]] = []
    speaker_map: dict[str, str] = {}

    for raw_line in clean_raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        meta_m = _META_TAG_RE.match(line)
        if meta_m and not line[1:2].isdigit():
            tag_k = meta_m.group(1).lower()
            tag_v = meta_m.group(2).strip()
            if tag_k == "offset":
                try:
                    offset_sec = float(tag_v) / 1000.0
                except ValueError:
                    pass
            continue

        matches = list(_LRC_LINE_TAG_RE.finditer(line))
        if not matches:
            p_clean, p_voice, p_singer = _strip_duet_tag(line, speaker_map)
            if p_clean:
                plain_fallback.append((p_clean, p_voice, p_singer))
            continue

        # Support multi-timestamp chorus lines like [00:12.00][01:45.00]Text
        body_raw = line[matches[-1].end() :].strip()
        body_raw, line_voice, line_singer = _strip_duet_tag(body_raw, speaker_map)
        # Also allow tag before first timestamp like v2: [00:12.00]Text
        pre_tag_region = line[: matches[0].start()].strip()
        if pre_tag_region and not line_voice:
            _, line_voice, line_singer = _strip_duet_tag(pre_tag_region, speaker_map)

        # Check Enhanced LRC word timing (<mm:ss.xx>Word ...)
        word_matches = list(_WORD_TAG_RE.finditer(body_raw))
        words: list[tuple[float, str]] = []
        if word_matches:
            for idx, wm in enumerate(word_matches):
                wt = max(0.0, _parse_ts(wm.group(1), wm.group(2), wm.group(3)) - offset_sec)
                w_start = wm.end()
                w_end = word_matches[idx + 1].start() if idx + 1 < len(word_matches) else len(body_raw)
                chunk = body_raw[w_start:w_end]
                if idx == 0 and chunk:
                    c_stripped, c_voice, c_singer = _strip_duet_tag(chunk, speaker_map)
                    if c_voice and not line_voice:
                        line_voice = c_voice
                    if c_singer and not line_singer:
                        line_singer = c_singer
                    chunk = c_stripped + (" " if chunk.endswith(" ") and not c_stripped.endswith(" ") else "")
                if chunk:
                    words.append((wt, chunk))
            body_clean = _WORD_TAG_RE.sub("", body_raw)
            body_clean, b_voice, b_singer = _strip_duet_tag(body_clean, speaker_map)
            line_voice = line_voice or b_voice
            line_singer = line_singer or b_singer
        else:
            body_clean = body_raw

        for m in matches:
            ts = max(0.0, _parse_ts(m.group(1), m.group(2), m.group(3)) - offset_sec)
            timed_entries.append((ts, body_clean or "♪", tuple(words), line_voice, line_singer))

    if timed_entries:
        timed_entries.sort(key=lambda x: x[0])
        merged: list[LyricLine] = []
        for ts, txt, wds, vc, sgr in timed_entries:
            if merged and abs(ts - merged[-1].time_sec) <= 0.025 and not merged[-1].sub_text:
                if txt and txt != "♪" and txt != merged[-1].text:
                    prev = merged[-1]
                    merged[-1] = LyricLine(
                        prev.time_sec,
                        prev.text,
                        sub_text=txt,
                        words=prev.words,
                        voice=prev.voice or vc,
                        singer_label=prev.singer_label or sgr,
                    )
                    continue
            merged.append(LyricLine(time_sec=ts, text=txt, words=wds, voice=vc, singer_label=sgr))
        plain = "\n".join(ln.text for ln in merged if ln.text and ln.text != "♪")
        return ParsedLyrics(is_synced=True, lines=merged, plain_text=plain, source=source)

    lines = [LyricLine(time_sec=0.0, text=txt, voice=vc, singer_label=sgr) for txt, vc, sgr in plain_fallback]
    plain = "\n".join(ln.text for ln in lines)
    return ParsedLyrics(is_synced=False, lines=lines, plain_text=plain, source=source)


def find_sidecar_lyrics_path(media_path: str) -> Path | None:
    """Locate sibling .lrc or .elrc file matching the audio/video track stem."""
    p = Path(media_path)
    if not p.is_file():
        return None
    for ext in (".elrc", ".lrc"):
        cand = p.with_suffix(ext)
        if cand.is_file():
            return cand
    return None


def find_folder_cover_art(media_path: str) -> Path | None:
    p = Path(media_path)
    parent = p if p.is_dir() else p.parent
    if not parent.is_dir():
        return None
    for name in _COVER_FILENAMES:
        cand = parent / name
        if cand.is_file():
            return cand
    return None


def _extract_lyrics_from_metadata(meta_lower: dict[str, str]) -> str:
    for key in ("lyrics", "unsyncedlyrics", "uslt", "©lyr", "\xa9lyr", "----:com.apple.itunes:lyrics", "ldes"):
        val = meta_lower.get(key)
        if val and val.strip():
            return val
    for k, v in meta_lower.items():
        if ("lyric" in k or "uslt" in k or "sylt" in k) and v and v.strip():
            return v
    return ""


def _parse_replaygain_db(raw: str) -> float | None:
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*dB", raw or "", re.IGNORECASE)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def extract_audio_details(media_path: str, *, include_cover: bool = True) -> AudioDetails:
    """Extract metadata, attached cover art bytes, stream audio specs, and lyrics via in-process PyAV."""
    details = AudioDetails()
    if not media_path:
        return details
    p = Path(media_path)
    if not p.is_file():
        return details

    meta_lower: dict[str, str] = {}
    try:
        import av  # type: ignore

        with av.open(str(p)) as container:
            if container.duration:
                details.duration_sec = float(container.duration) / 1_000_000.0
            if container.bit_rate:
                details.bitrate_bps = int(container.bit_rate)

            for k, v in (container.metadata or {}).items():
                if v is not None:
                    meta_lower[str(k).strip().lower()] = str(v)

            for ast in container.streams.audio:
                for k, v in (ast.metadata or {}).items():
                    if v is not None and str(k).strip().lower() not in meta_lower:
                        meta_lower[str(k).strip().lower()] = str(v)
                from rvl.engine.track_formatter import is_lossless_audio_codec

                cc = ast.codec_context
                details.codec = str(cc.name or "")
                details.sample_rate = int(cc.sample_rate or 0)
                details.channels = int(cc.channels or 0)
                if ast.bit_rate:
                    details.bitrate_bps = details.bitrate_bps or int(ast.bit_rate)
                c_low = details.codec.strip().lower()
                fmt_name = str(getattr(cc.format, "name", "") or "").lower()
                if is_lossless_audio_codec(c_low):
                    if getattr(cc, "bits_per_raw_sample", 0):
                        details.bits_per_sample = int(cc.bits_per_raw_sample)
                    elif c_low.startswith("pcm_"):
                        for tok, b in (("u8", 8), ("s16", 16), ("s24", 24), ("s32", 32), ("f32", 32), ("f64", 64)):
                            if tok in c_low:
                                details.bits_per_sample = b
                                break
                    elif getattr(cc, "bits_per_coded_sample", 0) in (8, 16, 20, 24, 32):
                        details.bits_per_sample = int(cc.bits_per_coded_sample)
                    elif "s16" in fmt_name:
                        details.bits_per_sample = 16
                    elif "s24" in fmt_name:
                        details.bits_per_sample = 24
                    elif "s32" in fmt_name:
                        # FLAC/ALAC 24-bit decodes into 32-bit integer planar frames when raw bit depth isn't exposed
                        details.bits_per_sample = 24
                break

            if include_cover:
                for vst in container.streams:
                    if vst.type == "video" and getattr(vst.disposition, "attached_pic", False):
                        try:
                            pkt = vst.attached_pic
                            if pkt is not None and bytes(pkt):
                                details.cover_bytes = bytes(pkt)
                                break
                        except Exception:
                            pass
                if details.cover_bytes is None:
                    # Fallback read first attached_pic packet if property empty
                    for vst in container.streams:
                        if vst.type == "video" and getattr(vst.disposition, "attached_pic", False):
                            try:
                                for packet in container.demux(vst):
                                    raw_b = bytes(packet)
                                    if raw_b:
                                        details.cover_bytes = raw_b
                                        break
                            except Exception:
                                pass
                        if details.cover_bytes:
                            break
    except Exception:
        pass

    details.title = meta_lower.get("title") or p.stem
    details.artist = meta_lower.get("artist") or meta_lower.get("album_artist") or meta_lower.get("albumartist") or ""
    details.album = meta_lower.get("album") or ""
    details.album_artist = meta_lower.get("album_artist") or meta_lower.get("albumartist") or ""
    details.date = meta_lower.get("date") or meta_lower.get("year") or ""
    details.genre = meta_lower.get("genre") or ""
    details.track_num = meta_lower.get("track") or meta_lower.get("tracknumber") or ""
    details.isrc = meta_lower.get("isrc") or ""
    details.replaygain_track_db = _parse_replaygain_db(meta_lower.get("replaygain_track_gain", ""))

    # Lyrics resolution: embedded tag -> sidecar .elrc/.lrc
    raw_lyrics = _extract_lyrics_from_metadata(meta_lower)
    if raw_lyrics:
        details.lyrics = parse_lyrics(raw_lyrics, source="embedded")
    else:
        sidecar = find_sidecar_lyrics_path(media_path)
        if sidecar is not None:
            try:
                txt = sidecar.read_text(encoding="utf-8", errors="replace")
                details.lyrics = parse_lyrics(txt, source="sidecar")
            except OSError:
                pass

    # Cover art fallback to folder artwork if requested
    if include_cover and details.cover_bytes is None:
        folder_art = find_folder_cover_art(media_path)
        if folder_art is not None:
            try:
                details.cover_bytes = folder_art.read_bytes()
            except OSError:
                pass

    return details


def extract_dominant_palette(image_bytes: bytes | None) -> tuple[str, str, str]:
    """Return dark-UI safe (top_hex, bottom_hex, accent_hex) extracted from cover art."""
    default_palette = ("#161F30", "#090D14", "#38BDF8")
    if not image_bytes:
        return default_palette
    try:
        import numpy as np
        from PIL import Image

        img = Image.open(BytesIO(image_bytes)).convert("RGB").resize((24, 24), Image.Resampling.BILINEAR)
        arr = np.asarray(img, dtype=np.float32).reshape(-1, 3)
        # Compute mean vivid color (bias toward saturated pixels for accent)
        mx = arr.max(axis=1)
        mn = arr.min(axis=1)
        sat = (mx - mn) / np.maximum(1.0, mx)
        bright_mask = (mx > 45.0) & (mx < 245.0)
        weights = np.where(bright_mask, 0.25 + sat * 2.5, 0.05)
        avg = (arr * weights[:, None]).sum(axis=0) / max(1e-5, weights.sum())
        r, g, b = float(avg[0]), float(avg[1]), float(avg[2])

        # Deepen for smooth ambient backdrop (preserve readability for light typography)
        top_c = (int(max(10, min(68, r * 0.34))), int(max(12, min(68, g * 0.34))), int(max(16, min(78, b * 0.38))))
        bot_c = (int(max(6, min(32, r * 0.14))), int(max(7, min(32, g * 0.14))), int(max(10, min(38, b * 0.17))))
        # Vibrant lifted accent color
        boost = 215.0 / max(100.0, max(r, g, b))
        acc_c = (
            int(max(95, min(250, r * boost))),
            int(max(95, min(250, g * boost))),
            int(max(115, min(255, b * boost))),
        )
        return (
            f"#{top_c[0]:02x}{top_c[1]:02x}{top_c[2]:02x}",
            f"#{bot_c[0]:02x}{bot_c[1]:02x}{bot_c[2]:02x}",
            f"#{acc_c[0]:02x}{acc_c[1]:02x}{acc_c[2]:02x}",
        )
    except Exception:
        return default_palette


def extract_palette_blobs(image_bytes: bytes | None) -> list[str]:
    """Extract 4 vivid quadrant colors from album art for drifting Liquid Glass mesh blobs."""
    fallback = ["#FF3D9A", "#7C3AED", "#FF8A3D", "#1D4ED8"]
    if not image_bytes:
        return fallback
    try:
        import numpy as np
        from PIL import Image

        im = Image.open(BytesIO(image_bytes)).convert("RGB").resize((24, 24), Image.Resampling.BILINEAR)
        arr = np.asarray(im, dtype=np.float32)
        quads = (arr[:12, :12], arr[:12, 12:], arr[12:, :12], arr[12:, 12:])
        out: list[str] = []
        for idx, q in enumerate(quads):
            flat = q.reshape(-1, 3)
            mx = flat.max(axis=1)
            mn = flat.min(axis=1)
            sat = (mx - mn) / np.maximum(1.0, mx)
            mask = (mx > 32.0) & (mx < 248.0)
            weights = np.where(mask, 0.25 + sat * 3.0, 0.05)
            avg = (flat * weights[:, None]).sum(axis=0) / max(1e-5, weights.sum())
            r, g, b = float(avg[0]), float(avg[1]), float(avg[2])
            if max(r, g, b) < 70.0:
                out.append(fallback[idx])
                continue
            scale = 225.0 / max(110.0, max(r, g, b))
            rr = int(max(45, min(255, r * scale)))
            gg = int(max(35, min(255, g * scale)))
            bb = int(max(55, min(255, b * scale)))
            out.append(f"#{rr:02x}{gg:02x}{bb:02x}")
        return out
    except Exception:
        return fallback


def extract_waveform_and_loudness(
    media_path: str,
    *,
    bins: int = 96,
    spec_bands: int = 16,
) -> tuple[list[float], list[list[float]], float | None, float | None]:
    """Decode audio quickly in-process via PyAV to produce waveform peaks, compact STFT bands, LUFS est & peak dBFS."""
    p = Path(media_path)
    if not p.is_file():
        return [], [], None, None
    try:
        import av  # type: ignore
        import numpy as np

        chunks: list[Any] = []
        with av.open(str(p)) as container:
            if not container.streams.audio:
                return [], [], None, None
            astream = container.streams.audio[0]
            resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=8000)
            for frame in container.decode(astream):
                for rf in resampler.resample(frame):
                    chunks.append(rf.to_ndarray()[0])
        if not chunks:
            return [], [], None, None

        sig = np.concatenate(chunks).astype(np.float32, copy=False)
        if sig.size < bins:
            return [], [], None, None

        true_peak = float(np.max(np.abs(sig)))
        peak_db = round(20.0 * float(np.log10(max(1e-7, true_peak))), 2)
        rms_all = float(np.sqrt(np.mean(sig * sig)))
        est_lufs = round(20.0 * float(np.log10(max(1e-7, rms_all))) - 0.691, 2)

        slices = np.array_split(sig, bins)
        rms_vals = [float(np.sqrt(np.mean(s * s))) if s.size else 0.0 for s in slices]
        mx = max(rms_vals) or 1.0
        peaks = [round(max(0.08, min(1.0, (v / mx) ** 0.78)), 3) for v in rms_vals]

        # Lightweight log-spaced 16-band STFT envelope synced to waveform bins
        spectrum_rows: list[list[float]] = []
        edges = np.geomspace(2, 256, spec_bands + 1).astype(int)
        for s in slices:
            seg = s[:512]
            if seg.size < 64:
                spectrum_rows.append([0.08] * spec_bands)
                continue
            win = seg * np.hanning(seg.size)
            mag = np.abs(np.fft.rfft(win, n=512))
            bands_row: list[float] = []
            for bi in range(spec_bands):
                lo = int(edges[bi])
                hi = max(lo + 1, int(edges[bi + 1]))
                band_v = float(np.mean(mag[lo:hi])) if lo < len(mag) else 0.0
                bands_row.append(band_v)
            spectrum_rows.append(bands_row)

        flat_max = max((max(row) for row in spectrum_rows), default=1.0) or 1.0
        norm_spec = [
            [round(max(0.06, min(1.0, (v / flat_max) ** 0.65)), 2) for v in row]
            for row in spectrum_rows
        ]
        return peaks, norm_spec, est_lufs, peak_db
    except Exception:
        return [], [], None, None
