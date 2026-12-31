"""Offline AI speech-to-text subtitle generation via faster-whisper (CPU default + optional CUDA)."""

from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.ai.model_manager import is_model_installed
from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.engine.subtitle_utils import SubtitleSegment, segments_to_srt, segments_to_vtt

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_whisper_pack_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def extract_mono_16k_wav(media_path: str, out_wav: Path, start_sec: float | None = None, duration_sec: float | None = None) -> bool:
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    cmd = [ffmpeg, "-y", "-hide_banner", "-v", "error"]
    if start_sec is not None:
        cmd.extend(["-ss", f"{max(0.0, start_sec):.3f}"])
    cmd.extend(["-i", media_path])
    if duration_sec is not None:
        cmd.extend(["-t", f"{duration_sec:.3f}"])
    cmd.extend(["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)])
    proc = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=_CREATE_NO_WINDOW)
    return proc.returncode == 0 and out_wav.is_file()


class TranscribeSignals(QObject):
    progress = Signal(int, str)  # pct 0..100, status
    segment_added = Signal(object)  # SubtitleSegment
    subtitle_saved = Signal(str)  # output file path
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
                self.signals.progress.emit(15, f"Loading Whisper ({self.model_id} on {self.device})...")
                model = WhisperModel(
                    str(self.models_dir / self.model_id),
                    device=self.device,
                    compute_type=compute_type,
                    local_files_only=True,
                )

                segments_iter, info = model.transcribe(
                    str(wav_path),
                    task=self.task,
                    language=self.language,
                    vad_filter=True,
                )

                collected: list[SubtitleSegment] = []
                for seg in segments_iter:
                    if self.cancel_event.is_set():
                        self.signals.finished.emit(False, "Cancelled")
                        return
                    s = SubtitleSegment(
                        index=len(collected) + 1,
                        start=float(seg.start),
                        end=float(seg.end),
                        text=str(seg.text).strip(),
                    )
                    collected.append(s)
                    self.signals.segment_added.emit(s)
                    pct = min(98, 20 + int((s.end / self.total_duration) * 78))
                    self.signals.progress.emit(pct, f"Transcribing ({s.end:.1f}s)...")

                lang_tag = "en" if self.task == "translate" else (getattr(info, "language", "") or "ai")
                src = Path(self.media_path)
                ext = ".vtt" if self.out_format == "vtt" else ".srt"
                out_path = src.with_name(f"{src.stem}.{lang_tag}.ai{ext}")
                txt = segments_to_vtt(collected) if self.out_format == "vtt" else segments_to_srt(collected)
                out_path.write_text(txt, encoding="utf-8")
                self.signals.progress.emit(100, "Done")
                self.signals.subtitle_saved.emit(str(out_path))
                self.signals.finished.emit(True, str(out_path))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))


class LiveAheadTranscriber(QRunnable):
    """Live mode: transcribes chunks ahead of the playhead and updates a sidecar .srt file."""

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
        chunk_sec: float = 15.0,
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
        self.chunk_sec = chunk_sec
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
                local_files_only=True,
            )
            src = Path(self.media_path)
            live_srt = src.with_name(f"{src.stem}.live.ai.srt")
            all_segments: list[SubtitleSegment] = []
            cursor = max(0.0, float(self.get_playhead_fn() or 0.0))

            with tempfile.TemporaryDirectory() as tmp_dir:
                wav = Path(tmp_dir) / "chunk.wav"
                while cursor < self.total_duration and not self.cancel_event.is_set():
                    playhead = float(self.get_playhead_fn() or 0.0)
                    if playhead > cursor + self.chunk_sec:
                        cursor = playhead
                    if not extract_mono_16k_wav(self.media_path, wav, start_sec=cursor, duration_sec=self.chunk_sec):
                        break
                    segs, _ = model.transcribe(str(wav), task=self.task, language=self.language, vad_filter=True)
                    added = False
                    for seg in segs:
                        s = SubtitleSegment(
                            index=len(all_segments) + 1,
                            start=cursor + float(seg.start),
                            end=cursor + float(seg.end),
                            text=str(seg.text).strip(),
                        )
                        all_segments.append(s)
                        self.signals.segment_added.emit(s)
                        added = True
                    if added:
                        live_srt.write_text(segments_to_srt(all_segments), encoding="utf-8")
                        self.signals.subtitle_saved.emit(str(live_srt))
                    cursor += self.chunk_sec
                    pct = min(99, int((cursor / self.total_duration) * 100))
                    self.signals.progress.emit(pct, f"Live buffer up to {cursor:.0f}s")
            self.signals.finished.emit(True, str(live_srt))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))
