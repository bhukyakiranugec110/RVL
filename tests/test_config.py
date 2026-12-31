from pathlib import Path

from rvl.config.hotkeys import (
    HOTKEY_DEFINITIONS,
    default_hotkey_bindings,
    find_hotkey_conflicts,
)
from rvl.config.settings import AppConfig, ConfigStore, migrate_config_dict


def test_config_roundtrip_and_clamping(tmp_path: Path) -> None:
    store = ConfigStore(base_dir=tmp_path)
    cfg = store.load()
    assert cfg.video.profile == "high_quality"
    assert cfg.audio.volume == 100.0

    cfg.audio.volume = 175.0
    cfg.video.tone_mapping = "spline"
    cfg.hotkeys["play_pause"] = "K"
    cfg.interface.recent_files = [r"C:\test\a.mkv", r"C:\test\b.flac"]
    store.save(cfg)

    loaded = store.load()
    assert loaded.audio.volume == 175.0
    assert loaded.video.tone_mapping == "spline"
    assert loaded.hotkeys["play_pause"] == "K"
    assert loaded.hotkeys["fullscreen"] == "F"
    assert loaded.interface.recent_files == [r"C:\test\a.mkv", r"C:\test\b.flac"]

    # Out-of-bounds volume gets clamped on load
    raw = AppConfig.from_dict({"audio": {"volume": 999.0}})
    assert raw.audio.volume == 200.0


def test_resume_map_roundtrip(tmp_path: Path) -> None:
    store = ConfigStore(base_dir=tmp_path)
    store.save_resume_map({r"C:\a.mp4": 15.25, r"C:\b.mkv": 310.0})
    loaded = store.load_resume_map()
    assert loaded[r"C:\a.mp4"] == 15.25
    assert loaded[r"C:\b.mkv"] == 310.0


def test_m1_hotkeys_hdr_validation_and_ui_revision_3_migration(tmp_path: Path) -> None:
    bindings = default_hotkey_bindings()
    assert find_hotkey_conflicts(bindings) == {}
    assert bindings["frame_step"] == "W"
    assert bindings["frame_step_back"] == "E"
    assert bindings["cycle_hdr_mode"] == "Shift+H"
    assert bindings["toggle_stats"] == "Ctrl+Shift+I"

    defs_by_id = {d.action_id: d for d in HOTKEY_DEFINITIONS}
    assert defs_by_id["cycle_hdr_mode"].category == "Video"
    assert defs_by_id["toggle_stats"].category == "Tools"
    assert defs_by_id["toggle_stats"].label == "Stats for Nerds"

    # VideoConfig.hdr_mode validation
    for valid_mode in ("auto", "passthrough", "tonemap", "sdr_to_hdr"):
        assert AppConfig.from_dict({"video": {"hdr_mode": valid_mode}}).video.hdr_mode == valid_mode
    assert AppConfig.from_dict({"video": {"hdr_mode": "invalid_mode"}}).video.hdr_mode == "auto"

    # ui_revision < 4 migrates legacy bindings + fixes Ctrl+Shift+I Stats conflict
    mig = migrate_config_dict({
        "schema_version": 3,
        "ui_revision": 2,
        "hotkeys": {"frame_step": "E", "frame_step_back": "Shift+E", "toggle_stats": "I", "mark_in": "I"},
    })
    assert mig["ui_revision"] == 4
    assert mig["hotkeys"]["frame_step"] == "W"
    assert mig["hotkeys"]["frame_step_back"] == "E"
    assert mig["hotkeys"]["cycle_hdr_mode"] == "Shift+H"
    assert mig["hotkeys"]["toggle_stats"] == "Ctrl+Shift+I"
    assert mig["hotkeys"]["mark_in"] == "I"
    assert mig["hotkeys"]["toggle_music_mini"] == "Ctrl+Shift+M"
    assert mig["hotkeys"]["command_palette"] == "Ctrl+K"

    # Custom user frame-step bindings are preserved during migration
    mig_custom = migrate_config_dict({
        "schema_version": 3,
        "ui_revision": 2,
        "hotkeys": {"frame_step": "F5", "frame_step_back": "F4"},
    })
    assert mig_custom["ui_revision"] == 4
    assert mig_custom["hotkeys"]["frame_step"] == "F5"
    assert mig_custom["hotkeys"]["frame_step_back"] == "F4"

    # Once ui_revision >= 3, explicit user revert to E/Shift+E is preserved
    mig_v3 = migrate_config_dict({
        "schema_version": 3,
        "ui_revision": 3,
        "hotkeys": {"frame_step": "E", "frame_step_back": "Shift+E"},
    })
    assert mig_v3["hotkeys"]["frame_step"] == "E"
    assert mig_v3["hotkeys"]["frame_step_back"] == "Shift+E"

    # ConfigStore persists ui_revision=4 on load of older config
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        '{"schema_version": 3, "ui_revision": 2, "hotkeys": {"frame_step": "E", "frame_step_back": "Shift+E"}}',
        encoding="utf-8",
    )
    loaded = ConfigStore(base_dir=tmp_path).load()
    assert loaded.ui_revision == 4
    assert loaded.hotkeys["frame_step"] == "W"
    assert loaded.hotkeys["frame_step_back"] == "E"
