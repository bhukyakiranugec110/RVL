"""Pure FFmpeg/FFprobe command builders, hardware encoder detection, and background runner."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess
import threading
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.engine.dll_loader import find_ffmpeg_executable

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_AUDIO_ONLY_OUTPUTS = {".mp3", ".flac", ".wav", ".m4a", ".aac", ".opus", ".ogg", ".mka", ".wma"}
# Opus refuses layouts such as "5.1(side)", which most AC3 movies use.
_OPUS_LAYOUTS = ["-af", "aformat=channel_layouts=7.1|5.1|stereo|mono"]


@dataclass(frozen=True)
class ConvertSpec:
    input_path: str
    output_path: str
    preset: str = "mp4_h264"  # mp4_h264 | mp4_h265 | mp4_av1 | mkv_h265 | webm_vp9
    encoder_mode: str = "auto"  # auto | software | nvenc | qsv | amf
    crf: int = 20
    bitrate: str = ""  # optional e.g. "6M"
    resolution: str = "original"  # original | 2160p | 1080p | 720p | 480p
    audio_codec: str = "aac"  # copy | aac | opus | flac | mp3


def _encoder_works(ffmpeg: str, name: str) -> bool:
    """FFmpeg lists every encoder it was built with, so only a tiny real encode shows what this PC can do."""
    try:
        cmd = [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=640x360:r=30", "-frames:v", "3", "-c:v", name, "-f", "null", "-"]
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=15, creationflags=_CREATE_NO_WINDOW)
        return proc.returncode == 0
    except Exception:
        return False


@lru_cache(maxsize=1)
def detect_available_hw_encoders() -> dict[str, list[str]]:
    """Software encoders plus the hardware encoders that really work on this PC. Takes a second the first time."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    result: dict[str, list[str]] = {"h264": ["libx264"], "hevc": ["libx265"], "av1": ["libsvtav1"], "vp9": ["libvpx-vp9"]}
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_CREATE_NO_WINDOW,
        )
        listed = proc.stdout
        names = [f"{fam}_{hw}" for fam in ("h264", "hevc", "av1") for hw in ("nvenc", "qsv", "amf") if f"{fam}_{hw}" in listed]
        with ThreadPoolExecutor(max_workers=3) as pool:
            txt = " ".join(n for n, ok in zip(names, pool.map(lambda n: _encoder_works(ffmpeg, n), names), strict=True) if ok)
        for fam, cands in (
            ("h264", ["h264_nvenc", "h264_qsv", "h264_amf"]),
            ("hevc", ["hevc_nvenc", "hevc_qsv", "hevc_amf"]),
            ("av1", ["av1_nvenc", "av1_qsv", "av1_amf"]),
        ):
            for c in cands:
                if c in txt:
                    result[fam].append(c)
    except Exception:
        pass
    return result


