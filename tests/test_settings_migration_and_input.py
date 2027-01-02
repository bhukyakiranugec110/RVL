from pathlib import Path

from rvl.config.hotkeys import (
    default_hotkey_bindings,
    default_mouse_bindings,
    export_input_bindings,
    find_hotkey_conflicts,
    import_input_bindings,
    qt_key_to_mpv_key,
)
from rvl.config.settings import (
    CURRENT_SCHEMA_VERSION,
    AppConfig,
    ConfigStore,
    apply_audio_profile_to_config,
    apply_output_profile_to_audio,
    migrate_config_dict,
    save_current_to_output_profile,
)
from rvl.engine import dll_loader
from rvl.engine.option_mapper import (
    apply_quality_profile_to_config,
    build_audio_filter_list,
    build_mpv_options,
)
from rvl.engine.track_formatter import format_audio_track_label

ROOT = Path(__file__).resolve().parent.parent
SHADERS_DIR = ROOT / "shaders"


def test_v1_to_v2_migration_expands_eq_and_preserves_single_instance(tmp_path: Path) -> None:
    v1_payload = {
        "interface": {"single_instance": False, "theme": "light"},
        "audio": {
            "volume": 88.0,
            "eq_enabled": True,
            "eq_bands": [1.0, 2.0, 3.0, 0.0, -1.0, 0.5, 1.5, 2.5, 0.0, -2.0],
        },
    }
    migrated = migrate_config_dict(v1_payload)
    assert migrated["schema_version"] == CURRENT_SCHEMA_VERSION == 3
    assert migrated["interface"]["single_instance_mode"] == "new_window"
    assert len(migrated["audio"]["eq_bands"]) == 20
    assert migrated["audio"]["eq_bands_count"] == 10

    cfg = AppConfig.from_dict(v1_payload)
    assert cfg.interface.single_instance_mode == "new_window"
    assert cfg.audio.eq_bands_count == 10
    assert len(cfg.audio.eq_bands) == 20
    assert cfg.audio.eq_bands[0] == 1.0 and cfg.audio.eq_bands[-1] == -2.0

    # Fresh ConfigStore activates 20-band ISO RVK by default on every open
    store = ConfigStore(base_dir=tmp_path)
    fresh = store.load()
    assert fresh.audio.default_audio_profile == "RVK"
    assert fresh.audio.eq_enabled is True
    assert fresh.audio.eq_preset_name == "RVK"
    assert fresh.audio.eq_freq_mode == "iso"
    assert fresh.audio.eq_bands_count == 20
    assert fresh.audio.preamp_db == -4.0
    assert fresh.audio.eq_2pass is False
    assert fresh.audio.eq_bands == [
        3.0, 3.5, 4.0, 2.5, 1.0, 0.0, -0.5, -0.5, 0.0, 0.5,
        1.0, 1.5, 2.0, 2.5, 2.5, 1.5, 2.0, 2.0, 1.5, 0.5,
    ]
    assert fresh.audio.compressor_enabled is True
    assert fresh.audio.comp_threshold_db == -16.0
    assert fresh.audio.comp_ratio == 2.2
    assert fresh.audio.comp_makeup_db == 1.5
    assert fresh.audio.stereo_widener_enabled is True
    assert fresh.audio.widener_delay_ms == 0.0

    fresh.interface.theme = "light"
    store.save(fresh)
    reloaded = store.load()
    assert reloaded.schema_version == 3
    assert reloaded.interface.theme == "dark"  # app is dark-only; old light configs are upgraded
    assert reloaded.audio.eq_preset_name == "RVK"

    # Build audio filter list for headroom-safe 20-band RVK (Q=2.871 + RMS Compressor + clean M/S Widener + SOXR -> -1.0 dBTP ASC limiter)
    af_rvk = build_audio_filter_list(fresh)
    assert all("dcshift=" not in node for node in af_rvk)
    assert any("equalizer=f=31:t=q:w=2.871:" in x and "alimiter" not in x for x in af_rvk)
    assert any("acompressor=" in x and "ratio=2.20" in x and "detection=rms" in x for x in af_rvk)
    assert any("stereotools=mlev=1.00:slev=" in x and "delay=" not in x and "aecho=" not in x and "softclip=1" not in x and "extrastereo=" not in x and "crossfeed=" not in x for x in af_rvk)
    assert "aresample=resampler=soxr:precision=28:osf=fltp" in af_rvk[-1]
    assert "alimiter=limit=0.912:attack=5:release=60:asc=1:level=disabled" in af_rvk[-1]
    assert af_rvk[-1].index("aresample=") < af_rvk[-1].index("alimiter=limit=0.912")

    # Legacy ui_revision=1 config with 10-band RVK upgrades cleanly to 20-band ISO RVK
    mig_rvk = migrate_config_dict({
        "schema_version": 3,
        "ui_revision": 1,
        "audio": {"eq_preset_name": "RVK", "eq_bands_count": 10, "eq_freq_mode": "vlc", "custom_audio_profiles": {"RVK": {"eq_bands_count": 10}}},
    })
    assert mig_rvk["ui_revision"] == 5
    assert mig_rvk["audio"]["eq_bands_count"] == 20
    assert mig_rvk["audio"]["eq_freq_mode"] == "iso"
    assert mig_rvk["audio"]["custom_audio_profiles"]["RVK"]["eq_bands_count"] == 20

    fresh.audio.audio_channels = "5.1"
    af_51 = build_audio_filter_list(fresh)
    assert not any("aformat=channel_layouts=stereo" in x for x in af_51)

    apply_quality_profile_to_config(fresh, "bit_perfect")
    assert build_audio_filter_list(fresh) == []


