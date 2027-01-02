"""What really travels to the sound device: PCM, a passthrough stream, or a Bluetooth codec with its bitrate.

Windows has no public way to ask for the Bluetooth codec. There are two honest sources:

* The alternative A2DP driver (LDAC and others) publishes codec and bitrate in the registry, readable by anyone.
* Microsoft's driver only reports them as trace events, which need an administrator to record. RVL records a few
  seconds when the user asks for it, with Windows' own ``logman``, and remembers the answer for that device.

Everything else is shown as unknown, never guessed.
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

log = logging.getLogger(__name__)

PROVIDER_GUID = "{8776ad1e-5022-4451-a566-f47e708b9075}"  # Microsoft.Windows.Bluetooth.BthA2dp
RECORD_S = 16
_SESSION = "RVLBluetoothCodec"
_ALT_KEY = r"SYSTEM\CurrentControlSet\Services\AltA2DP\Parameters\Devices\Current"
_ALT_CODECS = {1: "SBC", 2: "AAC", 4: "LDAC", 8: "aptX", 16: "aptX HD", 32: "aptX LL"}

_STANDARD = {0x00: "SBC", 0x01: "MP3", 0x02: "AAC", 0x04: "ATRAC"}
_VENDOR = {
    (0x004F, 0x0001): "aptX",
    (0x00D7, 0x0024): "aptX HD",
    (0x000A, 0x0002): "aptX LL",
    (0x00D7, 0x0002): "aptX LL",
    (0x00D7, 0x00AD): "aptX Adaptive",
    (0x012D, 0x00AA): "LDAC",
    (0x0075, 0x0102): "Samsung HD",
    (0x0075, 0x0103): "Samsung Scalable",
    (0x053A, 0x484C): "LHDC",
}

# The most each codec normally carries, in kbps, at 44.1 kHz and its multiples, and at 48 kHz and its multiples.
# aptX and aptX HD are fixed: 4 or 6 bits for every sample.
_MAX_KBPS = {"SBC": (328, 345), "AAC": (320, 320), "LDAC": (909, 990)}
_FIXED_BITS = {"aptX": 4, "aptX LL": 4, "aptX HD": 6}


@dataclass
class CodecReading:
    """One answer about a Bluetooth link. *kbps* is 0 when the driver did not report it."""

    codec: str = ""
    kbps: int = 0
    sample_rate: int = 0
    supported: list[str] = field(default_factory=list)  # what the headphones offer
    read_at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> CodecReading:
        if not isinstance(raw, dict):
            return cls()
        try:
            return cls(
                codec=str(raw.get("codec") or ""),
                kbps=max(0, int(raw.get("kbps") or 0)),
                sample_rate=max(0, int(raw.get("sample_rate") or 0)),
                supported=[str(c) for c in (raw.get("supported") or []) if c],
                read_at=float(raw.get("read_at") or 0.0),
            )
        except (TypeError, ValueError):
            return cls()


def codec_name(standard: int, vendor: int = 0, vendor_codec: int = 0) -> str:
    if standard != 0xFF:
        return _STANDARD.get(standard, f"Unknown codec {standard}")
    return _VENDOR.get((vendor & 0xFFFF, vendor_codec), f"Other codec ({vendor:04X}:{vendor_codec:04X})")


def _plausible_kbps(value: int) -> int:
    """Drivers report bits or kilobits per second. Anything no codec could use is dropped."""
    kbps = round(value / 1000) if value >= 10_000 else value
    return kbps if 16 <= kbps <= 1500 else 0


def fixed_kbps(codec: str, sample_rate: int) -> int:
    """Bitrate of the codecs that never vary it; 0 for the others."""
    bits = _FIXED_BITS.get(codec, 0)
    return round(sample_rate * 2 * bits / 1000) if bits and sample_rate > 0 else 0


def limit_kbps(codec: str, sample_rate: int = 48000) -> int:
    if codec in _MAX_KBPS:
        return _MAX_KBPS[codec][0 if sample_rate and sample_rate % 11025 == 0 else 1]
    return fixed_kbps(codec, sample_rate or 48000)


def sbc_kbps(frame_bytes: int, blocks: int, sample_rate: int) -> int:
    """SBC's exact bitrate: one frame holds 8 bands times 4 to 16 blocks of samples."""
    if blocks not in (4, 8, 12, 16) or frame_bytes <= 0 or sample_rate <= 0:
        return 0
    return round(8 * frame_bytes * sample_rate / (8 * blocks) / 1000)


