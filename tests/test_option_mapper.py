from pathlib import Path

from rvl.config.settings import AppConfig
from rvl.engine.option_mapper import (
    apply_quality_profile_to_config,
    build_audio_filter_list,
    build_mpv_options,
    parse_raw_mpv_options,
)

ROOT = Path(__file__).resolve().parent.parent
SHADERS_DIR = ROOT / "shaders"


def test_hdr_auto_mode_follows_windows_hdr_state() -> None:
    cfg = AppConfig()
    cfg.video.hdr_mode = "auto"

    opts_off = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False)
    assert opts_off["vo"] == "gpu-next"
    assert opts_off["target-colorspace-hint"] == "no"
    assert opts_off["tone-mapping"] == "bt.2390"

    opts_on = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=True)
    assert opts_on["target-colorspace-hint"] == "yes"


def test_hdr_force_modes() -> None:
    cfg = AppConfig()
    cfg.video.hdr_mode = "passthrough"
    assert build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=True)["target-colorspace-hint"] == "yes"
    # With HDR off in Windows the screen cannot take an HDR signal, so none is sent.
    assert build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False)["target-colorspace-hint"] == "no"

    cfg.video.hdr_mode = "tonemap"
    assert build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=True)["target-colorspace-hint"] == "no"


def test_quality_profiles_and_shaders() -> None:
    cfg = AppConfig()
    apply_quality_profile_to_config(cfg, "ultra")
    opts = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False)
    assert opts["scale"] == "ewa_lanczossharp"
    assert opts["deband"] is True
    assert any(p.endswith("ArtCNN_C4F16.glsl") for p in opts["glsl-shaders"])
    assert not any(p.endswith("SSimSuperRes.glsl") for p in opts["glsl-shaders"])
    assert any(p.endswith("KrigBilateral.glsl") for p in opts["glsl-shaders"])
    assert any(p.endswith("SSimDownscaler.glsl") for p in opts["glsl-shaders"])

    # Auto-bypass upscaling shaders when source resolution >= display resolution (keep downscaler + chroma)
    opts_4k_on_1080p = build_mpv_options(
        cfg, SHADERS_DIR, windows_hdr_enabled=False, source_size=(3840, 2160), display_size=(1920, 1080)
    )
    assert not any(p.endswith("ArtCNN_C4F16.glsl") for p in opts_4k_on_1080p["glsl-shaders"])
    assert any(p.endswith("KrigBilateral.glsl") for p in opts_4k_on_1080p["glsl-shaders"])
    assert any(p.endswith("SSimDownscaler.glsl") for p in opts_4k_on_1080p["glsl-shaders"])

    apply_quality_profile_to_config(cfg, "low_power")
    opts_lp = build_mpv_options(cfg, SHADERS_DIR)
    assert opts_lp["scale"] == "bilinear"
    assert opts_lp["glsl-shaders"] == []
    assert opts_lp["deband"] is False


def test_bit_perfect_profile_disables_all_dsp_and_locks_volume() -> None:
    cfg = AppConfig()
    cfg.audio.volume = 55.0
    cfg.audio.muted = True
    cfg.audio.eq_enabled = True
    cfg.audio.eq_bands = [6.0] * 10
    cfg.audio.normalizer_enabled = True
    cfg.audio.replaygain = "track"
    cfg.video.brightness = 15.0
    cfg.video.hflip = True

    apply_quality_profile_to_config(cfg, "bit_perfect")
    opts = build_mpv_options(cfg, SHADERS_DIR)

    assert opts["audio-exclusive"] is True
    assert opts["volume"] == 100.0
    assert opts["mute"] is False
    assert opts["audio-pitch-correction"] is False
    assert opts["replaygain"] == "no"
    assert opts["af"] == []
    assert opts["vf"] == []
    assert opts["glsl-shaders"] == []
    assert opts["video-unscaled"] == "yes"
    assert opts["brightness"] == 0.0
    assert opts["hwdec"] == "no"


def test_audio_eq_and_stereo_filters() -> None:
    cfg = AppConfig()
    cfg.audio.stereo_mode = "reverse"
    cfg.audio.eq_enabled = True
    cfg.audio.eq_bands_count = 10
    cfg.audio.eq_bands = [3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -2.5]
    cfg.audio.normalizer_enabled = True

    af = build_audio_filter_list(cfg)
    assert any("pan=stereo|c0=c1|c1=c0" in x for x in af)
    assert any("equalizer=f=31:t=q:w=1.4:g=3.00" in x and "equalizer=f=16000:t=q:w=1.4:g=-2.50" in x for x in af)
    assert any("dynaudnorm" in x for x in af)

    # Default 20-band EQ uses studio-clean 1/2-octave Q=2.871
    cfg20 = AppConfig()
    assert cfg20.audio.eq_bands_count == 20
    cfg20.audio.eq_enabled = True
    cfg20.audio.eq_bands = [4.0] + [0.0] * 19
    af20 = build_audio_filter_list(cfg20)
    assert any("equalizer=f=31:t=q:w=2.871:g=4.00" in x for x in af20)


def test_raw_mpv_options_blocks_network_and_scripts() -> None:
    parsed = parse_raw_mpv_options(
        """
        # comment
        ytdl=yes
        load-scripts=yes
        http-proxy=http://127.0.0.1:8080
        demuxer-lavf-o=protocol_whitelist=http,https
        deband-iterations=3
        --cache=no
        """
    )
    assert "ytdl" not in parsed
    assert "load-scripts" not in parsed
    assert "http-proxy" not in parsed
    assert "demuxer-lavf-o" not in parsed
    assert parsed["deband-iterations"] == "3"
    assert parsed["cache"] == "no"