def test_portable_mode_redirects_data_dir(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "portable.txt").write_text("portable", encoding="utf-8")
    monkeypatch.setattr(dll_loader, "get_exe_dir", lambda: tmp_path)
    assert dll_loader.is_portable_mode() is True
    assert dll_loader.get_portable_data_dir() == tmp_path / "data"

    store = ConfigStore(base_dir=tmp_path)
    cfg = AppConfig()
    cfg.interface.data_dir = r"D:\ShouldBeIgnoredInPortableMode"
    assert store.data_dir_for(cfg) == tmp_path / "data"


def test_hotkey_conflicts_mpv_mapping_and_json_roundtrip(tmp_path: Path) -> None:
    defaults = default_hotkey_bindings()
    # Default bindings must have zero accidental duplicates, 'A' cycles audio track
    assert find_hotkey_conflicts(defaults) == {}
    assert defaults["cycle_audio"] == "A"
    assert default_mouse_bindings()["MBTN_LEFT"] == "none"

    custom = dict(defaults)
    custom["play_pause"] = "ctrl+o"
    conflicts = find_hotkey_conflicts(custom)
    assert "Ctrl+O" in conflicts
    assert set(conflicts["Ctrl+O"]) == {"open_file", "play_pause"}

    assert qt_key_to_mpv_key("Space") == "SPACE"
    assert qt_key_to_mpv_key("Shift+S") == "S"
    assert qt_key_to_mpv_key("Ctrl+Shift+P") == "Ctrl+P"
    assert qt_key_to_mpv_key("Left") == "LEFT"

    out_json = tmp_path / "bindings.json"
    mouse = default_mouse_bindings()
    mouse["WHEEL_UP"] = "seek_fwd_tiny"
    export_input_bindings(out_json, defaults, mouse)
    loaded_hk, loaded_mb = import_input_bindings(out_json)
    assert loaded_hk["sub_delay_minus"] == "G"
    assert loaded_hk["audio_delay_plus"] == "K"
    assert loaded_mb["WHEEL_UP"] == "seek_fwd_tiny"
    assert loaded_mb["MBTN_MID"] == "mute"