_PASSTHROUGH = {"ac3": "Dolby Digital", "eac3": "Dolby Digital Plus", "truehd": "Dolby TrueHD", "dts": "DTS", "dtshd": "DTS-HD", "dsd": "DSD", "aac": "AAC", "mp3": "MP3"}


def _pcm_text(rate: int, channels: int, bits: int) -> str:
    return f"{round(rate * channels * bits / 1000)} kbps"


# --- What the stats show --------------------------------------------------------------------------


def describe_output(
    *,
    is_bluetooth: bool,
    enumerator: str = "",
    device_name: str = "",
    mix_rate: int = 0,
    out_format: str = "",
    pcm_bitrate: str = "",
    playing: bool = False,
    hw_format: tuple[int, int, int] = (0, 0, 0),
    reading: CodecReading | None = None,
) -> dict[str, Any]:
    """Codec, bitrate and limit of the last step to the device, as texts for the stats."""
    out = {"output_codec": "", "output_rate_str": pcm_bitrate, "output_limit_str": "", "output_supports": "", "output_codec_known": True}
    if not is_bluetooth:
        fmt = out_format.lower()
        if fmt.startswith("spdif"):
            name = fmt.removeprefix("spdif").strip("-").replace("-", "")
            out["output_codec"] = f"{_PASSTHROUGH.get(name, name.upper() or 'Bitstream')} (sent untouched)"
            return out
        out["output_codec"] = "PCM (not compressed)"
        if all(hw_format):  # shared mode: Windows converts the mix to the device's own format
            rate, channels, bits = hw_format
            out["output_codec"] = f"PCM, {rate / 1000:g} kHz, {channels} ch, {bits}-bit (not compressed)"
            if playing:
                out["output_rate_str"] = _pcm_text(rate, channels, bits)
        return out

    enum = enumerator.upper()
    idle_rate = "" if playing else pcm_bitrate
    if "HFENUM" in enum or "hands-free" in device_name.lower():
        codec = {8000: "CVSD", 16000: "mSBC"}.get(mix_rate, "")
        out.update(output_codec=f"{codec or 'Call codec'} (call mode)", output_rate_str=idle_rate or ("64 kbps" if codec else "Not shared by Windows"), output_limit_str="Low quality while the microphone is in use")
        return out
    if "BTHLE" in enum:
        out.update(output_codec="LC3 (Bluetooth LE Audio)", output_rate_str=idle_rate or "Not shared by Windows")
        return out

    r = reading or CodecReading()
    if not r.codec:
        out.update(
            output_codec="Not read yet (Audio menu, Detect Bluetooth Codec)",
            output_rate_str=idle_rate or "Unknown until the codec is read",
            output_limit_str="Depends on the codec, far below PCM",
            output_codec_known=False,
        )
        return out
    rate = r.sample_rate or mix_rate
    kbps = fixed_kbps(r.codec, rate) or r.kbps
    limit = max(limit_kbps(r.codec, rate), kbps) if limit_kbps(r.codec, rate) else 0
    out["output_codec"] = r.codec
    out["output_rate_str"] = idle_rate or (f"{kbps} kbps" if kbps else f"Up to {limit} kbps" if limit else "Not shared by Windows")
    out["output_limit_str"] = f"Up to {'about ' if r.codec == 'AAC' else ''}{limit} kbps with {r.codec}" if limit else ""
    out["output_supports"] = ", ".join(r.supported)
    return out


# --- Source 1: the alternative A2DP driver ---------------------------------------------------------


