"""Tiered on-demand display panel profile scanner & GitHub Raw downloader (minimal RAM & storage).

Instead of bundling hundreds of panel specs in memory, RVL stores only the single matched
~0.6 KB profile per connected monitor under <data_dir>/panels_cache/<PNP_ID>.json.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import threading
from typing import Any
import urllib.request

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl import __version__
from rvl.engine.display_profiler import (
    PANEL_TUNING_PRESETS,
    invalidate_display_profiler_cache,
    query_display_capabilities,
)

GITHUB_PANELS_BASE = "https://raw.githubusercontent.com/bhukyakiranugec110/RVL/main/panels"
_MAX_JSON_BYTES = 192 * 1024  # 192 KB safety cap per shard


@dataclass(frozen=True)
class PanelScanResult:
    ok: bool
    source: str  # "github_exact" | "github_rule" | "local_exact" | "edid_fallback"
    pnp_id: str
    model_name: str
    tier: str
    panel_class: str
    peak_nits: int
    contrast_ratio: int
    srgb_pct: float
    dci_p3_pct: float
    refresh_hz: float
    hdr_capable: bool
    tone_mapping: str
    target_trc: str
    target_peak: int
    notes: str
    cache_path: str = ""
    message: str = ""


def _cache_dir(data_dir: Path) -> Path:
    d = Path(data_dir) / "panels_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_cached_panel_entry(pnp_id: str, data_dir: Path | None = None) -> dict[str, Any] | None:
    """Read a single cached panel profile (~0.6 KB) without loading any global catalog into RAM."""
    pid = (pnp_id or "").strip().upper()
    if not pid:
        return None
    dirs: list[Path] = []
    if data_dir is not None:
        dirs.append(Path(data_dir) / "panels_cache")
    try:
        import os

        appdata = os.environ.get("APPDATA", "")
        if appdata:
            dirs.append(Path(appdata) / "RVL" / "panels_cache")
    except Exception:
        pass
    for d in dirs:
        fp = d / f"{pid}.json"
        if fp.is_file():
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("panel_class") in PANEL_TUNING_PRESETS:
                    return data
            except Exception:
                continue
    return None


def get_panel_cache_stats(data_dir: Path) -> tuple[int, int]:
    """Return (cached_profile_count, total_bytes)."""
    d = Path(data_dir) / "panels_cache"
    if not d.is_dir():
        return 0, 0
    files = [f for f in d.glob("*.json") if f.is_file()]
    return len(files), sum(f.stat().st_size for f in files)


def clear_panel_cache(data_dir: Path) -> int:
    d = Path(data_dir) / "panels_cache"
    if not d.is_dir():
        return 0
    removed = 0
    for f in d.glob("*.json"):
        try:
            f.unlink(missing_ok=True)
            removed += 1
        except Exception:
            pass
    invalidate_display_profiler_cache()
    return removed


def _fetch_json(url: str, timeout: float = 8.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"RVL-PanelScanner/{__version__}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_JSON_BYTES + 1)
    if len(raw) > _MAX_JSON_BYTES:
        raise ValueError("Remote panel catalog response exceeded safety cap.")
    parsed = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(parsed, dict):
        raise ValueError("Unexpected panel catalog JSON format.")
    return parsed


def _build_entry_from_rule(rule: dict[str, Any], model_name: str, refresh_hz: float, measured_nits: int) -> dict[str, Any]:
    return {
        "model": model_name or "Monitor (Rule Match)",
        "tier": str(rule.get("tier") or "high"),
        "panel_class": str(rule.get("panel_class") or "ips_standard"),
        "peak_nits": max(int(measured_nits or 0), int(rule.get("peak_nits") or 300)),
        "contrast_ratio": int(rule.get("contrast_ratio") or 1000),
        "srgb_pct": float(rule.get("srgb_pct") or 99.0),
        "dci_p3_pct": float(rule.get("dci_p3_pct") or 75.0),
        "bits_per_color": int(rule.get("bits_per_color") or 8),
        "refresh_hz": int(round(refresh_hz or 60.0)),
        "hdr_capable": bool(rule.get("hdr_capable", False)),
        "notes": f"Matched RVL monitor rule ({rule.get('panel_class')})",
        "source": "RVL GitHub monitor_match_rules",
    }


def _match_monitor_rule(index_data: dict[str, Any], model_name: str) -> dict[str, Any] | None:
    name_l = (model_name or "").strip().lower()
    if not name_l:
        return None
    for rule in index_data.get("monitor_match_rules") or []:
        if not isinstance(rule, dict):
            continue
        kws = rule.get("keywords") or []
        if any(str(kw).lower() in name_l for kw in kws):
            return rule
    return None


def _save_single_panel_cache(data_dir: Path, pnp_id: str, entry: dict[str, Any]) -> Path:
    pid = (pnp_id or "UNKNOWN").strip().upper()
    out = _cache_dir(data_dir) / f"{pid}.json"
    out.write_text(json.dumps(entry, indent=2), encoding="utf-8")
    invalidate_display_profiler_cache()
    return out


def _result_from_entry(
    source: str,
    pnp_id: str,
    entry: dict[str, Any],
    refresh_hz: float,
    room_lighting: str,
    cache_path: str,
    message: str = "",
) -> PanelScanResult:
    p_cls = str(entry.get("panel_class") or "ips_standard")
    if p_cls not in PANEL_TUNING_PRESETS:
        p_cls = "ips_standard"
    preset = PANEL_TUNING_PRESETS[p_cls]
    room = room_lighting if room_lighting in ("dark", "normal", "bright") else "normal"
    peak = int(entry.get("peak_nits") or preset["peak_normal"])
    target_peak = peak if bool(entry.get("hdr_capable")) and peak >= 400 else int(preset[f"peak_{room}"])
    if p_cls == "ips_budget" and room != "bright":
        target_peak = min(peak, target_peak)
    return PanelScanResult(
        ok=True,
        source=source,
        pnp_id=pnp_id,
        model_name=str(entry.get("model") or pnp_id or "Active Display"),
        tier=str(entry.get("tier") or "standard"),
        panel_class=p_cls,
        peak_nits=peak,
        contrast_ratio=int(entry.get("contrast_ratio") or preset["contrast"]),
        srgb_pct=float(entry.get("srgb_pct") or 0.0),
        dci_p3_pct=float(entry.get("dci_p3_pct") or 0.0),
        refresh_hz=float(refresh_hz or entry.get("refresh_hz") or 60.0),
        hdr_capable=bool(entry.get("hdr_capable", False)),
        tone_mapping=str(preset["tone_mapping"]),
        target_trc=str(preset[f"trc_{room}"]),
        target_peak=int(target_peak),
        notes=str(entry.get("notes") or ""),
        cache_path=cache_path,
        message=message,
    )


def scan_and_fetch_panel_profile(
    hwnd: int | None,
    data_dir: Path,
    *,
    room_lighting: str = "normal",
    allow_network: bool = True,
    base_url: str = GITHUB_PANELS_BASE,
    local_panels_dir: Path | None = None,
) -> PanelScanResult:
    """Scan live display EDID, fetch ONLY the single matching panel profile, and cache it locally."""
    invalidate_display_profiler_cache()
    dc = query_display_capabilities(hwnd, room_lighting=room_lighting)
    pnp_id = (dc.pnp_id or "").strip().upper()
    model_name = dc.model_name or pnp_id or "Active Display"
    prefix = pnp_id[:3] if len(pnp_id) >= 3 else ""

    # 1. Try remote GitHub tiered catalog (index.json -> ONE vendor shard -> extract ONE panel -> discard rest)
    net_err = ""
    if allow_network:
        try:
            index_data = _fetch_json(f"{base_url.rstrip('/')}/index.json")
            shards = index_data.get("vendor_shards") or {}
            shard_file = shards.get(prefix)
            if shard_file and pnp_id:
                shard_data = _fetch_json(f"{base_url.rstrip('/')}/{shard_file}")
                panels = shard_data.get("panels") or {}
                if pnp_id in panels and isinstance(panels[pnp_id], dict):
                    entry = dict(panels[pnp_id])
                    saved = _save_single_panel_cache(data_dir, pnp_id, entry)
                    return _result_from_entry(
                        "github_exact", pnp_id, entry, dc.refresh_hz, room_lighting, str(saved),
                        f"Downloaded exact profile for {pnp_id} from RVL GitHub ({saved.stat().st_size} B cached).",
                    )
            rule = _match_monitor_rule(index_data, model_name)
            if rule is not None:
                entry = _build_entry_from_rule(rule, model_name, dc.refresh_hz, dc.peak_nits)
                saved = _save_single_panel_cache(data_dir, pnp_id or "MONITOR", entry)
                return _result_from_entry(
                    "github_rule", pnp_id, entry, dc.refresh_hz, room_lighting, str(saved),
                    f"Matched monitor family rule '{rule.get('panel_class')}' on RVL GitHub ({saved.stat().st_size} B cached).",
                )
        except Exception as exc:
            net_err = str(exc)

    # 2. Optional local repo/bundle shard fallback (zero network, useful for offline/tests)
    if local_panels_dir is not None and Path(local_panels_dir).is_dir():
        idx_path = Path(local_panels_dir) / "index.json"
        if idx_path.is_file():
            index_data = json.loads(idx_path.read_text(encoding="utf-8"))
            shard_file = (index_data.get("vendor_shards") or {}).get(prefix)
            if shard_file and pnp_id and (Path(local_panels_dir) / shard_file).is_file():
                shard_data = json.loads((Path(local_panels_dir) / shard_file).read_text(encoding="utf-8"))
                panels = shard_data.get("panels") or {}
                if pnp_id in panels and isinstance(panels[pnp_id], dict):
                    entry = dict(panels[pnp_id])
                    saved = _save_single_panel_cache(data_dir, pnp_id, entry)
                    return _result_from_entry(
                        "local_exact", pnp_id, entry, dc.refresh_hz, room_lighting, str(saved),
                        f"Loaded exact profile for {pnp_id} from local catalog ({saved.stat().st_size} B cached).",
                    )
            rule = _match_monitor_rule(index_data, model_name)
            if rule is not None:
                entry = _build_entry_from_rule(rule, model_name, dc.refresh_hz, dc.peak_nits)
                saved = _save_single_panel_cache(data_dir, pnp_id or "MONITOR", entry)
                return _result_from_entry(
                    "local_rule", pnp_id, entry, dc.refresh_hz, room_lighting, str(saved),
                    f"Matched local monitor rule '{rule.get('panel_class')}' ({saved.stat().st_size} B cached).",
                )

    # 3. Synthesize calibrated fallback from live EDID/DXGI measurements (always succeeds offline!)
    fallback_entry = {
        "model": model_name,
        "tier": "edid_measured",
        "panel_class": dc.panel_class,
        "peak_nits": dc.peak_nits,
        "contrast_ratio": dc.contrast_ratio,
        "srgb_pct": dc.gamut_srgb_pct,
        "dci_p3_pct": dc.gamut_p3_pct,
        "bits_per_color": dc.bits_per_color,
        "refresh_hz": int(round(dc.refresh_hz)),
        "hdr_capable": dc.hdr_capable,
        "notes": "Synthesized from live EDID/DXGI measurements.",
        "source": "EDID/DXGI live scan",
    }
    saved = _save_single_panel_cache(data_dir, pnp_id or "ACTIVE", fallback_entry)
    note = f" (GitHub lookup skipped: {net_err})" if net_err else ""
    return _result_from_entry(
        "edid_fallback",
        pnp_id,
        fallback_entry,
        dc.refresh_hz,
        room_lighting,
        str(saved),
        f"No exact cloud entry for '{pnp_id or model_name}'; applied live EDID/DXGI profile{note}.",
    )


def apply_panel_profile_to_config(cfg, res: PanelScanResult) -> None:
    """Apply resolved panel profile tuning & tone-map parameters directly onto cfg.video."""
    v = cfg.video
    v.display_panel_override = res.panel_class
    v.display_peak_nits_override = int(res.peak_nits) if res.peak_nits >= 80 else 0
    v.display_contrast_override = int(res.contrast_ratio) if (res.contrast_ratio == -1 or res.contrast_ratio >= 100) else 0
    v.display_tuning_mode = "cinema"
    v.tone_mapping = res.tone_mapping
    v.hdr_tone_trc = res.target_trc
    v.target_peak = "auto" if res.hdr_capable and res.peak_nits >= 400 else str(int(res.target_peak))
    preset = PANEL_TUNING_PRESETS.get(res.panel_class)
    if preset is not None:
        v.hdr_contrast_recovery = float(preset["hdr_contrast_recovery"])
        v.gamut_mapping_mode = str(preset["gamut_mapping_mode"])
    if res.pnp_id:
        overrides = getattr(v, "per_monitor_display_overrides", None)
        if isinstance(overrides, dict):
            overrides[res.pnp_id] = {
                "panel_override": v.display_panel_override,
                "peak_nits_override": v.display_peak_nits_override,
                "contrast_override": v.display_contrast_override,
                "viewing_room": v.viewing_room,
            }


class _PanelScanSignals(QObject):
    finished = Signal(bool, object)  # ok, PanelScanResult | err str


class PanelScanWorker(QRunnable):
    """Non-blocking background worker scanning display EDID and fetching single panel JSON from GitHub."""

    def __init__(
        self,
        hwnd: int | None,
        data_dir: Path,
        room_lighting: str = "normal",
        local_panels_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self.hwnd = hwnd
        self.data_dir = Path(data_dir)
        self.room_lighting = room_lighting
        self.local_panels_dir = local_panels_dir
        self.signals = _PanelScanSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            res = scan_and_fetch_panel_profile(
                self.hwnd,
                self.data_dir,
                room_lighting=self.room_lighting,
                allow_network=True,
                local_panels_dir=self.local_panels_dir,
            )
            if not self.cancel_event.is_set():
                self.signals.finished.emit(True, res)
        except Exception as exc:
            if not self.cancel_event.is_set():
                self.signals.finished.emit(False, str(exc))
