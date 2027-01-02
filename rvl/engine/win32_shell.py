"""Windows 11 DWM Mica/Acrylic, ITaskbarList3, Jump List, SMTC, Media Keys, Toast & Volume Mixer."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QSystemTrayIcon, QWidget

from rvl.engine.dll_loader import get_resource_path, is_portable_mode

# Ensure STA apartment before importing comtypes
if sys.platform == "win32" and not hasattr(sys, "coinit_flags"):
    sys.coinit_flags = 2  # COINIT_APARTMENTTHREADED

# DWM constants (Windows 10/11)
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_COLOR_NONE = 0xFFFFFFFE
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2  # Mica
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic
DWMSBT_TABBEDWINDOW = 4  # Mica-Alt

# Windows 10/11 undocumented SetWindowCompositionAttribute fallback constants
_WCA_ACCENT_POLICY = 19
_ACCENT_DISABLED = 0
_ACCENT_ENABLE_BLURBEHIND = 3
_ACCENT_ENABLE_ACRYLICBLURBEHIND = 4


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint32),
        ("AnimationId", ctypes.c_int),
    ]


class _WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


def is_win11_backdrop_supported() -> bool:
    """Return True on Windows 11 22H2+ (build >= 22621) where DWMWA_SYSTEMBACKDROP_TYPE is supported."""
    if sys.platform != "win32":
        return False
    try:
        return sys.getwindowsversion().build >= 22621
    except Exception:
        return False


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


_DWM_STATE: dict[int, tuple[bool, str, str, int, bool, bool]] = {}


def apply_overlay_dwm_backdrop(
    hwnd: int,
    *,
    dark: bool = True,
    mode: str = "acrylic",
    corner: str = "round",
    tint_abgr: int = 0x281C1818,
    enabled: bool = True,
    extend_frame: bool = False,
) -> bool:
    """Apply real frosted Acrylic/Mica blur & rounded corners to an owned top-level overlay or QMenu HWND.

    Uses SetWindowCompositionAttribute (ACCENT_ENABLE_ACRYLICBLURBEHIND) on both Windows 10 and
    Windows 11 for WS_EX_LAYERED / WA_TranslucentBackground windows (where DWMWA_SYSTEMBACKDROP_TYPE
    alone does not blur behind libmpv D3D11 swapchains), with DWMWA_SYSTEMBACKDROP_TYPE fallback.
    """
    if sys.platform != "win32" or not hwnd:
        return False
    sb_key = (mode or "none").lower() if enabled else "none"
    d_key = (bool(dark), sb_key, str(corner), int(tint_abgr) & 0xFFFFFFFF, bool(enabled), bool(extend_frame))
    if _DWM_STATE.get(int(hwnd)) == d_key:
        return sb_key in ("clear", "blur", "acrylic", "mica", "mica_alt")
    if len(_DWM_STATE) > 48:
        try:
            u32 = ctypes.windll.user32
            for h in [k for k in list(_DWM_STATE) if not u32.IsWindow(wintypes.HWND(k))]:
                _DWM_STATE.pop(h, None)
        except Exception:
            pass
    applied_blur = False
    try:
        dwm = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32
        dark_val = ctypes.c_int(1 if dark else 0)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark_val), 4)

        sb_mode = (mode or "none").lower() if enabled else "none"
        # In "clear" or "none" mode, disable DWM's native 8px rounded backplate/border so
        # custom rounded cards (>8px) and SetWindowRgn never show white/grey boxy corners.
        eff_corner = "none" if sb_mode in ("clear", "none") else corner
        corner_map = {
            "round": DWMWCP_ROUND,
            "small": DWMWCP_ROUNDSMALL,
            "none": DWMWCP_DONOTROUND,
            "default": DWMWCP_DEFAULT,
        }
        corner_val = ctypes.c_int(corner_map.get(eff_corner, DWMWCP_DONOTROUND))
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner_val), 4)
        # Hide Windows 11's native 1px outer frame border on frameless glass overlays (Qt draws our own rim)
        if not extend_frame:
            no_border = ctypes.c_uint32(DWMWA_COLOR_NONE)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_BORDER_COLOR, ctypes.byref(no_border), 4)

        if extend_frame and enabled:
            margins = _MARGINS(-1, -1, -1, -1)
            dwm.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))

        wca_fn = getattr(user32, "SetWindowCompositionAttribute", None)
        if wca_fn is not None:
            wca_fn.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWCOMPOSITIONATTRIBDATA)]
            wca_fn.restype = wintypes.BOOL

        if sb_mode == "clear":
            # See-through glass over the live video: DWM blur/acrylic cannot sample mpv's GPU
            # swapchain and renders it BLACK, so we disable every DWM material and let the
            # window's own per-pixel alpha tint show the real video underneath.
            if is_win11_backdrop_supported():
                sb_none = ctypes.c_int(DWMSBT_NONE)
                dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(sb_none), 4)
            if wca_fn is not None:
                pol = _ACCENT_POLICY(_ACCENT_DISABLED, 0, 0, 0)
                data = _WINDOWCOMPOSITIONATTRIBDATA(_WCA_ACCENT_POLICY, ctypes.addressof(pol), ctypes.sizeof(pol))
                wca_fn(wintypes.HWND(hwnd), ctypes.byref(data))
            no_border = ctypes.c_uint32(DWMWA_COLOR_NONE)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_BORDER_COLOR, ctypes.byref(no_border), 4)
            _DWM_STATE[int(hwnd)] = d_key
            return True
        if sb_mode == "blur" and wca_fn is not None and not extend_frame:
            # Plain Gaussian blur-behind with no acrylic luminosity/noise layer: the window's own
            # per-pixel alpha tint decides how light/dark the glass is, so it stays truly see-through.
            if is_win11_backdrop_supported():
                sb_none = ctypes.c_int(DWMSBT_NONE)
                dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(sb_none), 4)
            pol = _ACCENT_POLICY(_ACCENT_ENABLE_BLURBEHIND, 0, 0, 0)
            data = _WINDOWCOMPOSITIONATTRIBDATA(_WCA_ACCENT_POLICY, ctypes.addressof(pol), ctypes.sizeof(pol))
            applied_blur = bool(wca_fn(wintypes.HWND(hwnd), ctypes.byref(data)))
            if applied_blur:
                _DWM_STATE[int(hwnd)] = d_key
                return True
            sb_mode = "acrylic"
        elif sb_mode == "blur":
            sb_mode = "acrylic"
        if sb_mode in ("acrylic", "mica", "mica_alt"):
            # On Windows 10/11 WS_EX_LAYERED / QMenu Qt windows, ACCENT_ENABLE_ACRYLICBLURBEHIND blurs live content underneath.
            # Keep tint alpha >= 0x01 because Win11 ignores alpha == 0x00, and pass addressof(pol) (c_void_p rejects byref).
            eff_tint = int(tint_abgr) & 0xFFFFFFFF
            if (eff_tint >> 24) == 0:
                eff_tint |= 0x20000000
            if wca_fn is not None and not extend_frame:
                pol = _ACCENT_POLICY(_ACCENT_ENABLE_ACRYLICBLURBEHIND, 0, eff_tint, 0)
                data = _WINDOWCOMPOSITIONATTRIBDATA(_WCA_ACCENT_POLICY, ctypes.addressof(pol), ctypes.sizeof(pol))
                applied_blur = bool(wca_fn(wintypes.HWND(hwnd), ctypes.byref(data)))
            if not applied_blur and is_win11_backdrop_supported():
                sb_map = {
                    "mica": DWMSBT_MAINWINDOW,
                    "acrylic": DWMSBT_TRANSIENTWINDOW,
                    "mica_alt": DWMSBT_TABBEDWINDOW,
                }
                sb_val = ctypes.c_int(sb_map.get(sb_mode, DWMSBT_TRANSIENTWINDOW))
                hr = dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(sb_val), 4)
                applied_blur = (hr == 0)
            if not applied_blur and wca_fn is not None:
                pol = _ACCENT_POLICY(_ACCENT_ENABLE_ACRYLICBLURBEHIND, 0, eff_tint, 0)
                data = _WINDOWCOMPOSITIONATTRIBDATA(_WCA_ACCENT_POLICY, ctypes.addressof(pol), ctypes.sizeof(pol))
                applied_blur = bool(wca_fn(wintypes.HWND(hwnd), ctypes.byref(data)))
        else:
            if is_win11_backdrop_supported():
                sb_val = ctypes.c_int(DWMSBT_NONE)
                dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(sb_val), 4)
            if wca_fn is not None:
                pol = _ACCENT_POLICY(_ACCENT_DISABLED, 0, 0, 0)
                data = _WINDOWCOMPOSITIONATTRIBDATA(_WCA_ACCENT_POLICY, ctypes.addressof(pol), ctypes.sizeof(pol))
                wca_fn(wintypes.HWND(hwnd), ctypes.byref(data))
    except Exception:
        return False
    _DWM_STATE[int(hwnd)] = d_key
    return applied_blur


_REGION_STATE: dict[int, tuple[int, int, int]] = {}


def apply_rounded_window_region(
    hwnd: int,
    width: int,
    height: int,
    radius: float,
    dpr: float = 1.0,
) -> None:
    """Clip a Win32 HWND (physical px) to a rounded rect so Acrylic blur matches radii > 8px with zero boxy corners."""
    if sys.platform != "win32" or not hwnd or width <= 0 or height <= 0:
        return
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        scale = max(1.0, float(dpr))
        pr = max(0, int(round(radius * scale)))
        if pr <= 0:
            # Clearing is only needed if we clipped this window before; an unconditional
            # SetWindowRgn(None, redraw=True) forces a full repaint on every resize/move.
            if _REGION_STATE.pop(int(hwnd), None) is not None:
                user32.SetWindowRgn(wintypes.HWND(hwnd), None, True)
            return
        if len(_REGION_STATE) > 32:
            dead = [h for h in list(_REGION_STATE) if not user32.IsWindow(wintypes.HWND(h))]
            for h in dead:
                _REGION_STATE.pop(h, None)
        pw = max(1, int(round(width * scale)))
        ph = max(1, int(round(height * scale)))
        key = (pw, ph, pr)
        if _REGION_STATE.get(int(hwnd)) == key:
            return  # identical region already applied
        _REGION_STATE[int(hwnd)] = key
        pr = min(pr, min(pw, ph) // 2)
        # Disable Win11's 8px native corner frame/border so it cannot draw an extra boxy line outside SetWindowRgn
        try:
            dwm = ctypes.windll.dwmapi
            donot_round = ctypes.c_int(DWMWCP_DONOTROUND)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(donot_round), 4)
            no_border = ctypes.c_uint32(DWMWA_COLOR_NONE)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_BORDER_COLOR, ctypes.byref(no_border), 4)
        except Exception:
            pass
        rgn = gdi32.CreateRoundRectRgn(0, 0, pw + 1, ph + 1, pr * 2, pr * 2)
        if rgn:
            # SetWindowRgn takes ownership of rgn on success; only delete on failure.
            if not user32.SetWindowRgn(wintypes.HWND(hwnd), rgn, True):
                gdi32.DeleteObject(rgn)
    except Exception:
        pass


_MULTI_REGION_STATE: dict[int, tuple[tuple[int, int, int, int, int], ...]] = {}


def apply_rounded_rects_region(
    hwnd: int,
    rects: list[tuple[int, int, int, int, float]],
    dpr: float = 1.0,
) -> None:
    """Clip a Win32 HWND to the union of rounded rects (logical px) for multi-capsule transparent bars."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        scale = max(1.0, float(dpr))
        if len(_MULTI_REGION_STATE) > 32:
            dead = [h for h in list(_MULTI_REGION_STATE) if not user32.IsWindow(wintypes.HWND(h))]
            for h in dead:
                _MULTI_REGION_STATE.pop(h, None)
        px_rects: list[tuple[int, int, int, int, int]] = []
        for x, y, w, h, rad in rects:
            if w <= 0 or h <= 0:
                continue
            px = int(round(x * scale))
            py = int(round(y * scale))
            pw = max(1, int(round(w * scale)))
            ph = max(1, int(round(h * scale)))
            pr = max(0, min(int(round(rad * scale)), min(pw, ph) // 2))
            px_rects.append((px, py, pw, ph, pr))
        key = tuple(px_rects)
        if not key:
            if _MULTI_REGION_STATE.pop(int(hwnd), None) is not None:
                user32.SetWindowRgn(wintypes.HWND(hwnd), None, True)
            return
        if _MULTI_REGION_STATE.get(int(hwnd)) == key:
            return
        _MULTI_REGION_STATE[int(hwnd)] = key
        try:
            dwm = ctypes.windll.dwmapi
            donot_round = ctypes.c_int(DWMWCP_DONOTROUND)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(donot_round), 4)
            no_border = ctypes.c_uint32(DWMWA_COLOR_NONE)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_BORDER_COLOR, ctypes.byref(no_border), 4)
        except Exception:
            pass
        RGN_OR = 2
        combined = gdi32.CreateRectRgn(0, 0, 0, 0)
        if not combined:
            return
        for px, py, pw, ph, pr in key:
            part = gdi32.CreateRoundRectRgn(px, py, px + pw + 1, py + ph + 1, pr * 2, pr * 2)
            if part:
                gdi32.CombineRgn(combined, combined, part, RGN_OR)
                gdi32.DeleteObject(part)
        if not user32.SetWindowRgn(wintypes.HWND(hwnd), combined, True):
            gdi32.DeleteObject(combined)
    except Exception:
        pass