def test_hdr_boost_sharpen_shader_and_hardware_options() -> None:
    from rvl.config.settings import BUILTIN_VIDEO_COLOR_PROFILES, apply_color_profile_to_config

    cfg = AppConfig()
    cfg.video.gpu_api = "d3d11"
    cfg.video.gpu_adapter = ""
    cfg.video.sharpen = 0.8
    cfg.video.interpolation = True

    # v0.4.18+ neutral Original / Reference default omits rvl_hdr_boost.glsl until boost sliders are raised
    opts_def = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False, is_hdr_content=True)
    assert "vulkan-device" not in opts_def
    assert "d3d11-adapter" not in opts_def
    assert opts_def["audio-normalize-downmix"] is True
    assert opts_def["audio-fallback-to-null"] is True
    assert opts_def["tscale"] == "oversample"
    assert any(p.endswith("rvl_sharpen.glsl") for p in opts_def["glsl-shaders"])
    assert not any(p.endswith("rvl_hdr_boost.glsl") for p in opts_def["glsl-shaders"])
    assert opts_def["glsl-shader-opts"]["sharpen_amount"] == "0.800"
    assert opts_def["target-peak"] == "auto"

    # Raising Cinema HDR Boost / shadow lift enables rvl_hdr_boost.glsl and calibrated tone curve
    apply_color_profile_to_config(cfg.video, "Cinema HDR Boost")
    opts = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False, is_hdr_content=True)
    assert any(p.endswith("rvl_hdr_boost.glsl") for p in opts["glsl-shaders"])
    boost = BUILTIN_VIDEO_COLOR_PROFILES["Cinema HDR Boost"]
    assert opts["glsl-shader-opts"]["hdr_shadow_lift"] == f"{boost['hdr_shadow_lift']:.3f}"
    assert opts["hdr-contrast-recovery"] == boost["hdr_contrast_recovery"] > 0.2

    # Active Windows HDR automatically enables target-colorspace-hint=yes when hdr_mode=auto
    opts_auto_winhdr = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=True, is_hdr_content=True)
    assert opts_auto_winhdr["target-colorspace-hint"] == "yes"

    # Original / Reference strictly preserves auto peak + auto TRC without clipping
    apply_color_profile_to_config(cfg.video, "Original / Reference")
    opts_ref = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False, is_hdr_content=True)
    assert opts_ref["target-peak"] == "auto"
    assert opts_ref["target-trc"] == "auto"

    # Boost presets supply their own target-peak explicitly
    apply_color_profile_to_config(cfg.video, "Bright Room")
    opts_bright = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False, is_hdr_content=True)
    assert opts_bright["target-peak"] == "200"

    cfg.video.hdr_mode = "passthrough"
    opts_pt = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=True, is_hdr_content=True)
    assert opts_pt["target-colorspace-hint"] == "yes"
    assert opts_pt["target-colorspace-hint-mode"] == "source-dynamic"
    assert opts_pt["target-colorspace-hint-strict"] is True
    assert opts_pt["d3d11-output-csp"] == "pq"
    assert opts_pt["d3d11-output-format"] == "rgb10_a2"
    # The sliders work on real HDR too: the shader is told that the picture leaves as an HDR signal.
    assert any(p.endswith("rvl_hdr_boost.glsl") for p in opts_pt["glsl-shaders"])
    assert opts_pt["glsl-shader-opts"]["out_pq"] == "1"


def test_stereo_modes_include_downmix_for_multichannel_and_mono() -> None:
    cfg = AppConfig()
    for mode, expected in (
        ("stereo", "aformat=channel_layouts=stereo"),
        ("mono", "aformat=channel_layouts=stereo,pan=mono|c0=0.5*c0+0.5*c1"),
        ("left", "aformat=channel_layouts=stereo,pan=stereo|c0=c0|c1=c0"),
        ("right", "aformat=channel_layouts=stereo,pan=stereo|c0=c1|c1=c1"),
        ("reverse", "aformat=channel_layouts=stereo,pan=stereo|c0=c1|c1=c0"),
    ):
        cfg.audio.stereo_mode = mode
        af = build_audio_filter_list(cfg)
        assert expected in af[0]


def test_hrtf_51_lfe_hpf_prelimiter_volume_and_sdr_dr_shader() -> None:
    sofa = ROOT / "assets" / "hrtf" / "mit_kemar_normal_pinna.sofa"
    assert sofa.is_file()

    cfg = AppConfig()
    cfg.audio.audio_output_mode = "hrtf_51"
    cfg.audio.volume = 160.0
    cfg.audio.drc_dialogue_clarity = True
    cfg.video.exposure_boost = 0.25
    cfg.video.filmic_contrast = 0.35
    cfg.video.vibrance = 0.25
    cfg.video.adaptive_dr = 0.40
    cfg.video.color_range_mode = "full"
    cfg.video.dither_algo = "error-diffusion"

    opts = build_mpv_options(
        cfg,
        SHADERS_DIR,
        windows_hdr_enabled=False,
        is_hdr_content=False,
        target_samplerate=48000,
        input_audio_channels=6,
        include_peak_meter=True,
        is_bluetooth_endpoint=True,
    )
    # Volume > 100% must move BEFORE -0.8 dBTP limiter while mpv's own volume stays <= 100
    assert opts["volume"] == 100.0
    assert opts["audio-buffer"] == 0.35
    assert build_mpv_options(cfg, SHADERS_DIR, is_bluetooth_endpoint=False)["audio-buffer"] == 0.20
    assert opts["video-output-levels"] == "full"
    assert opts["dither"] == "error-diffusion"
    assert any(p.endswith("rvl_hdr_boost.glsl") for p in opts["glsl-shaders"])
    assert opts["glsl-shader-opts"]["hdr_shadow_lift"] == "0.000"
    assert opts["glsl-shader-opts"]["exposure_boost"] == "0.250"
    assert opts["glsl-shader-opts"]["filmic_contrast"] == "0.350"
    assert opts["glsl-shader-opts"]["adaptive_dr"] == "0.400"

    af = opts["af"]
    assert all("dcshift=" not in node for node in af)
    assert "aformat=sample_fmts=fltp" in af[0]
    assert "pan=5.1(side)" in af[0]
    assert "lowpass=f=110:p=2" in af[0]
    assert "highpass=f=28:p=2" in af[0]
    assert "sofalizer=sofa='" in af[0]
    post = af[-2]
    assert "equalizer=f=2400:t=q:w=0.9:g=2.50" in post
    assert post.index("volume=") < post.index("aresample=48000:resampler=soxr:precision=28:osf=fltp")
    assert post.index("aresample=48000:resampler=soxr:precision=28:osf=fltp") < post.index("alimiter=limit=0.871")
    assert af[-1].startswith("@peak:lavfi=[astats=")

    # Normalized Pure Stereo on 7.1
    cfg.audio.audio_output_mode = "normalized_stereo"
    af_norm = build_audio_filter_list(cfg, hrtf_sofa_path=sofa, input_channels=8, target_samplerate=48000)
    assert "channelsplit=channel_layout=7.1" in af_norm[0]
    assert "pan=stereo|c0<1.0*c0" in af_norm[0]

    # Bit-Perfect bypasses everything including SDR DR shader and audio DSP
    apply_quality_profile_to_config(cfg, "bit_perfect")
    opts_bp = build_mpv_options(cfg, SHADERS_DIR, is_hdr_content=False, target_samplerate=48000, input_audio_channels=6)
    assert opts_bp["af"] == []
    assert opts_bp["glsl-shaders"] == []
    assert opts_bp["video-output-levels"] == "auto"