def test_addon_option_mapper_nr_color_dual_subs_viz_and_bit_perfect(tmp_path: Path) -> None:
    # 1. GPU NR + Color + Dual Subs + Visualization (audio only)
    cfg = AppConfig()
    cfg.video.noise_reduction = "medium"
    cfg.video.noise_reduction_mode = "gpu_shader"
    cfg.video.color_temp = 0.25
    cfg.video.gain_r = 1.15
    cfg.video.max_speed = 16.0
    cfg.audio.bass_db = 4.0
    cfg.audio.treble_db = -2.0
    cfg.audio.balance = 0.25
    cfg.audio.visualization = "spectrum"
    cfg.subtitles.dual_enabled = True
    cfg.subtitles.secondary_pos_y = 12.0
    cfg.subtitles.preferred_sub_langs = ["eng", "jpn"]

    opts = build_mpv_options(cfg, SHADERS_DIR, is_audio_only=True)
    assert opts["hwdec"] == "auto-safe"
    assert any(p.endswith("rvl_nlmeans.glsl") for p in opts["glsl-shaders"])
    assert any(p.endswith("rvl_color.glsl") for p in opts["glsl-shaders"])
    assert "nr_strength" in opts["glsl-shader-opts"]
    assert "temp" in opts["glsl-shader-opts"]
    assert "gain_r" in opts["glsl-shader-opts"]
    assert "showspectrum" in opts["lavfi-complex"]
    assert any("bass=g=4.00" in f for f in opts["af"])
    assert any("treble=g=-2.00" in f for f in opts["af"])
    assert any("stereotools=balance_out=0.250" in f for f in opts["af"])
    assert opts["secondary-sub-visibility"] is True
    assert opts["secondary-sub-pos"] == 12.0
    assert opts["slang"] == ["eng", "jpn"]

    # 2. CPU hqdn3d automatically switches hwdec to auto-copy
    cfg_cpu = AppConfig()
    cfg_cpu.video.noise_reduction = "high"
    cfg_cpu.video.noise_reduction_mode = "hqdn3d_cpu"
    opts_cpu = build_mpv_options(cfg_cpu, SHADERS_DIR)
    assert opts_cpu["hwdec"] == "auto-copy"
    assert any(v.startswith("hqdn3d=") for v in opts_cpu["vf"])

    # 3. Bit-Perfect bypasses NR, Color, LUT, bass/treble/balance, and viz
    lut = tmp_path / "look.cube"
    lut.write_text("# dummy", encoding="utf-8")
    cfg_bp = AppConfig()
    cfg_bp.video.noise_reduction = "high"
    cfg_bp.video.color_temp = 0.5
    cfg_bp.video.lut_path = str(lut)
    cfg_bp.audio.bass_db = 6.0
    cfg_bp.audio.visualization = "cqt"
    apply_quality_profile_to_config(cfg_bp, "bit_perfect")
    opts_bp = build_mpv_options(cfg_bp, SHADERS_DIR, is_audio_only=True)
    assert opts_bp["glsl-shaders"] == []
    assert opts_bp["image-lut"] == ""
    assert opts_bp["af"] == []
    assert opts_bp["vf"] == []
    assert opts_bp["lavfi-complex"] == ""


def test_audio_track_formatter_dolby_bitrate_and_samplerate() -> None:
    eac3 = format_audio_track_label(
        {"id": 3, "lang": "te", "title": "Telugu", "codec": "eac3", "demux-channel-count": 6, "demux-samplerate": 48000},
        {"codec_name": "eac3", "channels": 6, "channel_layout": "5.1(side)", "bit_rate": "640000", "sample_rate": "48000"},
    )
    assert "Dolby Digital Plus 5.1" in eac3
    assert "640 kbps" in eac3
    assert "48 kHz" in eac3

    ac3 = format_audio_track_label(
        {"id": 1, "lang": "en", "codec": "ac3", "demux-channel-count": 6, "demux-samplerate": 48000, "demux-bitrate": 448000},
    )
    assert "Dolby Digital 5.1" in ac3 and "448 kbps" in ac3 and "48 kHz" in ac3

    thd = format_audio_track_label(
        {"id": 2, "codec": "truehd"},
        {"codec_name": "truehd", "profile": "Dolby TrueHD + Dolby Atmos", "channels": 8, "channel_layout": "7.1", "sample_rate": "96000"},
    )
    assert "Dolby TrueHD Atmos 7.1" in thd and "Lossless" in thd and "96 kHz" in thd

    aac_stereo = format_audio_track_label(
        {"id": 1, "codec": "aac", "demux-channels": "stereo", "demux-channel-count": 2, "demux-samplerate": 44100, "demux-bitrate": 192000}
    )
    assert "AAC Stereo" in aac_stereo and "192 kbps" in aac_stereo and "44.1 kHz" in aac_stereo


