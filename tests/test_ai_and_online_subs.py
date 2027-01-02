"""Tests for RVL v0.6.1 AI pack upgrades, audio-to-subtitle FFT auto-sync, cue repair & online subtitle tools."""

from __future__ import annotations

from pathlib import Path
import wave
import zipfile

import numpy as np
import pytest

from rvl import __version__
from rvl.ai.model_manager import MODEL_CATALOG
from rvl.ai.online_subtitles import (
    FREE_SUBTITLE_LIBRARIES,
    build_library_url,
    compute_opensubtitles_hash,
    import_downloaded_subtitle,
    parse_media_query,
)
from rvl.ai.subtitle_sync import (
    ENV_HZ,
    estimate_subtitle_sync,
    extract_speech_envelope_100hz,
    shift_and_scale_segments,
    upgrade_and_tidy_segments,
)
from rvl.ai.transcriber import load_mono_16k_wav_f32, resolve_cpu_threads
from rvl.config.settings import AIConfig, AppConfig
from rvl.engine.subtitle_utils import SubtitleSegment


def test_ai_defaults_and_catalog_v061() -> None:
    assert __version__ == "0.11.1"
    cfg = AppConfig()
    assert cfg.ai.enabled is True
    assert cfg.ai.auto_load_generated_subs is True
    assert cfg.ai.auto_tidy_generated_subs is True
    assert cfg.ai.auto_sync_imported_subs is True
    assert cfg.ai.preferred_online_lang == "eng"
    assert cfg.ai.opensubtitles_api_key == ""
    for mid in ("tiny", "base", "base.en", "small", "small.en", "medium", "large-v3-turbo", "large-v3", "nllb-200-distilled-600M"):
        assert mid in MODEL_CATALOG
        assert len(MODEL_CATALOG[mid].model_bin_sha256) == 64
    assert resolve_cpu_threads(0) >= 1
    assert resolve_cpu_threads(4) == 4


