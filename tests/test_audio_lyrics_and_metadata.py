"""Tests for LRC/USLT lyrics parsing, PyAV waveform/palette extraction, AutoEq parsing & DSP THD/IMD."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import wave

import numpy as np
from PIL import Image
import pytest

from rvl.config.settings import AppConfig, AudioConfig, apply_audio_profile_to_config, music_hifi_profile_dict
from rvl.engine.audio_metadata import (
    extract_dominant_palette,
    extract_waveform_and_loudness,
    find_folder_cover_art,
    find_sidecar_lyrics_path,
    parse_lyrics,
)
from rvl.engine.option_mapper import build_audio_filter_list, parse_autoeq_txt


def test_lrc_multi_timestamp_enhanced_karaoke_and_dual_language() -> None:
    raw = """
[ar:Test Artist]
[ti:Test Song]
[offset:500]
[00:10.00][01:00.00]Chorus line
[00:20.00]<00:20.10>Hello <00:20.60>World
[00:25.00]Original Line
[00:25.01]Translated Line
"""
    parsed = parse_lyrics(raw, source="embedded")
    assert parsed.is_synced is True
    assert parsed.source == "embedded"
    # offset:+500 shifts timestamps earlier by 0.5s
    assert len(parsed.lines) == 4
    assert abs(parsed.lines[0].time_sec - 9.5) < 0.01
    assert parsed.lines[0].text == "Chorus line"
    # Enhanced karaoke words preserved
    assert parsed.lines[1].text == "Hello World"
    assert len(parsed.lines[1].words) == 2
    assert parsed.lines[1].words[0][1].strip() == "Hello"
    # Dual-language line merged into sub_text cleanly
    assert parsed.lines[2].text == "Original Line"
    assert parsed.lines[2].sub_text == "Translated Line"
    # Second chorus expansion
    assert abs(parsed.lines[3].time_sec - 59.5) < 0.01


def test_plain_unsynced_lyrics_fallback() -> None:
    plain = "Line one without timing\nLine two without timing"
    parsed = parse_lyrics(plain, source="sidecar")
    assert parsed.is_synced is False
    assert len(parsed.lines) == 2
    assert "Line one without timing" in parsed.plain_text


def test_sidecar_lyrics_folder_art_and_dominant_palette(tmp_path: Path) -> None:
    track = tmp_path / "01_Track.flac"
    track.write_bytes(b"")
    lrc = tmp_path / "01_Track.lrc"
    lrc.write_text("[00:01.00]First lyric", encoding="utf-8")
    cover = tmp_path / "cover.jpg"
    img = Image.new("RGB", (64, 64), (210, 80, 40))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    cover.write_bytes(buf.getvalue())

    assert find_sidecar_lyrics_path(str(track)) == lrc
    assert find_folder_cover_art(str(track)) == cover

    top_hex, bot_hex, acc_hex = extract_dominant_palette(buf.getvalue())
    assert top_hex.startswith("#") and len(top_hex) == 7
    assert bot_hex.startswith("#") and len(bot_hex) == 7
    assert acc_hex.startswith("#") and len(acc_hex) == 7


def test_pyav_waveform_and_loudness_extraction(tmp_path: Path) -> None:
    wav_path = tmp_path / "tone.wav"
    sr = 44100
    t = np.linspace(0, 1.5, int(sr * 1.5), endpoint=False)
    sig = (0.25 * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        stereo = np.column_stack([sig, sig]).tobytes()
        wf.writeframes(stereo)

    peaks, spec, lufs, peak_db = extract_waveform_and_loudness(str(wav_path), bins=48, spec_bands=16)
    assert len(peaks) == 48
    assert all(0.05 <= v <= 1.0 for v in peaks)
    assert len(spec) == 48 and len(spec[0]) == 16
    assert lufs is not None and -40.0 <= lufs <= 0.0
    assert peak_db is not None and peak_db < 0.0


def test_autoeq_txt_parser() -> None:
    sample = (
        "Preamp: -6.4 dB\n"
        "Filter 1: ON PK Fc 32 Hz Gain 4.0 dB Q 1.2\n"
        "Filter 2: ON PK Fc 1000 Hz Gain -2.0 dB Q 1.41\n"
        "Filter 3: ON PK Fc 8000 Hz Gain 3.0 dB Q 1.0\n"
    )
    parsed = parse_autoeq_txt(sample)
    assert parsed is not None
    preamp, bands_20 = parsed
    assert len(bands_20) == 20
    assert preamp <= 0.0
    # 31Hz (idx 0) should be positive, 1kHz (idx 10) negative, 8kHz (idx 16) positive
    assert bands_20[0] > 1.5
    assert bands_20[10] < -0.5
    assert bands_20[16] > 1.5

    graphic = "GraphicEQ: 25 2.0; 100 0.0; 1000 -3.0; 10000 2.5"
    g_parsed = parse_autoeq_txt(graphic)
    assert g_parsed is not None
    assert len(g_parsed[1]) == 20
    assert g_parsed[1][10] < -1.0


def test_music_hifi_profile_and_rvk_zero_clipping_via_ffmpeg(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed on PATH")

    # Apply the default Music Hi-Fi profile with widener active and verify hot -2 dBFS signal has zero clipping & clean balance
    cfg = AudioConfig()
    cfg.active_output_profile = "headphones"
    cfg.widener_enabled = True
    cfg.widener_mode = "ms"
    assert apply_audio_profile_to_config(cfg, "Clean Bass / Controlled V-Shape", is_audio_only=True) is True

    cfg_full = AppConfig()
    cfg_full.audio = cfg
    af_chain = build_audio_filter_list(
        cfg_full,
        target_samplerate=48000,
        input_channels=2,
        is_audio_only=True,
    )
    # Build pure ffmpeg filter graph string from mpv lavfi=[...] nodes cleanly
    raw_nodes = [
        (x.split(":", 1)[1] if x.startswith("@") else x)[7:-1]
        for x in af_chain
        if "lavfi=[" in x
    ]
    filter_expr = ",".join(raw_nodes)

    out_wav = tmp_path / "dsp_out.wav"
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:sample_rate=48000:duration=1.5,aformat=sample_fmts=flt:channel_layouts=stereo,volume=-2dB",
        "-af",
        filter_expr,
        "-c:a",
        "pcm_f32le",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"FFmpeg failed: {proc.stderr}"

    import av

    samples = []
    with av.open(str(out_wav)) as c:
        for fr in c.decode(audio=0):
            samples.append(fr.to_ndarray())
    arr = np.concatenate(samples, axis=1)  # shape (channels, N) or interleaved packed
    if arr.shape[0] != 2 and arr.ndim == 2:
        # Packed f32le comes back as (1, N*2) in some PyAV builds -> reshape cleanly
        arr = arr.reshape(-1, 2).T

    # Skip first 0.2s transient settling
    steady = arr[:, 9600:]
    peak_abs = float(np.max(np.abs(steady)))
    assert peak_abs <= 0.99, f"Digital clipping detected! peak={peak_abs}"

    left_rms = float(np.sqrt(np.mean(steady[0] ** 2)))
    right_rms = float(np.sqrt(np.mean(steady[1] ** 2)))
    diff_db = abs(20.0 * np.log10(max(1e-9, left_rms) / max(1e-9, right_rms)))
    assert diff_db < 0.05, f"Stereo L/R imbalance in Music Hi-Fi DSP: {diff_db:.3f} dB"

    # Measure harmonic distortion + noise (THD+N) on steady 1 kHz tone via FFT
    sig = steady[0] * np.hanning(len(steady[0]))
    spec = np.abs(np.fft.rfft(sig))
    freqs = np.fft.rfftfreq(len(sig), d=1.0 / 48000.0)
    fund_idx = int(np.argmin(np.abs(freqs - 1000.0)))
    lo = max(0, fund_idx - 10)
    hi = min(len(spec), fund_idx + 11)
    fund_pow = float(np.sum(spec[lo:hi] ** 2))
    noise_mask = (freqs >= 30.0) & (np.abs(freqs - 1000.0) > 40.0)
    harm_pow = float(np.sum(spec[noise_mask] ** 2))
    thd_pct = 100.0 * np.sqrt(harm_pow / max(1e-12, fund_pow))
    assert thd_pct < 0.5, f"Expected ultra-clean THD+N < 0.5%, got {thd_pct:.3f}%"

    # Confirm preset builder keeps negative preamp compensating +4dB peaks
    prof = music_hifi_profile_dict()
    assert prof["preamp_db"] < 0.0


def test_smpte_imd_distortion_below_half_percent_in_music_and_cinema(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed on PATH")

    import av

    for preset_name, is_audio in (("Clean Bass / Controlled V-Shape", True), ("RVK", False)):
        cfg_full = AppConfig()
        apply_audio_profile_to_config(cfg_full.audio, preset_name, is_audio_only=is_audio)
        af_chain = build_audio_filter_list(
            cfg_full,
            target_samplerate=48000,
            input_channels=2,
            is_audio_only=is_audio,
        )
        raw_nodes = [
            (x.split(":", 1)[1] if x.startswith("@") else x)[7:-1]
            for x in af_chain
            if "lavfi=[" in x
        ]
        filter_expr = ",".join(raw_nodes)
        out_wav = tmp_path / f"imd_{preset_name.split()[0]}.wav"
        # SMPTE dual-tone: 60 Hz (4 parts) + 7 kHz (1 part) at -4 dBFS
        src_graph = (
            "[0:a][1:a]amix=inputs=2:weights='0.50 0.125':normalize=0,"
            "aformat=sample_fmts=flt:channel_layouts=stereo," + filter_expr
        )
        cmd = [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "sine=frequency=60:sample_rate=48000:duration=1.5",
            "-f", "lavfi", "-i", "sine=frequency=7000:sample_rate=48000:duration=1.5",
            "-filter_complex", src_graph,
            "-c:a", "pcm_f32le",
            str(out_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"FFmpeg failed on {preset_name}: {proc.stderr}"

        samples = []
        with av.open(str(out_wav)) as c:
            for fr in c.decode(audio=0):
                samples.append(fr.to_ndarray())
        arr = np.concatenate(samples, axis=1)
        if arr.shape[0] != 2 and arr.ndim == 2:
            arr = arr.reshape(-1, 2).T
        steady = arr[:, 12000:]
        assert float(np.max(np.abs(steady))) <= 0.99

        win = np.hanning(len(steady[0]))
        spec = np.abs(np.fft.rfft(steady[0] * win))
        freqs = np.fft.rfftfreq(len(steady[0]), d=1.0 / 48000.0)
        hi_mask = (freqs >= 6985.0) & (freqs <= 7015.0)
        carrier_pow = float(np.sum(spec[hi_mask] ** 2))
        sb_mask = (
            ((freqs >= 6870.0) & (freqs <= 6955.0))
            | ((freqs >= 7045.0) & (freqs <= 7130.0))
        )
        sb_pow = float(np.sum(spec[sb_mask] ** 2))
        imd_pct = 100.0 * np.sqrt(sb_pow / max(1e-12, carrier_pow))
        assert imd_pct < 0.5, f"{preset_name} SMPTE IMD too high: {imd_pct:.3f}%"


def test_source_bit_depth_measurement_not_fooled_by_float32_dsp(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed on PATH")

    from rvl.engine.audio_metadata import extract_audio_details
    from rvl.engine.track_formatter import extract_audio_bit_depth, probe_streams_detailed

    f16 = tmp_path / "tone_16.flac"
    f24 = tmp_path / "tone_24.flac"
    f32w = tmp_path / "tone_32.wav"
    faac = tmp_path / "tone_aac.m4a"
    cmds = [
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=f=440:r=44100:d=0.4", "-c:a", "flac", "-sample_fmt", "s16", str(f16)],
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=0.4", "-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", str(f24)],
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=0.4", "-c:a", "pcm_f32le", str(f32w)],
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=0.4", "-c:a", "aac", "-b:a", "192k", str(faac)],
    ]
    for cmd in cmds:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, proc.stderr

    # 1. PyAV direct source bit-depth measurement
    assert extract_audio_details(str(f16), include_cover=False).bits_per_sample == 16
    assert extract_audio_details(str(f24), include_cover=False).bits_per_sample == 24
    assert extract_audio_details(str(f32w), include_cover=False).bits_per_sample == 32
    assert extract_audio_details(str(faac), include_cover=False).bits_per_sample == 0

    # 2. FFprobe stream + simulated floatp runtime audio_params
    st16 = next(iter(probe_streams_detailed(str(f16)).values()))
    st24 = next(iter(probe_streams_detailed(str(f24)).values()))
    st32w = next(iter(probe_streams_detailed(str(f32w)).values()))
    staac = next(iter(probe_streams_detailed(str(faac)).values()))

    assert extract_audio_bit_depth({"codec": "flac"}, st16, {"format": "floatp"}) == 16
    assert extract_audio_bit_depth({"codec": "flac"}, st24, {"format": "floatp"}) == 24
    assert extract_audio_bit_depth({"codec": "pcm_f32le"}, st32w, {"format": "floatp"}) == 32
    assert extract_audio_bit_depth({"codec": "aac"}, staac, {"format": "floatp"}) == 0
    # Unprobed FLAC with floatp runtime params must return 0 (unknown), NEVER 32!
    assert extract_audio_bit_depth({"codec": "flac"}, None, {"format": "floatp"}) == 0
