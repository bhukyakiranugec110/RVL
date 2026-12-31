"""Offline audio-to-subtitle auto-sync (FFT cross-correlation + FPS drift) and subtitle cue repair/upgrade."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import subprocess
import threading

import numpy as np

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.engine.subtitle_utils import (
    SubtitleSegment,
    parse_microdvd_or_subviewer,
    parse_sami_segments,
    parse_srt_segments,
    parse_ttml_segments,
    read_text_auto_encoding,
    segments_to_srt,
)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 10 ms hop = 100 Hz speech activity envelope (2 hr movie = ~2.9 MB float32)
SAMPLE_RATE = 16000
HOP_SAMPLES = 160  # 10 ms
ENV_HZ = SAMPLE_RATE // HOP_SAMPLES  # 100 Hz

# (label, scale_factor) where new_time = old_time * scale_factor + offset_sec
DRIFT_RATIOS: tuple[tuple[str, float], ...] = (
    ("None (1.000x)", 1.0),
    ("25 fps sub -> 23.976 fps video (x1.04271)", 25.0 / 23.976),
    ("23.976 fps sub -> 25 fps video (x0.95904)", 23.976 / 25.0),
    ("25 fps sub -> 24 fps video (x1.04167)", 25.0 / 24.0),
    ("24 fps sub -> 25 fps video (x0.96000)", 24.0 / 25.0),
    ("24 fps sub -> 23.976 fps video (x1.00100)", 24.0 / 23.976),
    ("23.976 fps sub -> 24 fps video (x0.99900)", 23.976 / 24.0),
)

_HI_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_HI_PAREN_RE = re.compile(r"\((?:[^()]{1,40})\)")
_MUSIC_NOTE_RE = re.compile(r"[♪♫]+")
_HTML_TAG_RE = re.compile(r"</?[biuBIU]>")


@dataclass(frozen=True)
class SyncResult:
    """Result of FFT audio-to-subtitle alignment."""

    offset_sec: float
    drift_scale: float
    drift_label: str
    confidence_pct: float
    peak_zscore: float
    audio_duration_sec: float
    cue_count: int

    @property
    def offset_ms(self) -> int:
        return int(round(self.offset_sec * 1000.0))

    @property
    def quality_label(self) -> str:
        if self.confidence_pct >= 75.0:
            return "High"
        if self.confidence_pct >= 45.0:
            return "Medium"
        return "Low"


def load_subtitle_segments(sub_path: str | Path, fps: float = 23.976) -> list[SubtitleSegment]:
    """Load segments from .srt, .vtt, .sub, .smi, or .ttml/.dfxp with automatic encoding detection."""
    p = Path(sub_path)
    ext = p.suffix.lower()
    text, _enc = read_text_auto_encoding(p)
    if ext == ".sub":
        return parse_microdvd_or_subviewer(text, fps=fps)
    if ext == ".smi":
        return parse_sami_segments(text)
    if ext in (".ttml", ".dfxp", ".xml"):
        return parse_ttml_segments(text)
    return parse_srt_segments(text)


def extract_embedded_subtitle_segments(media_path: str, sub_stream_index: int = 0) -> list[SubtitleSegment]:
    """Extract an embedded text subtitle stream (0-based subtitle stream index) via bundled ffmpeg."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-v",
        "error",
        "-i",
        media_path,
        "-map",
        f"0:s:{max(0, int(sub_stream_index))}",
        "-f",
        "srt",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=_CREATE_NO_WINDOW)
    if proc.returncode != 0 or not proc.stdout:
        return []
    text = proc.stdout.decode("utf-8", errors="replace")
    return parse_srt_segments(text)