def window_corner_radius(hwnd: int) -> int:
    """Corner radius (physical px) this window was clipped to; 0 if it was not."""
    region = _REGION_STATE.get(int(hwnd))
    return region[2] if region else 0


def glass_panel_rects(hwnd: int, width: int, height: int) -> list[tuple[int, int, int, int, int]]:
    """Visible shape of a see-through glass window as (x, y, w, h, radius) in physical px; [] if it is not glass."""
    multi = _MULTI_REGION_STATE.get(int(hwnd))
    if multi:  # a row of separate glass capsules
        return list(multi)
    state = _DWM_STATE.get(int(hwnd))
    if state is None or state[1] != "clear":
        return []
    region = _REGION_STATE.get(int(hwnd))
    return [(0, 0, width, height, region[2] if region else 0)]


def set_hwnd_owned_not_topmost(hwnd: int, owner_hwnd: int) -> None:
    """Ensure a floating overlay HWND is owned by MainWindow without forcing global WS_EX_TOPMOST."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        GWLP_HWNDPARENT = -8
        HWND_NOTOPMOST = wintypes.HWND(-2)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        if owner_hwnd:
            user32.SetWindowLongPtrW(wintypes.HWND(hwnd), GWLP_HWNDPARENT, wintypes.HWND(owner_hwnd))
        user32.SetWindowPos(wintypes.HWND(hwnd), HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    except Exception:
        pass

# Taskbar progress flags (TBPFLAG)
TBPF_NOPROGRESS = 0x0
TBPF_INDETERMINATE = 0x1
TBPF_NORMAL = 0x2
TBPF_ERROR = 0x4
TBPF_PAUSED = 0x8

# Thumbnail toolbar constants
THB_ICON = 0x2
THB_TOOLTIP = 0x4
THB_FLAGS = 0x8
THBF_ENABLED = 0x0
THBN_CLICKED = 0x1800

BTN_PREV_ID = 1001
BTN_PLAY_PAUSE_ID = 1002
BTN_NEXT_ID = 1003

# Win32 messages & media keys
WM_DISPLAYCHANGE = 0x007E
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3


def set_caption_color(hwnd: int, r: int, g: int, b: int) -> bool:
    """Tint the title bar (Windows 11). Windows 10 refuses the attribute and keeps its dark title bar."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        col = ctypes.c_uint32((int(b) << 16) | (int(g) << 8) | int(r))  # DWMWA_CAPTION_COLOR, 0x00BBGGRR
        return ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 35, ctypes.byref(col), 4) == 0
    except Exception:
        return False


