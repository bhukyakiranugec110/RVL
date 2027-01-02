"""Windows-specific display, HDR status, GPU adapter enumeration, refresh-rate matching, and sleep-inhibit helpers."""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import re
import struct
import sys
import threading
import time
from dataclasses import dataclass

from rvl.engine.dll_loader import is_portable_mode

_DISPLAY_CACHE_LOCK = threading.Lock()
_GPU_CACHE: tuple[float, list["GpuAdapterInfo"]] | None = None
_HDR_CACHE: dict[str, tuple[float, "WindowsHdrInfo"]] = {}
_GPU_CACHE_TTL_SEC = 30.0
_HDR_CACHE_TTL_SEC = 2.0


def invalidate_display_caches() -> None:
    """Clear cached DXGI adapter, Display Profiler, and Windows HDR DisplayConfig results."""
    global _GPU_CACHE
    with _DISPLAY_CACHE_LOCK:
        _GPU_CACHE = None
        _HDR_CACHE.clear()
    try:
        from rvl.engine.display_profiler import invalidate_display_profiler_cache

        invalidate_display_profiler_cache()
    except Exception:
        pass

# Win32 constants
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

QDC_ONLY_ACTIVE_PATHS = 0x00000002
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO = 9
DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL = 11
DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO_2 = 15

MONITOR_DEFAULTTONEAREST = 0x00000002
ENUM_CURRENT_SETTINGS = -1
CDS_FULLSCREEN = 0x00000004
DISP_CHANGE_SUCCESSFUL = 0
DM_DISPLAYFREQUENCY = 0x00400000


@dataclass(frozen=True)
class WindowsHdrInfo:
    supported: bool
    enabled: bool
    wide_color_enforced: bool
    force_color_disabled: bool
    sdr_white_nits: float
    monitor_name: str = ""
    active_color_mode: int = 0  # 0=SDR, 1=WCG (ACM), 2=HDR
    bits_per_color: int = 8
    advanced_color_supported: bool = False
    used_aci2: bool = False


@dataclass(frozen=True)
class GpuAdapterInfo:
    index: int
    description: str
    vram_mb: int
    is_software: bool
    vendor_id: int = 0


def set_sleep_inhibition(inhibit_display: bool, inhibit_system: bool) -> None:
    """Prevent or allow Windows sleep/screensaver via SetThreadExecutionState."""
    if sys.platform != "win32":
        return
    flags = ES_CONTINUOUS
    if inhibit_system:
        flags |= ES_SYSTEM_REQUIRED
    if inhibit_display:
        flags |= ES_DISPLAY_REQUIRED
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def is_windows_dark_theme() -> bool:
    """Query Windows AppsUseLightTheme registry value; defaults to True (dark) if missing."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return True


def get_windows_accent_hex(default: str = "#38BDF8") -> str:
    """Return Windows 10/11 accent color as #RRGGBB hex string."""
    if sys.platform != "win32":
        return default
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            val, _ = winreg.QueryValueEx(key, "AccentColor")
            # DWORD is ABGR
            abgr = int(val) & 0xFFFFFFFF
            r = abgr & 0xFF
            g = (abgr >> 8) & 0xFF
            b = (abgr >> 16) & 0xFF
            return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        return default