def test_stereo_symmetry_compensated_hrtf_and_no_haas_bias() -> None:
    import re
    import subprocess
    from rvl.config.settings import apply_audio_profile_to_config
    from rvl.engine.dll_loader import find_ffmpeg_executable
    from rvl.engine.option_mapper import build_audio_filter_list

    sofa = ROOT / "assets" / "hrtf" / "mit_kemar_normal_pinna.sofa"
    cfg = AppConfig()
    apply_audio_profile_to_config(cfg.audio, "RVK")
    af_st = build_audio_filter_list(cfg, input_channels=2, target_samplerate=48000)
    assert any("stereotools=" in x and "delay=" not in x and "mlev=1.00" in x and "aecho=" not in x and "softclip=1" not in x for x in af_st)

    af_hrtf = build_audio_filter_list(cfg, hrtf_sofa_path=sofa, input_channels=6, target_samplerate=48000)
    assert "sofalizer=sofa='" in af_hrtf[0]
    assert "equalizer=f=3600:t=q:w=1.25:g=-13.00" in af_hrtf[0]
    assert "crossfeed=strength=0.06:" in af_hrtf[0]
    assert not any("stereotools=mlev=" in x for x in af_hrtf)

    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    if not Path(ffmpeg).is_file():
        return

    def _astats(src: str, af_list: list[str]) -> list[tuple[float, float]]:
        chain = ",".join(
            (x.split(":", 1)[1] if x.startswith("@") else x)[7:-1]
            for x in af_list
        )
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-f", "lavfi", "-i", src, "-af", f"{chain},astats", "-f", "null", "-"],
            capture_output=True,
            text=True,
            check=True,
        )
        matches = re.findall(
            r"Channel: ([12]).*?Peak level dB:\s*([-\d.inf]+).*?RMS level dB:\s*([-\d.inf]+)",
            proc.stderr,
            re.S,
        )
        return [(float(r), float(pk)) for _c, pk, r in matches]

    res_st = _astats("anoisesrc=c=pink:r=48000:d=1.2:a=0.4,aformat=channel_layouts=stereo", af_st)
    assert abs(res_st[0][0] - res_st[1][0]) < 0.05
    assert max(res_st[0][1], res_st[1][1]) <= -0.75

    res_fc = _astats(
        "anoisesrc=c=pink:r=48000:d=1.2:a=0.4,pan=5.1(side)|c0=0*c0|c1=0*c0|c2=c0|c3=0*c0|c4=0*c0|c5=0*c0",
        af_hrtf,
    )
    assert abs(res_fc[0][0] - res_fc[1][0]) < 0.05

    res_sl = _astats(
        "anoisesrc=c=pink:r=48000:d=1.2:a=0.4,pan=5.1(side)|c0=0*c0|c1=0*c0|c2=0*c0|c3=0*c0|c4=c0|c5=0*c0",
        af_hrtf,
    )
    res_sr = _astats(
        "anoisesrc=c=pink:r=48000:d=1.2:a=0.4,pan=5.1(side)|c0=0*c0|c1=0*c0|c2=0*c0|c3=0*c0|c4=0*c0|c5=c0",
        af_hrtf,
    )
    assert (res_sl[0][0] - res_sl[1][0]) > 4.0
    assert (res_sr[1][0] - res_sr[0][0]) > 4.0


def test_20band_eq_log_interpolation_and_2pass() -> None:
    from rvl.config.settings import apply_audio_profile_to_config, migrate_config_dict, rvk_audio_profile_dict
    from rvl.engine.option_mapper import (
        BUILTIN_EQ_PRESETS_20,
        EQ_BAND_FREQUENCIES_20,
        VLC_EQ_BAND_FREQUENCIES,
        build_audio_filter_list,
        interpolate_eq_bands_log,
    )

    assert len(EQ_BAND_FREQUENCIES_20) == 20
    assert EQ_BAND_FREQUENCIES_20[17] == 11300
    rvk_10 = [10.1, 5.3, 6.3, 5.4, 6.0, 3.9, 5.3, 4.4, 1.4, 2.7]
    interp_20 = interpolate_eq_bands_log(VLC_EQ_BAND_FREQUENCIES, rvk_10, EQ_BAND_FREQUENCIES_20)
    assert len(interp_20) == 20
    assert interp_20[10] == 6.0   # 1.0 kHz exact VLC anchor
    assert interp_20[15] >= 4.5   # 5.6 kHz preserved, never zeroed!
    assert interp_20[18] == 2.7   # 16.0 kHz exact VLC anchor
    assert BUILTIN_EQ_PRESETS_20["RVK"] == rvk_audio_profile_dict()["eq_bands"]

    cfg = AppConfig()
    apply_audio_profile_to_config(cfg.audio, "RVK")
    cfg.audio.eq_2pass = False
    af_1p = build_audio_filter_list(cfg)
    cfg.audio.eq_2pass = True
    af_2p = build_audio_filter_list(cfg)
    assert any(x.count("equalizer=f=31:t=q:w=2.871:") == 1 for x in af_1p)
    assert any(x.count("equalizer=f=31:t=q:w=2.871:") == 2 for x in af_2p)
    assert migrate_config_dict({"audio": {"eq_two_pass": True}})["audio"]["eq_2pass"] is True