def extract_speech_envelope_100hz(
    media_path: str,
    start_sec: float = 0.0,
    duration_sec: float | None = None,
    cancel_event: threading.Event | None = None,
) -> np.ndarray:
    """Stream bandpass-filtered mono audio from ffmpeg into a 100 Hz speech-activity envelope."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    cmd = [ffmpeg, "-hide_banner", "-v", "error"]
    if start_sec > 0.0:
        cmd.extend(["-ss", f"{start_sec:.3f}"])
    cmd.extend(["-i", media_path])
    if duration_sec is not None and duration_sec > 0.0:
        cmd.extend(["-t", f"{duration_sec:.3f}"])
    cmd.extend([
        "-vn",
        "-af",
        "highpass=f=300,lowpass=f=3400",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "pipe:1",
    ])

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_CREATE_NO_WINDOW,
    )
    frame_bytes = HOP_SAMPLES * 2  # int16
    chunk_frames = 1000  # 10 s per read
    chunk_bytes = frame_bytes * chunk_frames
    env_parts: list[np.ndarray] = []
    leftover = b""

    try:
        assert proc.stdout is not None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                raise RuntimeError("Cancelled")
            data = proc.stdout.read(chunk_bytes)
            if not data:
                break
            buf = leftover + data
            n_frames = len(buf) // frame_bytes
            if n_frames == 0:
                leftover = buf
                continue
            usable = n_frames * frame_bytes
            leftover = buf[usable:]
            pcm = np.frombuffer(buf[:usable], dtype=np.int16).astype(np.float32) / 32768.0
            pcm = pcm.reshape(n_frames, HOP_SAMPLES)
            rms = np.sqrt(np.mean(pcm * pcm, axis=1) + 1e-12)
            env_parts.append(rms)
        proc.wait(timeout=15)
    except Exception:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        raise

    if not env_parts:
        return np.zeros((0,), dtype=np.float32)
    env = np.concatenate(env_parts).astype(np.float32, copy=False)
    return normalize_speech_envelope(env)


def normalize_speech_envelope(rms: np.ndarray) -> np.ndarray:
    """Convert raw 100 Hz RMS into a robust soft speech-activity signal in [0, 1]."""
    if rms.size == 0:
        return np.zeros((0,), dtype=np.float32)
    positive = rms[rms > 1e-5]
    if positive.size == 0:
        return np.zeros_like(rms, dtype=np.float32)
    # Use log-compressed RMS clamped to 20th..90th percentile so explosions don't drown dialogue
    log_e = np.log1p(rms * 200.0)
    pos_log = np.log1p(positive * 200.0)
    lo = float(np.percentile(pos_log, 25))
    hi = float(np.percentile(pos_log, 85))
    if hi <= lo + 1e-6:
        return (rms > float(np.median(positive))).astype(np.float32)
    act = (log_e - lo) / (hi - lo)
    return np.clip(act, 0.0, 1.0).astype(np.float32)


def segments_to_activity_100hz(
    segments: list[SubtitleSegment],
    length: int,
    scale: float = 1.0,
    offset_sec: float = 0.0,
) -> np.ndarray:
    """Rasterize subtitle cues onto a 100 Hz float32 activity vector."""
    vec = np.zeros((max(1, int(length)),), dtype=np.float32)
    for seg in segments:
        t0 = seg.start * scale + offset_sec
        t1 = seg.end * scale + offset_sec
        i0 = max(0, int(round(t0 * ENV_HZ)))
        i1 = min(length, int(round(t1 * ENV_HZ)))
        if i1 > i0:
            vec[i0:i1] = 1.0
    return vec


def _fft_best_lag(
    audio_env: np.ndarray,
    sub_env: np.ndarray,
    max_lag_frames: int,
) -> tuple[float, float, float, float]:
    """Return (best_lag_frames, best_score, zscore, peak_margin) where lag > 0 delays subtitles."""
    n_a = audio_env.size
    n_s = sub_env.size
    if n_a < 10 or n_s < 10 or float(np.std(sub_env)) < 1e-6 or float(np.std(audio_env)) < 1e-6:
        return 0.0, 0.0, 0.0, 0.0

    # Zero-mean unit-variance vectors for normalized cross-correlation
    a = (audio_env - float(np.mean(audio_env))).astype(np.float32)
    s = (sub_env - float(np.mean(sub_env))).astype(np.float32)

    n_total = n_a + n_s - 1
    n_fft = 1 << (n_total - 1).bit_length()
    fa = np.fft.rfft(a, n=n_fft)
    fs = np.fft.rfft(s, n=n_fft)
    # corr[k] = sum_n a[n] * s[n - k], so peak at +lag means a[t + lag] aligns with s[t] -> shift s by +lag
    cc = np.fft.irfft(fa * np.conj(fs), n=n_fft)

    max_lag = min(int(max_lag_frames), n_a - 1, n_s - 1)
    if max_lag < 1:
        return 0.0, 0.0, 0.0, 0.0

    pos_part = cc[: max_lag + 1]
    neg_part = cc[n_fft - max_lag :]
    window = np.concatenate([neg_part, pos_part])
    lags = np.arange(-max_lag, max_lag + 1, dtype=np.float64)

    norm = float(np.linalg.norm(a) * np.linalg.norm(s)) + 1e-9
    window = window / norm

    idx = int(np.argmax(window))
    peak = float(window[idx])

    # Parabolic interpolation for sub-10ms precision
    lag_interp = float(lags[idx])
    if 0 < idx < window.size - 1:
        y0, y1, y2 = float(window[idx - 1]), peak, float(window[idx + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = 0.5 * (y0 - y2) / denom
            if -1.0 <= delta <= 1.0:
                lag_interp += delta

    # Robust z-score & second-best distinct peak margin (exclude +-2s around peak)
    excl = 2 * ENV_HZ
    mask = np.abs(lags - lags[idx]) > excl
    bg = window[mask]
    if bg.size >= 50:
        med = float(np.median(bg))
        mad = float(np.median(np.abs(bg - med))) * 1.4826
        std = max(mad, float(np.std(bg)) * 0.5, 1e-6)
        zscore = (peak - med) / std
        margin = max(0.0, peak - float(np.max(bg)))
    else:
        zscore = max(0.0, peak * 10.0)
        margin = max(0.0, peak)

    return lag_interp, peak, float(zscore), float(margin)


def _compute_confidence(peak: float, zscore: float, margin: float) -> float:
    """Combine peak-to-second-peak dominance margin (strong on short clips) and z-score (strong on long movies)."""
    if peak <= 0.08:
        return 0.0
    # Z-score confidence (drives real noisy 2-hour movie tracks where Pearson r is ~0.25-0.45 but SNR is huge)
    z_conf = 0.0 if zscore <= 1.8 else 100.0 * (1.0 - math.exp(-max(0.0, zscore - 1.8) / 3.2))
    # Peak-dominance margin confidence (drives clean/short clips where periodic sidelobes inflate MAD)
    rel_ratio = margin / max(peak, 1e-6)
    m_conf = 0.0 if margin <= 0.04 else 100.0 * min(1.0, (margin / 0.35) * 0.65 + rel_ratio * 0.55)
    conf = max(z_conf, m_conf)
    return round(max(0.0, min(100.0, conf)), 1)


def estimate_subtitle_sync(
    audio_env: np.ndarray,
    segments: list[SubtitleSegment],
    max_offset_sec: float = 120.0,
    try_fps_ratios: bool = False,
) -> SyncResult:
    """Estimate global shift (+offset delays subtitles) and optional FPS drift ratio."""
    if audio_env.size == 0 or not segments:
        return SyncResult(
            offset_sec=0.0,
            drift_scale=1.0,
            drift_label=DRIFT_RATIOS[0][0],
            confidence_pct=0.0,
            peak_zscore=0.0,
            audio_duration_sec=audio_env.size / ENV_HZ,
            cue_count=len(segments),
        )

    max_sub_t = max((s.end for s in segments), default=1.0)
    base_len = max(audio_env.size, int(math.ceil(max_sub_t * ENV_HZ)) + 1)
    max_lag_frames = max(10, int(round(max(1.0, max_offset_sec) * ENV_HZ)))

    ratios = DRIFT_RATIOS if try_fps_ratios else (DRIFT_RATIOS[0],)

    # First evaluate baseline 1.0x
    base_label, base_scale = DRIFT_RATIOS[0]
    base_sub = segments_to_activity_100hz(segments, base_len, scale=base_scale)
    best_lag, best_score, best_z, best_margin = _fft_best_lag(audio_env, base_sub, max_lag_frames)
    best_scale = base_scale
    best_label = base_label
    base_score_ref = max(best_score, 1e-6)

    if try_fps_ratios:
        for label, scale in ratios[1:]:
            scaled_len = max(audio_env.size, int(math.ceil(max_sub_t * scale * ENV_HZ)) + 1)
            sub_vec = segments_to_activity_100hz(segments, scaled_len, scale=scale)
            lag, score, z, margin = _fft_best_lag(audio_env, sub_vec, max_lag_frames)
            # Only switch away from 1.0x when improvement is clearly above noise
            if score > base_score_ref * 1.12 and score > best_score and (z >= 4.5 or margin >= 0.15):
                best_lag, best_score, best_z, best_margin = lag, score, z, margin
                best_scale = scale
                best_label = label

    return SyncResult(
        offset_sec=round(best_lag / ENV_HZ, 3),
        drift_scale=best_scale,
        drift_label=best_label,
        confidence_pct=_compute_confidence(best_score, best_z, best_margin),
        peak_zscore=round(best_z, 2),
        audio_duration_sec=round(audio_env.size / ENV_HZ, 2),
        cue_count=len(segments),
    )


def shift_and_scale_segments(
    segments: list[SubtitleSegment],
    offset_sec: float,
    scale: float = 1.0,
) -> list[SubtitleSegment]:
    """Shift and/or framerate-scale subtitle cues."""
    out: list[SubtitleSegment] = []
    for idx, seg in enumerate(segments, start=1):
        new_start = max(0.0, seg.start * scale + offset_sec)
        new_end = max(new_start + 0.1, seg.end * scale + offset_sec)
        out.append(SubtitleSegment(index=idx, start=new_start, end=new_end, text=seg.text))
    return out


def _clean_cue_text(text: str, strip_hi_tags: bool = False) -> str:
    txt = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if strip_hi_tags:
        txt = _HI_BRACKET_RE.sub("", txt)
        txt = _HI_PAREN_RE.sub("", txt)
        txt = _MUSIC_NOTE_RE.sub("", txt)
    # Remove stray empty formatting tags
    txt = re.sub(r"<i>\s*</i>|<b>\s*</b>|<u>\s*</u>", "", txt, flags=re.IGNORECASE)
    # Collapse spaces per line and drop blank lines
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in txt.split("\n")]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def _balanced_wrap(text: str, max_chars_per_line: int = 42, max_lines: int = 2) -> str:
    """Wrap subtitle text cleanly into balanced lines without orphan single words."""
    if not text:
        return ""
    existing_lines = text.split("\n")
    # Preserve explicit dual-speaker dialogue lines (starting with '-')
    if len(existing_lines) >= 2 and all(ln.lstrip().startswith("-") for ln in existing_lines[:2]):
        return "\n".join(existing_lines[:max_lines]) if len(existing_lines) > max_lines else "\n".join(existing_lines)

    # Check if existing lines already fit neatly
    if len(existing_lines) <= max_lines and all(len(_HTML_TAG_RE.sub("", ln)) <= max_chars_per_line for ln in existing_lines):
        return "\n".join(existing_lines)

    flat = " ".join(existing_lines).strip()
    plain = _HTML_TAG_RE.sub("", flat)
    if len(plain) <= max_chars_per_line:
        return flat

    words = flat.split()
    if max_lines == 2 and len(words) >= 2:
        # Choose split minimizing line-length imbalance while respecting max_chars_per_line
        best_split = None
        best_cost = float("inf")
        for i in range(1, len(words)):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:])
            p1 = len(_HTML_TAG_RE.sub("", l1))
            p2 = len(_HTML_TAG_RE.sub("", l2))
            overflow = max(0, p1 - max_chars_per_line) + max(0, p2 - max_chars_per_line)
            cost = overflow * 20.0 + abs(p1 - p2)
            # Slight bonus for splitting after punctuation
            if words[i - 1][-1:] in (",", ".", "?", "!", ";", ":", "—"):
                cost -= 6.0
            if cost < best_cost:
                best_cost = cost
                best_split = (l1, l2)
        if best_split is not None:
            l1, l2 = best_split
            if len(_HTML_TAG_RE.sub("", l1)) <= max_chars_per_line + 12 and len(_HTML_TAG_RE.sub("", l2)) <= max_chars_per_line + 12:
                return f"{l1}\n{l2}"

    # Greedy wrap for very long cues (keeps full text, avoids losing words)
    wrapped: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for w in words:
        w_len = len(_HTML_TAG_RE.sub("", w))
        add = w_len if not cur else cur_len + 1 + w_len
        if cur and add > max_chars_per_line:
            wrapped.append(" ".join(cur))
            cur = [w]
            cur_len = w_len
        else:
            cur.append(w)
            cur_len = add
    if cur:
        wrapped.append(" ".join(cur))
    return "\n".join(wrapped)


def upgrade_and_tidy_segments(
    segments: list[SubtitleSegment],
    max_chars_per_line: int = 42,
    max_lines: int = 2,
    min_duration_sec: float = 0.8,
    strip_hi_tags: bool = False,
    fix_overlaps: bool = True,
) -> tuple[list[SubtitleSegment], int]:
    """Clean, re-wrap, sort, fix overlaps, and extend ultra-short cues. Returns (segments, change_count)."""
    if not segments:
        return [], 0

    changes = 0
    ordered = sorted(segments, key=lambda s: (s.start, s.end))
    if any(ordered[i] is not segments[i] for i in range(len(segments))):
        changes += 1

    cleaned: list[SubtitleSegment] = []
    for seg in ordered:
        new_txt = _clean_cue_text(seg.text, strip_hi_tags=strip_hi_tags)
        if not new_txt:
            changes += 1
            continue
        wrapped = _balanced_wrap(new_txt, max_chars_per_line=max_chars_per_line, max_lines=max_lines)
        if wrapped != seg.text.strip():
            changes += 1
        start = max(0.0, float(seg.start))
        end = max(start + 0.1, float(seg.end))
        if abs(start - seg.start) > 1e-4 or abs(end - seg.end) > 1e-4:
            changes += 1
        cleaned.append(SubtitleSegment(index=len(cleaned) + 1, start=start, end=end, text=wrapped))

    if not cleaned:
        return [], changes

    # Fix overlaps & extend ultra-short cues gently without colliding into neighbors
    min_gap = 0.04
    for i in range(len(cleaned)):
        cur = cleaned[i]
        nxt_start = cleaned[i + 1].start if i + 1 < len(cleaned) else None

        if fix_overlaps and nxt_start is not None and cur.end > nxt_start - min_gap:
            new_end = max(cur.start + 0.15, nxt_start - min_gap)
            if abs(new_end - cur.end) > 0.005:
                cur.end = new_end
                changes += 1

        if min_duration_sec > 0.0 and (cur.end - cur.start) < min_duration_sec:
            target_end = cur.start + min_duration_sec
            if nxt_start is not None:
                target_end = min(target_end, max(cur.end, nxt_start - min_gap))
            if target_end > cur.end + 0.01:
                cur.end = target_end
                changes += 1

    for idx, seg in enumerate(cleaned, start=1):
        seg.index = idx
    return cleaned, changes


def save_synced_srt(segments: list[SubtitleSegment], media_path: str, lang_tag: str = "synced") -> Path:
    """Save cleaned/synced cues next to media_path as UTF-8 .srt."""
    src = Path(media_path)
    out = src.with_name(f"{src.stem}.{lang_tag}.srt")
    out.write_text(segments_to_srt(segments), encoding="utf-8")
    return out


class SyncSignals(QObject):
    progress = Signal(int, str)
    finished = Signal(bool, object)  # ok, SyncResult | error str


class SubtitleAutoSyncWorker(QRunnable):
    """Background worker extracting speech envelope and finding optimal subtitle shift/drift."""

    def __init__(
        self,
        media_path: str,
        segments: list[SubtitleSegment],
        max_offset_sec: float = 120.0,
        try_fps_ratios: bool = False,
    ) -> None:
        super().__init__()
        self.media_path = media_path
        self.segments = list(segments)
        self.max_offset_sec = float(max_offset_sec)
        self.try_fps_ratios = bool(try_fps_ratios)
        self.signals = SyncSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        if not self.media_path or not Path(self.media_path).is_file():
            self.signals.finished.emit(False, "Select a valid local video or audio file first.")
            return
        if not self.segments:
            self.signals.finished.emit(False, "Load a subtitle file or cues to sync first.")
            return
        try:
            self.signals.progress.emit(15, "Extracting bandpass speech energy envelope (100 Hz)...")
            env = extract_speech_envelope_100hz(self.media_path, cancel_event=self.cancel_event)
            if self.cancel_event.is_set():
                self.signals.finished.emit(False, "Cancelled")
                return
            if env.size == 0:
                self.signals.finished.emit(False, "No audio samples extracted from media file.")
                return
            self.signals.progress.emit(
                70,
                "Running FFT cross-correlation" + (" & FPS drift scan..." if self.try_fps_ratios else "..."),
            )
            res = estimate_subtitle_sync(
                env,
                self.segments,
                max_offset_sec=self.max_offset_sec,
                try_fps_ratios=self.try_fps_ratios,
            )
            self.signals.progress.emit(100, f"Offset {res.offset_ms:+d} ms ({res.confidence_pct:.0f}% confidence)")
            self.signals.finished.emit(True, res)
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))