def test_rvl_branding_and_appdata_migration(tmp_path: Path, monkeypatch) -> None:
    from rvl import __app_name__
    from rvl.config import settings as settings_mod

    assert __app_name__ == "RVL"
    legacy = tmp_path / "LumenPlayer"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"schema_version": 3}', encoding="utf-8")

    monkeypatch.setattr(settings_mod, "is_portable_mode", lambda: False)
    monkeypatch.setenv("APPDATA", str(tmp_path))

    resolved = settings_mod.get_appdata_dir()
    assert resolved == tmp_path / "RVL"
    assert (resolved / "config.json").is_file()


def test_video_color_profiles_and_bit_perfect_wasapi_reset(tmp_path: Path) -> None:
    from rvl.config.settings import apply_color_profile_to_config

    cfg = AppConfig()
    apply_quality_profile_to_config(cfg, "bit_perfect")
    assert cfg.audio.bit_perfect is True
    assert cfg.audio.wasapi_exclusive is True

    apply_quality_profile_to_config(cfg, "balanced")
    assert cfg.audio.bit_perfect is False
    assert cfg.audio.wasapi_exclusive is False

    cfg.video.saved_looks["MyNeonLook"] = {"color_temp": 0.25, "saturation": 18.0, "hdr_shadow_lift": 1.05}
    cfg.video.default_color_profile = "MyNeonLook"
    store = ConfigStore(base_dir=tmp_path)
    store.save(cfg)
    reloaded = store.load()
    assert reloaded.video.color_profile_name == "MyNeonLook"
    assert reloaded.video.color_temp == 0.25
    assert reloaded.video.hdr_shadow_lift == 1.05
    assert apply_color_profile_to_config(reloaded.video, "Vivid HDR") is True
    assert reloaded.video.saturation == 0.0 and reloaded.video.vibrance == 0.44


def test_output_profiles_and_video_dr_presets(tmp_path: Path) -> None:
    from rvl.config.settings import apply_color_profile_to_config

    cfg = AppConfig()
    assert cfg.audio.audio_output_mode == "hrtf_51"
    assert cfg.audio.active_output_profile == "headphones"
    cfg.audio.lfe_mix = 0.72
    save_current_to_output_profile(cfg.audio, "headphones")

    apply_output_profile_to_audio(cfg.audio, "speakers")
    assert cfg.audio.active_output_profile == "speakers"
    assert cfg.audio.audio_output_mode == "normalized_stereo"
    assert cfg.audio.subsonic_hpf_hz == 40.0

    apply_output_profile_to_audio(cfg.audio, "headphones")
    assert cfg.audio.active_output_profile == "headphones"
    assert cfg.audio.audio_output_mode == "hrtf_51"
    assert abs(cfg.audio.lfe_mix - 0.72) < 1e-6

    assert apply_color_profile_to_config(cfg.video, "Bright Room") is True
    assert cfg.video.exposure_boost == 0.18
    assert cfg.video.adaptive_dr == 0.28
    assert cfg.video.target_peak == "200"
    assert apply_color_profile_to_config(cfg.video, "Original / Reference") is True
    assert cfg.video.exposure_boost == 0.0 and cfg.video.filmic_contrast == 0.0
    assert cfg.video.target_peak == "auto" and cfg.video.hdr_tone_trc == "auto"
    assert cfg.audio.audio_delay == 0.0 and cfg.audio.force_headphones_override is False