def apply_win11_window_style(hwnd: int, dark: bool, backdrop: str = "acrylic") -> None:
    """Apply Windows 11 immersive dark titlebar, rounded corners, and Mica/Acrylic backdrop."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwm = ctypes.windll.dwmapi
        bd = str(backdrop or "acrylic").strip().lower()
        if bd not in ("mica", "acrylic", "none"):
            bd = "acrylic"
        dark_val = ctypes.c_int(1 if dark else 0)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark_val), 4)

        corner = ctypes.c_int(DWMWCP_ROUND)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner), 4)

        sb_map = {"mica": DWMSBT_MAINWINDOW, "acrylic": DWMSBT_TRANSIENTWINDOW, "none": DWMSBT_NONE}
        sb_val = ctypes.c_int(sb_map.get(bd, DWMSBT_TRANSIENTWINDOW))
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(sb_val), 4)
        # Update Windows 11 caption bar color so switching Mica / Acrylic / Solid gives visible titlebar feedback.
        DWMWA_CAPTION_COLOR = 35
        cap_map = {
            "mica": 0x0018100D,     # #0D1018 cool Mica slate (COLORREF 0x00BBGGRR)
            "acrylic": 0x000B0706,  # #06070B deep Acrylic
            "none": 0x00201614,     # #141620 solid matte
        }
        cap_col = ctypes.c_uint32(cap_map.get(bd, 0x000B0706))
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CAPTION_COLOR, ctypes.byref(cap_col), 4)
    except Exception:
        pass


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


def _qimage_to_win32_hicon(img: QImage) -> int:
    """Convert a QImage (ARGB32) directly into a 32-bit alpha Win32 HICON handle."""
    if sys.platform != "win32" or img.isNull():
        return 0
    argb = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = argb.width(), argb.height()
    if w <= 0 or h <= 0:
        return 0
    byte_count = w * h * 4
    raw = bytes(argb.constBits())[:byte_count]

    gdi32 = ctypes.windll.gdi32
    user32 = ctypes.windll.user32
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
    gdi32.CreateBitmap.restype = wintypes.HBITMAP
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(_ICONINFO)]
    user32.CreateIconIndirect.restype = wintypes.HICON
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int

    bmi = _BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # Top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0  # BI_RGB

    hdc = user32.GetDC(None)
    bits_ptr = ctypes.c_void_p()
    hbm_color = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
    if hdc:
        user32.ReleaseDC(None, hdc)
    if not hbm_color or not bits_ptr:
        if hbm_color:
            gdi32.DeleteObject(hbm_color)
        return 0

    hbm_mask = None
    try:
        ctypes.memmove(bits_ptr.value, raw, len(raw))
        hbm_mask = gdi32.CreateBitmap(w, h, 1, 1, None)
        if not hbm_mask:
            return 0
        ii = _ICONINFO(fIcon=True, xHotspot=0, yHotspot=0, hbmMask=hbm_mask, hbmColor=hbm_color)
        hicon = user32.CreateIconIndirect(ctypes.byref(ii))
        return int(hicon or 0)
    finally:
        gdi32.DeleteObject(hbm_color)
        if hbm_mask:
            gdi32.DeleteObject(hbm_mask)


def _destroy_hicon(hicon: int) -> None:
    if sys.platform == "win32" and hicon:
        try:
            user32 = ctypes.windll.user32
            user32.DestroyIcon.argtypes = [wintypes.HICON]
            user32.DestroyIcon.restype = wintypes.BOOL
            user32.DestroyIcon(wintypes.HICON(int(hicon)))
        except Exception:
            pass


def _make_symbol_hicon(symbol: str, color_hex: str = "#F8FAFC") -> int:
    """Render a crisp 24x24 antialiased vector Win32 HICON for Taskbar thumbnail buttons."""
    size = 24
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor("#0F172A"), 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(QColor(color_hex))

    sym = symbol.strip().lower()
    if sym in ("⏮", "prev", "previous"):
        p.drawRoundedRect(4.5, 5.5, 2.8, 13.0, 1.0, 1.0)
        p.drawPolygon(QPolygonF([QPointF(18.5, 5.5), QPointF(8.5, 12.0), QPointF(18.5, 18.5)]))
    elif sym in ("▶", "play"):
        p.drawPolygon(QPolygonF([QPointF(7.0, 4.5), QPointF(19.5, 12.0), QPointF(7.0, 19.5)]))
    elif sym in ("⏸", "pause"):
        p.drawRoundedRect(6.0, 5.0, 4.2, 14.0, 1.2, 1.2)
        p.drawRoundedRect(13.8, 5.0, 4.2, 14.0, 1.2, 1.2)
    elif sym in ("⏭", "next"):
        p.drawPolygon(QPolygonF([QPointF(5.5, 5.5), QPointF(15.5, 12.0), QPointF(5.5, 18.5)]))
        p.drawRoundedRect(16.7, 5.5, 2.8, 13.0, 1.0, 1.0)
    else:
        p.setPen(QColor(color_hex))
        p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, symbol)
    p.end()
    return _qimage_to_win32_hicon(img)


def _create_fallback_hicon(symbol: str) -> int:
    """Create a 24x24 vector HICON for Taskbar thumbnail toolbar buttons."""
    if sys.platform != "win32":
        return 0
    try:
        hicon = _make_symbol_hicon(symbol)
        if hicon:
            return hicon
    except Exception:
        pass
    try:
        return int(ctypes.windll.user32.LoadIconW(None, 32512))
    except Exception:
        return 0


class TaskbarController:
    """Wraps Windows ITaskbarList3 for taskbar progress bar and Prev/Play-Pause/Next thumbnail buttons."""

    def __init__(self, hwnd: int) -> None:
        self.hwnd = int(hwnd)
        self._tb = None
        self._buttons_added = False
        self._thumb_icons: dict[int, int] = {}
        self._last_play_paused: bool | None = None
        self._init_com()

    def _init_com(self) -> None:
        if sys.platform != "win32" or not self.hwnd:
            return
        try:
            import comtypes
            from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

            class ITaskbarList(IUnknown):
                _iid_ = GUID("{56FDF342-FD6D-11d0-958A-006097C9A090}")
                _methods_ = [
                    COMMETHOD([], HRESULT, "HrInit"),
                    COMMETHOD([], HRESULT, "AddTab", (["in"], wintypes.HWND, "hwnd")),
                    COMMETHOD([], HRESULT, "DeleteTab", (["in"], wintypes.HWND, "hwnd")),
                    COMMETHOD([], HRESULT, "ActivateTab", (["in"], wintypes.HWND, "hwnd")),
                    COMMETHOD([], HRESULT, "SetActiveAlt", (["in"], wintypes.HWND, "hwnd")),
                ]

            class ITaskbarList2(ITaskbarList):
                _iid_ = GUID("{602D4995-B13A-429b-A66E-1935E44F4317}")
                _methods_ = [
                    COMMETHOD([], HRESULT, "MarkFullscreenWindow", (["in"], wintypes.HWND, "hwnd"), (["in"], wintypes.BOOL, "fFullscreen")),
                ]

            class THUMBBUTTON(ctypes.Structure):
                _fields_ = [
                    ("dwMask", wintypes.DWORD),
                    ("iId", wintypes.UINT),
                    ("iBitmap", wintypes.UINT),
                    ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 260),
                    ("dwFlags", wintypes.DWORD),
                ]

            class ITaskbarList3(ITaskbarList2):
                _iid_ = GUID("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}")
                _methods_ = [
                    COMMETHOD([], HRESULT, "SetProgressValue", (["in"], wintypes.HWND, "hwnd"), (["in"], ctypes.c_ulonglong, "ullCompleted"), (["in"], ctypes.c_ulonglong, "ullTotal")),
                    COMMETHOD([], HRESULT, "SetProgressState", (["in"], wintypes.HWND, "hwnd"), (["in"], ctypes.c_uint, "tbpFlags")),
                    COMMETHOD([], HRESULT, "RegisterTab", (["in"], wintypes.HWND, "hwndTab"), (["in"], wintypes.HWND, "hwndMDI")),
                    COMMETHOD([], HRESULT, "UnregisterTab", (["in"], wintypes.HWND, "hwndTab")),
                    COMMETHOD([], HRESULT, "SetTabOrder", (["in"], wintypes.HWND, "hwndTab"), (["in"], wintypes.HWND, "hwndInsertBefore")),
                    COMMETHOD([], HRESULT, "SetTabActive", (["in"], wintypes.HWND, "hwndTab"), (["in"], wintypes.HWND, "hwndMDI"), (["in"], wintypes.DWORD, "dwReserved")),
                    COMMETHOD([], HRESULT, "ThumbBarAddButtons", (["in"], wintypes.HWND, "hwnd"), (["in"], wintypes.UINT, "cButtons"), (["in"], ctypes.POINTER(THUMBBUTTON), "pButton")),
                    COMMETHOD([], HRESULT, "ThumbBarUpdateButtons", (["in"], wintypes.HWND, "hwnd"), (["in"], wintypes.UINT, "cButtons"), (["in"], ctypes.POINTER(THUMBBUTTON), "pButton")),
                ]

            self._THUMBBUTTON = THUMBBUTTON
            tb = comtypes.CoCreateInstance(
                GUID("{56FDF344-FD6D-11d0-958A-006097C9A090}"),
                interface=ITaskbarList3,
            )
            tb.HrInit()
            self._tb = tb
        except Exception:
            self._tb = None

    def ensure_thumb_buttons(self) -> None:
        if self._tb is None or self._buttons_added:
            return
        try:
            arr = (self._THUMBBUTTON * 3)()
            specs = [
                (BTN_PREV_ID, "prev", "Previous"),
                (BTN_PLAY_PAUSE_ID, "play", "Play"),
                (BTN_NEXT_ID, "next", "Next"),
            ]
            for idx, (bid, sym, tip) in enumerate(specs):
                hicon = _create_fallback_hicon(sym)
                self._thumb_icons[bid] = hicon
                arr[idx].dwMask = THB_ICON | THB_TOOLTIP | THB_FLAGS
                arr[idx].iId = bid
                arr[idx].hIcon = hicon
                arr[idx].szTip = tip
                arr[idx].dwFlags = THBF_ENABLED
            self._tb.ThumbBarAddButtons(self.hwnd, 3, arr)
            self._buttons_added = True
            self._last_play_paused = True
        except Exception:
            pass

    def update_play_pause_icon(self, paused: bool) -> None:
        if self._tb is None:
            return
        if not self._buttons_added:
            self.ensure_thumb_buttons()
        if not self._buttons_added or self._last_play_paused == bool(paused):
            return
        try:
            btn = (self._THUMBBUTTON * 1)()
            sym = "play" if paused else "pause"
            tip = "Play" if paused else "Pause"
            new_icon = _create_fallback_hicon(sym)
            old_icon = self._thumb_icons.get(BTN_PLAY_PAUSE_ID, 0)
            self._thumb_icons[BTN_PLAY_PAUSE_ID] = new_icon
            btn[0].dwMask = THB_ICON | THB_TOOLTIP | THB_FLAGS
            btn[0].iId = BTN_PLAY_PAUSE_ID
            btn[0].hIcon = new_icon
            btn[0].szTip = tip
            btn[0].dwFlags = THBF_ENABLED
            self._tb.ThumbBarUpdateButtons(self.hwnd, 1, btn)
            self._last_play_paused = bool(paused)
            if old_icon and old_icon != new_icon:
                _destroy_hicon(old_icon)
        except Exception:
            pass

    def close(self) -> None:
        for h in list(self._thumb_icons.values()):
            if h:
                _destroy_hicon(h)
        self._thumb_icons.clear()

    def set_progress(self, pos: float, dur: float, paused: bool, idle: bool) -> None:
        if self._tb is None:
            return
        try:
            if idle or dur <= 0:
                self._tb.SetProgressState(self.hwnd, TBPF_NOPROGRESS)
                return
            self._tb.SetProgressState(self.hwnd, TBPF_PAUSED if paused else TBPF_NORMAL)
            pct = max(0, min(1000, int((pos / dur) * 1000)))
            self._tb.SetProgressValue(self.hwnd, pct, 1000)
        except Exception:
            pass


def update_windows_jump_list(recent_files: list[str]) -> None:
    """Populate Windows Taskbar Jump List with recent local media files (disabled in Portable Mode)."""
    if sys.platform != "win32" or is_portable_mode() or not recent_files:
        return
    try:
        import comtypes
        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

        # Lightweight Jump List update via SHAddToRecentDocs (SHARD_PATHW = 0x3)
        # Note: Windows automatically merges SHAddToRecentDocs items into the app's Jump List Recent section!
        shell32 = ctypes.windll.shell32
        for fp in recent_files[:10]:
            if Path(fp).is_file():
                shell32.SHAddToRecentDocs(0x00000003, ctypes.c_wchar_p(str(fp)))
    except Exception:
        pass


class SmtcBridge(QObject):
    """Windows 10/11 System Media Transport Controls (SMTC) integration via WinRT."""

    play_requested = Signal()
    pause_requested = Signal()
    next_requested = Signal()
    prev_requested = Signal()
    stop_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mp = None
        self._smtc = None
        self._init_smtc()

    def _init_smtc(self) -> None:
        if sys.platform != "win32":
            return
        try:
            from winrt.windows.media import MediaPlaybackStatus, SystemMediaTransportControlsButton
            from winrt.windows.media.playback import MediaPlayer, MediaPlayerAudioCategory

            mp = MediaPlayer()
            try:
                mp.audio_category = MediaPlayerAudioCategory.MEDIA
            except Exception:
                pass
            smtc = mp.system_media_transport_controls
            smtc.is_enabled = True
            smtc.is_play_enabled = True
            smtc.is_pause_enabled = True
            smtc.is_next_enabled = True
            smtc.is_previous_enabled = True
            smtc.is_stop_enabled = True
            smtc.playback_status = MediaPlaybackStatus.CLOSED

            def _on_btn(_sender, args) -> None:
                b = args.button
                if b == SystemMediaTransportControlsButton.PLAY:
                    self.play_requested.emit()
                elif b == SystemMediaTransportControlsButton.PAUSE:
                    self.pause_requested.emit()
                elif b == SystemMediaTransportControlsButton.NEXT:
                    self.next_requested.emit()
                elif b == SystemMediaTransportControlsButton.PREVIOUS:
                    self.prev_requested.emit()
                elif b == SystemMediaTransportControlsButton.STOP:
                    self.stop_requested.emit()

            smtc.add_button_pressed(_on_btn)
            self._mp = mp
            self._smtc = smtc
        except Exception:
            self._mp = None
            self._smtc = None

    def update_state(
        self,
        title: str,
        artist: str,
        paused: bool,
        idle: bool,
        is_video: bool,
        art_path: str = "",
    ) -> None:
        if self._smtc is None:
            return
        try:
            from winrt.windows.media import MediaPlaybackStatus, MediaPlaybackType

            if idle:
                self._smtc.playback_status = MediaPlaybackStatus.STOPPED
                return
            self._smtc.playback_status = (
                MediaPlaybackStatus.PAUSED if paused else MediaPlaybackStatus.PLAYING
            )
            du = self._smtc.display_updater
            du.type = MediaPlaybackType.VIDEO if is_video else MediaPlaybackType.MUSIC
            if is_video:
                du.video_properties.title = title or "RVL"
            else:
                du.music_properties.title = title or "RVL"
                du.music_properties.artist = artist or ""
            if art_path and Path(art_path).is_file():
                try:
                    from winrt.windows.foundation import Uri
                    from winrt.windows.storage.streams import RandomAccessStreamReference

                    du.thumbnail = RandomAccessStreamReference.create_from_uri(Uri(Path(art_path).resolve().as_uri()))
                except Exception:
                    pass
            du.update()
        except Exception:
            pass

    def close(self) -> None:
        if self._mp is not None:
            try:
                self._mp.close()
            except Exception:
                pass
            self._mp = None
            self._smtc = None


class Win32NativeEventFilter(QAbstractNativeEventFilter):
    """Handles Windows Taskbar THBN_CLICKED toolbar clicks and global RegisterHotKey media keys."""

    def __init__(
        self,
        hwnd: int,
        on_play_pause: Callable[[], None],
        on_prev: Callable[[], None],
        on_next: Callable[[], None],
        on_stop: Callable[[], None],
        on_taskbar_created: Callable[[], None],
        on_display_change: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.hwnd = int(hwnd)
        self.on_play_pause = on_play_pause
        self.on_prev = on_prev
        self.on_next = on_next
        self.on_stop = on_stop
        self.on_taskbar_created = on_taskbar_created
        self.on_display_change = on_display_change
        self._tb_created_msg = (
            ctypes.windll.user32.RegisterWindowMessageW("TaskbarButtonCreated")
            if sys.platform == "win32"
            else 0
        )

    def register_media_hotkeys(self) -> None:
        if sys.platform != "win32" or not self.hwnd:
            return
        user32 = ctypes.windll.user32
        for hk_id, vk in (
            (1, VK_MEDIA_PLAY_PAUSE),
            (2, VK_MEDIA_NEXT_TRACK),
            (3, VK_MEDIA_PREV_TRACK),
            (4, VK_MEDIA_STOP),
        ):
            user32.RegisterHotKey(wintypes.HWND(self.hwnd), hk_id, 0, vk)

    def unregister_media_hotkeys(self) -> None:
        if sys.platform != "win32" or not self.hwnd:
            return
        user32 = ctypes.windll.user32
        for hk_id in (1, 2, 3, 4):
            user32.UnregisterHotKey(wintypes.HWND(self.hwnd), hk_id)

    def nativeEventFilter(self, eventType, message):
        if sys.platform != "win32":
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
            if self._tb_created_msg and msg.message == self._tb_created_msg:
                self.on_taskbar_created()
            elif msg.message == WM_DISPLAYCHANGE:
                if self.on_display_change is not None:
                    self.on_display_change()
            elif msg.message == WM_COMMAND:
                hi = (msg.wParam >> 16) & 0xFFFF
                lo = msg.wParam & 0xFFFF
                if hi == THBN_CLICKED:
                    if lo == BTN_PREV_ID:
                        self.on_prev()
                        return True, 0
                    if lo == BTN_PLAY_PAUSE_ID:
                        self.on_play_pause()
                        return True, 0
                    if lo == BTN_NEXT_ID:
                        self.on_next()
                        return True, 0
            elif msg.message == WM_HOTKEY:
                hk = msg.wParam
                if hk == 1:
                    self.on_play_pause()
                elif hk == 2:
                    self.on_next()
                elif hk == 3:
                    self.on_prev()
                elif hk == 4:
                    self.on_stop()
        except Exception:
            pass
        return False, 0


class ToastNotifier:
    """Opt-in desktop toast/balloon notifications using QSystemTrayIcon (reliable in portable/unpackaged EXEs)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        self._tray: QSystemTrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            ico_path = get_resource_path("assets", "icons", "rvl.ico")
            icon = QIcon(str(ico_path)) if ico_path.is_file() else QIcon()
            self._tray = QSystemTrayIcon(icon, parent)
            self._tray.setToolTip("RVL")

    def notify(self, title: str, message: str, enabled: bool = True) -> None:
        if not enabled or self._tray is None:
            return
        try:
            if not self._tray.isVisible():
                self._tray.show()
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 3500)
        except Exception:
            pass

    def close(self) -> None:
        if self._tray is not None:
            try:
                self._tray.hide()
                self._tray.deleteLater()
            except Exception:
                pass
            self._tray = None


