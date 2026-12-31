"""Tests for RVL v0.6.4 tiered on-demand panel catalog, low-RAM caching & 120/180/240 Hz pacing."""

from __future__ import annotations

import json
from pathlib import Path

from rvl import __version__
from rvl.config.settings import AppConfig
from rvl.engine.display_profiler import PANEL_CLASS_LABELS, PANEL_TUNING_PRESETS, DisplayCapabilities
from rvl.engine.option_mapper import build_mpv_options
from rvl.engine.panel_catalog import (
    apply_panel_profile_to_config,
    clear_panel_cache,
    get_panel_cache_stats,
    load_cached_panel_entry,
    scan_and_fetch_panel_profile,
)
from rvl.ui.tokens import hz_frame_interval_ms


def test_version_and_tiered_panel_catalog_integrity() -> None:
    assert __version__ == "0.6.11"
    root = Path(__file__).resolve().parents[1]
    panels_dir = root / "panels"
    idx = json.loads((panels_dir / "index.json").read_text(encoding="utf-8"))
    total = 0
    for vendor, fname in idx["vendor_shards"].items():
        shard = json.loads((panels_dir / fname).read_text(encoding="utf-8"))
        assert shard["vendor"] == vendor
        for pid, spec in shard["panels"].items():
            assert spec["panel_class"] in PANEL_TUNING_PRESETS, f"{pid} bad class"
            assert spec["peak_nits"] >= 150
            assert spec["source"]
            total += 1
    assert total == idx["total_verified_panels"]
    assert total >= 40
    assert "qd_oled" in PANEL_CLASS_LABELS and "woled" in PANEL_CLASS_LABELS
    # Every shard stays tiny (< 8 KB) for minimal RAM & bandwidth
    for fname in idx["vendor_shards"].values():
        assert (panels_dir / fname).stat().st_size < 8192


def test_on_demand_panel_scan_caches_single_tiny_json(tmp_path: Path, monkeypatch) -> None:
    root = Path(__file__).resolve().parents[1]
    panels_dir = root / "panels"

    # Simulate a user laptop with BOE0BC4 (Mini-LED HDR1000 240 Hz)
    fake_dc = DisplayCapabilities(
        pnp_id="BOE0BC4",
        model_name="BOE NE160QDM-NM4",
        refresh_hz=240.0,
        panel_class="ips_p3",
        peak_nits=500,
        contrast_ratio=1200,
        hdr_capable=True,
    )
    monkeypatch.setattr("rvl.engine.panel_catalog.query_display_capabilities", lambda *a, **kw: fake_dc)

    res = scan_and_fetch_panel_profile(
        None,
        tmp_path,
        room_lighting="normal",
        allow_network=False,
        local_panels_dir=panels_dir,
    )
    assert res.ok is True
    assert res.source == "local_exact"
    assert res.panel_class == "miniled"
    assert res.peak_nits == 1250
    assert res.contrast_ratio == 8000
    assert res.refresh_hz == 240.0

    # Cache stores ONLY this single tiny profile (< 1 KB), NOT all 44 panels!
    cnt, total_bytes = get_panel_cache_stats(tmp_path)
    assert cnt == 1
    assert total_bytes < 1024
    assert load_cached_panel_entry("BOE0BC4", data_dir=tmp_path) is not None

    cfg = AppConfig()
    apply_panel_profile_to_config(cfg, res)
    assert cfg.video.display_panel_override == "miniled"
    assert cfg.video.display_peak_nits_override == 1250
    assert cfg.video.display_contrast_override == 8000
    assert cfg.video.tone_mapping == "st2094-40"
    assert cfg.video.per_monitor_display_overrides["BOE0BC4"]["panel_override"] == "miniled"

    assert clear_panel_cache(tmp_path) == 1
    assert get_panel_cache_stats(tmp_path) == (0, 0)


def test_high_refresh_rate_intervals_and_mpv_cadence_pacing(tmp_path: Path) -> None:
    assert hz_frame_interval_ms(60.0) == 17 or hz_frame_interval_ms(60.0) == 16
    assert hz_frame_interval_ms(120.0) == 8
    assert hz_frame_interval_ms(144.0) == 7
    assert hz_frame_interval_ms(180.0) == 6
    assert hz_frame_interval_ms(240.0) == 4

    cfg = AppConfig()
    cfg.video.cinema_motion_mode = "smooth_24p"
    cfg.video.interpolation = False
    shaders_dir = tmp_path / "shaders"
    shaders_dir.mkdir()

    # 120 Hz + 24 fps -> exact 5x integer cadence -> no unnecessary interpolation, swapchain-depth=4
    dc_120 = DisplayCapabilities(refresh_hz=120.0, panel_class="ips_standard")
    opts_120 = build_mpv_options(cfg, shaders_dir=shaders_dir, source_fps=24.0, display_caps=dc_120)
    assert opts_120["swapchain-depth"] == 4
    assert opts_120["d3d11-sync-interval"] == 1
    assert opts_120["interpolation"] is False
    assert opts_120["video-sync"] == "audio"

    # 180 Hz + 24 fps -> 7.5x non-integer cadence -> auto display-resample + oversample, swapchain-depth=4
    dc_180 = DisplayCapabilities(refresh_hz=180.0, panel_class="ips_p3")
    opts_180 = build_mpv_options(cfg, shaders_dir=shaders_dir, source_fps=24.0, display_caps=dc_180)
    assert opts_180["swapchain-depth"] == 4
    assert opts_180["interpolation"] is True
    assert opts_180["video-sync"] == "display-resample"
    assert opts_180["tscale"] == "oversample"

    # 60 Hz + 24 fps -> 2.5x non-integer -> swapchain-depth=3, display-resample
    dc_60 = DisplayCapabilities(refresh_hz=60.0, panel_class="ips_standard")
    opts_60 = build_mpv_options(cfg, shaders_dir=shaders_dir, source_fps=24.0, display_caps=dc_60)
    assert opts_60["swapchain-depth"] == 3
    assert opts_60["interpolation"] is True