def test_fullscreen_hud_and_effects_dialog_20band_ui() -> None:
    import os
    import sys
    from types import SimpleNamespace
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from rvl.config.settings import apply_audio_profile_to_config
    from rvl.engine.win32_display import AudioEndpointInfo
    from rvl.ui.dialogs.effects_dialog import EffectsDialog
    from rvl.ui.fullscreen_controller import FullscreenController

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig()
    apply_audio_profile_to_config(cfg.audio, "RVK")
    assert cfg.interface.auto_hide_cursor_ms == 1400

    hud = FullscreenController()
    assert bool(hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
    assert hud.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    hud.fade_in(120)
    assert hud._fade_anim.duration() == 120
    hud.fade_out(250)
    assert hud._fade_anim.duration() == 250
    hud.hide_immediately()
    hud.close()

    stub_mpv = SimpleNamespace(
        is_video_loaded=lambda: False,
        picture_mode_text=lambda: "",
        get_stats_snapshot=lambda: {},
        wid=0,
        query_hardware_brightness=lambda: (-1, ""),
        get_audio_endpoint_info=lambda: AudioEndpointInfo(
            device_id="test",
            friendly_name="Test",
            is_bluetooth=False,
            is_headphones=True,
            sample_rate=48000,
            bits_per_sample=32,
            period_ms=10.0,
        ),
        sync_bluetooth_av_delay=lambda enable=None: (0.0, None),
        driver_upscaler_name=lambda: "",
        driver_upscale_status=lambda: "",
        load_level=lambda: 0,
        has_rtx=lambda: False,
        is_hdr_video=lambda: False,
    )
    dlg = EffectsDialog(cfg, stub_mpv)  # type: ignore[arg-type]
    applied: list[bool] = []
    dlg.config_applied.connect(lambda: applied.append(True))

    idx_20 = dlg.cmb_eq_count.findData("20_iso")
    idx_10 = dlg.cmb_eq_count.findData("10_vlc")
    assert idx_20 >= 0 and idx_10 >= 0
    assert dlg.cmb_eq_count.currentIndex() == idx_20
    labels = [dlg.eq_freq_labels[i].text() for i in range(20)]
    assert len(set(labels)) == 20
    assert labels[10:] == ["1.0 kHz", "1.4 kHz", "2.0 kHz", "2.8 kHz", "4.0 kHz", "5.6 kHz", "8.0 kHz", "11.3 kHz", "16.0 kHz", "20.0 kHz"]
    assert cfg.audio.eq_bands[10] == 1.0 and cfg.audio.eq_bands[15] == 1.5 and cfg.audio.eq_bands[18] == 1.5
    dlg.cmb_eq_count.setCurrentIndex(idx_10)
    assert applied
    dlg.cmb_eq_count.setCurrentIndex(idx_20)
    assert cfg.audio.eq_bands_count == 20 and cfg.audio.eq_bands[10] >= 1.0

    before_len = len(applied)
    dlg.chk_2pass.setChecked(not dlg.chk_2pass.isChecked())
    assert len(applied) > before_len
    assert cfg.audio.eq_2pass == dlg.chk_2pass.isChecked()
    dlg.close()
    app.processEvents()


def test_subtitle_s_hotkey_yellow_color_ctrl_wheel_drag_and_loudness_centering() -> None:
    import os
    import sys
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication
    from rvl.config.hotkeys import default_hotkey_bindings, default_mouse_bindings, find_hotkey_conflicts
    from rvl.config.settings import SubtitleConfig, migrate_config_dict
    from rvl.ui.video_surface import VideoSurface

    hk = default_hotkey_bindings()
    mb = default_mouse_bindings()
    assert find_hotkey_conflicts(hk) == {}
    assert hk["cycle_subtitle"] == "S"
    assert hk["stop"] == "X"
    assert mb["Ctrl+WHEEL_UP"] == "sub_size_up"
    assert mb["Ctrl+WHEEL_DOWN"] == "sub_size_down"
    assert SubtitleConfig().color == "#FFFFF59D"

    # Legacy v0.2.0/v0.2.1 untouched config migrates once cleanly
    mig = migrate_config_dict({
        "schema_version": 3,
        "hotkeys": {"stop": "S", "cycle_subtitle": "V"},
        "mouse_bindings": {"Ctrl+WHEEL_UP": "seek_fwd_short", "Ctrl+WHEEL_DOWN": "seek_back_short"},
        "subtitles": {"color": "#FFFFFFFF", "font": "Segoe Fluent Icons"},
        "audio": {"active_output_profile": "headphones", "audio_channels": "5.1", "audio_output_mode": "hrtf_51"},
    })
    assert mig["hotkeys"]["cycle_subtitle"] == "S" and mig["hotkeys"]["stop"] == "X"
    assert mig["mouse_bindings"]["Ctrl+WHEEL_UP"] == "sub_size_up"
    assert mig["subtitles"]["color"] == "#FFFFF59D"
    assert mig["subtitles"]["font"] == "Segoe UI"
    assert mig["audio"]["audio_channels"] == "auto-safe"
    assert mig["ui_revision"] == 5

    # Customized white color is preserved once ui_revision >= 1
    custom_keep = migrate_config_dict({"schema_version": 3, "ui_revision": 1, "subtitles": {"color": "#FFFFFFFF"}})
    assert custom_keep["subtitles"]["color"] == "#FFFFFFFF"

    # Headphone / HRTF output never passes silent-center 5.1 WASAPI layout to libmpv
    cfg = AppConfig()
    cfg.audio.audio_channels = "5.1"
    cfg.audio.audio_output_mode = "hrtf_51"
    cfg.audio.active_output_profile = "headphones"
    opts = build_mpv_options(cfg, SHADERS_DIR, input_audio_channels=6, target_samplerate=48000)
    assert opts["audio-channels"] == "stereo"
    assert any("volume=9.50dB" in x and "crossfeed=strength=0.06:" in x for x in opts["af"])

    app = QApplication.instance() or QApplication([])
    vs = VideoSurface()
    vs.resize(640, 360)
    vs.set_subtitle_hit_test(lambda x, y: 150 <= x <= 500 and y >= 260)
    ctrl_events: list[tuple[int, int, int]] = []
    drag_deltas: list[float] = []
    drag_ended: list[bool] = []
    vs.ctrl_wheel_scrolled.connect(lambda d, x, y: ctrl_events.append((d, x, y)))
    vs.sub_drag_delta.connect(drag_deltas.append)
    vs.sub_drag_ended.connect(lambda: drag_ended.append(True))

    ev = QWheelEvent(
        QPointF(100, 100),
        QPointF(100, 100),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    vs.wheelEvent(ev)
    assert ctrl_events == [(120, 100, 100)]

    # Dragging outside caption hitbox must NOT trigger subtitle drag
    vs.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(200, 120), QPointF(200, 120), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vs.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(200, 80), QPointF(200, 80), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vs.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(200, 80), QPointF(200, 80), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert drag_deltas == [] and drag_ended == []

    # Dragging inside caption hitbox emits subtitle drag delta
    vs.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(200, 300), QPointF(200, 300), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vs.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(200, 260), QPointF(200, 260), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vs.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(200, 260), QPointF(200, 260), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert drag_deltas and drag_deltas[0] < 0 and drag_ended == [True]
    vs.close()
    app.processEvents()


def test_r1_subtitle_defaults_light_yellow_and_ass_override() -> None:
    from rvl.config.settings import SubtitleConfig

    sub = SubtitleConfig()
    assert sub.color == "#FFFFF59D"
    assert sub.font == "Segoe UI"

    cfg = AppConfig()
    opts = build_mpv_options(cfg, SHADERS_DIR)
    assert opts["sub-color"] == "#FFFFF59D"
    assert opts["sub-ass-override"] == "yes"
    assert opts["sub-font"] == "Segoe UI"

    # Empty string fallbacks must also resolve to Light Yellow and Segoe UI
    cfg.subtitles.color = ""
    cfg.subtitles.font = ""
    opts_fallback = build_mpv_options(cfg, SHADERS_DIR)
    assert opts_fallback["sub-color"] == "#FFFFF59D"
    assert opts_fallback["sub-font"] == "Segoe UI"


def test_r2_loudness_plus_20_percent_and_centered_balance() -> None:
    import re
    import subprocess
    from rvl.config.settings import apply_audio_profile_to_config, apply_output_profile_to_audio
    from rvl.engine.dll_loader import find_ffmpeg_executable
    from rvl.engine.option_mapper import BASELINE_LOUDNESS_GAIN_DB

    assert BASELINE_LOUDNESS_GAIN_DB >= 1.58

    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    assert Path(ffmpeg).is_file(), f"Bundled ffmpeg.exe not found at {ffmpeg}"
    sofa = ROOT / "assets" / "hrtf" / "mit_kemar_normal_pinna.sofa"
    assert sofa.is_file()

    def _to_baseline_0db(af_list: list[str]) -> list[str]:
        return [node.replace(f"volume={BASELINE_LOUDNESS_GAIN_DB:.2f}dB", "volume=0.00dB") for node in af_list]

    def _astats(src: str, af_list: list[str]) -> list[tuple[float, float]]:
        chain = ",".join(
            (x.split(":", 1)[1] if x.startswith("@") else x)[7:-1]
            for x in af_list
        )
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-f", "lavfi", "-i", src, "-af", f"{chain},astats", "-f", "null", "-"],
            capture_output=True,
            text=True,
            check=True,
        )
        matches = re.findall(
            r"Channel: ([12]).*?Peak level dB:\s*([-\d.inf]+).*?RMS level dB:\s*([-\d.inf]+)",
            proc.stderr,
            re.S,
        )
        assert len(matches) == 2, f"Expected 2 output channels in astats, got: {proc.stderr}"
        return [(float(r), float(pk)) for _c, pk, r in matches]

    pink_st_quiet = "anoisesrc=c=pink:r=48000:d=1.5:a=0.1:seed=42,aformat=channel_layouts=stereo"
    pink_51_quiet = (
        "anoisesrc=c=pink:r=48000:d=1.5:a=0.1:seed=42,"
        "pan=5.1(side)|c0=c0|c1=c0|c2=0.7*c0|c3=0.3*c0|c4=0.5*c0|c5=0.5*c0"
    )
    pink_st_hot = "anoisesrc=c=pink:r=48000:d=1.5:a=0.85:seed=42,aformat=channel_layouts=stereo"

    # 1. Flat stereo
    cfg_flat = AppConfig()
    apply_audio_profile_to_config(cfg_flat.audio, "Flat")
    af_flat = build_audio_filter_list(cfg_flat, input_channels=2, target_samplerate=48000)
    assert any(f"volume={BASELINE_LOUDNESS_GAIN_DB:.2f}dB" in node for node in af_flat)
    res_flat_new = _astats(pink_st_quiet, af_flat)
    res_flat_base = _astats(pink_st_quiet, _to_baseline_0db(af_flat))
    gain_flat = res_flat_new[0][0] - res_flat_base[0][0]
    assert abs(gain_flat - BASELINE_LOUDNESS_GAIN_DB) <= 0.45, f"Flat stereo gain {gain_flat:.2f} dB differs from the baseline gain"
    assert abs(res_flat_new[0][0] - res_flat_new[1][0]) < 0.05

    # 2. RVK stereo
    cfg_rvk = AppConfig()
    apply_audio_profile_to_config(cfg_rvk.audio, "RVK")
    af_rvk = build_audio_filter_list(cfg_rvk, input_channels=2, target_samplerate=48000)
    res_rvk_new = _astats(pink_st_quiet, af_rvk)
    res_rvk_base = _astats(pink_st_quiet, _to_baseline_0db(af_rvk))
    gain_rvk = res_rvk_new[0][0] - res_rvk_base[0][0]
    assert abs(gain_rvk - BASELINE_LOUDNESS_GAIN_DB) <= 0.45, f"RVK stereo gain {gain_rvk:.2f} dB differs from the baseline gain"
    assert abs(res_rvk_new[0][0] - res_rvk_new[1][0]) < 0.05

    # 3. RVK 5.1 HRTF
    af_hrtf = build_audio_filter_list(cfg_rvk, hrtf_sofa_path=sofa, input_channels=6, target_samplerate=48000)
    res_hrtf_new = _astats(pink_51_quiet, af_hrtf)
    res_hrtf_base = _astats(pink_51_quiet, _to_baseline_0db(af_hrtf))
    gain_hrtf = res_hrtf_new[0][0] - res_hrtf_base[0][0]
    assert abs(gain_hrtf - BASELINE_LOUDNESS_GAIN_DB) <= 0.45, f"RVK 5.1 HRTF gain {gain_hrtf:.2f} dB differs from the baseline gain"
    assert abs(res_hrtf_new[0][0] - res_hrtf_new[1][0]) < 0.05

    # 4. RVK 5.1 Speakers normalized stereo
    cfg_spk = AppConfig()
    apply_audio_profile_to_config(cfg_spk.audio, "RVK")
    apply_output_profile_to_audio(cfg_spk.audio, "speakers")
    af_spk = build_audio_filter_list(cfg_spk, input_channels=6, target_samplerate=48000)
    res_spk_new = _astats(pink_51_quiet, af_spk)
    res_spk_base = _astats(pink_51_quiet, _to_baseline_0db(af_spk))
    gain_spk = res_spk_new[0][0] - res_spk_base[0][0]
    assert abs(gain_spk - BASELINE_LOUDNESS_GAIN_DB) <= 0.45, f"RVK 5.1 Speakers gain {gain_spk:.2f} dB differs from the baseline gain"
    assert abs(res_spk_new[0][0] - res_spk_new[1][0]) < 0.05

    # 5. Peak limiter safety on hot input (<= -0.75 dBFS)
    res_hot = _astats(pink_st_hot, af_rvk)
    assert max(res_hot[0][1], res_hot[1][1]) <= -0.75
    assert abs(res_hot[0][0] - res_hot[1][0]) < 0.05

    # 6. Bit-Perfect untouched (af == [] and volume == 100.0)
    apply_quality_profile_to_config(cfg_rvk, "bit_perfect")
    opts_bp = build_mpv_options(cfg_rvk, SHADERS_DIR, input_audio_channels=6, target_samplerate=48000)
    assert opts_bp["af"] == []
    assert opts_bp["volume"] == 100.0


def test_4k_igpu_fast_path_and_caching_options(monkeypatch) -> None:
    from rvl.engine import win32_display

    monkeypatch.setattr(
        win32_display,
        "enumerate_gpu_adapters",
        lambda: [
            win32_display.GpuAdapterInfo(index=0, description="Intel(R) Iris(R) Xe Graphics", vram_mb=128, is_software=False),
            win32_display.GpuAdapterInfo(index=1, description="Microsoft Basic Render Driver", vram_mb=0, is_software=True),
        ],
    )
    assert win32_display.is_integrated_gpu_active() is True

    monkeypatch.setattr(
        win32_display,
        "enumerate_gpu_adapters",
        lambda: [
            win32_display.GpuAdapterInfo(index=0, description="NVIDIA GeForce RTX 4070", vram_mb=12288, is_software=False),
        ],
    )
    assert win32_display.is_integrated_gpu_active() is False

    cfg = AppConfig()
    apply_quality_profile_to_config(cfg, "ultra")
    cfg.video.dither_algo = "error-diffusion"
    cfg.video.hdr_compute_peak = "yes"
    cfg.video.deband = True
    cfg.video.sharpen = 0.35
    cfg.video.hdr_shadow_lift = 0.35

    opts_4k = build_mpv_options(
        cfg,
        SHADERS_DIR,
        windows_hdr_enabled=False,
        is_hdr_content=True,
        source_size=(3840, 2160),
        display_size=(1920, 1080),
        is_integrated_gpu=True,
    )
    assert opts_4k["cache"] == "yes"
    assert opts_4k["demuxer-max-bytes"] == "256MiB"
    assert opts_4k["demuxer-readahead-secs"] == 20
    assert opts_4k["dither"] == "fruit"
    assert opts_4k["hdr-compute-peak"] == "no"
    assert opts_4k["deband"] is False
    assert opts_4k["scale"] == "spline36"
    assert opts_4k["cscale"] == "bilinear"
    assert all(not p.endswith(("ArtCNN_C4F16.glsl", "KrigBilateral.glsl", "SSimDownscaler.glsl", "rvl_sharpen.glsl")) for p in opts_4k["glsl-shaders"])
    assert any(p.endswith("rvl_hdr_boost.glsl") for p in opts_4k["glsl-shaders"])


def test_m1_sdr_to_hdr_options_resets_and_hdmi_passthrough_guard() -> None:
    from rvl.engine.option_mapper import build_audio_visualization_filter

    cfg = AppConfig()
    cfg.video.hdr_mode = "sdr_to_hdr"
    # True PQ inverse tone-mapping activates when Windows HDR swapchain is enabled
    opts_hdr = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=True, is_hdr_content=False)
    assert opts_hdr["inverse-tone-mapping"] is True
    assert opts_hdr["target-colorspace-hint"] is True
    assert opts_hdr["target-colorspace-hint-mode"] == "target"
    assert opts_hdr["target-prim"] == "bt.2020"
    assert opts_hdr["target-trc"] == "pq"
    assert opts_hdr["d3d11-output-csp"] == "pq"
    assert opts_hdr["d3d11-output-format"] == "rgb10_a2"
    assert opts_hdr["hdr-compute-peak"] is False
    assert not any(p.endswith("rvl_hdr_boost.glsl") for p in opts_hdr["glsl-shaders"])

    # On SDR-only displays (Windows HDR OFF), avoid bogus PQ output
    opts_sdr_sim = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False, is_hdr_content=False)
    assert opts_sdr_sim["inverse-tone-mapping"] is False
    assert opts_sdr_sim["target-colorspace-hint"] == "no"
    assert opts_sdr_sim["target-prim"] == "auto"

    # Live runtime toggle back to auto/tonemap explicitly resets all sdr_to_hdr properties
    cfg.video.hdr_mode = "auto"
    opts_reset = build_mpv_options(cfg, SHADERS_DIR, windows_hdr_enabled=False, is_hdr_content=False)
    assert opts_reset["inverse-tone-mapping"] is False
    assert opts_reset["target-colorspace-hint"] == "no"
    assert opts_reset["target-colorspace-hint-mode"] == "source"
    assert opts_reset["target-prim"] == "auto"
    assert opts_reset["target-trc"] == "auto"
    assert opts_reset["d3d11-output-csp"] == "auto"
    assert opts_reset["d3d11-output-format"] == "auto"
    assert opts_reset["hdr-compute-peak"] == "auto"

    # HDMI passthrough guard disables lavfi audio filters & visualization
    cfg.audio.eq_enabled = True
    cfg.audio.visualization = "spectrum"
    cfg.audio.hdmi_passthrough = True
    assert build_audio_filter_list(cfg, input_channels=6, target_samplerate=48000, include_peak_meter=True) == []
    assert build_audio_visualization_filter(cfg, is_audio_only=True) == ""