def enumerate_gpu_adapters() -> list[GpuAdapterInfo]:
    """Enumerate local DXGI GPU adapters (TTL-cached 30s) for d3d11-adapter / vulkan-device selection."""
    global _GPU_CACHE
    if sys.platform != "win32":
        return []
    now = time.monotonic()
    with _DISPLAY_CACHE_LOCK:
        if _GPU_CACHE is not None and (now - _GPU_CACHE[0]) < _GPU_CACHE_TTL_SEC:
            return list(_GPU_CACHE[1])

    class DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", wintypes.WCHAR * 128),
            ("VendorId", wintypes.UINT),
            ("DeviceId", wintypes.UINT),
            ("SubSysId", wintypes.UINT),
            ("Revision", wintypes.UINT),
            ("DedicatedVideoMemory", ctypes.c_size_t),
            ("DedicatedSystemMemory", ctypes.c_size_t),
            ("SharedSystemMemory", ctypes.c_size_t),
            ("AdapterLuid", ctypes.c_int64),
            ("Flags", wintypes.UINT),
        ]

    class GUID_STRUCT(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    # IID_IDXGIFactory1 = {770aae78-f26f-4dba-a829-253c83d1b387}
    iid = GUID_STRUCT(
        0x770AAE78,
        0xF26F,
        0x4DBA,
        (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
    )
    adapters: list[GpuAdapterInfo] = []
    try:
        dxgi = ctypes.windll.dxgi
        factory_ptr = ctypes.c_void_p()
        hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory_ptr))
        if hr != 0 or not factory_ptr:
            return adapters
        vtbl = ctypes.cast(ctypes.cast(factory_ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        enum_fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(vtbl[12])
        rel_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])

        idx = 0
        while True:
            ad_ptr = ctypes.c_void_p()
            rc = enum_fn(factory_ptr, idx, ctypes.byref(ad_ptr))
            if rc != 0 or not ad_ptr:
                break
            ad_vtbl = ctypes.cast(ctypes.cast(ad_ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
            desc_fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DXGI_ADAPTER_DESC1))(ad_vtbl[10])
            ad_rel = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(ad_vtbl[2])
            desc = DXGI_ADAPTER_DESC1()
            if desc_fn(ad_ptr, ctypes.byref(desc)) == 0:
                is_sw = bool(desc.Flags & 0x2)
                adapters.append(
                    GpuAdapterInfo(
                        index=idx,
                        description=desc.Description.strip(),
                        vram_mb=int(desc.DedicatedVideoMemory // (1024 * 1024)),
                        is_software=is_sw,
                        vendor_id=int(desc.VendorId),
                    )
                )
            ad_rel(ad_ptr)
            idx += 1
        rel_fn(factory_ptr)
    except Exception:
        pass
    with _DISPLAY_CACHE_LOCK:
        _GPU_CACHE = (time.monotonic(), list(adapters))
    return adapters


# Discrete cards among names that otherwise look integrated: Arc A/B-series boards and Iris Xe MAX.
_INTEL_DISCRETE_RE = re.compile(r"\barc(\s+pro)?\s+[ab]\d{2,3}\w?\b|\bxe max\b")
# AMD processor graphics: "Radeon Graphics", "Radeon Vega 8 Graphics", "Radeon R7 Graphics", "Radeon 780M".
_AMD_INTEGRATED_RE = re.compile(r"\bradeon (rx )?(vega \d{1,2} |r\d )?graphics\b|\bradeon (rx )?vega (3|6|7|8|9|1[01])\b|\bradeon \d{3}m\b")


def is_integrated_adapter(ad: GpuAdapterInfo) -> bool:
    """Tell processor graphics from a graphics card by name.

    Memory size alone misleads: laptops reserve 2-4 GB for AMD processor graphics.
    """
    name = re.sub(r"\((r|tm|c)\)|[\u00ae\u2122]", "", ad.description.lower())
    name = re.sub(r"\s+", " ", name).strip()
    if "intel" in name or "iris" in name or "uhd graphics" in name:
        return _INTEL_DISCRETE_RE.search(name) is None
    if "adreno" in name or "qualcomm" in name or "snapdragon" in name:
        return True
    if "radeon" in name:
        return _AMD_INTEGRATED_RE.search(name) is not None or ad.vram_mb <= 1024
    return False


def active_gpu_adapter(preferred_adapter: str = "") -> GpuAdapterInfo | None:
    """Return the GPU that draws the video.

    That is the adapter chosen in Preferences, else DXGI adapter 0, which is what libmpv uses by default.
    On Intel + NVIDIA laptops the NVIDIA card being present does not mean it does the drawing.
    """
    hw = [a for a in enumerate_gpu_adapters() if not a.is_software]
    if not hw:
        return None
    pref_low = preferred_adapter.strip().lower()
    if pref_low:
        for a in hw:
            if a.description.strip().lower() == pref_low or pref_low in a.description.strip().lower():
                return a
    return min(hw, key=lambda a: a.index)


def is_integrated_gpu_active(preferred_adapter: str = "") -> bool:
    """Return True when the GPU that draws the video is integrated (e.g., Intel Iris Xe / UHD)."""
    ad = active_gpu_adapter(preferred_adapter)
    return ad is not None and is_integrated_adapter(ad)


def driver_upscaler_of(ad: GpuAdapterInfo | None) -> str:
    """Which driver AI upscaler a GPU offers: "nvidia" (RTX cards only), "intel" or ""."""
    if ad is None:
        return ""
    name = ad.description.lower()
    if ad.vendor_id == 0x10DE or "nvidia" in name:
        return "nvidia" if "rtx" in name else ""
    if ad.vendor_id == 0x8086 or "intel" in name:
        return "intel"
    return ""


def set_windows_gpu_preference(exe_path: str, preference: int) -> bool:
    """Write HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences (0=Default, 1=PowerSaving, 2=HighPerf).

    No-op in Portable Mode so nothing touches the Windows Registry.
    """
    if sys.platform != "win32" or is_portable_mode() or not exe_path:
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\DirectX\UserGpuPreferences"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            if preference in (1, 2):
                winreg.SetValueEx(key, exe_path, 0, winreg.REG_SZ, f"GpuPreference={preference};")
            else:
                try:
                    winreg.DeleteValue(key, exe_path)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


# --- DisplayConfig structs for HDR detection ---

class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("statusFlags", wintypes.UINT),
    ]


class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]


class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT),
        ("refreshRate", DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", wintypes.UINT),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", wintypes.UINT),
    ]


class DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_byte * 64)]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", LUID),
        ("id", wintypes.UINT),
    ]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", wintypes.WCHAR * 32),
    ]


class DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("value", wintypes.UINT),
        ("colorEncoding", wintypes.UINT),
        ("bitsPerColorChannel", wintypes.UINT),
    ]


class DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("value", wintypes.UINT),
        ("colorEncoding", wintypes.UINT),
        ("bitsPerColorChannel", wintypes.UINT),
        ("activeColorMode", wintypes.UINT),
    ]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("flags", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("edidManufactureId", wintypes.WORD),
        ("edidProductCodeId", wintypes.WORD),
        ("connectorInstance", wintypes.UINT),
        ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
        ("monitorDevicePath", wintypes.WCHAR * 128),
    ]