def read_alternative_driver() -> CodecReading | None:
    """Live codec of the alternative A2DP driver, or None when it is not the one playing."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ALT_KEY) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                with winreg.OpenKey(root, winreg.EnumKey(root, i)) as dev:
                    values = {}
                    for n in range(winreg.QueryInfoKey(dev)[1]):
                        name, value, _kind = winreg.EnumValue(dev, n)
                        values[name.lower()] = value
                found = parse_alternative_driver(values)
                if found is not None:
                    return found
    except OSError:
        pass
    return None


def parse_alternative_driver(values: dict[str, Any]) -> CodecReading | None:
    if values.get("opened") != 1 or values.get("codec") not in _ALT_CODECS:
        return None
    raw = values.get("bitrate")
    return CodecReading(codec=_ALT_CODECS[values["codec"]], kbps=_plausible_kbps(raw) if isinstance(raw, int) else 0, read_at=time.time())


# --- Source 2: a short recording of Windows' own Bluetooth events ------------------------------------


def parse_events(events: list[tuple[str, dict[str, int]]]) -> CodecReading:
    """Codec, bitrate and abilities from the driver's events. Only the sending side counts."""
    r = CodecReading(read_at=time.time())
    offered: dict[int, list[str]] = {}
    address = aac = sbc = rate = 0
    frame = (0, 0)
    for name, v in events:
        addr = v.get("BTDeviceAddress") or v.get("BTDeviceAddressRemote") or 0
        codec = codec_name(v["A2dpStandardCodecId"], v.get("A2dpVendorId", 0), v.get("A2dpVendorCodecId", 0)) if "A2dpStandardCodecId" in v else ""
        if name == "A2dpAvailableRemoteCodec" and codec:
            names = offered.setdefault(addr, [])
            if codec not in names:
                names.append(codec)
        elif name == "AvdtpSetConfigInfo" and codec and v.get("ResultCode", 0) == 0:
            r.codec, address, rate = codec, addr, v.get("SampleRate", 0)
        elif name == "A2dpStreaming" and codec and not v.get("A2dpIsSink"):
            if address != addr:
                rate = 0
            r.codec, address = codec, addr
        elif name == "A2dpSetAacBitrate":
            aac = v.get("AacBitrate", 0)
            rate = v.get("AacSamplingFrequency", 0) or rate
        elif name == "A2dpSetSbcBitrate":
            sbc = v.get("A2dpSbcBitRate", 0)
            frame = (v.get("A2dpSbcFrameSize", 0), v.get("A2dpSbcBlocks", 0))
    r.sample_rate = rate if 8000 <= rate <= 192000 else 0
    r.kbps = _plausible_kbps({"AAC": aac, "SBC": sbc_kbps(*frame, r.sample_rate) or sbc}.get(r.codec, 0))
    r.supported = offered.get(address, [])
    return r


def parse_trace_xml(path: Path) -> list[tuple[str, dict[str, int]]]:
    """Events of Microsoft's A2DP driver from tracerpt's XML."""
    events = []
    for _, el in ET.iterparse(path):
        if el.tag.rsplit("}", 1)[-1] != "Event":
            continue
        name, ours, values = "", False, {}
        for node in el.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "Provider" and str(node.get("Guid") or "").lower() == PROVIDER_GUID:
                ours = True
            elif tag == "Data" and node.get("Name"):
                try:
                    text = (node.text or "").strip()
                    values[node.get("Name")] = {"true": 1, "false": 0}.get(text.lower(), None) if text.lower() in ("true", "false") else int(text, 0)
                except ValueError:
                    pass
            elif tag in ("Task", "EventName") and (node.text or "").strip().startswith(("A2dp", "Avdtp")):
                name = (node.text or "").strip()
        if ours and name:
            events.append((name, values))
        el.clear()
    return events


def _system32(exe: str) -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", exe)