def test_load_mono_16k_wav_f32(tmp_path: Path) -> None:
    wav_path = tmp_path / "tone.wav"
    sr = 16000
    t = np.arange(sr, dtype=np.float32) / sr
    sig = (0.5 * np.sin(2 * np.pi * 440.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(sig.tobytes())

    arr = load_mono_16k_wav_f32(wav_path)
    assert arr.dtype == np.float32
    assert arr.shape == (sr,)
    assert 0.45 < float(np.max(np.abs(arr))) < 0.55


def test_fft_subtitle_autosync_recovers_positive_and_negative_shifts() -> None:
    # Build deterministic 60-second synthetic speech-burst pattern at 100 Hz
    rng = np.random.default_rng(42)
    dur_sec = 60.0
    n = int(dur_sec * ENV_HZ)
    audio_env = np.zeros(n, dtype=np.float32)
    true_cues: list[SubtitleSegment] = []

    cursor = 4.0
    idx = 1
    while cursor < dur_sec - 6.0:
        seg_len = float(rng.uniform(1.1, 3.0))
        i0 = int(round(cursor * ENV_HZ))
        i1 = int(round((cursor + seg_len) * ENV_HZ))
        audio_env[i0:i1] = 1.0
        true_cues.append(SubtitleSegment(idx, cursor, cursor + seg_len, f"Line {idx}"))
        idx += 1
        cursor += seg_len + float(rng.uniform(0.9, 3.2))

    # Intentionally make subtitles 3.2 s TOO EARLY -> expected detected offset ≈ +3.2 s
    early_cues = shift_and_scale_segments(true_cues, offset_sec=-3.2, scale=1.0)
    res_pos = estimate_subtitle_sync(audio_env, early_cues, max_offset_sec=15.0, try_fps_ratios=False)
    assert abs(res_pos.offset_sec - 3.2) <= 0.15
    assert res_pos.confidence_pct >= 70.0

    # Intentionally make subtitles 2.4 s TOO LATE -> expected detected offset ≈ -2.4 s
    late_cues = shift_and_scale_segments(true_cues, offset_sec=2.4, scale=1.0)
    res_neg = estimate_subtitle_sync(audio_env, late_cues, max_offset_sec=15.0, try_fps_ratios=False)
    assert abs(res_neg.offset_sec - (-2.4)) <= 0.15
    assert res_neg.confidence_pct >= 70.0

    # Unrelated cues must stay low confidence (< 25%)
    unrelated = [SubtitleSegment(k + 1, float(k * 4.7 + 0.3), float(k * 4.7 + 2.1), "x") for k in range(10)]
    res_bad = estimate_subtitle_sync(audio_env, unrelated, max_offset_sec=15.0, try_fps_ratios=False)
    assert res_bad.confidence_pct < 25.0


def test_fft_subtitle_autosync_on_real_wav_ffmpeg_pipeline(tmp_path: Path) -> None:
    wav_path = tmp_path / "speech_bursts.wav"
    sr = 16000
    dur_sec = 40.0
    t = np.arange(int(sr * dur_sec), dtype=np.float32) / sr
    # 1 kHz carrier inside speech bandpass (300..3400 Hz)
    carrier = np.sin(2.0 * np.pi * 1000.0 * t).astype(np.float32)
    env = np.zeros_like(t)
    bursts = [(3.0, 5.2), (7.5, 9.1), (12.0, 15.0), (18.2, 20.4), (24.0, 26.8), (30.5, 33.1), (35.0, 37.5)]
    for b0, b1 in bursts:
        env[int(b0 * sr) : int(b1 * sr)] = 0.6
    pcm = (carrier * env * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    extracted = extract_speech_envelope_100hz(str(wav_path))
    assert extracted.size >= 3900

    # Shifted 3.2 s early relative to audio bursts
    cues = [SubtitleSegment(i + 1, b0 - 3.2 if b0 >= 3.2 else 0.0, b1 - 3.2 if b1 >= 3.2 else 0.5, f"Cue {i+1}") for i, (b0, b1) in enumerate(bursts) if b0 >= 3.2]
    res = estimate_subtitle_sync(extracted, cues, max_offset_sec=10.0, try_fps_ratios=True)
    assert abs(res.offset_sec - 3.2) <= 0.15
    assert res.drift_scale == pytest.approx(1.0, abs=1e-4)
    assert res.confidence_pct >= 65.0


def test_upgrade_and_tidy_segments() -> None:
    raw = [
        SubtitleSegment(1, 5.0, 7.0, "This is a really long subtitle line that definitely should wrap neatly into two balanced lines."),
        SubtitleSegment(2, 1.0, 1.25, "[coughing] Hello there!  (laughs)"),
        SubtitleSegment(3, 1.2, 3.0, "Overlapping cue"),
        SubtitleSegment(4, 3.5, 3.7, "[music]"),
    ]
    cleaned, changes = upgrade_and_tidy_segments(raw, max_chars_per_line=42, max_lines=2, min_duration_sec=0.8, strip_hi_tags=True, fix_overlaps=True)
    assert changes > 0
    # Cue 4 stripped completely as empty HI cue
    assert len(cleaned) == 3
    # Sorted chronologically
    assert cleaned[0].start == 1.0
    # Overlap fixed cleanly
    assert cleaned[0].end < cleaned[1].start
    # HI tags removed
    assert "[coughing]" not in cleaned[0].text
    assert "(laughs)" not in cleaned[0].text
    # Long cue wrapped into 2 balanced lines
    lines = cleaned[2].text.split("\n")
    assert len(lines) == 2
    assert all(len(ln) <= 54 for ln in lines)


def test_parse_media_query_and_library_urls() -> None:
    q1 = parse_media_query("Prisoners (2013) 1080p BluRay [Hindi DDP 2.0 + English TrueHD] [4kHdHub.com].mkv")
    assert q1.title == "Prisoners"
    assert q1.year == "2013"
    assert q1.query_str == "Prisoners 2013"

    q2 = parse_media_query("Breaking.Bad.S01E02.1080p.WEB-DL.x265.mkv")
    assert q2.title == "Breaking Bad"
    assert q2.season == 1 and q2.episode == 2
    assert q2.query_str == "Breaking Bad S01E02"

    # Year-titled movie preserved!
    q3 = parse_media_query("1917.2019.2160p.UHD.BluRay.HDR.mkv")
    assert q3.title == "1917"
    assert q3.year == "2019"

    assert len(FREE_SUBTITLE_LIBRARIES) >= 5
    subdl = next(lib for lib in FREE_SUBTITLE_LIBRARIES if lib.lib_id == "subdl")
    url = build_library_url(subdl, q1.query_str, lang_iso2="en", lang_iso3="eng")
    assert url == "https://subdl.com/search/Prisoners+2013"

    os_org = next(lib for lib in FREE_SUBTITLE_LIBRARIES if lib.lib_id == "opensubtitles_org")
    url_org = build_library_url(os_org, "Dune 2021", lang_iso2="te", lang_iso3="tel")
    assert "sublanguageid-tel" in url_org and "Dune+2021" in url_org


def test_import_downloaded_subtitle_zip_and_zipslip_block(tmp_path: Path) -> None:
    media = tmp_path / "MyMovie.2024.mkv"
    media.write_bytes(b"0")

    good_zip = tmp_path / "sub_good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("sample.srt", "1\n00:00:01,000 --> 00:00:02,000\nSample\n")
        zf.writestr("MyMovie.eng.srt", "1\n00:00:01,000 --> 00:00:03,000\nHello World\n")

    imported = import_downloaded_subtitle(good_zip, media_path=media, lang_iso3="eng")
    assert imported.is_file()
    assert imported.parent == tmp_path
    assert "Hello World" in imported.read_text(encoding="utf-8")

    # Malicious zip-slip member must be rejected!
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../outside.srt", "1\n00:00:01,000 --> 00:00:02,000\nBad\n")
    with pytest.raises(ValueError, match="zip-slip"):
        import_downloaded_subtitle(evil_zip, media_path=media, lang_iso3="eng")


def test_compute_opensubtitles_hash(tmp_path: Path) -> None:
    small = tmp_path / "tiny.mkv"
    small.write_bytes(b"abc")
    assert compute_opensubtitles_hash(small) is None

    big = tmp_path / "movie.mkv"
    big.write_bytes((b"\x01\x02\x03\x04\x05\x06\x07\x08") * (20 * 1024))  # 160 KB
    h = compute_opensubtitles_hash(big)
    assert h is not None and len(h) == 16
    assert int(h, 16) > 0


def test_51_dialogue_filter_word_bounds_and_silent_sub_reload(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from rvl.ai.transcriber import _build_dialogue_audio_filter, _seg_word_bounds
    from rvl.engine.mpv_controller import MpvController

    # 5.1/7.1 surround mixes prioritize Center (FC) dialogue and drop booming LFE
    af_51 = _build_dialogue_audio_filter(6, "5.1(side)")
    assert "0.72*FC" in af_51 and "LFE" not in af_51
    af_20 = _build_dialogue_audio_filter(2, "stereo")
    assert af_20 == "highpass=f=110,lowpass=f=7600"

    # Spoken-word bounds eliminate Whisper's 2-4s early pre-speech lead-in
    fake_seg = SimpleNamespace(
        start=0.5,
        end=8.0,
        words=[
            SimpleNamespace(start=4.10, end=4.35, word="Hello"),
            SimpleNamespace(start=4.40, end=4.85, word="there"),
        ],
    )
    st, en = _seg_word_bounds(fake_seg)
    assert st == pytest.approx(4.06, abs=0.01)
    assert en == pytest.approx(4.97, abs=0.01)

    # Silent sub-reload must reuse existing track ID without duplicate sub-add or OSD spam
    sub = tmp_path / "movie.live.ai.srt"
    sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")

    cmds: list[tuple] = []
    osds: list[str] = []
    ctrl = MpvController.__new__(MpvController)
    ctrl.config = AppConfig()
    ctrl.get_prop = lambda name, default=None: (
        [{"id": 7, "type": "sub", "external": True, "external-filename": str(sub)}]
        if name == "track-list"
        else 23.976
    )
    ctrl.set_prop = lambda name, val: None
    ctrl.show_osd = lambda msg: osds.append(msg)
    ctrl.player = SimpleNamespace(command=lambda *args: cmds.append(args))
    ctrl.error_occurred = SimpleNamespace(emit=lambda msg: (_ for _ in ()).throw(AssertionError(msg)))

    ok = ctrl.add_subtitle_file(str(sub), as_secondary=False, silent=True)
    assert ok is True
    assert cmds == [("sub-reload", 7)]
    assert osds == []