def test_m1_hdr_display_state_badge_formatting_and_flac_probe() -> None:
    from rvl.engine.track_formatter import (
        extract_audio_bit_depth,
        format_collapsed_status_badge,
        format_compact_audio_track_badge,
        format_expanded_status_details,
        format_resolution_bucket,
        probe_streams_detailed,
        resolve_hdr_display_state,
    )

    cfg = AppConfig()
    cfg.video.hdr_mode = "sdr_to_hdr"
    assert resolve_hdr_display_state(cfg, False, False)[0] == "SDR to HDR"
    assert resolve_hdr_display_state(cfg, True, True) == ("HDR", "HDR (Native Passthrough)")  # already HDR

    # passthrough requires is_hdr_content=True to report "HDR"
    cfg.video.hdr_mode = "passthrough"
    assert resolve_hdr_display_state(cfg, False, True) == ("SDR", "SDR")
    assert resolve_hdr_display_state(cfg, True, True)[0] == "HDR"
    assert resolve_hdr_display_state(cfg, True, False)[0] == "HDR look"  # no HDR signal, so no HDR claim

    cfg.video.hdr_mode = "auto"
    assert resolve_hdr_display_state(cfg, True, True)[0] == "HDR"
    assert resolve_hdr_display_state(cfg, True, False) == ("SDR", "SDR (HDR Tone-Mapped)")
    assert resolve_hdr_display_state(cfg, False, True) == ("SDR", "SDR")

    cfg.video.hdr_mode = "tonemap"
    assert resolve_hdr_display_state(cfg, True, True) == ("SDR", "SDR (HDR Tone-Mapped)")

    assert format_resolution_bucket(3840, 2160) == "4k"
    assert format_resolution_bucket(1920, 1080) == "1080p"
    assert format_resolution_bucket(0, 0, is_audio_only=True, is_idle=False) == "Audio"
    assert format_resolution_bucket(0, 0, is_audio_only=False, is_idle=True) == "No Media"

    # Lossy codecs never show N-bit even when decoded audio-params format is fltp/s32p
    eac3_track = {"id": 1, "codec": "eac3", "demux-channel-count": 6}
    assert extract_audio_bit_depth(eac3_track, {"codec_name": "eac3"}, {"format": "fltp"}) == 0
    assert format_compact_audio_track_badge(eac3_track, {"codec_name": "eac3", "channel_layout": "5.1(side)"}, {"format": "fltp"}) == "EAC3 5.1"

    aac_track = {"id": 2, "codec": "aac", "demux-channel-count": 2, "demux-channels": "stereo"}
    assert extract_audio_bit_depth(aac_track, None, {"format": "s32p"}) == 0
    assert format_compact_audio_track_badge(aac_track, None, {"format": "s32p"}) == "AAC Stereo"

    # Lossless / PCM codecs show N-bit
    flac_track = {"id": 1, "codec": "flac", "demux-channel-count": 2}
    flac_ff = {"codec_name": "flac", "bits_per_raw_sample": "24", "sample_fmt": "s32"}
    assert extract_audio_bit_depth(flac_track, flac_ff, {"format": "s32"}) == 24
    assert format_compact_audio_track_badge(flac_track, flac_ff, {"format": "s32"}) == "24-bit"

    pcm_track = {"id": 1, "codec": "pcm_s16le"}
    assert extract_audio_bit_depth(pcm_track) == 16
    assert format_compact_audio_track_badge(pcm_track) == "16-bit"

    badge = format_collapsed_status_badge("4k", "HDR", "24-bit", 96000, has_audio=True, is_idle=False)
    assert badge == "4k | HDR | 24-bit | 96 kHz"
    assert len(badge.split(" | ")) == 4

    idle_badge = format_collapsed_status_badge("No Media", "SDR", "-", 0, has_audio=False, is_idle=True)
    assert idle_badge == "No Media | SDR | - | -"
    assert len(idle_badge.split(" | ")) == 4

    # ffprobe format.bit_rate fallback for single-audio FLAC
    flac_sample = ROOT / "test_media" / "sample_lossless_24_96.flac"
    if flac_sample.is_file():
        probed = probe_streams_detailed(str(flac_sample))
        assert 0 in probed
        assert int(probed[0]["bit_rate"]) > 0
        assert probed[0]["bits_per_raw_sample"] == "24"

    expanded = format_expanded_status_details({
        "idle": False,
        "is_audio_only": False,
        "resolution_str": "3840x2160 (4k)",
        "hdr_detail": "HDR (Native Passthrough)",
        "video_codec": "hevc",
        "fps": 23.976,
        "track_full_label": "Track 1 [eng] • FLAC Stereo • 969 kbps • 96 kHz",
        "track_bitrate_str": "969 kbps",
        "track_sample_rate_str": "96000 Hz (96 kHz)",
        "track_bit_depth": 24,
        "has_audio_track": True,
        "device_name": "Speakers (USB DAC)",
        "device_mode": "WASAPI Shared (10.0 ms)",
        "device_bitrate_str": "3072 kbps",
        "device_sample_rate_str": "48000 Hz (48 kHz)",
        "device_channels": 2,
        "device_bits_per_sample": 32,
    })
    assert "969 kbps" in expanded["track_metrics_line"]
    assert "3072 kbps" in expanded["device_metrics_line"]