def decode_recording(etl: Path) -> CodecReading:
    xml = etl.with_suffix(".xml")
    subprocess.run(
        [_system32("tracerpt.exe"), str(etl), "-o", str(xml), "-of", "XML", "-y"],
        capture_output=True,
        timeout=60,
        check=False,
        cwd=str(etl.parent),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return parse_events(parse_trace_xml(xml)) if xml.is_file() else CodecReading()


class ProbeDeclined(Exception):
    """The user said no to Windows' administrator question."""


def recording_command(etl: Path) -> str:
    """Arguments for cmd.exe: start a small recording, wait, stop it. Only tools that come with Windows."""
    logman, ping = _system32("logman.exe"), _system32("ping.exe")
    return (
        f'/d /s /c ""{logman}" stop {_SESSION} -ets >nul 2>&1 & '
        f'"{logman}" start {_SESSION} -p {PROVIDER_GUID} 0xffffffffffffffff 5 -o "{etl}" -max 16 -ets && '
        f'("{ping}" -n {RECORD_S + 1} 127.0.0.1 >nul & "{logman}" stop {_SESSION} -ets)"'
    )


def _run_as_administrator(etl: Path, window: int = 0) -> Callable[[], bool]:
    """Start the recording after Windows' own question. Returns a function that tells whether it has ended."""

    class INFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
        ]  # fmt: skip

    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    info = INFO(cbSize=ctypes.sizeof(INFO), fMask=0x40 | 0x100, hwnd=window or None, lpVerb="runas", lpFile=_system32("cmd.exe"), lpParameters=recording_command(etl), lpDirectory=_system32(""), nShow=0)
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        if ctypes.get_last_error() == 1223:  # ERROR_CANCELLED
            raise ProbeDeclined
        raise OSError(ctypes.get_last_error(), "Windows could not start the recording")
    handle = info.hProcess
    done = False

    def ended() -> bool:
        nonlocal done
        if not done and (not handle or kernel.WaitForSingleObject(handle, 0) == 0):
            done = True
            if handle:
                kernel.CloseHandle(handle)
        return done

    return ended


def record_codec(
    on_recording: Callable[[], None],
    start: Callable[[Path], Callable[[], bool]] | None = None,
    timeout_s: float = RECORD_S + 15.0,
    window: int = 0,
    cancelled: Callable[[], bool] = lambda: False,
) -> CodecReading:
    """Blocking, for a worker thread. *on_recording* runs once recording, so the player can restart its sound."""
    folder = Path(tempfile.mkdtemp(prefix="rvl_bt_"))
    try:
        etl = folder / "codec.etl"
        ended = start(etl) if start else _run_as_administrator(etl, window)
        begun = time.monotonic()
        while not etl.is_file() and not ended() and time.monotonic() - begun < 5.0:
            time.sleep(0.05)
        on_recording()
        stop_at = time.monotonic() + timeout_s
        while not ended() and time.monotonic() < stop_at and not cancelled():
            time.sleep(0.1)
        return decode_recording(etl) if etl.is_file() and not cancelled() else CodecReading()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class CodecProbeSignals(QObject):
    recording = Signal()  # the player should stop and restart its sound now
    finished = Signal(object, str)  # CodecReading, and "" or "declined" or "failed"


class CodecProbeWorker(QRunnable):
    """Runs one recording off the main thread."""

    def __init__(self, window: int = 0, open_device: bool = False) -> None:
        super().__init__()
        self.signals = CodecProbeSignals()
        self.stopped = False
        self._window = window
        self._open_device = open_device  # nothing is playing: open the device with silence instead

    def _on_recording(self) -> None:
        self.signals.recording.emit()
        if self._open_device:
            play_silence()

    def run(self) -> None:
        reading, problem = CodecReading(), ""
        try:
            reading = record_codec(self._on_recording, window=self._window, cancelled=lambda: self.stopped)
        except ProbeDeclined:
            problem = "declined"
        except Exception as exc:  # the recording is a bonus; it must never take the player down
            log.warning("Bluetooth codec could not be read: %s", exc)
            problem = "failed"
        if not self.stopped:
            self.signals.finished.emit(reading, problem)


def play_silence(seconds: float = 3.0) -> None:
    """Open the sound device for a moment without making a sound, so Windows starts the Bluetooth link."""
    import io
    import wave

    import winsound

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(bytes(int(48000 * seconds) * 4))
    try:
        winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    except RuntimeError as exc:
        log.info("Silent sound could not be played: %s", exc)