def test_r1_legacy_config_json_migration_and_persistence(tmp_path: Path) -> None:
    import json

    legacy_cases = [
        ("V", "#ffffffff"),
        ("", "#FFFFFFFF"),
        (None, ""),
    ]
    for idx, (cycle_sub, color) in enumerate(legacy_cases):
        case_dir = tmp_path / f"case_{idx}"
        case_dir.mkdir(parents=True, exist_ok=True)
        hotkeys: dict[str, str] = {"stop": "S"}
        if cycle_sub is not None:
            hotkeys["cycle_subtitle"] = cycle_sub
        legacy_json = {
            "schema_version": 3,
            "hotkeys": hotkeys,
            "mouse_bindings": {
                "Ctrl+WHEEL_UP": "seek_fwd_short",
                "Ctrl+WHEEL_DOWN": "seek_back_short",
            },
            "subtitles": {
                "color": color,
                "font": "Segoe Fluent Icons",
            },
            "audio": {
                "active_output_profile": "headphones",
                "audio_channels": "5.1",
                "audio_output_mode": "hrtf_51",
            },
        }
        cfg_file = case_dir / "config.json"
        cfg_file.write_text(json.dumps(legacy_json, indent=2), encoding="utf-8")

        store = ConfigStore(base_dir=case_dir)
        cfg = store.load()
        assert cfg.ui_revision == 5
        assert cfg.hotkeys["cycle_subtitle"] == "S"
        assert cfg.hotkeys["stop"] == "X"
        assert cfg.mouse_bindings["Ctrl+WHEEL_UP"] == "sub_size_up"
        assert cfg.mouse_bindings["Ctrl+WHEEL_DOWN"] == "sub_size_down"
        assert cfg.subtitles.color == "#FFFFF59D"
        assert cfg.subtitles.font == "Segoe UI"
        assert cfg.audio.audio_channels == "auto-safe"

        # ConfigStore.load() must persist ui_revision = 4 back to disk
        persisted = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert persisted["ui_revision"] == 5
        assert persisted["hotkeys"]["cycle_subtitle"] == "S"
        assert persisted["hotkeys"]["stop"] == "X"
        assert persisted["subtitles"]["color"] == "#FFFFF59D"

        # Once ui_revision >= 4, explicit user customization is preserved on subsequent load()
        cfg.subtitles.color = "#FFFFFFFF"
        store.save(cfg)
        reloaded = store.load()
        assert reloaded.ui_revision == 5
        assert reloaded.subtitles.color == "#FFFFFFFF"

    # Legacy ui_revision=3 with broken toggle_stats='I' colliding against mark_in='I' migrates cleanly
    mig_stats = migrate_config_dict({
        "schema_version": 3,
        "ui_revision": 3,
        "hotkeys": {"toggle_stats": "I", "mark_in": "I"},
    })
    assert mig_stats["ui_revision"] == 5
    assert mig_stats["hotkeys"]["toggle_stats"] == "Ctrl+Shift+I"
    assert mig_stats["hotkeys"]["mark_in"] == "I"


