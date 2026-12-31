"""Offline AI speech-to-text subtitle generation via faster-whisper (CPU default + optional CUDA)."""

from __future__ import annotations

from pathlib import Path
import os
import subprocess
import tempfile
import threading
import time
import wave

import numpy as np

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.ai.model_manager import is_model_installed
from rvl.ai.subtitle_sync import upgrade_and_tidy_segments
from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.engine.subtitle_utils import SubtitleSegment, segments_to_srt, segments_to_vtt

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def resolve_cpu_threads(requested: int = 0) -> int:
    """Resolve optimal Whisper CPU thread count without starving UI/playback."""
    req = int(requested or 0)
    if req > 0:
        return max(1, min(64, req))
    cores = os.cpu_count() or 4
    return max(1, min(12, cores // 2))


def is_whisper_pack_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def _probe_audio_channels(media_path: str) -> tuple[int, str]:
    """Quickly detect first audio stream channel count & layout using bundled PyAV."""
    try:
        import av

        with av.open(media_path) as container:
            if container.streams.audio:
                st = container.streams.audio[0]
                ch = int(getattr(st, "channels", 0) or getattr(st.codec_context, "channels", 0) or 0)
                layout = str(getattr(st.codec_context, "layout", None) or "")
                if hasattr(st.codec_context, "layout") and getattr(st.codec_context.layout, "name", None):
                    layout = str(st.codec_context.layout.name)
                return ch, layout.lower()
    except Exception:
        pass
    return 0, ""


def _build_dialogue_audio_filter(channels: int, layout: str) -> str:
    """Build speech-clarity FFmpeg filter (weights Center dialogue on 5.1/7.1 and drops booming LFE)."""
    if channels >= 5 or ("5.1" in layout or "7.1" in layout or "5.0" in layout):
        return "pan=mono|c0=0.72*FC+0.14*FL+0.14*FR,highpass=f=110,lowpass=f=7600"
    return "highpass=f=110,lowpass=f=7600"


def _seg_word_bounds(seg) -> tuple[float, float]:
    """Return tight spoken-word (start, end) timestamps so captions don't appear seconds before speech."""
    words = getattr(seg, "words", None) or []
    valid = [w for w in words if getattr(w, "start", None) is not None and getattr(w, "end", None) is not None]
    if valid:
        st = max(0.0, float(valid[0].start) - 0.04)
        en = max(st + 0.25, float(valid[-1].end) + 0.12)
        return st, en
    st = max(0.0, float(seg.start))
    en = max(st + 0.25, float(seg.end))
    return st, en


def _split_seg_by_word_pauses(seg, pause_sec: float = 0.65, max_chars: int = 84) -> list[SubtitleSegment]:
    """Split a Whisper segment on natural speech pauses or long runs using word timestamps."""
    words = getattr(seg, "words", None) or []
    valid = [w for w in words if getattr(w, "start", None) is not None and getattr(w, "end", None) is not None and str(getattr(w, "word", "")).strip()]
    if not valid:
        txt = str(seg.text).strip()
        if not txt:
            return []
        st, en = _seg_word_bounds(seg)
        return [SubtitleSegment(0, st, en, txt)]

    groups: list[list] = []
    cur: list = [valid[0]]
    cur_len = len(str(valid[0].word).strip())
    for w in valid[1:]:
        prev = cur[-1]
        gap = float(w.start) - float(prev.end)
        prev_txt = str(prev.word).strip()
        w_txt = str(w.word).strip()
        end_punct = prev_txt[-1:] in (".", "?", "!")
        should_split = (gap >= pause_sec) or (end_punct and (gap >= 0.30 or cur_len >= 42)) or (cur_len + 1 + len(w_txt) > max_chars and end_punct)
        if should_split:
            groups.append(cur)
            cur = [w]
            cur_len = len(w_txt)
        else:
            cur.append(w)
            cur_len += 1 + len(w_txt)
    if cur:
        groups.append(cur)

    out: list[SubtitleSegment] = []
    for g in groups:
        txt = "".join(str(x.word) for x in g).strip()
        txt = " ".join(txt.split())
        if not txt:
            continue
        st = max(0.0, float(g[0].start) - 0.04)
        en = max(st + 0.25, float(g[-1].end) + 0.12)
        out.append(SubtitleSegment(0, st, en, txt))
    return out


_MOVIE_VAD_PARAMS: dict[str, object] = {
    "min_silence_duration_ms": 400,
    "speech_pad_ms": 120,
    "threshold": 0.45,
}


def extract_mono_16k_wav(
    media_path: str,
    out_wav: Path,
    start_sec: float | None = None,
    duration_sec: float | None = None,
    dialogue_focus: bool = True,
) -> bool:
    """Extract sample-accurate 16 kHz mono WAV (uses two-stage seek & Center-channel weighting on 5.1/7.1)."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    ch, layout = _probe_audio_channels(media_path) if dialogue_focus else (0, "")
    af = _build_dialogue_audio_filter(ch, layout) if dialogue_focus else ""

    def _run_cmd(use_af: str) -> bool:
        cmd = [ffmpeg, "-y", "-hide_banner", "-v", "error"]
        if start_sec is not None:
            target = max(0.0, float(start_sec))
            # Two-stage seek: fast jump to 10s before target, then decode-exact trim after -i
            pre_seek = max(0.0, target - 10.0)
            inner_seek = target - pre_seek
            if pre_seek > 0.0:
                cmd.extend(["-ss", f"{pre_seek:.3f}"])
            cmd.extend(["-i", media_path])
            if inner_seek > 0.0:
                cmd.extend(["-ss", f"{inner_seek:.3f}"])
        else:
            cmd.extend(["-i", media_path])
        if duration_sec is not None:
            cmd.extend(["-t", f"{duration_sec:.3f}"])
        cmd.append("-vn")
        if use_af:
            cmd.extend(["-af", use_af])
        cmd.extend(["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)])
        proc = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=_CREATE_NO_WINDOW)
        return proc.returncode == 0 and out_wav.is_file() and out_wav.stat().st_size > 44

    if af and _run_cmd(af):
        return True
    # Safe fallback if pan channel labels differ on an unusual surround stream
    if af.startswith("pan="):
        if _run_cmd("highpass=f=110,lowpass=f=7600"):
            return True
    return _run_cmd("")


def load_mono_16k_wav_f32(wav_path: Path) -> np.ndarray:
    """Load a 16 kHz mono s16le WAV directly as float32 [-1, 1] (bypasses PyAV metadata_errors incompatibility)."""
    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    if not raw:
        return np.zeros((0,), dtype=np.float32)
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


class TranscribeSignals(QObject):
    progress = Signal(int, str)  # pct 0..100, status
    segment_added = Signal(object)  # SubtitleSegment
    subtitle_saved = Signal(str)  # final output file path (shows OSD once)
    live_subtitle_updated = Signal(str)  # live sidecar refresh (silent sub-reload, zero OSD spam)
    finished = Signal(bool, str)


class WhisperTranscribeWorker(QRunnable):
    """Background worker generating .srt/.vtt next to the video using local faster-whisper model."""

    def __init__(
        self,
        media_path: str,
        models_dir: Path,
        model_id: str = "base",
        device: str = "cpu",
        task: str = "transcribe",  # transcribe | translate (Whisper translate-to-English shortcut)
        language: str = "",  # "" = auto-detect
        out_format: str = "srt",  # srt | vtt
        total_duration: float = 0.0,
        cpu_threads: int = 0,
        beam_size: int = 5,
        initial_prompt: str = "",
        auto_tidy: bool = True,
        max_chars_per_line: int = 42,
    ) -> None:
        super().__init__()
        self.media_path = media_path
        self.models_dir = models_dir
        self.model_id = model_id
        self.device = device
        self.task = task
        self.language = language.strip() or None
        self.out_format = out_format
        self.total_duration = max(1.0, float(total_duration or 1.0))
        self.cpu_threads = resolve_cpu_threads(cpu_threads)
        self.beam_size = max(1, min(10, int(beam_size or 5)))
        self.initial_prompt = initial_prompt.strip() or None
        self.auto_tidy = bool(auto_tidy)
        self.max_chars_per_line = max(24, min(80, int(max_chars_per_line or 42)))
        self.signals = TranscribeSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        if not is_whisper_pack_available():
            self.signals.finished.emit(False, "Optional AI pack ('faster-whisper') is not installed.")
            return
        if not is_model_installed(self.models_dir, self.model_id):
            self.signals.finished.emit(
                False,
                f"Local Whisper model '{self.model_id}' not found in {self.models_dir}. Download or import it in Preferences -> AI Pack.",
            )
            return

        try:
            from faster_whisper import WhisperModel

            self.signals.progress.emit(5, "Extracting 16 kHz audio...")
            with tempfile.TemporaryDirectory() as tmp_dir:
                wav_path = Path(tmp_dir) / "audio.wav"
                if not extract_mono_16k_wav(self.media_path, wav_path):
                    self.signals.finished.emit(False, "Failed to extract audio track with FFmpeg.")
                    return
                if self.cancel_event.is_set():
                    self.signals.finished.emit(False, "Cancelled")
                    return

                compute_type = "float16" if self.device == "cuda" else "int8"
                self.signals.progress.emit(
                    15,
                    f"Loading Whisper ({self.model_id}, {self.device}, {self.cpu_threads} threads)...",
                )
                model = WhisperModel(
                    str(self.models_dir / self.model_id),
                    device=self.device,
                    compute_type=compute_type,
                    cpu_threads=self.cpu_threads,
                    local_files_only=True,
                )

                audio_f32 = load_mono_16k_wav_f32(wav_path)
                est_total_dur = max(self.total_duration, float(audio_f32.size) / 16000.0, 1.0)
                t0 = time.monotonic()
                segments_iter, info = model.transcribe(
                    audio_f32,
                    task=self.task,
                    language=self.language,
                    beam_size=self.beam_size,
                    initial_prompt=self.initial_prompt,
                    vad_filter=True,
                    vad_parameters=_MOVIE_VAD_PARAMS,
                    word_timestamps=True,
                    condition_on_previous_text=True,
                    no_speech_threshold=0.6,
                    log_prob_threshold=-1.0,
                    compression_ratio_threshold=2.2,
                    hallucination_silence_threshold=1.0,
                )

                collected: list[SubtitleSegment] = []
                for seg in segments_iter:
                    if self.cancel_event.is_set():
                        self.signals.finished.emit(False, "Cancelled")
                        return
                    for sub_s in _split_seg_by_word_pauses(seg):
                        sub_s.index = len(collected) + 1
                        collected.append(sub_s)
                        self.signals.segment_added.emit(sub_s)
                    if not collected:
                        continue
                    last_end = collected[-1].end
                    elapsed = max(0.01, time.monotonic() - t0)
                    frac = min(0.99, max(0.01, last_end / est_total_dur))
                    eta = max(0, int(round(elapsed * (1.0 - frac) / frac)))
                    pct = min(98, 20 + int(frac * 78))
                    self.signals.progress.emit(
                        pct,
                        f"Transcribing {last_end:.1f}s / {est_total_dur:.0f}s (ETA {eta}s)...",
                    )

                if self.auto_tidy and collected:
                    collected, _ = upgrade_and_tidy_segments(
                        collected,
                        max_chars_per_line=self.max_chars_per_line,
                        max_lines=2,
                        min_duration_sec=0.8,
                        strip_hi_tags=False,
                        fix_overlaps=True,
                    )

                lang_tag = "en" if self.task == "translate" else (getattr(info, "language", "") or "ai")
                src = Path(self.media_path)
                ext = ".vtt" if self.out_format == "vtt" else ".srt"
                out_path = src.with_name(f"{src.stem}.{lang_tag}.ai{ext}")
                txt = segments_to_vtt(collected) if self.out_format == "vtt" else segments_to_srt(collected)
                out_path.write_text(txt, encoding="utf-8")
                self.signals.progress.emit(100, f"Done ({len(collected)} cues)")
                self.signals.subtitle_saved.emit(str(out_path))
                self.signals.finished.emit(True, str(out_path))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))


class LiveAheadTranscriber(QRunnable):
    """Live mode: transcribes overlapping sample-accurate chunks ahead of the playhead and reloads silently."""

    def __init__(
        self,
        media_path: str,
        models_dir: Path,
        model_id: str,
        device: str,
        get_playhead_fn,
        total_duration: float,
        task: str = "transcribe",
        language: str = "",
        chunk_sec: float = 25.0,
        overlap_sec: float = 2.0,
        cpu_threads: int = 0,
        beam_size: int = 5,
        initial_prompt: str = "",
        auto_tidy: bool = True,
    ) -> None:
        super().__init__()
        self.media_path = media_path
        self.models_dir = models_dir
        self.model_id = model_id
        self.device = device
        self.get_playhead_fn = get_playhead_fn
        self.total_duration = max(1.0, float(total_duration or 1.0))
        self.task = task
        self.language = language.strip() or None
        self.chunk_sec = max(10.0, float(chunk_sec))
        self.overlap_sec = max(0.0, min(5.0, float(overlap_sec)))
        self.cpu_threads = resolve_cpu_threads(cpu_threads)
        self.beam_size = max(1, min(10, int(beam_size or 5)))
        self.initial_prompt = initial_prompt.strip() or None
        self.auto_tidy = bool(auto_tidy)
        self.signals = TranscribeSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        if not is_whisper_pack_available() or not is_model_installed(self.models_dir, self.model_id):
            self.signals.finished.emit(False, "AI model or faster-whisper package unavailable.")
            return
        try:
            from faster_whisper import WhisperModel

            compute_type = "float16" if self.device == "cuda" else "int8"
            model = WhisperModel(
                str(self.models_dir / self.model_id),
                device=self.device,
                compute_type=compute_type,
                cpu_threads=self.cpu_threads,
                local_files_only=True,
            )
            src = Path(self.media_path)
            live_srt = src.with_name(f"{src.stem}.live.ai.srt")
            all_segments: list[SubtitleSegment] = []
            cursor = max(0.0, float(self.get_playhead_fn() or 0.0))
            step_sec = max(8.0, self.chunk_sec - self.overlap_sec)
            last_end_written = 0.0
            first_load_emitted = False

            with tempfile.TemporaryDirectory() as tmp_dir:
                wav = Path(tmp_dir) / "chunk.wav"
                while cursor < self.total_duration and not self.cancel_event.is_set():
                    playhead = float(self.get_playhead_fn() or 0.0)
                    if playhead > cursor + self.chunk_sec:
                        cursor = playhead
                        last_end_written = max(last_end_written, cursor - 0.1)
                    if not extract_mono_16k_wav(
                        self.media_path,
                        wav,
                        start_sec=cursor,
                        duration_sec=self.chunk_sec,
                        dialogue_focus=True,
                    ):
                        break
                    audio_f32 = load_mono_16k_wav_f32(wav)
                    segs, _ = model.transcribe(
                        audio_f32,
                        task=self.task,
                        language=self.language,
                        beam_size=self.beam_size,
                        initial_prompt=self.initial_prompt,
                        vad_filter=True,
                        vad_parameters=_MOVIE_VAD_PARAMS,
                        word_timestamps=True,
                        condition_on_previous_text=False,
                        no_speech_threshold=0.6,
                        log_prob_threshold=-1.0,
                        compression_ratio_threshold=2.2,
                        hallucination_silence_threshold=1.0,
                    )
                    added = False
                    for seg in segs:
                        for sub_s in _split_seg_by_word_pauses(seg):
                            seg_start = cursor + sub_s.start
                            seg_end = cursor + sub_s.end
                            # Skip duplicate speech inside the overlap window from the previous chunk
                            if all_segments and seg_start < last_end_written - 0.35:
                                continue
                            if all_segments and seg_start < all_segments[-1].end:
                                all_segments[-1].end = max(all_segments[-1].start + 0.15, seg_start - 0.04)
                            s = SubtitleSegment(
                                index=len(all_segments) + 1,
                                start=seg_start,
                                end=max(seg_start + 0.25, seg_end),
                                text=sub_s.text,
                            )
                            all_segments.append(s)
                            last_end_written = max(last_end_written, s.end)
                            self.signals.segment_added.emit(s)
                            added = True
                    if added:
                        write_segs = (
                            upgrade_and_tidy_segments(all_segments, fix_overlaps=True, min_duration_sec=0.5)[0]
                            if self.auto_tidy
                            else all_segments
                        )
                        live_srt.write_text(segments_to_srt(write_segs), encoding="utf-8")
                        if not first_load_emitted:
                            first_load_emitted = True
                            self.signals.live_subtitle_updated.emit(str(live_srt))
                        else:
                            # Silent in-place sub-reload — zero OSD banner spam, zero duplicate tracks
                            self.signals.live_subtitle_updated.emit(str(live_srt))
                    cursor += step_sec
                    pct = min(99, int((cursor / self.total_duration) * 100))
                    self.signals.progress.emit(pct, f"Live buffer up to {cursor:.0f}s / {self.total_duration:.0f}s")
            self.signals.finished.emit(True, str(live_srt))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))