class DISPLAYCONFIG_SDR_WHITE_LEVEL(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("SDRWhiteLevel", wintypes.ULONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


def get_monitor_device_name_for_hwnd(hwnd: int | None) -> str:
    """Return GDI device name (e.g. \\\\.\\DISPLAY1) for *hwnd*, or empty string."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        user32 = ctypes.windll.user32
        hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return ""
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return mi.szDevice
    except Exception:
        pass
    return ""


def query_windows_hdr_info(hwnd: int | None = None) -> WindowsHdrInfo:
    """Query Windows Advanced Color (Use HDR) state for the monitor containing *hwnd* (2s TTL cache)."""
    if sys.platform != "win32":
        return WindowsHdrInfo(False, False, False, False, 80.0)

    target_gdi = get_monitor_device_name_for_hwnd(hwnd)
    cache_key = target_gdi or "__primary__"
    now = time.monotonic()
    with _DISPLAY_CACHE_LOCK:
        cached = _HDR_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < _HDR_CACHE_TTL_SEC:
            return cached[1]
    try:
        user32 = ctypes.windll.user32
        num_paths = wintypes.UINT(0)
        num_modes = wintypes.UINT(0)
        rc = user32.GetDisplayConfigBufferSizes(
            QDC_ONLY_ACTIVE_PATHS, ctypes.byref(num_paths), ctypes.byref(num_modes)
        )
        if rc != 0 or num_paths.value == 0:
            return WindowsHdrInfo(False, False, False, False, 80.0, target_gdi)

        paths = (DISPLAYCONFIG_PATH_INFO * num_paths.value)()
        modes = (DISPLAYCONFIG_MODE_INFO * num_modes.value)()
        rc = user32.QueryDisplayConfig(
            QDC_ONLY_ACTIVE_PATHS,
            ctypes.byref(num_paths),
            paths,
            ctypes.byref(num_modes),
            modes,
            None,
        )
        if rc != 0:
            return WindowsHdrInfo(False, False, False, False, 80.0, target_gdi)

        chosen_path = paths[0]
        chosen_gdi = target_gdi
        for i in range(num_paths.value):
            p = paths[i]
            src_name = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
            src_name.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
            src_name.header.size = ctypes.sizeof(DISPLAYCONFIG_SOURCE_DEVICE_NAME)
            src_name.header.adapterId = p.sourceInfo.adapterId
            src_name.header.id = p.sourceInfo.id
            if user32.DisplayConfigGetDeviceInfo(ctypes.byref(src_name)) == 0:
                if not target_gdi or src_name.viewGdiDeviceName == target_gdi:
                    chosen_path = p
                    chosen_gdi = src_name.viewGdiDeviceName or target_gdi
                    break

        # Prefer Windows 11 24H2+ GET_ADVANCED_COLOR_INFO_2 (type=15) which separates true HDR
        # hardware capability from SDR Wide Color Gamut / Auto Color Management (ACM).
        used_aci2 = False
        active_color_mode = 0
        bpc = 8
        adv_supported = False
        aci2 = DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2()
        aci2.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO_2
        aci2.header.size = ctypes.sizeof(DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2)
        aci2.header.adapterId = chosen_path.targetInfo.adapterId
        aci2.header.id = chosen_path.targetInfo.id
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(aci2)) == 0:
            used_aci2 = True
            val = int(aci2.value)
            adv_supported = bool(val & 0x01)
            force_disabled = bool(val & 0x08)
            hdr_supported = bool(val & 0x10)
            hdr_user_enabled = bool(val & 0x20)
            wide_color = bool(val & 0x40)
            active_color_mode = int(aci2.activeColorMode)
            if active_color_mode not in (0, 1, 2):
                active_color_mode = 2 if hdr_user_enabled else 0
            enabled = bool(hdr_user_enabled or active_color_mode == 2)
            supported = bool(hdr_supported or enabled)
            bpc = int(aci2.bitsPerColorChannel) if int(aci2.bitsPerColorChannel) > 0 else 8
        else:
            aci = DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO()
            aci.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO
            aci.header.size = ctypes.sizeof(DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO)
            aci.header.adapterId = chosen_path.targetInfo.adapterId
            aci.header.id = chosen_path.targetInfo.id
            if user32.DisplayConfigGetDeviceInfo(ctypes.byref(aci)) != 0:
                return WindowsHdrInfo(False, False, False, False, 80.0, chosen_gdi)
            val = int(aci.value)
            adv_supported = bool(val & 0x01)
            supported = bool(val & 0x01)
            enabled = bool(val & 0x02)
            wide_color = bool(val & 0x04)
            force_disabled = bool(val & 0x08)
            active_color_mode = 2 if enabled else (1 if wide_color and supported else 0)
            bpc = int(aci.bitsPerColorChannel) if int(aci.bitsPerColorChannel) > 0 else 8

        sdr_nits = 80.0
        sdr = DISPLAYCONFIG_SDR_WHITE_LEVEL()
        sdr.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL
        sdr.header.size = ctypes.sizeof(DISPLAYCONFIG_SDR_WHITE_LEVEL)
        sdr.header.adapterId = chosen_path.targetInfo.adapterId
        sdr.header.id = chosen_path.targetInfo.id
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(sdr)) == 0 and sdr.SDRWhiteLevel > 0:
            sdr_nits = (sdr.SDRWhiteLevel / 1000.0) * 80.0

        info = WindowsHdrInfo(
            supported=supported,
            enabled=enabled,
            wide_color_enforced=wide_color,
            force_color_disabled=force_disabled,
            sdr_white_nits=round(sdr_nits, 1),
            monitor_name=chosen_gdi,
            active_color_mode=active_color_mode,
            bits_per_color=bpc,
            advanced_color_supported=adv_supported,
            used_aci2=used_aci2,
        )
        with _DISPLAY_CACHE_LOCK:
            _HDR_CACHE[cache_key] = (time.monotonic(), info)
        return info
    except Exception:
        return WindowsHdrInfo(False, False, False, False, 80.0, target_gdi)


# --- Refresh rate matching ---

class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", wintypes.LONG),
        ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


class RefreshRateManager:
    """Safely switches display refresh rate to match video FPS and restores on stop/exit."""

    def __init__(self) -> None:
        self._saved_device: str = ""
        self._saved_mode: DEVMODEW | None = None
        atexit.register(self.restore)

    def match_fps(self, hwnd: int | None, video_fps: float) -> int | None:
        if sys.platform != "win32" or video_fps <= 1.0:
            return None
        dev_name = get_monitor_device_name_for_hwnd(hwnd)
        if not dev_name:
            return None

        user32 = ctypes.windll.user32
        cur = DEVMODEW()
        cur.dmSize = ctypes.sizeof(DEVMODEW)
        if not user32.EnumDisplaySettingsW(dev_name, ENUM_CURRENT_SETTINGS, ctypes.byref(cur)):
            return None

        candidates: list[int] = []
        idx = 0
        probe = DEVMODEW()
        probe.dmSize = ctypes.sizeof(DEVMODEW)
        while user32.EnumDisplaySettingsW(dev_name, idx, ctypes.byref(probe)):
            if (
                probe.dmPelsWidth == cur.dmPelsWidth
                and probe.dmPelsHeight == cur.dmPelsHeight
                and probe.dmBitsPerPel == cur.dmBitsPerPel
            ):
                candidates.append(int(probe.dmDisplayFrequency))
            idx += 1

        if not candidates:
            return None

        best_hz: int | None = None
        best_score = 1e9
        for hz in sorted(set(candidates)):
            if hz < 23:
                continue
            for mult in (1, 2, 3, 4, 5):
                target = video_fps * mult
                err = abs(hz - target)
                rel_err = err / max(target, 1.0)
                if rel_err < 0.015:
                    score = rel_err * 1000.0 + mult * 0.1
                    if score < best_score:
                        best_score = score
                        best_hz = hz

        if best_hz is None or best_hz == int(cur.dmDisplayFrequency):
            return None

        if self._saved_mode is None:
            saved = DEVMODEW()
            saved.dmSize = ctypes.sizeof(DEVMODEW)
            ctypes.memmove(ctypes.byref(saved), ctypes.byref(cur), ctypes.sizeof(DEVMODEW))
            self._saved_mode = saved
            self._saved_device = dev_name

        new_mode = DEVMODEW()
        new_mode.dmSize = ctypes.sizeof(DEVMODEW)
        ctypes.memmove(ctypes.byref(new_mode), ctypes.byref(cur), ctypes.sizeof(DEVMODEW))
        new_mode.dmFields = DM_DISPLAYFREQUENCY
        new_mode.dmDisplayFrequency = best_hz
        res = user32.ChangeDisplaySettingsExW(
            dev_name, ctypes.byref(new_mode), None, CDS_FULLSCREEN, None
        )
        if res == DISP_CHANGE_SUCCESSFUL:
            return best_hz
        return None

    def restore(self) -> None:
        if sys.platform != "win32" or self._saved_mode is None:
            return
        try:
            ctypes.windll.user32.ChangeDisplaySettingsExW(
                self._saved_device or None,
                ctypes.byref(self._saved_mode),
                None,
                0,
                None,
            )
        except Exception:
            pass
        finally:
            self._saved_mode = None
            self._saved_device = ""


from dataclasses import dataclass as _dataclass

WAVE_FORMAT_EXTENSIBLE = 0xFFFE


def parse_waveformat_bytes(raw: bytes) -> dict[str, int | str]:
    """Parse WAVEFORMATEX / WAVEFORMATEXTENSIBLE (0xFFFE) byte buffer safely."""
    if not raw or len(raw) < 16:
        return {}
    if len(raw) >= 18:
        w_format_tag, n_channels, n_samples_per_sec, n_avg_bytes_per_sec, n_block_align, w_bits_per_sample, cb_size = (
            struct.unpack_from("<HHIIHHH", raw, 0)
        )
    else:
        w_format_tag, n_channels, n_samples_per_sec, n_avg_bytes_per_sec, n_block_align, w_bits_per_sample = (
            struct.unpack_from("<HHIIHH", raw, 0)
        )
        cb_size = 0

    valid_bits = int(w_bits_per_sample)
    channel_mask = 0
    subformat = ""
    if int(w_format_tag) == WAVE_FORMAT_EXTENSIBLE and cb_size >= 22 and len(raw) >= 40:
        w_valid_bits, channel_mask, sub_bytes = struct.unpack_from("<HI16s", raw, 18)
        if w_valid_bits > 0 and (w_bits_per_sample <= 0 or w_valid_bits <= w_bits_per_sample):
            valid_bits = int(w_valid_bits)
        d1, d2, d3 = struct.unpack_from("<IHH", sub_bytes, 0)
        d4 = sub_bytes[8:16]
        subformat = f"{{{d1:08X}-{d2:04X}-{d3:04X}-{d4[:2].hex().upper()}-{d4[2:].hex().upper()}}}"

    container_bits = int(w_bits_per_sample) if w_bits_per_sample > 0 else int(valid_bits)
    avg_bytes = int(n_avg_bytes_per_sec)
    if avg_bytes <= 0 and n_samples_per_sec > 0 and n_channels > 0 and container_bits > 0:
        avg_bytes = (int(n_samples_per_sec) * int(n_channels) * container_bits) // 8
    bitrate_bps = avg_bytes * 8 if avg_bytes > 0 else (
        int(n_samples_per_sec) * int(n_channels) * container_bits
        if (n_samples_per_sec > 0 and n_channels > 0 and container_bits > 0)
        else 0
    )
    return {
        "format_tag": int(w_format_tag),
        "channels": int(n_channels),
        "sample_rate": int(n_samples_per_sec),
        "avg_bytes_per_sec": avg_bytes,
        "block_align": int(n_block_align),
        "bits_per_sample": container_bits,
        "valid_bits_per_sample": int(valid_bits) if valid_bits > 0 else container_bits,
        "channel_mask": int(channel_mask),
        "subformat": subformat,
        "bitrate_bps": int(bitrate_bps),
    }


@_dataclass
class AudioEndpointInfo:
    """Active Windows WASAPI / CoreAudio output endpoint telemetry."""

    device_id: str = ""
    friendly_name: str = ""
    enumerator_name: str = ""
    form_factor: int = -1
    sample_rate: int = 48000
    channels: int = 2
    bits_per_sample: int = 32
    period_ms: float = 10.0
    min_period_ms: float = 3.0
    is_bluetooth: bool = False
    is_headphones: bool = False
    recommended_profile: str = "speakers"
    valid_bits_per_sample: int = 0
    avg_bytes_per_sec: int = 0
    format_tag: int = 0
    hw_format: tuple[int, int, int] = (0, 0, 0)  # rate, channels, bits that Windows sends to the hardware in shared mode

    @property
    def bitrate_bps(self) -> int:
        if self.avg_bytes_per_sec > 0:
            return int(self.avg_bytes_per_sec) * 8
        if self.sample_rate > 0 and self.channels > 0 and self.bits_per_sample > 0:
            return int(self.sample_rate) * int(self.channels) * int(self.bits_per_sample)
        return 0


def query_active_audio_endpoint_info(preferred_device: str = "auto") -> AudioEndpointInfo:
    """Query the active CoreAudio endpoint for mix sample rate, BT/Headphone classification, and WASAPI period."""
    info = AudioEndpointInfo()
    if sys.platform != "win32":
        return info
    try:
        import comtypes
        from comtypes import CLSCTX_ALL, COMMETHOD, GUID, IUnknown

        class WAVEFORMATEX(ctypes.Structure):
            _pack_ = 1
            _fields_ = [
                ("wFormatTag", wintypes.WORD),
                ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD),
            ]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [
                ("vt", wintypes.WORD),
                ("r1", wintypes.WORD),
                ("r2", wintypes.WORD),
                ("r3", wintypes.WORD),
                ("val", ctypes.c_void_p),
                ("val2", ctypes.c_void_p),
            ]

        class IPropertyStore(IUnknown):
            _iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
            _methods_ = [
                COMMETHOD([], ctypes.HRESULT, "GetCount", (["out"], ctypes.POINTER(wintypes.DWORD), "cProps")),
                COMMETHOD([], ctypes.HRESULT, "GetAt", (["in"], wintypes.DWORD, "iProp"), (["out"], ctypes.POINTER(PROPERTYKEY), "pkey")),
                COMMETHOD([], ctypes.HRESULT, "GetValue", (["in"], ctypes.POINTER(PROPERTYKEY), "key"), (["out"], ctypes.POINTER(PROPVARIANT), "pv")),
            ]

        class IMMDevice(IUnknown):
            _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
            _methods_ = [
                COMMETHOD([], ctypes.HRESULT, "Activate", (["in"], ctypes.POINTER(GUID), "iid"), (["in"], wintypes.DWORD, "dwClsCtx"), (["in"], ctypes.c_void_p, "pActivationParams"), (["out"], ctypes.POINTER(ctypes.c_void_p), "ppInterface")),
                COMMETHOD([], ctypes.HRESULT, "OpenPropertyStore", (["in"], wintypes.DWORD, "stgmAccess"), (["out"], ctypes.POINTER(ctypes.POINTER(IPropertyStore)), "ppProperties")),
                COMMETHOD([], ctypes.HRESULT, "GetId", (["out"], ctypes.POINTER(wintypes.LPWSTR), "ppstrId")),
                COMMETHOD([], ctypes.HRESULT, "GetState", (["out"], ctypes.POINTER(wintypes.DWORD), "pdwState")),
            ]

        class IMMDeviceCollection(IUnknown):
            _iid_ = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}")
            _methods_ = [
                COMMETHOD([], ctypes.HRESULT, "GetCount", (["out"], ctypes.POINTER(wintypes.UINT), "pcDevices")),
                COMMETHOD([], ctypes.HRESULT, "Item", (["in"], wintypes.UINT, "nDevice"), (["out"], ctypes.POINTER(ctypes.POINTER(IMMDevice)), "ppDevice")),
            ]

        class IMMDeviceEnumerator(IUnknown):
            _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            _methods_ = [
                COMMETHOD([], ctypes.HRESULT, "EnumAudioEndpoints", (["in"], wintypes.DWORD, "dataFlow"), (["in"], wintypes.DWORD, "dwStateMask"), (["out"], ctypes.POINTER(ctypes.POINTER(IMMDeviceCollection)), "ppDevices")),
                COMMETHOD([], ctypes.HRESULT, "GetDefaultAudioEndpoint", (["in"], wintypes.DWORD, "dataFlow"), (["in"], wintypes.DWORD, "role"), (["out"], ctypes.POINTER(ctypes.POINTER(IMMDevice)), "ppEndpoint")),
            ]

        class IAudioClient(IUnknown):
            _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
            _methods_ = [
                COMMETHOD([], ctypes.HRESULT, "Initialize"),
                COMMETHOD([], ctypes.HRESULT, "GetBufferSize", (["out"], ctypes.POINTER(wintypes.UINT), "pNumBufferFrames")),
                COMMETHOD([], ctypes.HRESULT, "GetStreamLatency", (["out"], ctypes.POINTER(ctypes.c_longlong), "phnsLatency")),
                COMMETHOD([], ctypes.HRESULT, "GetCurrentPadding", (["out"], ctypes.POINTER(wintypes.UINT), "pNumPaddingFrames")),
                COMMETHOD([], ctypes.HRESULT, "IsFormatSupported"),
                COMMETHOD([], ctypes.HRESULT, "GetMixFormat", (["out"], ctypes.POINTER(ctypes.POINTER(WAVEFORMATEX)), "ppDeviceFormat")),
                COMMETHOD([], ctypes.HRESULT, "GetDevicePeriod", (["out"], ctypes.POINTER(ctypes.c_longlong), "phnsDefaultDevicePeriod"), (["out"], ctypes.POINTER(ctypes.c_longlong), "phnsMinimumDevicePeriod")),
            ]

        CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        PKEY_FriendlyName = PROPERTYKEY(GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)
        PKEY_Enumerator = PROPERTYKEY(GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 24)
        PKEY_DeviceFormat = PROPERTYKEY(GUID("{F19F064D-082C-4E27-BC73-6882A1BB8E4C}"), 0)
        PKEY_FormFactor = PROPERTYKEY(GUID("{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E}"), 0)

        ole32 = ctypes.windll.ole32
        COINIT_APARTMENTTHREADED = 0x2
        S_OK = 0x00000000
        S_FALSE = 0x00000001
        RPC_E_CHANGED_MODE = 0x80010106
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        hr = int(ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)) & 0xFFFFFFFF
        if hr not in (S_OK, S_FALSE, RPC_E_CHANGED_MODE):
            return info
        should_uninit = hr in (S_OK, S_FALSE)

        def _query_com() -> None:
            enum = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, CLSCTX_ALL)

            def _read_prop_str(ps, key) -> str:
                pv = ps.GetValue(ctypes.byref(key))
                try:
                    if pv.vt == 31 and pv.val:
                        return ctypes.wstring_at(pv.val).strip()
                finally:
                    try:
                        ole32.PropVariantClear(ctypes.byref(pv))
                    except Exception:
                        pass
                return ""

            def _read_prop_u32(ps, key, default: int = -1) -> int:
                pv = ps.GetValue(ctypes.byref(key))
                try:
                    if pv.vt in (3, 19, 22, 23):
                        return int(ctypes.c_uint32(pv.val or 0).value)
                finally:
                    try:
                        ole32.PropVariantClear(ctypes.byref(pv))
                    except Exception:
                        pass
                return default

            def _read_prop_blob(ps, key) -> bytes:
                pv = ps.GetValue(ctypes.byref(key))
                try:
                    size = int(ctypes.c_uint32(pv.val or 0).value)
                    return ctypes.string_at(pv.val2, size) if pv.vt == 65 and pv.val2 and 16 <= size <= 128 else b""
                finally:
                    try:
                        ole32.PropVariantClear(ctypes.byref(pv))
                    except Exception:
                        pass

            dev = None
            target = (preferred_device or "auto").strip()
            if target.lower().startswith("wasapi/"):
                target = target[7:].strip()
            if target and target.lower() != "auto":
                try:
                    coll = enum.EnumAudioEndpoints(0, 1)
                    cnt = coll.GetCount()
                    t_low = target.lower()
                    for i in range(cnt):
                        cand = coll.Item(i)
                        cid = ""
                        cname = ""
                        try:
                            cid_ptr = cand.GetId()
                            cid = str(cid_ptr or "")
                        except Exception:
                            cid = ""
                        try:
                            cps = cand.OpenPropertyStore(0)
                            cname = _read_prop_str(cps, PKEY_FriendlyName)
                        except Exception:
                            cname = ""
                        if (cid and cid.lower() == t_low) or (cname and t_low in cname.lower()):
                            dev = cand
                            break
                except Exception:
                    dev = None

            if dev is None:
                dev = enum.GetDefaultAudioEndpoint(0, 0)

            try:
                dev_id_ptr = dev.GetId()
                info.device_id = str(dev_id_ptr or "")
            except Exception:
                pass

            try:
                ps = dev.OpenPropertyStore(0)
                info.friendly_name = _read_prop_str(ps, PKEY_FriendlyName)
                info.enumerator_name = _read_prop_str(ps, PKEY_Enumerator)
                info.form_factor = _read_prop_u32(ps, PKEY_FormFactor, -1)
                hw = parse_waveformat_bytes(_read_prop_blob(ps, PKEY_DeviceFormat))
                info.hw_format = tuple(int(hw.get(k) or 0) for k in ("sample_rate", "channels", "valid_bits_per_sample"))
            except Exception:
                pass

            try:
                ac_ptr = dev.Activate(ctypes.byref(IAudioClient._iid_), CLSCTX_ALL, None)
                ac = ctypes.cast(ac_ptr, ctypes.POINTER(IAudioClient))
                fmt_ptr = ac.GetMixFormat()
                if fmt_ptr:
                    try:
                        fmt = fmt_ptr.contents
                        extra_len = min(max(0, int(fmt.cbSize)), 64) if fmt.wFormatTag == WAVE_FORMAT_EXTENSIBLE else 0
                        raw_fmt = ctypes.string_at(fmt_ptr, 18 + extra_len)
                        parsed = parse_waveformat_bytes(raw_fmt)
                        if int(parsed.get("sample_rate") or 0) > 0:
                            info.sample_rate = int(parsed["sample_rate"])
                        if int(parsed.get("channels") or 0) > 0:
                            info.channels = int(parsed["channels"])
                        if int(parsed.get("bits_per_sample") or 0) > 0:
                            info.bits_per_sample = int(parsed["bits_per_sample"])
                        if int(parsed.get("valid_bits_per_sample") or 0) > 0:
                            info.valid_bits_per_sample = int(parsed["valid_bits_per_sample"])
                        if int(parsed.get("avg_bytes_per_sec") or 0) > 0:
                            info.avg_bytes_per_sec = int(parsed["avg_bytes_per_sec"])
                        info.format_tag = int(parsed.get("format_tag") or 0)
                    finally:
                        ole32.CoTaskMemFree(fmt_ptr)
                try:
                    def_p, min_p = ac.GetDevicePeriod()
                    info.period_ms = round(float(def_p) / 10000.0, 2)
                    info.min_period_ms = round(float(min_p) / 10000.0, 2)
                except Exception:
                    pass
            except Exception:
                pass

            enum_u = info.enumerator_name.upper()
            name_l = info.friendly_name.lower()
            info.is_bluetooth = bool(
                enum_u.startswith("BTH")  # BTHENUM music, BTHHFENUM calls, BTHLE... LE Audio
                or "bluetooth" in name_l
                or "a2dp" in name_l
                or "hands-free" in name_l
            )
            info.is_headphones = bool(
                info.form_factor in (3, 5)
                or info.is_bluetooth
                or any(
                    k in name_l
                    for k in (
                        "headphone",
                        "headset",
                        "earphone",
                        "earbud",
                        "airpod",
                        "buds",
                        "aux",
                        "iem",
                        "wh-",
                        "wf-",
                    )
                )
            )
            info.recommended_profile = "headphones" if info.is_headphones else "speakers"

        try:
            _query_com()
        finally:
            if should_uninit:
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass
    except Exception:
        pass
    return info


class HardwareBrightnessManager:
    """Adjusts laptop WMI / external DDC/CI monitor brightness during playback and restores it cleanly."""

    def __init__(self) -> None:
        self._saved_brightness: int | None = None
        self._saved_backend: str = ""
        self._saved_hwnd: int = 0
        try:
            import atexit as _atexit

            _atexit.register(self.restore)
        except Exception:
            pass

    @staticmethod
    def _wmi_get_set(new_level: int | None = None) -> tuple[int, bool]:
        """Query WMI brightness, and optionally apply `new_level` (0..100). Returns (current_level, applied)."""
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            loc = comtypes.client.CreateObject("WbemScripting.SWbemLocator")
            svc = loc.ConnectServer(".", r"root\WMI")
            cur = -1
            for m in svc.ExecQuery("SELECT * FROM WmiMonitorBrightness"):
                cur = int(m.Properties_("CurrentBrightness").Value)
                break
            if cur < 0:
                return -1, False
            if new_level is None:
                return cur, True
            lv = max(0, min(100, int(new_level)))
            ok = False
            for m in svc.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods"):
                in_p = m.Methods_("WmiSetBrightness").InParameters.SpawnInstance_()
                in_p.Properties_("Timeout").Value = 1
                in_p.Properties_("Brightness").Value = lv
                m.ExecMethod_("WmiSetBrightness", in_p)
                ok = True
            return cur, ok
        except Exception:
            return -1, False

    @staticmethod
    def _dxva2_get_set(new_level: int | None = None, hwnd: int = 0) -> tuple[int, bool]:
        """Query or set external monitor DDC/CI brightness via dxva2.dll. Returns (current_pct, applied)."""
        try:
            class PHYSICAL_MONITOR(ctypes.Structure):
                _fields_ = [
                    ("hPhysicalMonitor", wintypes.HANDLE),
                    ("szPhysicalMonitorDescription", wintypes.WCHAR * 128),
                ]

            dxva2 = ctypes.windll.dxva2
            user32 = ctypes.windll.user32
            if hwnd:
                hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)
            else:
                hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)
            cnt = wintypes.DWORD(0)
            if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(cnt)) or cnt.value <= 0:
                return -1, False
            arr = (PHYSICAL_MONITOR * cnt.value)()
            if not dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, cnt.value, arr):
                return -1, False
            try:
                mn = wintypes.DWORD()
                cur = wintypes.DWORD()
                mx = wintypes.DWORD()
                if not dxva2.GetMonitorBrightness(
                    arr[0].hPhysicalMonitor, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx)
                ):
                    return -1, False
                span = max(1, int(mx.value) - int(mn.value))
                cur_pct = int(round((int(cur.value) - int(mn.value)) * 100.0 / span))
                if new_level is None:
                    return max(0, min(100, cur_pct)), True
                lv = max(0, min(100, int(new_level)))
                raw = int(round(int(mn.value) + (lv / 100.0) * span))
                ok = True
                for i in range(cnt.value):
                    if not dxva2.SetMonitorBrightness(arr[i].hPhysicalMonitor, wintypes.DWORD(raw)):
                        ok = False
                return max(0, min(100, cur_pct)), ok
            finally:
                dxva2.DestroyPhysicalMonitors(cnt.value, arr)
        except Exception:
            return -1, False

    def query_current(self, hwnd: int | None = None) -> tuple[int, str]:
        if sys.platform != "win32":
            return -1, "none"
        cur, ok = self._wmi_get_set(None)
        if ok and cur >= 0:
            return cur, "wmi"
        cur, ok = self._dxva2_get_set(None, int(hwnd or 0))
        if ok and cur >= 0:
            return cur, "dxva2"
        return -1, "none"

    def apply(self, target_percent: int, hwnd: int | None = None) -> bool:
        if sys.platform != "win32":
            return False
        if target_percent < 0:
            self.restore()
            return False
        target = max(5, min(100, int(target_percent)))
        if self._saved_brightness is None:
            cur, backend = self.query_current(hwnd)
            if cur >= 0 and backend != "none":
                self._saved_brightness = cur
                self._saved_backend = backend
                self._saved_hwnd = int(hwnd or 0)
            else:
                return False
        if self._saved_backend == "wmi":
            _, ok = self._wmi_get_set(target)
            return ok
        if self._saved_backend == "dxva2":
            _, ok = self._dxva2_get_set(target, int(hwnd or self._saved_hwnd or 0))
            return ok
        return False

    def restore(self) -> None:
        if sys.platform != "win32" or self._saved_brightness is None:
            return
        try:
            if self._saved_backend == "wmi":
                self._wmi_get_set(self._saved_brightness)
            elif self._saved_backend == "dxva2":
                self._dxva2_get_set(self._saved_brightness, self._saved_hwnd)
        except Exception:
            pass
        finally:
            self._saved_brightness = None
            self._saved_backend = ""
            self._saved_hwnd = 0


def get_display_resolution(hwnd: int | None = None) -> tuple[int, int]:
    """Return physical pixel width x height of the monitor containing *hwnd* (or primary monitor)."""
    if sys.platform != "win32":
        return 0, 0
    try:
        class _MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32),
            ]

        user32 = ctypes.windll.user32
        hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2) if hwnd else user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            dm = DEVMODEW()
            dm.dmSize = ctypes.sizeof(DEVMODEW)
            if mi.szDevice and user32.EnumDisplaySettingsW(mi.szDevice, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
                if int(dm.dmPelsWidth) > 0 and int(dm.dmPelsHeight) > 0:
                    return int(dm.dmPelsWidth), int(dm.dmPelsHeight)
            w = max(0, int(mi.rcMonitor.right - mi.rcMonitor.left))
            h = max(0, int(mi.rcMonitor.bottom - mi.rcMonitor.top))
            if w > 0 and h > 0:
                return w, h
    except Exception:
        pass
    return 0, 0