def test_r1_mpv_rvl_input_bytes_and_cycle_track_edge_cases(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication
    from rvl.engine.mpv_controller import MpvController

    app = QApplication.instance() or QApplication([])
    w_dummy_store = ConfigStore(base_dir=tmp_path)
    cfg = w_dummy_store.load()

    from PySide6.QtWidgets import QWidget

    host = QWidget()
    host.winId()
    ctrl = MpvController(int(host.winId()), cfg)
    try:
        triggered: list[str] = []
        ctrl.input_action_triggered.connect(triggered.append)

        # Bytes / bytearray from libmpv script-message CLIENT_MESSAGE
        ctrl._on_rvl_input(b"action:cycle_subtitle")
        ctrl._on_rvl_input(bytearray(b"action:sub_size_up"))
        ctrl._on_rvl_input("action:sub_size_down")
        app.processEvents()
        assert triggered == ["cycle_subtitle", "sub_size_up", "sub_size_down"]

        # cycle_track("sub") when sid == "auto" and track 1 is selected -> advances to track 2
        fake_tracks = [
            {"type": "video", "id": 1, "selected": True},
            {"type": "sub", "id": 1, "selected": True, "lang": "eng", "title": "English"},
            {"type": "sub", "id": 2, "selected": False, "lang": "spa", "title": "Spanish"},
        ]
        state = {"sid": "auto", "sub-visibility": False}
        vis_signals: list[bool] = []
        ctrl.sub_visibility_changed.connect(vis_signals.append)

        orig_get = ctrl.get_prop
        orig_set = ctrl.set_prop

        def fake_get(name: str, default=None):
            if name == "track-list":
                return fake_tracks
            if name in state:
                return state[name]
            return default

        def fake_set(name: str, value):
            state[name] = value
            return True

        ctrl.get_prop = fake_get  # type: ignore[method-assign]
        ctrl.set_prop = fake_set  # type: ignore[method-assign]

        ctrl.cycle_track("sub")
        assert state["sid"] == 2
        assert state["sub-visibility"] is True
        assert ctrl.config.subtitles.visibility is True
        assert vis_signals[-1] is True

        # Next cycle goes to "no" (disabled), then wraps back to 1 and restores visibility
        ctrl.cycle_track("sub")
        assert state["sid"] == "no"

        state["sub-visibility"] = False
        ctrl.config.subtitles.visibility = False
        ctrl.cycle_track("sub")
        assert state["sid"] == 1
        assert state["sub-visibility"] is True
        assert ctrl.config.subtitles.visibility is True
        assert vis_signals[-1] is True

        ctrl.get_prop = orig_get  # type: ignore[method-assign]
        ctrl.set_prop = orig_set  # type: ignore[method-assign]
    finally:
        ctrl.shutdown()
        host.close()
        app.processEvents()


def test_r1_mainwindow_s_hotkey_drag_touch_suppression_and_ctrl_wheel(tmp_path: Path) -> None:
    import subprocess
    import time
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from rvl.engine.dll_loader import find_ffmpeg_executable
    from rvl.ui.main_window import MainWindow

    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    assert Path(ffmpeg).is_file()

    srt1 = tmp_path / "sub1.srt"
    srt2 = tmp_path / "sub2.srt"
    srt1.write_text("1\n00:00:00,000 --> 00:00:03,000\nEnglish Track\n", encoding="utf-8")
    srt2.write_text("1\n00:00:00,000 --> 00:00:03,000\nSpanish Track\n", encoding="utf-8")
    mkv = tmp_path / "multi_sub_test.mkv"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=3",
            "-i",
            str(srt1),
            "-i",
            str(srt2),
            "-map",
            "0:v",
            "-map",
            "1:s",
            "-map",
            "2:s",
            "-c:v",
            "libx264",
            "-c:s",
            "srt",
            str(mkv),
        ],
        check=True,
        capture_output=True,
    )

    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = store.load()
    cfg.interface.remember_window = False
    cfg.interface.touch_mode = False

    win = MainWindow(store, cfg)
    try:
        win.show()
        win.activateWindow()
        win.open_external_targets([str(mkv)], replace=True)
        win.mpv.set_prop("loop-file", "inf")

        sub_ids: list[int] = []
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            app.processEvents()
            tracks = win.mpv.get_prop("track-list", []) or []
            sub_ids = [t.get("id") for t in tracks if t.get("type") == "sub"]
            if win._duration > 0 and not win._idle and len(sub_ids) >= 2:
                break
            time.sleep(0.02)
        assert win._duration > 0 and not win._idle, "Timed out waiting for multi-track mkv playback"
        assert sub_ids == [1, 2]
        assert win.mpv.get_prop("sid") == 1

        # Press S hotkey via QTest -> cycles 1 -> 2 -> disabled(False) -> 1
        win.activateWindow()
        win.video_surface.setFocus()
        app.processEvents()
        QTest.keyClick(win.video_surface, Qt.Key.Key_S)
        app.processEvents()
        assert win.mpv.get_prop("sid") == 2

        QTest.keyClick(win.video_surface, Qt.Key.Key_S)
        app.processEvents()
        assert win.mpv.get_prop("sid") in (False, "no")

        # Hide subtitles, then press S again -> wraps to 1 and restores sub-visibility=True
        win.mpv.set_prop("sub-visibility", False)
        win.config.subtitles.visibility = False
        QTest.keyClick(win.video_surface, Qt.Key.Key_S)
        app.processEvents()
        assert win.mpv.get_prop("sid") == 1
        assert win.mpv.get_prop("sub-visibility") is True
        assert win.config.subtitles.visibility is True

        # Dragging OUTSIDE subtitle caption band (upper/middle video) must NOT move subtitles
        win.video_surface.resize(640, 360)
        start_pos_y = float(win.config.subtitles.pos_y)
        win.video_surface.mousePressEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(200, 120),
                QPointF(200, 120),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.video_surface.mouseMoveEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(200, 80),
                QPointF(200, 80),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.video_surface.mouseReleaseEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease,
                QPointF(200, 80),
                QPointF(200, 80),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        app.processEvents()
        assert float(win.config.subtitles.pos_y) == start_pos_y

        # VideoSurface drag directly ON subtitle caption band (near bottom y=325) updates pos_y & sub-pos
        assert win._is_point_on_subtitle_caption(320, 325)
        win.video_surface.mousePressEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(320, 325),
                QPointF(320, 325),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.video_surface.mouseMoveEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(320, 265),
                QPointF(320, 265),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.video_surface.mouseReleaseEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease,
                QPointF(320, 265),
                QPointF(320, 265),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        app.processEvents()
        dragged_pos_y = float(win.config.subtitles.pos_y)
        assert dragged_pos_y < start_pos_y
        assert abs(float(win.mpv.get_prop("sub-pos")) - dragged_pos_y) < 0.05

        # Touch mode suppresses subtitle drag even inside caption band
        win.toggle_touch_mode()
        assert win.config.interface.touch_mode is True
        win.video_surface.mousePressEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(320, 285),
                QPointF(320, 285),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.video_surface.mouseMoveEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(320, 210),
                QPointF(320, 210),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        win.video_surface.mouseReleaseEvent(
            QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease,
                QPointF(320, 210),
                QPointF(320, 210),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        app.processEvents()
        assert float(win.config.subtitles.pos_y) == dragged_pos_y

        # Ctrl+Wheel OUTSIDE caption band does NOT resize subtitles; ON caption band DOES resize
        base_font_sz = float(win.config.subtitles.font_size)
        ev_outside = QWheelEvent(
            QPointF(200, 90),
            QPointF(200, 90),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        win.video_surface.wheelEvent(ev_outside)
        app.processEvents()
        assert float(win.config.subtitles.font_size) == base_font_sz

        # Locate an active point in the dragged caption band for Ctrl+Wheel
        cap_x = max(1, win.video_surface.width() // 2)
        cap_y = next(yy for yy in range(0, max(1, win.video_surface.height()), 4) if win._is_point_on_subtitle_caption(cap_x, yy))
        ev_up = QWheelEvent(
            QPointF(cap_x, cap_y),
            QPointF(cap_x, cap_y),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        win.video_surface.wheelEvent(ev_up)
        app.processEvents()
        assert float(win.config.subtitles.font_size) == base_font_sz + 2.0
        assert abs(float(win.mpv.get_prop("sub-font-size")) - (base_font_sz + 2.0)) < 0.05

        ev_down = QWheelEvent(
            QPointF(cap_x, cap_y),
            QPointF(cap_x, cap_y),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        win.video_surface.wheelEvent(ev_down)
        app.processEvents()
        assert float(win.config.subtitles.font_size) == base_font_sz
        assert abs(float(win.mpv.get_prop("sub-font-size")) - base_font_sz) < 0.05

        # Stop returns surface to IdleLogoView (for Windows Taskbar preview logo)
        win.stop_playback()
        app.processEvents()
        assert win.media_stack.currentWidget() is win.idle_logo_view
        assert win.idle_logo_view.has_logo() is True
    finally:
        win.close()
        app.processEvents()
        win.db.close()


def test_taskbar_hicons_idle_logo_mini_controller_and_hdr_popup_limit(tmp_path: Path, monkeypatch) -> None:
    import ctypes
    import sys
    from rvl.engine import win32_shell
    from rvl.engine.win32_display import WindowsHdrInfo
    from rvl.ui.main_window import MainWindow
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    # 1. Taskbar HICONs are real custom vector icons (never generic 32512 fallback)
    if sys.platform == "win32":
        stock_app_icon = int(ctypes.windll.user32.LoadIconW(None, 32512))
        for sym in ("prev", "play", "pause", "next"):
            hi = win32_shell._make_symbol_hicon(sym)
            assert hi != 0 and hi != stock_app_icon
            win32_shell._destroy_hicon(hi)

    # 2. MainWindow starts on IdleLogoView, Mini Controller hides extra buttons & animates Play/Pause
    store = ConfigStore(base_dir=tmp_path / "cfg_ui")
    cfg = store.load()
    cfg.interface.remember_window = False
    win = MainWindow(store, cfg)
    try:
        win.show()
        app.processEvents()
        assert win.media_stack.currentWidget() is win.idle_logo_view
        assert win.idle_logo_view.has_logo() is True

        fc = win.fs_controller
        for removed in ("btn_fback", "btn_ffwd", "btn_playlist", "btn_loop", "btn_shuffle"):
            assert not hasattr(fc, removed)
        assert fc.btn_play.is_paused is True
        win._is_fullscreen = True
        fc.show()
        win._on_paused_changed(False)
        assert fc.btn_play.is_paused is False
        assert fc.btn_play._anim.endValue() == 1.0
        win._on_paused_changed(True)
        assert fc.btn_play.is_paused is True
        assert fc.btn_play._anim.endValue() == 0.0
        fc.hide_immediately()
        win._is_fullscreen = False

        # 3. HDR banner displays ONLY 10s & ONLY for first 2 HDR file opens (never 3rd open)
        from rvl.ui import main_window as mw_mod
        monkeypatch.setattr(
            mw_mod,
            "query_windows_hdr_info",
            lambda _hwnd=0: WindowsHdrInfo(
                supported=True,
                enabled=False,
                wide_color_enforced=False,
                force_color_disabled=False,
                sdr_white_nits=80.0,
            ),
        )
        win._idle = False
        win._current_vparams = {"gamma": "pq", "primaries": "bt.2020"}

        # Open 1
        win._hdr_banner_counted_for_open = False
        win._hdr_banner_expired = False
        win._check_hdr_banner()
        assert win.hdr_banner.isVisible() is True
        assert win.config.video.hdr_popup_shown_count == 1
        assert win._hdr_banner_timer.isActive() is True and win._hdr_banner_timer.interval() == 10000
        win._on_hdr_banner_timeout()
        assert win.hdr_banner.isVisible() is False

        # Open 2
        win._hdr_banner_counted_for_open = False
        win._hdr_banner_expired = False
        win._check_hdr_banner()
        assert win.hdr_banner.isVisible() is True
        assert win.config.video.hdr_popup_shown_count == 2
        win._on_hdr_banner_timeout()
        assert win.hdr_banner.isVisible() is False

        # Open 3 (permanently suppressed on 3rd+ open)
        win._hdr_banner_counted_for_open = False
        win._hdr_banner_expired = False
        win._check_hdr_banner()
        assert win.hdr_banner.isVisible() is False
        assert win.config.video.hdr_popup_shown_count == 2
    finally:
        win.close()
        app.processEvents()
        win.db.close()