def list_dshow_devices() -> tuple[list[str], list[str]]:
    """Return (video_devices, audio_devices) reported by ffmpeg -f dshow -list_devices true."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    video_devs: list[str] = []
    audio_devs: list[str] = []
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_CREATE_NO_WINDOW,
        )
        txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
        dev_re = re.compile(r'"([^"]+)"\s*\((video|audio)\)', re.IGNORECASE)
        for m in dev_re.finditer(txt):
            name, kind = m.group(1), m.group(2).lower()
            if kind == "video" and name not in video_devs:
                video_devs.append(name)
            elif kind == "audio" and name not in audio_devs:
                audio_devs.append(name)
    except Exception:
        pass
    return video_devs, audio_devs


def build_trim_command(
    input_path: str,
    output_path: str,
    start_sec: float,
    end_sec: float,
    stream_copy: bool = True,
) -> list[str]:
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    start = max(0.0, float(start_sec))
    duration = max(0.1, float(end_sec) - start)
    cmd = [ffmpeg, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats"]
    if stream_copy:
        cmd.extend(["-ss", f"{start:.3f}", "-i", input_path, "-t", f"{duration:.3f}"])
        if Path(input_path).suffix.lower() == Path(output_path).suffix.lower():
            cmd.extend(["-map", "0:v?", "-map", "0:a?", "-map", "0:s?"])  # keep every language, not just the first
        cmd.extend(["-c", "copy", "-avoid_negative_ts", "make_zero"])
    elif Path(output_path).suffix.lower() in _AUDIO_ONLY_OUTPUTS:
        cmd.extend(["-ss", f"{start:.3f}", "-i", input_path, "-t", f"{duration:.3f}", "-vn"])
    else:
        cmd.extend(
            [
                "-ss", f"{start:.3f}", "-i", input_path, "-t", f"{duration:.3f}",
                "-c:v", "libx264", "-crf", "18", "-preset", "medium",
                "-c:a", "aac", "-b:a", "192k",
            ]
        )
    cmd.append(output_path)
    return cmd


def _pick_video_encoder(family: str, mode: str, available: dict[str, list[str]]) -> str:
    opts = available.get(family, [])
    if mode == "software":
        return opts[0] if opts else ("libx264" if family == "h264" else "libx265")
    if mode in ("nvenc", "qsv", "amf"):
        cand = f"{family}_{mode}"
        if cand in opts:
            return cand
    if mode == "auto":
        for suffix in ("_nvenc", "_qsv", "_amf"):
            cand = f"{family}{suffix}"
            if cand in opts:
                return cand
    return opts[0] if opts else "libx264"


def build_convert_command(
    spec: ConvertSpec,
    available_encoders: dict[str, list[str]] | None = None,
) -> list[str]:
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    avail = available_encoders or detect_available_hw_encoders()

    family = {
        "mp4_h264": "h264",
        "mp4_h265": "hevc",
        "mkv_h265": "hevc",
        "mp4_av1": "av1",
        "webm_vp9": "vp9",
    }.get(spec.preset, "h264")
    vcodec = "libvpx-vp9" if family == "vp9" else _pick_video_encoder(family, spec.encoder_mode, avail)

    cmd = [ffmpeg, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats", "-i", spec.input_path]

    scale_heights = {"2160p": 2160, "1080p": 1080, "720p": 720, "480p": 480}
    if spec.resolution in scale_heights:
        h = scale_heights[spec.resolution]
        cmd.extend(["-vf", f"scale=-2:{h}"])
    else:
        cmd.extend(["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"])  # H.264 and H.265 need even sizes

    cmd.extend(["-c:v", vcodec])
    if spec.bitrate.strip():
        cmd.extend(["-b:v", spec.bitrate.strip()])
    else:
        crf = max(0, min(51, int(spec.crf)))
        if vcodec.endswith("_nvenc"):
            cmd.extend(["-rc", "vbr", "-cq", str(crf), "-b:v", "0"])
        elif vcodec.endswith("_qsv"):
            cmd.extend(["-global_quality:v", str(crf)])  # without :v it also changes the sound
        elif vcodec.endswith("_amf"):
            cmd.extend(["-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf)])
        elif vcodec == "libvpx-vp9":
            cmd.extend(["-crf", str(crf), "-b:v", "0"])
        else:
            cmd.extend(["-crf", str(crf)])

    ac = "opus" if spec.preset == "webm_vp9" else spec.audio_codec.lower()  # WebM holds only Opus or Vorbis
    if ac == "copy":
        cmd.extend(["-c:a", "copy"])
    elif ac == "flac":
        cmd.extend(["-c:a", "flac"])
    elif ac == "opus":
        cmd.extend(["-c:a", "libopus", "-b:a", "192k", *_OPUS_LAYOUTS])
    elif ac == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
    else:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])

    cmd.append(spec.output_path)
    return cmd


def build_extract_audio_command(
    input_path: str,
    output_path: str,
    audio_stream_index: int = 0,
    audio_format: str = "flac",  # copy | flac | wav | mp3 | aac | opus
) -> list[str]:
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats",
        "-i", input_path, "-vn", "-map", f"0:a:{max(0, int(audio_stream_index))}",
    ]
    fmt = audio_format.lower()
    if fmt == "copy":
        cmd.extend(["-c:a", "copy"])
    elif fmt == "wav":
        cmd.extend(["-c:a", "pcm_s24le"])
    elif fmt == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-q:a", "0"])
    elif fmt == "aac":
        cmd.extend(["-c:a", "aac", "-b:a", "256k"])
    elif fmt == "opus":
        cmd.extend(["-c:a", "libopus", "-b:a", "192k", *_OPUS_LAYOUTS])
    else:
        cmd.extend(["-c:a", "flac"])
    cmd.append(output_path)
    return cmd


def build_psnr_ssim_command(ref_path: str, test_path: str) -> list[str]:
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    return [
        ffmpeg, "-hide_banner",
        "-i", test_path, "-i", ref_path,
        "-lavfi", "[0:v][1:v]scale2ref[t][r];[t]split=2[t1][t2];[r]split=2[r1][r2];[t1][r1]ssim;[t2][r2]psnr",
        "-f", "null", "-",
    ]


def compute_psnr_ssim(ref_path: str, test_path: str) -> dict[str, str]:
    """Run FFmpeg PSNR + SSIM evaluation between two videos or images."""
    cmd = build_psnr_ssim_command(ref_path, test_path)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, creationflags=_CREATE_NO_WINDOW)
    txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
    out: dict[str, str] = {"psnr": "N/A", "ssim": "N/A", "raw": txt[-800:]}
    m_psnr = re.search(r"PSNR\s+.*?average:([0-9.inf]+)", txt, re.IGNORECASE)
    m_ssim = re.search(r"SSIM\s+.*?All:([0-9.]+)", txt, re.IGNORECASE)
    if m_psnr:
        out["psnr"] = m_psnr.group(1)
    if m_ssim:
        out["ssim"] = m_ssim.group(1)
    return out


def build_screen_record_command(
    output_path: str,
    mode: str = "desktop",  # desktop | window | region
    backend: str = "gdigrab",  # gdigrab | ddagrab
    window_title: str = "",
    region: tuple[int, int, int, int] | None = None,  # x, y, w, h
    fps: int = 30,
    audio_device: str = "",
) -> list[str]:
    """Build FFmpeg Windows screen recording command (ddagrab or gdigrab + optional dshow audio)."""
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostats", "-loglevel", "error"]

    if backend == "ddagrab" and mode == "desktop":
        cmd.extend(["-f", "lavfi", "-i", f"ddagrab=framerate={fps}:draw_mouse=1,hwdownload,format=bgra"])
    else:
        cmd.extend(["-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "1"])
        if mode == "window" and window_title:
            cmd.extend(["-i", f"title={window_title}"])
        elif mode == "region" and region is not None:
            x, y, w, h = region
            cmd.extend(["-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w - (w % 2)}x{h - (h % 2)}", "-i", "desktop"])
        else:
            cmd.extend(["-i", "desktop"])

    if audio_device:
        cmd.extend(["-f", "dshow", "-i", f"audio={audio_device}"])

    cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"])
    cmd.extend(["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2"])  # a window may have an odd size
    if audio_device:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    cmd.append(output_path)
    return cmd


class FFmpegJobSignals(QObject):
    progress = Signal(float, str)  # 0..100, status_text
    finished = Signal(bool, str)  # ok, message_or_output


class FFmpegJobRunner(QRunnable):
    """Runs an FFmpeg command in the background with real-time progress parsing and cancellation."""

    def __init__(self, cmd: list[str], total_duration_sec: float, output_path: str) -> None:
        super().__init__()
        self.cmd = cmd
        self.total_duration_sec = max(0.1, float(total_duration_sec or 1.0))
        self.output_path = output_path
        self.signals = FFmpegJobSignals()
        self.cancel_event = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        # Written under another name first, so a failed or cancelled job never leaves a broken file or harms an old one.
        out = Path(output_path)
        self._part = out.with_name(f"{out.stem}.rvl-part{out.suffix}")
        if self.cmd and self.cmd[-1] == output_path:
            self.cmd = [*self.cmd[:-1], str(self._part)]

    def cancel(self) -> None:
        self.cancel_event.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def run(self) -> None:
        ok, msg = False, "Cancelled"
        try:
            if not self.cancel_event.is_set():
                ok, msg = self._encode()
            if ok:
                os.replace(self._part, self.output_path)
        except Exception as exc:
            ok, msg = False, str(exc)
        if not ok:
            try:
                self._part.unlink(missing_ok=True)
            except OSError:
                pass
        self.signals.finished.emit(ok, msg)

    def _encode(self) -> tuple[bool, str]:
        self._proc = subprocess.Popen(
            self.cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
        log: list[str] = []
        # Read both outputs at once: FFmpeg stops dead when its message pipe fills up.
        reader = threading.Thread(target=lambda: log.append(self._proc.stderr.read()), daemon=True)
        reader.start()
        for line in self._proc.stdout:
            if self.cancel_event.is_set():
                self._proc.terminate()
                break
            line = line.strip()
            if line.startswith("out_time_us="):
                try:
                    sec = int(line.split("=", 1)[1]) / 1_000_000.0
                except ValueError:
                    continue
                pct = max(0.0, min(99.5, (sec / self.total_duration_sec) * 100.0))
                self.signals.progress.emit(pct, f"{pct:.1f}%")
        rc = self._proc.wait()
        reader.join(timeout=5)
        if self.cancel_event.is_set():
            return False, "Cancelled"
        if rc == 0:
            return True, self.output_path
        return False, explain_ffmpeg_error("".join(log))


def explain_ffmpeg_error(log: str) -> str:
    """The lines that say what went wrong, without FFmpeg's statistics."""
    low = log.lower()
    if "no space left" in low:
        return "The drive is full."
    if "permission denied" in low:
        return "Windows did not let RVL write to that folder. Choose another one."
    if "error opening input" in low and "invalid data" in low:
        return "This file is damaged, or it is not a media file."
    words = ("error", "invalid", "could not", "cannot", "failed", "unsupported", "not supported", "no such", "does not contain", "unable")
    lines = [ln.split("] ", 1)[-1].strip() for ln in log.splitlines() if any(w in ln.lower() for w in words)]
    useful = [ln for ln in dict.fromkeys(lines) if ln and not ln.lower().startswith("conversion failed")]
    return "\n".join(useful[:3]) or "FFmpeg could not finish this job."