def _find_process_audio_volume():
    """Locate ISimpleAudioVolume for the current process on the default render device (Shared mode only)."""
    if sys.platform != "win32":
        return None
    try:
        import comtypes
        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

        CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        IID_IMMDeviceEnumerator = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        IID_IAudioSessionManager2 = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
        IID_IAudioSessionControl2 = GUID("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
        IID_ISimpleAudioVolume = GUID("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")

        class ISimpleAudioVolume(IUnknown):
            _iid_ = IID_ISimpleAudioVolume
            _methods_ = [
                COMMETHOD([], HRESULT, "SetMasterVolume", (["in"], ctypes.c_float, "fLevel"), (["in"], ctypes.POINTER(GUID), "EventContext")),
                COMMETHOD([], HRESULT, "GetMasterVolume", (["out"], ctypes.POINTER(ctypes.c_float), "pfLevel")),
                COMMETHOD([], HRESULT, "SetMute", (["in"], wintypes.BOOL, "bMute"), (["in"], ctypes.POINTER(GUID), "EventContext")),
                COMMETHOD([], HRESULT, "GetMute", (["out"], ctypes.POINTER(wintypes.BOOL), "pbMute")),
            ]

        class IAudioSessionControl(IUnknown):
            _iid_ = GUID("{F4B1A599-7266-4319-A8CA-E70ACB11E8CD}")
            _methods_ = [
                COMMETHOD([], HRESULT, "GetState", (["out"], ctypes.POINTER(ctypes.c_int), "pRetVal")),
                COMMETHOD([], HRESULT, "GetDisplayName", (["out"], ctypes.POINTER(wintypes.LPWSTR), "pRetVal")),
                COMMETHOD([], HRESULT, "SetDisplayName", (["in"], wintypes.LPCWSTR, "Value"), (["in"], ctypes.POINTER(GUID), "EventContext")),
                COMMETHOD([], HRESULT, "GetIconPath", (["out"], ctypes.POINTER(wintypes.LPWSTR), "pRetVal")),
                COMMETHOD([], HRESULT, "SetIconPath", (["in"], wintypes.LPCWSTR, "Value"), (["in"], ctypes.POINTER(GUID), "EventContext")),
                COMMETHOD([], HRESULT, "GetGroupingParam", (["out"], ctypes.POINTER(GUID), "pRetVal")),
                COMMETHOD([], HRESULT, "SetGroupingParam", (["in"], ctypes.POINTER(GUID), "Override"), (["in"], ctypes.POINTER(GUID), "EventContext")),
                COMMETHOD([], HRESULT, "RegisterAudioSessionNotification", (["in"], ctypes.c_void_p, "NewNotifications")),
                COMMETHOD([], HRESULT, "UnregisterAudioSessionNotification", (["in"], ctypes.c_void_p, "NewNotifications")),
            ]

        class IAudioSessionControl2(IAudioSessionControl):
            _iid_ = IID_IAudioSessionControl2
            _methods_ = [
                COMMETHOD([], HRESULT, "GetSessionIdentifier", (["out"], ctypes.POINTER(wintypes.LPWSTR), "pRetVal")),
                COMMETHOD([], HRESULT, "GetSessionInstanceIdentifier", (["out"], ctypes.POINTER(wintypes.LPWSTR), "pRetVal")),
                COMMETHOD([], HRESULT, "GetProcessId", (["out"], ctypes.POINTER(wintypes.DWORD), "pRetVal")),
                COMMETHOD([], HRESULT, "IsSystemSoundsSession"),
                COMMETHOD([], HRESULT, "SetDuckingPreference", (["in"], wintypes.BOOL, "optOut")),
            ]

        class IAudioSessionEnumerator(IUnknown):
            _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
            _methods_ = [
                COMMETHOD([], HRESULT, "GetCount", (["out"], ctypes.POINTER(ctypes.c_int), "SessionCount")),
                COMMETHOD([], HRESULT, "GetSession", (["in"], ctypes.c_int, "SessionCount"), (["out"], ctypes.POINTER(ctypes.POINTER(IAudioSessionControl)), "Session")),
            ]

        class IAudioSessionManager2(IUnknown):
            _iid_ = IID_IAudioSessionManager2
            _methods_ = [
                COMMETHOD([], HRESULT, "GetAudioSessionControl", (["in"], ctypes.POINTER(GUID), "AudioSessionGuid"), (["in"], wintypes.DWORD, "StreamFlags"), (["out"], ctypes.POINTER(ctypes.c_void_p), "SessionControl")),
                COMMETHOD([], HRESULT, "GetSimpleAudioVolume", (["in"], ctypes.POINTER(GUID), "AudioSessionGuid"), (["in"], wintypes.DWORD, "StreamFlags"), (["out"], ctypes.POINTER(ctypes.c_void_p), "AudioVolume")),
                COMMETHOD([], HRESULT, "GetSessionEnumerator", (["out"], ctypes.POINTER(ctypes.POINTER(IAudioSessionEnumerator)), "SessionEnum")),
            ]

        class IMMDevice(IUnknown):
            _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
            _methods_ = [
                COMMETHOD([], HRESULT, "Activate", (["in"], ctypes.POINTER(GUID), "iid"), (["in"], wintypes.DWORD, "dwClsCtx"), (["in"], ctypes.c_void_p, "pActivationParams"), (["out"], ctypes.POINTER(ctypes.c_void_p), "ppInterface")),
            ]

        class IMMDeviceEnumerator(IUnknown):
            _iid_ = IID_IMMDeviceEnumerator
            _methods_ = [
                COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], ctypes.c_int, "dataFlow"), (["in"], wintypes.DWORD, "dwStateMask"), (["out"], ctypes.POINTER(ctypes.c_void_p), "ppDevices")),
                COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], ctypes.c_int, "dataFlow"), (["in"], ctypes.c_int, "role"), (["out"], ctypes.POINTER(ctypes.POINTER(IMMDevice)), "ppEndpoint")),
            ]

        enum = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, interface=IMMDeviceEnumerator)
        dev = enum.GetDefaultAudioEndpoint(0, 1)  # eRender, eMultimedia
        mgr_ptr = ctypes.c_void_p()
        dev.Activate(ctypes.byref(IID_IAudioSessionManager2), 23, None, ctypes.byref(mgr_ptr))
        mgr = ctypes.cast(mgr_ptr, ctypes.POINTER(IAudioSessionManager2))
        sess_enum = mgr.GetSessionEnumerator()
        count = sess_enum.GetCount()
        my_pid = os.getpid()
        for i in range(count):
            ctrl = sess_enum.GetSession(i)
            ctrl2 = ctrl.QueryInterface(IAudioSessionControl2)
            if ctrl2.GetProcessId() == my_pid:
                return ctrl.QueryInterface(ISimpleAudioVolume)
    except Exception:
        pass
    return None


def get_process_windows_session_volume() -> float | None:
    """Return current process Volume Mixer level (0.0 - 1.0) in Shared mode, else None."""
    sav = _find_process_audio_volume()
    if sav is None:
        return None
    try:
        return float(sav.GetMasterVolume())
    except Exception:
        return None


def set_process_windows_session_volume(level_0_to_1: float) -> bool:
    """Set current process Volume Mixer level (0.0 - 1.0) in Shared mode."""
    sav = _find_process_audio_volume()
    if sav is None:
        return False
    try:
        clamped = max(0.0, min(1.0, float(level_0_to_1)))
        sav.SetMasterVolume(ctypes.c_float(clamped), None)
        return True
    except Exception:
        return False
