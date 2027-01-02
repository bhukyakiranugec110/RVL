"""Offline per-monitor display capability profiler (EDID + DisplayConfig ACI2 + DXGI_OUTPUT_DESC1 + Panel DB).

Provides accurate gamut coverage (Sutherland-Hodgman CIE 1931 xy polygon intersection),
true HDR capability detection (eliminating Windows 11 24H2 WCG/ACM false positives),
panel bit-depth/luminance/contrast resolution, and panel-specific libplacebo tuning profiles.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
import threading
import time
from typing import Any

from rvl.engine.dll_loader import get_resource_path
from rvl.engine.win32_display import (
    DEVMODEW,
    DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME,
    DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME,
    DISPLAYCONFIG_MODE_INFO,
    DISPLAYCONFIG_PATH_INFO,
    DISPLAYCONFIG_SOURCE_DEVICE_NAME,
    DISPLAYCONFIG_TARGET_DEVICE_NAME,
    ENUM_CURRENT_SETTINGS,
    QDC_ONLY_ACTIVE_PATHS,
    WindowsHdrInfo,
    get_monitor_device_name_for_hwnd,
    query_windows_hdr_info,
)

# Standard reference CIE 1931 xy triangles (CCW winding)
_TRI_SRGB = ((0.6400, 0.3300), (0.3000, 0.6000), (0.1500, 0.0600))
_TRI_DCI_P3 = ((0.6800, 0.3200), (0.2650, 0.6900), (0.1500, 0.0600))
_TRI_ADOBE_RGB = ((0.6400, 0.3300), (0.2100, 0.7100), (0.1500, 0.0600))
_TRI_NTSC = ((0.6700, 0.3300), (0.2100, 0.7100), (0.1400, 0.0800))

PANEL_CLASS_LABELS: dict[str, str] = {
    "auto": "Auto Detected",
    "ips_budget": "IPS LCD (Budget / ~63% sRGB)",
    "ips_standard": "IPS LCD (Standard / sRGB)",
    "ips_p3": "IPS LCD (Wide Gamut / DCI-P3)",
    "va": "VA LCD (High Contrast)",
    "miniled": "Mini-LED FALD HDR LCD",
    "oled": "OLED (Laptop / General)",
    "woled": "WOLED (Desktop Monitor / TV)",
    "qd_oled": "QD-OLED (Flagship Monitor)",
}

PANEL_CLASS_SHORT: dict[str, str] = {
    "ips_budget": "IPS LCD",
    "ips_standard": "IPS LCD",
    "ips_p3": "IPS P3",
    "va": "VA LCD",
    "miniled": "Mini-LED",
    "oled": "OLED",
    "woled": "WOLED",
    "qd_oled": "QD-OLED",
}

# How RVL tunes the picture for each kind of screen.
# `contrast`: static contrast ratio (-1 = infinite). `panel_nits`: typical brightness when the screen does not report one.
# `peak_*`: HDR video on an SDR signal. 203 makes normal white use the whole screen; every nit above it keeps
#   room for highlights and dims the rest. So a dark room gets more highlight room, and a bright room gets none.
# `cinema_shader`: gentle correction for what this panel is weak at. `hdr_look`: the HDR look on an SDR signal.
PANEL_TUNING_PRESETS: dict[str, dict[str, Any]] = {
    "ips_budget": {
        "contrast": 800,
        "panel_nits": 250,
        "peak_dark": 240,
        "peak_normal": 222,
        "peak_bright": 203,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.9,
        "hdr_contrast_recovery": 0.2,
        "hdr_contrast_smoothness": 4.0,
        "gamut_mapping_mode": "perceptual",
        "deband": (1, 40.0, 20.0, 5.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.3,
            "hdr_bright_boost": 0.3,
            "local_contrast": 0.2,
            "exposure_boost": 0.05,
            "filmic_contrast": 0.12,
            "vibrance": 0.2,
            "adaptive_dr": 0.12,
            "sharpen": 0.18,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.4,
            "hdr_bright_boost": 0.9,
            "local_contrast": 0.45,
            "exposure_boost": 0.05,
            "filmic_contrast": 0.28,
            "vibrance": 0.34,
        },
    },
    "ips_standard": {
        "contrast": 1000,
        "panel_nits": 300,
        "peak_dark": 250,
        "peak_normal": 230,
        "peak_bright": 203,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.95,
        "hdr_contrast_recovery": 0.2,
        "hdr_contrast_smoothness": 4.0,
        "gamut_mapping_mode": "perceptual",
        "deband": (1, 38.0, 18.0, 6.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.25,
            "hdr_bright_boost": 0.3,
            "local_contrast": 0.18,
            "exposure_boost": 0.04,
            "filmic_contrast": 0.14,
            "vibrance": 0.1,
            "adaptive_dr": 0.12,
            "sharpen": 0.18,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.35,
            "hdr_bright_boost": 0.85,
            "local_contrast": 0.4,
            "exposure_boost": 0.04,
            "filmic_contrast": 0.3,
            "vibrance": 0.22,
        },
    },
    "ips_p3": {
        "contrast": 1200,
        "panel_nits": 400,
        "peak_dark": 260,
        "peak_normal": 238,
        "peak_bright": 203,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.98,
        "hdr_contrast_recovery": 0.15,
        "hdr_contrast_smoothness": 3.5,
        "gamut_mapping_mode": "perceptual",
        "deband": (2, 34.0, 16.0, 8.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.2,
            "hdr_bright_boost": 0.28,
            "local_contrast": 0.16,
            "exposure_boost": 0.02,
            "filmic_contrast": 0.14,
            "vibrance": 0.04,
            "adaptive_dr": 0.12,
            "sharpen": 0.16,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.3,
            "hdr_bright_boost": 0.85,
            "local_contrast": 0.38,
            "exposure_boost": 0.03,
            "filmic_contrast": 0.32,
            "vibrance": 0.1,
        },
    },
    "va": {
        "contrast": 3000,
        "panel_nits": 300,
        "peak_dark": 270,
        "peak_normal": 246,
        "peak_bright": 203,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.98,
        "hdr_contrast_recovery": 0.15,
        "hdr_contrast_smoothness": 3.5,
        "gamut_mapping_mode": "perceptual",
        "deband": (2, 35.0, 18.0, 8.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.35,
            "hdr_bright_boost": 0.28,
            "local_contrast": 0.14,
            "exposure_boost": 0.02,
            "filmic_contrast": 0.1,
            "vibrance": 0.06,
            "adaptive_dr": 0.1,
            "sharpen": 0.2,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.5,
            "hdr_bright_boost": 0.8,
            "local_contrast": 0.35,
            "exposure_boost": 0.03,
            "filmic_contrast": 0.24,
            "vibrance": 0.16,
        },
    },
    "miniled": {
        "contrast": 8000,
        "panel_nits": 1000,
        "peak_dark": 290,
        "peak_normal": 262,
        "peak_bright": 210,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.995,
        "hdr_contrast_recovery": 0.1,
        "hdr_contrast_smoothness": 3.5,
        "gamut_mapping_mode": "perceptual",
        "deband": (2, 32.0, 16.0, 8.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.15,
            "hdr_bright_boost": 0.25,
            "local_contrast": 0.12,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.1,
            "vibrance": 0.04,
            "adaptive_dr": 0.08,
            "sharpen": 0.14,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.25,
            "hdr_bright_boost": 0.75,
            "local_contrast": 0.32,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.28,
            "vibrance": 0.1,
        },
    },
    "oled": {
        "contrast": -1,
        "panel_nits": 400,
        "peak_dark": 285,
        "peak_normal": 258,
        "peak_bright": 210,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.995,
        "hdr_contrast_recovery": 0.05,
        "hdr_contrast_smoothness": 3.5,
        "gamut_mapping_mode": "perceptual",
        "deband": (2, 30.0, 16.0, 12.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.15,
            "hdr_bright_boost": 0.22,
            "local_contrast": 0.1,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.08,
            "vibrance": 0.02,
            "adaptive_dr": 0.06,
            "sharpen": 0.12,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.25,
            "hdr_bright_boost": 0.75,
            "local_contrast": 0.3,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.26,
            "vibrance": 0.06,
        },
    },
    "woled": {
        "contrast": -1,
        "panel_nits": 450,
        "peak_dark": 285,
        "peak_normal": 258,
        "peak_bright": 210,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.995,
        "hdr_contrast_recovery": 0.05,
        "hdr_contrast_smoothness": 3.5,
        "gamut_mapping_mode": "perceptual",
        "deband": (2, 30.0, 16.0, 10.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.18,
            "hdr_bright_boost": 0.25,
            "local_contrast": 0.1,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.08,
            "vibrance": 0.05,
            "adaptive_dr": 0.06,
            "sharpen": 0.12,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.28,
            "hdr_bright_boost": 0.8,
            "local_contrast": 0.3,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.26,
            "vibrance": 0.12,
        },
    },
    "qd_oled": {
        "contrast": -1,
        "panel_nits": 450,
        "peak_dark": 290,
        "peak_normal": 262,
        "peak_bright": 210,
        "tone_mapping": "bt.2390",
        "hdr_peak_percentile": 99.995,
        "hdr_contrast_recovery": 0.05,
        "hdr_contrast_smoothness": 3.5,
        "gamut_mapping_mode": "perceptual",
        "deband": (2, 28.0, 14.0, 10.0),
        "cinema_shader": {
            "hdr_shadow_lift": 0.12,
            "hdr_bright_boost": 0.2,
            "local_contrast": 0.1,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.06,
            "vibrance": 0.0,
            "adaptive_dr": 0.05,
            "sharpen": 0.1,
        },
        "hdr_look": {
            "hdr_shadow_lift": 0.22,
            "hdr_bright_boost": 0.72,
            "local_contrast": 0.28,
            "exposure_boost": 0.0,
            "filmic_contrast": 0.24,
            "vibrance": 0.0,
        },
    },
}

# A bright room hides dark detail on any screen.
BRIGHT_ROOM_BOOST: dict[str, float] = {"hdr_shadow_lift": 0.60, "exposure_boost": 0.12}
SDR_PEAK_LIMIT = 320  # above this, HDR video on an SDR signal only gets darker

_CACHE_LOCK = threading.Lock()
_RAW_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 5.0
_PANEL_DB_CACHE: dict[str, dict[str, Any]] | None = None

DISPLAYCONFIG_OUTPUT_TECHNOLOGY_INTERNAL = 0x80000000
DISPLAYCONFIG_OUTPUT_TECHNOLOGY_DISPLAYPORT_EMBEDDED = 11


def invalidate_display_profiler_cache() -> None:
    """Clear per-monitor cached EDID/DXGI/DisplayConfig measurements."""
    with _CACHE_LOCK:
        _RAW_CACHE.clear()


def _load_panels_db() -> dict[str, dict[str, Any]]:
    """Read compact built-in fallback panel DB on demand (zero permanent catalog RAM cache)."""
    db_path = get_resource_path("assets", "panels_db.json")
    data: dict[str, dict[str, Any]] = {}
    try:
        if db_path.is_file():
            raw = json.loads(db_path.read_text(encoding="utf-8"))
            panels = raw.get("panels") if isinstance(raw, dict) else None
            if isinstance(panels, dict):
                for k, v in panels.items():
                    if isinstance(v, dict):
                        data[str(k).strip().upper()] = dict(v)
    except Exception:
        pass
    return data


def _lookup_panel_entry(pnp_id: str) -> dict[str, Any] | None:
    """Low-RAM lookup: check single cached JSON (~0.6 KB) first, then compact built-in fallback."""
    pid = (pnp_id or "").strip().upper()
    if not pid:
        return None
    # 1. On-demand cached panel profile downloaded from RVL GitHub (~0.6 KB, zero catalog RAM bloat)
    try:
        import os

        appdata = os.environ.get("APPDATA", "")
        if appdata:
            cached = Path(appdata) / "RVL" / "panels_cache" / f"{pid}.json"
            if cached.is_file():
                data = json.loads(cached.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("panel_class") in PANEL_TUNING_PRESETS:
                    return data
    except Exception:
        pass
    # 2. Portable data/panels_cache check beside exe
    try:
        portable_cached = get_resource_path("data", "panels_cache", f"{pid}.json")
        if portable_cached.is_file():
            data = json.loads(portable_cached.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("panel_class") in PANEL_TUNING_PRESETS:
                return data
    except Exception:
        pass
    # 3. Minimal built-in fallback DB (10 core entries only)
    return _load_panels_db().get(pid)


# ---------------- CIE 1931 Polygon Intersection Coverage Math ----------------

def _signed_area(poly: list[tuple[float, float]]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return 0.5 * s


def _ensure_ccw(poly: tuple[tuple[float, float], ...] | list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = list(poly)
    if _signed_area(pts) < 0.0:
        pts.reverse()
    return pts


def _cross(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * by - ay * bx


def _clip_polygon_suth_hodg(
    subject: list[tuple[float, float]],
    clipper: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    out = list(subject)
    if len(out) < 3 or len(clipper) < 3:
        return []
    for i in range(len(clipper)):
        inp = out
        out = []
        if not inp:
            break
        ax, ay = clipper[i]
        bx, by = clipper[(i + 1) % len(clipper)]
        ex, ey = bx - ax, by - ay

        def _inside(p: tuple[float, float]) -> bool:
            return _cross(ex, ey, p[0] - ax, p[1] - ay) >= -1e-12

        def _seg_line_intersect(s: tuple[float, float], e: tuple[float, float]) -> tuple[float, float]:
            sx, sy = s
            dx, dy = e[0] - sx, e[1] - sy
            denom = _cross(dx, dy, ex, ey)
            if abs(denom) < 1e-12:
                return e
            t = _cross(ax - sx, ay - sy, ex, ey) / denom
            return (sx + t * dx, sy + t * dy)

        prev = inp[-1]
        prev_in = _inside(prev)
        for cur in inp:
            cur_in = _inside(cur)
            if cur_in:
                if not prev_in:
                    out.append(_seg_line_intersect(prev, cur))
                out.append(cur)
            elif prev_in:
                out.append(_seg_line_intersect(prev, cur))
            prev, prev_in = cur, cur_in
    return out


def compute_gamut_coverage(
    red: tuple[float, float],
    green: tuple[float, float],
    blue: tuple[float, float],
) -> dict[str, float]:
    """Compute true CIE 1931 xy triangle intersection coverage % against sRGB, DCI-P3, AdobeRGB, NTSC."""
    subj = _ensure_ccw([red, green, blue])
    if abs(_signed_area(subj)) < 1e-5:
        return {"srgb": 0.0, "dci_p3": 0.0, "adobe_rgb": 0.0, "ntsc": 0.0}

    def _cov(ref: tuple[tuple[float, float], ...]) -> float:
        clip = _ensure_ccw(ref)
        ref_area = abs(_signed_area(clip))
        if ref_area <= 1e-8:
            return 0.0
        inter = _clip_polygon_suth_hodg(subj, clip)
        inter_area = abs(_signed_area(inter))
        return round(max(0.0, min(100.0, (inter_area / ref_area) * 100.0)), 1)

    return {
        "srgb": _cov(_TRI_SRGB),
        "dci_p3": _cov(_TRI_DCI_P3),
        "adobe_rgb": _cov(_TRI_ADOBE_RGB),
        "ntsc": _cov(_TRI_NTSC),
    }


# ---------------- Zero-Admin EDID / CTA-861 / DisplayID Parser ----------------

@dataclass(frozen=True)
class EdidInfo:
    valid: bool = False
    pnp_id: str = ""
    friendly_name: str = ""
    edid_version: str = ""
    bits_per_color: int = 0
    width_cm: int = 0
    height_cm: int = 0
    diagonal_in: float = 0.0
    red_xy: tuple[float, float] = (0.0, 0.0)
    green_xy: tuple[float, float] = (0.0, 0.0)
    blue_xy: tuple[float, float] = (0.0, 0.0)
    white_xy: tuple[float, float] = (0.0, 0.0)
    gamut_srgb_pct: float = 0.0
    gamut_p3_pct: float = 0.0
    gamut_adobe_pct: float = 0.0
    gamut_ntsc_pct: float = 0.0
    ext_blocks: int = 0
    hdr_static_present: bool = False
    hdr_eotf_pq: bool = False
    hdr_eotf_hlg: bool = False
    hdr_max_nits: float = 0.0
    hdr_max_fall_nits: float = 0.0
    hdr_min_nits: float = 0.0
    supports_bt2020: bool = False
    supports_p3_block: bool = False
    has_displayid_hdr: bool = False


def _decode_mfg_bytes(b0: int, b1: int) -> str:
    raw = (b0 << 8) | b1
    c1 = chr(((raw >> 10) & 0x1F) + 64)
    c2 = chr(((raw >> 5) & 0x1F) + 64)
    c3 = chr((raw & 0x1F) + 64)
    return f"{c1}{c2}{c3}"


def _decode_edid_mfg_word(mfg_id: int) -> str:
    sw = ((int(mfg_id) & 0xFF) << 8) | ((int(mfg_id) >> 8) & 0xFF)
    c1 = chr(((sw >> 10) & 0x1F) + 64)
    c2 = chr(((sw >> 5) & 0x1F) + 64)
    c3 = chr((sw & 0x1F) + 64)
    return f"{c1}{c2}{c3}"


def parse_edid_bytes(raw: bytes) -> EdidInfo:
    """Parse EDID v1.3/1.4 base block plus CTA-861 (0x02) and DisplayID (0x70) extension blocks."""
    if not raw or len(raw) < 128 or raw[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return EdidInfo()

    mfg = _decode_mfg_bytes(raw[8], raw[9])
    prod = int(raw[10]) | (int(raw[11]) << 8)
    pnp_id = f"{mfg}{prod:04X}"
    ver = f"{raw[18]}.{raw[19]}"

    b20 = raw[20]
    bpc = 0
    if b20 & 0x80:
        depth_code = (b20 >> 4) & 0x07
        bpc_map = {1: 6, 2: 8, 3: 10, 4: 12, 5: 14, 6: 16}
        bpc = bpc_map.get(depth_code, 0)

    w_cm = int(raw[21])
    h_cm = int(raw[22])
    diag_in = round(math.hypot(w_cm, h_cm) / 2.54, 1) if (w_cm > 0 and h_cm > 0) else 0.0

    b25, b26 = raw[25], raw[26]
    rx = ((raw[27] << 2) | ((b25 >> 6) & 3)) / 1024.0
    ry = ((raw[28] << 2) | ((b25 >> 4) & 3)) / 1024.0
    gx = ((raw[29] << 2) | ((b25 >> 2) & 3)) / 1024.0
    gy = ((raw[30] << 2) | (b25 & 3)) / 1024.0
    bx = ((raw[31] << 2) | ((b26 >> 6) & 3)) / 1024.0
    by = ((raw[32] << 2) | ((b26 >> 4) & 3)) / 1024.0
    wx = ((raw[33] << 2) | ((b26 >> 2) & 3)) / 1024.0
    wy = ((raw[34] << 2) | (b26 & 3)) / 1024.0
    cov = compute_gamut_coverage((rx, ry), (gx, gy), (bx, by))

    friendly = ""
    for off in (54, 72, 90, 108):
        if raw[off] == 0 and raw[off + 1] == 0 and raw[off + 2] == 0 and raw[off + 3] == 0xFC:
            friendly = raw[off + 5 : off + 18].decode("ascii", errors="ignore").strip()
            break

    ext_count = int(raw[126])
    hdr_static = False
    hdr_pq = False
    hdr_hlg = False
    hdr_max_nits = 0.0
    hdr_max_fall = 0.0
    hdr_min_nits = 0.0
    bt2020 = False
    p3_blk = False
    did_hdr = False

    max_blocks = min(ext_count, (len(raw) - 128) // 128)
    for b_idx in range(max_blocks):
        blk = raw[128 + b_idx * 128 : 256 + b_idx * 128]
        tag = blk[0]
        if tag == 0x02:  # CTA-861 Extension Block
            dtd_off = int(blk[2])
            if 4 < dtd_off <= 127:
                pos = 4
                while pos < dtd_off:
                    hdr_byte = blk[pos]
                    db_tag = (hdr_byte >> 5) & 0x07
                    db_len = hdr_byte & 0x1F
                    payload_start = pos + 1
                    payload_end = min(dtd_off, payload_start + db_len)
                    if db_tag == 0x07 and payload_start < payload_end:
                        ext_tag = blk[payload_start]
                        if ext_tag == 0x05 and payload_start + 1 < payload_end:
                            # Colorimetry Data Block
                            c_bits = blk[payload_start + 1]
                            c_bits2 = blk[payload_start + 2] if payload_start + 2 < payload_end else 0
                            if c_bits & 0xE0:
                                bt2020 = True
                            if c_bits2 & 0x80:
                                p3_blk = True
                        elif ext_tag == 0x06 and payload_start + 2 < payload_end:
                            # HDR Static Metadata Data Block (CTA-861.3)
                            hdr_static = True
                            eotf = blk[payload_start + 1]
                            hdr_pq = bool(eotf & 0x04)
                            hdr_hlg = bool(eotf & 0x08)
                            if payload_start + 3 < payload_end:
                                cv_max = int(blk[payload_start + 3])
                                if cv_max > 0:
                                    hdr_max_nits = round(50.0 * (2.0 ** (cv_max / 32.0)), 1)
                            if payload_start + 4 < payload_end:
                                cv_fall = int(blk[payload_start + 4])
                                if cv_fall > 0:
                                    hdr_max_fall = round(50.0 * (2.0 ** (cv_fall / 32.0)), 1)
                            if payload_start + 5 < payload_end and hdr_max_nits > 0:
                                cv_min = int(blk[payload_start + 5])
                                if cv_min > 0:
                                    hdr_min_nits = round(hdr_max_nits * ((cv_min / 255.0) ** 2) / 100.0, 4)
                    pos = payload_end
        elif tag == 0x70:  # DisplayID Extension Block (v1.3 / v2.0)
            sec_len = int(blk[2]) if len(blk) > 2 else 0
            pos = 5
            end_pos = min(126, 5 + sec_len)
            while pos + 2 < end_pos:
                db_tag = blk[pos]
                db_len = int(blk[pos + 2])
                p_start = pos + 3
                p_end = min(end_pos, p_start + db_len)
                # DisplayID 2.0 Display Interface Features (0x26) or HDR Static Metadata
                if db_tag in (0x26,) and p_start + 4 < p_end:
                    # Bitmask hints for wide color / EOTF PQ or HLG support
                    if blk[p_start + 1] & 0x30:
                        did_hdr = True
                        hdr_pq = True
                pos = p_end if p_end > pos else (pos + 3)

    return EdidInfo(
        valid=True,
        pnp_id=pnp_id,
        friendly_name=friendly,
        edid_version=ver,
        bits_per_color=bpc,
        width_cm=w_cm,
        height_cm=h_cm,
        diagonal_in=diag_in,
        red_xy=(round(rx, 4), round(ry, 4)),
        green_xy=(round(gx, 4), round(gy, 4)),
        blue_xy=(round(bx, 4), round(by, 4)),
        white_xy=(round(wx, 4), round(wy, 4)),
        gamut_srgb_pct=cov["srgb"],
        gamut_p3_pct=cov["dci_p3"],
        gamut_adobe_pct=cov["adobe_rgb"],
        gamut_ntsc_pct=cov["ntsc"],
        ext_blocks=ext_count,
        hdr_static_present=hdr_static,
        hdr_eotf_pq=hdr_pq,
        hdr_eotf_hlg=hdr_hlg,
        hdr_max_nits=hdr_max_nits,
        hdr_max_fall_nits=hdr_max_fall,
        hdr_min_nits=hdr_min_nits,
        supports_bt2020=bt2020,
        supports_p3_block=p3_blk,
        has_displayid_hdr=did_hdr,
    )


def _read_edid_from_device_path(monitor_device_path: str) -> bytes:
    """Read raw EDID bytes from HKLM without admin privileges using DisplayConfig monitorDevicePath."""
    if sys.platform != "win32" or not monitor_device_path:
        return b""
    try:
        import winreg

        path = monitor_device_path
        if path.startswith("\\\\?\\"):
            parts = path[4:].split("#")
            if len(parts) >= 3:
                reg_path = rf"SYSTEM\CurrentControlSet\Enum\{parts[0]}\{parts[1]}\{parts[2]}\Device Parameters"
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as k:
                    raw, _ = winreg.QueryValueEx(k, "EDID")
                    if isinstance(raw, (bytes, bytearray)):
                        return bytes(raw)
    except Exception:
        pass
    return b""


# ---------------- DXGI_OUTPUT_DESC1 Query ----------------

def _query_dxgi_output_desc1(target_gdi: str) -> dict[str, Any]:
    if sys.platform != "win32":
        return {}

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class DXGI_OUTPUT_DESC1(ctypes.Structure):
        _fields_ = [
            ("DeviceName", wintypes.WCHAR * 32),
            ("DesktopCoordinates", wintypes.RECT),
            ("AttachedToDesktop", wintypes.BOOL),
            ("Rotation", wintypes.UINT),
            ("Monitor", wintypes.HANDLE),
            ("BitsPerColor", wintypes.UINT),
            ("ColorSpace", wintypes.UINT),
            ("RedPrimary", ctypes.c_float * 2),
            ("GreenPrimary", ctypes.c_float * 2),
            ("BluePrimary", ctypes.c_float * 2),
            ("WhitePoint", ctypes.c_float * 2),
            ("MinLuminance", ctypes.c_float),
            ("MaxLuminance", ctypes.c_float),
            ("MaxFullFrameLuminance", ctypes.c_float),
        ]

    iid_factory = GUID(
        0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87)
    )
    iid_out6 = GUID(
        0x068346E8, 0xAAEC, 0x4B84, (ctypes.c_ubyte * 8)(0xAD, 0xD7, 0x13, 0x7F, 0x51, 0x3F, 0x77, 0xA1)
    )

    def _vtbl(ptr: ctypes.c_void_p):
        return ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))

    def _release(ptr: ctypes.c_void_p) -> None:
        if ptr:
            try:
                vt = _vtbl(ptr)
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(ptr)
            except Exception:
                pass

    fac = ctypes.c_void_p()
    try:
        if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid_factory), ctypes.byref(fac)) != 0 or not fac:
            return {}
        f_vt = _vtbl(fac)
        enum_ad = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(f_vt[12])
        ad_idx = 0
        best: dict[str, Any] = {}
        while ad_idx < 8:
            ad = ctypes.c_void_p()
            if enum_ad(fac, ad_idx, ctypes.byref(ad)) != 0 or not ad:
                break
            try:
                a_vt = _vtbl(ad)
                enum_out = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(a_vt[7])
                out_idx = 0
                while out_idx < 8:
                    out = ctypes.c_void_p()
                    if enum_out(ad, out_idx, ctypes.byref(out)) != 0 or not out:
                        break
                    try:
                        o_vt = _vtbl(out)
                        qi = ctypes.WINFUNCTYPE(
                            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)
                        )(o_vt[0])
                        out6 = ctypes.c_void_p()
                        if qi(out, ctypes.byref(iid_out6), ctypes.byref(out6)) == 0 and out6:
                            try:
                                o6_vt = _vtbl(out6)
                                get_desc1 = ctypes.WINFUNCTYPE(
                                    ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DXGI_OUTPUT_DESC1)
                                )(o6_vt[27])
                                d = DXGI_OUTPUT_DESC1()
                                if get_desc1(out6, ctypes.byref(d)) == 0:
                                    info = {
                                        "device_name": d.DeviceName,
                                        "bpc": int(d.BitsPerColor),
                                        "color_space": int(d.ColorSpace),
                                        "red_xy": (float(d.RedPrimary[0]), float(d.RedPrimary[1])),
                                        "green_xy": (float(d.GreenPrimary[0]), float(d.GreenPrimary[1])),
                                        "blue_xy": (float(d.BluePrimary[0]), float(d.BluePrimary[1])),
                                        "white_xy": (float(d.WhitePoint[0]), float(d.WhitePoint[1])),
                                        "min_lum": float(d.MinLuminance),
                                        "max_lum": float(d.MaxLuminance),
                                        "max_full_lum": float(d.MaxFullFrameLuminance),
                                    }
                                    if not target_gdi or d.DeviceName == target_gdi:
                                        return info
                                    if not best:
                                        best = info
                            finally:
                                _release(out6)
                    finally:
                        _release(out)
                    out_idx += 1
            finally:
                _release(ad)
            ad_idx += 1
        return best
    except Exception:
        return {}
    finally:
        _release(fac)


def _query_target_info(target_gdi: str) -> dict[str, Any]:
    if sys.platform != "win32":
        return {}
    try:
        user32 = ctypes.windll.user32
        np_c, nm_c = wintypes.UINT(0), wintypes.UINT(0)
        if user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np_c), ctypes.byref(nm_c)) != 0:
            return {}
        if np_c.value == 0:
            return {}
        paths = (DISPLAYCONFIG_PATH_INFO * np_c.value)()
        modes = (DISPLAYCONFIG_MODE_INFO * nm_c.value)()
        if user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(np_c), paths, ctypes.byref(nm_c), modes, None) != 0:
            return {}
        chosen = paths[0]
        chosen_gdi = target_gdi
        for i in range(np_c.value):
            p = paths[i]
            sn = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
            sn.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
            sn.header.size = ctypes.sizeof(sn)
            sn.header.adapterId = p.sourceInfo.adapterId
            sn.header.id = p.sourceInfo.id
            if user32.DisplayConfigGetDeviceInfo(ctypes.byref(sn)) == 0:
                if not target_gdi or sn.viewGdiDeviceName == target_gdi:
                    chosen = p
                    chosen_gdi = sn.viewGdiDeviceName or target_gdi
                    break
        tn = DISPLAYCONFIG_TARGET_DEVICE_NAME()
        tn.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
        tn.header.size = ctypes.sizeof(tn)
        tn.header.adapterId = chosen.targetInfo.adapterId
        tn.header.id = chosen.targetInfo.id
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(tn)) != 0:
            return {"gdi_name": chosen_gdi}
        mfg = _decode_edid_mfg_word(tn.edidManufactureId) if tn.edidManufactureId else ""
        pnp_id = f"{mfg}{int(tn.edidProductCodeId):04X}".upper() if mfg else ""
        tech = int(tn.outputTechnology)
        is_internal = tech in (DISPLAYCONFIG_OUTPUT_TECHNOLOGY_INTERNAL, DISPLAYCONFIG_OUTPUT_TECHNOLOGY_DISPLAYPORT_EMBEDDED)
        refresh_hz = 60.0
        try:
            dm = DEVMODEW()
            dm.dmSize = ctypes.sizeof(DEVMODEW)
            if chosen_gdi and user32.EnumDisplaySettingsW(chosen_gdi, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
                if int(dm.dmDisplayFrequency) > 1:
                    refresh_hz = float(dm.dmDisplayFrequency)
        except Exception:
            pass
        return {
            "gdi_name": chosen_gdi,
            "pnp_id": pnp_id,
            "friendly_name": tn.monitorFriendlyDeviceName.strip(),
            "device_path": tn.monitorDevicePath.strip(),
            "is_internal": is_internal,
            "refresh_hz": refresh_hz,
        }
    except Exception:
        return {}


@dataclass(frozen=True)
class DisplayCapabilities:
    gdi_name: str = ""
    pnp_id: str = ""
    model_name: str = ""
    is_internal: bool = False
    refresh_hz: float = 60.0
    diagonal_in: float = 0.0
    panel_class: str = "ips_standard"
    peak_nits: int = 300
    contrast_ratio: int = 1000  # -1 == inf (OLED)
    bits_per_color: int = 8
    gamut_srgb_pct: float = 0.0
    gamut_p3_pct: float = 0.0
    gamut_adobe_pct: float = 0.0
    gamut_ntsc_pct: float = 0.0
    hdr_capable: bool = False
    hdr_enabled: bool = False
    active_color_mode: int = 0  # 0=SDR, 1=WCG/ACM, 2=HDR
    wide_color_enforced: bool = False
    sdr_white_nits: float = 80.0
    room_lighting: str = "normal"
    effective_target_peak: int = 250
    confidence: str = "Estimated"

    @property
    def target_contrast_option(self) -> str:
        if self.contrast_ratio < 0:
            return "inf"
        if self.contrast_ratio >= 10:
            return str(int(self.contrast_ratio))
        return "auto"

    @property
    def color_mode_label(self) -> str:
        if self.active_color_mode == 2 or self.hdr_enabled:
            return "HDR"
        if self.active_color_mode == 1:
            return "WCG/ACM"
        return "HDR Off" if self.hdr_capable else "SDR"

    def summary_line(self) -> str:
        parts: list[str] = []
        if self.pnp_id:
            parts.append(self.pnp_id)
        elif self.model_name:
            parts.append(self.model_name)
        parts.append(PANEL_CLASS_SHORT.get(self.panel_class, self.panel_class))
        if self.diagonal_in > 0:
            parts.append(f'{self.diagonal_in:.1f}"')
        if self.bits_per_color > 0:
            parts.append(f"{self.bits_per_color}-bit+FRC" if self.bits_per_color == 6 else f"{self.bits_per_color}-bit")
        if self.gamut_srgb_pct > 0:
            parts.append(f"{self.gamut_srgb_pct:.0f}% sRGB / {self.gamut_p3_pct:.0f}% P3")
        parts.append(f"{self.peak_nits} nits")
        parts.append("inf" if self.contrast_ratio < 0 else f"{self.contrast_ratio}:1")
        parts.append(f"{self.refresh_hz:.0f} Hz")
        parts.append(self.color_mode_label)
        return f"{' · '.join(parts)} [{self.confidence}]"


def _query_raw_display_bundle(hwnd: int | None) -> dict[str, Any]:
    target_gdi = get_monitor_device_name_for_hwnd(hwnd)
    cache_key = target_gdi or "__primary__"
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _RAW_CACHE.get(cache_key)
        if hit is not None and (now - hit[0]) < _CACHE_TTL_SEC:
            return hit[1]

    tinfo = _query_target_info(target_gdi)
    eff_gdi = tinfo.get("gdi_name") or target_gdi
    hdr_info = query_windows_hdr_info(hwnd)
    dxgi = _query_dxgi_output_desc1(eff_gdi)
    edid_bytes = _read_edid_from_device_path(str(tinfo.get("device_path") or ""))
    edid = parse_edid_bytes(edid_bytes)

    bundle = {
        "tinfo": tinfo,
        "hdr_info": hdr_info,
        "dxgi": dxgi,
        "edid": edid,
        "gdi_name": eff_gdi,
    }
    with _CACHE_LOCK:
        _RAW_CACHE[cache_key] = (time.monotonic(), bundle)
    return bundle


def query_display_capabilities(
    hwnd: int | None = None,
    *,
    panel_override: str = "auto",
    peak_nits_override: int = 0,
    contrast_override: int = 0,
    room_lighting: str = "normal",
) -> DisplayCapabilities:
    """Resolve full physical display profile & tuning targets for the monitor containing *hwnd*."""
    room = room_lighting if room_lighting in ("dark", "normal", "bright") else "normal"
    if sys.platform != "win32":
        p_cls = panel_override if panel_override in PANEL_TUNING_PRESETS else "ips_standard"
        preset = PANEL_TUNING_PRESETS[p_cls]
        pk = int(peak_nits_override) if peak_nits_override >= 80 else int(preset["panel_nits"])
        cr = int(contrast_override) if (contrast_override == -1 or contrast_override >= 100) else int(preset["contrast"])
        return DisplayCapabilities(
            panel_class=p_cls,
            peak_nits=pk,
            contrast_ratio=cr,
            room_lighting=room,
            effective_target_peak=int(preset[f"peak_{room}"]),
            confidence="Default",
        )

    bundle = _query_raw_display_bundle(hwnd)
    tinfo: dict[str, Any] = bundle["tinfo"]
    hdr: WindowsHdrInfo = bundle["hdr_info"]
    dxgi: dict[str, Any] = bundle["dxgi"]
    edid: EdidInfo = bundle["edid"]
    gdi_name = str(bundle["gdi_name"] or "")

    pnp_id = str(tinfo.get("pnp_id") or edid.pnp_id or "").upper()
    db_entry = _lookup_panel_entry(pnp_id)
    friendly = str(tinfo.get("friendly_name") or edid.friendly_name or (db_entry or {}).get("model") or "")
    is_internal = bool(tinfo.get("is_internal", False))
    refresh_hz = float(tinfo.get("refresh_hz") or 60.0)

    # True HDR capability: cross-check ACI2 against EDID HDR metadata so SDR panels never lie.
    edid_hdr = bool(edid.hdr_static_present or edid.has_displayid_hdr or edid.hdr_eotf_pq or edid.hdr_eotf_hlg)
    if hdr.used_aci2:
        hdr_capable = bool(hdr.supported or hdr.enabled or edid_hdr)
    else:
        # Legacy Win10 ACI1: require EDID HDR confirmation unless Windows HDR is actively enabled
        hdr_capable = bool(hdr.enabled or edid_hdr)
    if db_entry is not None and not hdr.enabled and "hdr_capable" in db_entry:
        hdr_capable = bool(db_entry["hdr_capable"]) or hdr_capable

    # Bit depth preference: ACI2/DXGI active signal -> EDID -> DB -> 8
    bpc = 0
    if hdr.used_aci2 and hdr.bits_per_color > 0:
        bpc = int(hdr.bits_per_color)
    elif int(dxgi.get("bpc") or 0) > 0:
        bpc = int(dxgi["bpc"])
    elif edid.bits_per_color > 0:
        bpc = int(edid.bits_per_color)
    elif db_entry is not None and int(db_entry.get("bits_per_color") or 0) > 0:
        bpc = int(db_entry["bits_per_color"])
    else:
        bpc = 8

    # Gamut coverage: prefer raw EDID CIE xy (real panel hardware!) over generic SDR DXGI defaults.
    srgb_pct = edid.gamut_srgb_pct
    p3_pct = edid.gamut_p3_pct
    adobe_pct = edid.gamut_adobe_pct
    ntsc_pct = edid.gamut_ntsc_pct
    if srgb_pct <= 0.0 and hdr.active_color_mode in (1, 2) and dxgi.get("red_xy"):
        cov = compute_gamut_coverage(dxgi["red_xy"], dxgi["green_xy"], dxgi["blue_xy"])
        srgb_pct, p3_pct, adobe_pct, ntsc_pct = cov["srgb"], cov["dci_p3"], cov["adobe_rgb"], cov["ntsc"]
    if db_entry is not None and srgb_pct <= 0.0:
        srgb_pct = float(db_entry.get("srgb_pct") or 0.0)
        p3_pct = float(db_entry.get("dci_p3_pct") or 0.0)

    # Panel class heuristic / DB / manual override
    confidence_parts: list[str] = []
    dxgi_max_lum = float(dxgi.get("max_lum") or 0.0)
    dxgi_min_lum = float(dxgi.get("min_lum") if dxgi.get("min_lum") is not None else 1.0)
    measured_max_nits = 0.0
    if hdr.active_color_mode == 2 and dxgi_max_lum > 100.0:
        measured_max_nits = dxgi_max_lum
        confidence_parts.append("HDR")
    elif edid.hdr_max_nits > 100.0:
        measured_max_nits = edid.hdr_max_nits
        confidence_parts.append("EDID-HDR")
    if edid.valid:
        confidence_parts.append("EDID")

    if db_entry is not None and db_entry.get("panel_class") in PANEL_TUNING_PRESETS:
        panel_class = str(db_entry["panel_class"])
        peak_nits = int(round(measured_max_nits)) if measured_max_nits >= 100.0 else int(db_entry.get("peak_nits") or 300)
        contrast_ratio = int(db_entry.get("contrast_ratio") or 1000)
        confidence_parts.insert(0, "DB")
    else:
        name_l = friendly.lower()
        if "oled" in name_l:
            panel_class = "oled"
        elif "mini" in name_l and "led" in name_l:
            panel_class = "miniled"
        elif hdr_capable and hdr.active_color_mode == 2 and dxgi_min_lum <= 0.005 and p3_pct >= 90.0:
            panel_class = "oled"
        elif hdr_capable and measured_max_nits >= 700.0:
            panel_class = "miniled"
        elif p3_pct >= 88.0:
            panel_class = "ips_p3"
        elif (srgb_pct > 0.0 and srgb_pct <= 78.0) or (bpc == 6 and is_internal):
            panel_class = "ips_budget"
        else:
            panel_class = "ips_standard"
        preset_auto = PANEL_TUNING_PRESETS[panel_class]
        peak_nits = int(round(measured_max_nits)) if measured_max_nits >= 100.0 else int(preset_auto["panel_nits"])
        contrast_ratio = int(preset_auto["contrast"])

    if panel_override in PANEL_TUNING_PRESETS:
        panel_class = panel_override
        confidence_parts = ["Manual"]
        if db_entry is None and measured_max_nits < 100.0:
            peak_nits = int(PANEL_TUNING_PRESETS[panel_class]["panel_nits"])
            contrast_ratio = int(PANEL_TUNING_PRESETS[panel_class]["contrast"])
        elif contrast_override == 0:
            contrast_ratio = int(PANEL_TUNING_PRESETS[panel_class]["contrast"])

    if peak_nits_override >= 80:
        peak_nits = int(peak_nits_override)
        if "Manual" not in confidence_parts:
            confidence_parts.append("Manual")
    if contrast_override == -1 or contrast_override >= 100:
        contrast_ratio = int(contrast_override)
        if "Manual" not in confidence_parts:
            confidence_parts.append("Manual")

    # A real HDR signal is mapped to what the screen can reach; an SDR signal uses the panel's own headroom.
    if hdr.active_color_mode == 2 or hdr.enabled:
        eff_peak = max(100, peak_nits)
    elif peak_nits_override >= 80:
        eff_peak = max(203, min(SDR_PEAK_LIMIT, int(peak_nits_override)))
    else:
        eff_peak = int(PANEL_TUNING_PRESETS[panel_class][f"peak_{room}"])

    conf = "+".join(dict.fromkeys(confidence_parts)) if confidence_parts else "Estimated"
    return DisplayCapabilities(
        gdi_name=gdi_name,
        pnp_id=pnp_id,
        model_name=friendly,
        is_internal=is_internal,
        refresh_hz=refresh_hz,
        diagonal_in=edid.diagonal_in,
        panel_class=panel_class,
        peak_nits=peak_nits,
        contrast_ratio=contrast_ratio,
        bits_per_color=bpc,
        gamut_srgb_pct=srgb_pct,
        gamut_p3_pct=p3_pct,
        gamut_adobe_pct=adobe_pct,
        gamut_ntsc_pct=ntsc_pct,
        hdr_capable=hdr_capable,
        hdr_enabled=bool(hdr.enabled),
        active_color_mode=int(hdr.active_color_mode),
        wide_color_enforced=bool(hdr.wide_color_enforced),
        sdr_white_nits=float(hdr.sdr_white_nits),
        room_lighting=room,
        effective_target_peak=int(eff_peak),
        confidence=conf,
    )