def test_m1_waveformat_extensible_and_mpv_stats_snapshot(tmp_path: Path, monkeypatch) -> None:
    import struct
    from PySide6.QtWidgets import QApplication, QWidget
    from rvl.engine import win32_display
    from rvl.engine.mpv_controller import MpvController
    from rvl.engine.win32_display import AudioEndpointInfo, WindowsHdrInfo, parse_waveformat_bytes

    # 1. WAVEFORMATEXTENSIBLE (0xFFFE) 24-bit valid in 32-bit container @ 96 kHz 2ch
    subformat_pcm = struct.pack("<IHH8s", 1, 0, 0x10, b"\x80\x00\x00\xAA\x00\x38\x9B\x71")
    raw_ext = struct.pack(
        "<HHIIHHHHI",
        0xFFFE,      # wFormatTag
        2,           # nChannels
        96000,       # nSamplesPerSec
        768000,      # nAvgBytesPerSec (96000 * 2 * 4)
        8,           # nBlockAlign
        32,          # wBitsPerSample (container)
        22,          # cbSize
        24,          # wValidBitsPerSample
        0x3,         # dwChannelMask (FL | FR)
    ) + subformat_pcm
    parsed = parse_waveformat_bytes(raw_ext)
    assert parsed["format_tag"] == 0xFFFE
    assert parsed["sample_rate"] == 96000
    assert parsed["channels"] == 2
    assert parsed["bits_per_sample"] == 32
    assert parsed["valid_bits_per_sample"] == 24
    assert parsed["avg_bytes_per_sec"] == 768000
    assert parsed["bitrate_bps"] == 6144000

    # Standard WAVEFORMATEX (PCM 16-bit 44.1 kHz stereo) with zero nAvgBytesPerSec fallback
    raw_pcm = struct.pack("<HHIIHHH", 1, 2, 44100, 0, 4, 16, 0)
    parsed_pcm = parse_waveformat_bytes(raw_pcm)
    assert parsed_pcm["bits_per_sample"] == 16
    assert parsed_pcm["valid_bits_per_sample"] == 16
    assert parsed_pcm["avg_bytes_per_sec"] == 176400
    assert parsed_pcm["bitrate_bps"] == 1411200

    # 2. MpvController.get_stats_snapshot(), toggle_stats(), and get_audio_endpoint_info()
    app = QApplication.instance() or QApplication([])
    cfg = AppConfig()
    cfg.video.hdr_mode = "sdr_to_hdr"
    host = QWidget()
    host.winId()
    ctrl = MpvController(int(host.winId()), cfg)
    try:
        ctrl._cached_hdr_info = WindowsHdrInfo(True, False, True, False, 80.0)
        ctrl._cached_display_resolution = (3840, 2160)
        ep_new = AudioEndpointInfo(
            device_id="{0.0.0.00000000}.{test-dac}",
            friendly_name="Test USB DAC",
            sample_rate=48000,
            channels=2,
            bits_per_sample=32,
            valid_bits_per_sample=24,
            avg_bytes_per_sec=384000,
            format_tag=0xFFFE,
            period_ms=10.0,
        )
        monkeypatch.setattr(
            "rvl.engine.mpv_controller.query_active_audio_endpoint_info",
            lambda _dev="auto": ep_new,
        )
        ctrl.config.audio.device = "wasapi/{test-dac}"
        ep_res = ctrl.get_audio_endpoint_info()
        assert ep_res.friendly_name == "Test USB DAC"
        assert ctrl._audio_endpoint_info.avg_bytes_per_sec == 384000

        fake_props = {
            "idle-active": False,
            "track-list": [
                {"type": "video", "id": 1, "selected": True, "codec": "hevc", "demux-w": 1920, "demux-h": 1080},
                {"type": "audio", "id": 1, "selected": True, "codec": "eac3", "demux-channel-count": 6, "demux-samplerate": 48000, "demux-bitrate": 640000},
            ],
            "video-params": {"w": 1920, "h": 1080, "pixelformat": "nv12", "primaries": "bt.709", "gamma": "bt.1886"},
            "video-out-params": {"w": 1920, "h": 1080},
            "audio-params": {"samplerate": 48000, "channel-count": 6, "channels": "5.1(side)", "format": "fltp"},
            "audio-out-params": {"samplerate": 48000, "channel-count": 2, "channels": "stereo", "format": "float"},
            "hwdec-current": "d3d11va",
            "video-codec": "hevc",
            "audio-codec": "eac3",
            "estimated-vf-fps": 23.976,
            "af-metadata/peak": None,
        }
        orig_get_prop = ctrl.get_prop
        ctrl.get_prop = lambda name, default=None: fake_props.get(name, default)  # type: ignore[method-assign]

        snap = ctrl.get_stats_snapshot()
        assert snap["resolution_str"] == "1920x1080 (1080p)"
        assert snap["hdr_short"] == "SDR to HDR"
        assert snap["track_bitrate_bps"] == 640000
        assert snap["track_sample_rate_hz"] == 48000
        assert snap["track_bit_depth"] == 0  # lossy codec must not show bit depth
        assert snap["device_name"] == "Test USB DAC"
        assert snap["device_sample_rate_hz"] == 48000
        assert snap["device_bitrate_bps"] == 3072000
        assert snap["collapsed_badge_text"] == "1080p | SDR to HDR | EAC3 5.1 | 48 kHz"

        # Exclusive mode uses audio-out-params format mapping (s24 -> 24-bit @ 96kHz)
        ctrl.config.audio.wasapi_exclusive = True
        fake_props["audio-out-params"] = {"samplerate": 96000, "channel-count": 2, "channels": "stereo", "format": "s24"}
        snap_excl = ctrl.get_stats_snapshot()
        assert snap_excl["device_sample_rate_hz"] == 96000
        assert snap_excl["device_bits_per_sample"] == 24
        assert snap_excl["device_bitrate_bps"] == 96000 * 2 * 24

        # toggle_stats never raises even when apply_config throws and af-metadata/peak is missing
        ctrl.apply_config = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("simulated af error"))  # type: ignore[method-assign]
        ctrl._current_item = type("Item", (), {"path": "x.mkv", "title": "x"})()
        assert ctrl.toggle_stats() is True
        assert ctrl.toggle_stats() is False

        # get_stats_snapshot never raises even if get_prop raises
        ctrl.get_prop = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("prop error"))  # type: ignore[method-assign]
        try:
            snap_err = ctrl.get_stats_snapshot()
        except Exception as exc:
            raise AssertionError(f"get_stats_snapshot raised: {exc}") from exc
        assert isinstance(snap_err, dict)
        ctrl.get_prop = orig_get_prop  # type: ignore[method-assign]
    finally:
        ctrl.shutdown()
        host.close()
        app.processEvents()




