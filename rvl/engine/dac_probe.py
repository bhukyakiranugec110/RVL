"""Ask Windows, silently, which exclusive formats an output device accepts and whether it has its own volume.

Only IsFormatSupported / GetMasterVolumeLevel are called: no stream is opened, so nothing plays and no
other app is interrupted.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import sys
import uuid

PROBE_RATES: tuple[int, ...] = (44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000, 705600, 768000)
# container bits, valid bits
_PROBE_FORMATS: tuple[tuple[int, int], ...] = ((32, 32), (32, 24), (24, 24), (16, 16))
# DSD over PCM carries 16 DSD bits per sample, so DSD64 needs 176.4 kHz, DSD128 352.8 kHz, DSD256 705.6 kHz
DOP_RATES: tuple[tuple[str, int], ...] = (("DSD64", 176400), ("DSD128", 352800), ("DSD256", 705600))


@dataclass
class DacCaps:
    device_id: str = ""
    name: str = ""
    rates: dict[int, int] = field(default_factory=dict)  # sample rate -> highest accepted bit depth
    dop_rates: tuple[int, ...] = ()  # rates accepted as 24-in-32, which mpv's DSD output needs
    hardware_volume: bool = True
    checked: bool = False

    @property
    def max_rate(self) -> int:
        return max(self.rates, default=0)

    @property
    def dsd_names(self) -> list[str]:
        return [n for n, r in DOP_RATES if r in self.dop_rates]


class _WFX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
        ("wValidBitsPerSample", wintypes.WORD),
        ("dwChannelMask", wintypes.DWORD),
        ("SubFormat", ctypes.c_byte * 16),
    ]


def _guid(text: str) -> ctypes.Array:
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def make_waveformat(rate: int, container: int, valid: int, channels: int = 2) -> _WFX:
    f = _WFX()
    f.wFormatTag = 0xFFFE
    f.nChannels = channels
    f.nSamplesPerSec = rate
    f.wBitsPerSample = container
    f.nBlockAlign = channels * container // 8
    f.nAvgBytesPerSec = rate * f.nBlockAlign
    f.cbSize = 22
    f.wValidBitsPerSample = valid
    f.dwChannelMask = 0x3 if channels == 2 else 0
    ctypes.memmove(f.SubFormat, _guid("00000001-0000-0010-8000-00aa00389b71"), 16)
    return f


def _call(obj: ctypes.c_void_p, index: int, argtypes: tuple, *args) -> int:
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
    return int(fn(obj, *args))


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(obj)


class _Device:
    """Endpoint by id ("" = Windows default) with COM set up and torn down around it."""

    def __init__(self, device_id: str) -> None:
        self._id = device_id
        self._objs: list[ctypes.c_void_p] = []
        self._uninit = False
        self.dev = ctypes.c_void_p()

    def __enter__(self) -> "_Device":
        self._ole = ctypes.WinDLL("ole32")
        hr = self._ole.CoInitializeEx(None, 2) & 0xFFFFFFFF
        self._uninit = hr in (0, 1)
        try:
            enum = ctypes.c_void_p()
            clsid, iid = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
            if self._ole.CoCreateInstance(clsid, None, 0x17, iid, ctypes.byref(enum)) < 0:
                raise OSError("no audio service")
            self._objs.append(enum)
            vpp = ctypes.POINTER(ctypes.c_void_p)
            if self._id:
                hr = _call(enum, 5, (wintypes.LPCWSTR, vpp), self._id, ctypes.byref(self.dev))
            else:
                hr = _call(enum, 4, (ctypes.c_uint, ctypes.c_uint, vpp), 0, 0, ctypes.byref(self.dev))
            if hr < 0 or not self.dev:
                raise OSError("no audio device")
            self._objs.append(self.dev)
        except BaseException:
            self.__exit__()
            raise
        return self

    def activate(self, iid: str) -> ctypes.c_void_p:
        out = ctypes.c_void_p()
        raw = _guid(iid)
        hr = _call(
            self.dev, 3, (ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
            ctypes.addressof(raw), 0x17, None, ctypes.byref(out),
        )  # fmt: skip
        if hr < 0 or not out:
            raise OSError(f"activate failed {hr & 0xFFFFFFFF:08x}")
        self._objs.append(out)
        return out

    def __exit__(self, *_exc) -> None:
        for o in reversed(self._objs):
            _release(o)
        self._objs.clear()
        if self._uninit:
            self._ole.CoUninitialize()
            self._uninit = False


_IID_AUDIO_CLIENT = "1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"
_IID_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"


def probe_dac(device_id: str = "", name: str = "") -> DacCaps:
    """Which stereo PCM formats the device accepts in exclusive mode."""
    caps = DacCaps(device_id=device_id, name=name)
    if sys.platform != "win32":
        return caps
    try:
        with _Device(device_id) as d:
            client = d.activate(_IID_AUDIO_CLIENT)
            dop: list[int] = []
            for rate in PROBE_RATES:
                for container, valid in _PROBE_FORMATS:
                    fmt = make_waveformat(rate, container, valid)
                    # IsFormatSupported(AUDCLNT_SHAREMODE_EXCLUSIVE, &fmt, NULL) == S_OK
                    hr = _call(client, 7, (ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p), 1, ctypes.addressof(fmt), None)
                    if hr == 0:
                        caps.rates[rate] = max(caps.rates.get(rate, 0), valid)
                        if (container, valid) == (32, 24):
                            dop.append(rate)
            caps.dop_rates = tuple(dop)
            try:
                mask = wintypes.DWORD(0)
                vol = d.activate(_IID_ENDPOINT_VOLUME)
                if _call(vol, 19, (ctypes.POINTER(wintypes.DWORD),), ctypes.byref(mask)) >= 0:
                    caps.hardware_volume = bool(mask.value & 1)
            except OSError:
                pass
            caps.checked = True
    except Exception:
        pass
    return caps


def read_windows_volume_db(device_id: str = "") -> tuple[float, bool] | None:
    """Windows volume slider of the device as (dB, muted), or None when it can't be read."""
    if sys.platform != "win32":
        return None
    try:
        with _Device(device_id) as d:
            vol = d.activate(_IID_ENDPOINT_VOLUME)
            level, muted = ctypes.c_float(0.0), wintypes.BOOL(0)
            if _call(vol, 8, (ctypes.POINTER(ctypes.c_float),), ctypes.byref(level)) < 0:
                return None
            _call(vol, 15, (ctypes.POINTER(wintypes.BOOL),), ctypes.byref(muted))
            return float(level.value), bool(muted.value)
    except Exception:
        return None
