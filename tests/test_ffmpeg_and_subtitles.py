from pathlib import Path
import zipfile

from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.ffmpeg_tools import (
    ConvertSpec,
    build_convert_command,
    build_extract_audio_command,
    build_psnr_ssim_command,
    build_screen_record_command,
    build_trim_command,
)
from rvl.engine.subtitle_utils import (
    SubtitleSegment,
    parse_microdvd_or_subviewer,
    parse_sami_segments,
    parse_srt_segments,
    parse_ttml_segments,
    prepare_subtitle_for_mpv,
    read_text_auto_encoding,
    segments_to_srt,
    segments_to_vtt,
)
from rvl.storage.database import RvlDatabase
from rvl.storage.sync_bundle import export_local_backup_zip, import_local_backup_zip, relocate_data_folder


def test_ffmpeg_command_builders() -> None:
    trim_copy = build_trim_command("in.mkv", "out.mkv", 10.5, 25.0, stream_copy=True)
    assert "-c" in trim_copy and "copy" in trim_copy
    assert "10.500" in trim_copy and "14.500" in trim_copy

    trim_enc = build_trim_command("in.mkv", "out.mp4", 0.0, 5.0, stream_copy=False)
    assert "libx264" in trim_enc and "aac" in trim_enc

    fake_hw = {"h264": ["libx264", "h264_nvenc"], "hevc": ["libx265", "hevc_qsv"], "av1": ["libsvtav1"]}
    conv_nvenc = build_convert_command(
        ConvertSpec("in.mkv", "out.mp4", preset="mp4_h264", resolution="1080p", crf=21, encoder_mode="auto", audio_codec="aac"),
        available_encoders=fake_hw,
    )
    assert "h264_nvenc" in conv_nvenc
    assert "scale=-2:1080" in conv_nvenc
    assert "-cq" in conv_nvenc

    conv_qsv = build_convert_command(
        ConvertSpec("in.mkv", "out.mkv", preset="mkv_h265", resolution="source", crf=22, encoder_mode="qsv", audio_codec="copy"),
        available_encoders=fake_hw,
    )
    assert "hevc_qsv" in conv_qsv and "-global_quality:v" in conv_qsv

    ext = build_extract_audio_command("in.mkv", "out.flac", audio_stream_index=1, audio_format="flac")
    assert "0:a:1" in ext and "flac" in ext

    ps = build_psnr_ssim_command("ref.png", "test.png")
    assert any("ssim" in p and "psnr" in p for p in ps)

    rec_dda = build_screen_record_command("cap.mp4", mode="desktop", backend="ddagrab", fps=60, audio_device="Mic")
    assert any("ddagrab=framerate=60" in a for a in rec_dda)
    assert "audio=Mic" in rec_dda

    rec_reg = build_screen_record_command("reg.mp4", mode="region", backend="gdigrab", region=(10, 20, 641, 480), fps=30)
    assert "-offset_x" in rec_reg and "640x480" in rec_reg


def test_subtitle_formats_encoding_and_conversion(tmp_path: Path) -> None:
    # MicroDVD
    micro = "{25}{75}Hello|World\n{100}{150}{Y:i}Line two\n"
    segs_m = parse_microdvd_or_subviewer(micro, fps=25.0)
    assert len(segs_m) == 2
    assert segs_m[0].start == 1.0 and segs_m[0].end == 3.0
    assert segs_m[0].text == "Hello\nWorld"
    assert segs_m[1].text == "Line two"

    # SubViewer
    sv = "[INFORMATION]\n00:00:01.00,00:00:03.50\nFirst[br]Line\n\n00:00:05.00,00:00:07.00\nSecond\n"
    segs_sv = parse_microdvd_or_subviewer(sv)
    assert len(segs_sv) == 2 and segs_sv[0].text == "First\nLine"

    # SAMI
    sami = "<SAMI><BODY><SYNC Start=1000><P>Line<br>One</P><SYNC Start=3500><P>&nbsp;</P><SYNC Start=5000><P>Two</P></BODY></SAMI>"
    segs_sami = parse_sami_segments(sami)
    assert len(segs_sami) == 2
    assert segs_sami[0].start == 1.0 and segs_sami[0].end == 3.5

    # TTML
    ttml = (
        '<tt xmlns="http://www.ns/ttml"><body><div>'
        '<p begin="00:00:02.000" end="00:00:04.500">Top<br/>Bottom</p>'
        '<p begin="00:00:06.000" dur="00:00:02.000">Dur cue</p>'
        "</div></body></tt>"
    )
    segs_ttml = parse_ttml_segments(ttml)
    assert len(segs_ttml) == 2
    assert segs_ttml[0].text == "Top\nBottom"
    assert segs_ttml[1].end == 8.0

    # Legacy CP1252 file detection & conversion to UTF-8 SRT
    ttml_file = tmp_path / "sample.ttml"
    ttml_file.write_text(ttml, encoding="utf-8")
    prepared = Path(prepare_subtitle_for_mpv(str(ttml_file), auto_detect_encoding=True))
    assert prepared.suffix == ".srt"
    parsed_back = parse_srt_segments(prepared.read_text(encoding="utf-8"))
    assert len(parsed_back) == 2 and parsed_back[0].text == "Top\nBottom"

    # CP1252 accented text detection
    cp_srt = tmp_path / "latin.srt"
    raw_txt = "1\n00:00:01,000 --> 00:00:02,000\nCafé résumé\n"
    cp_srt.write_bytes(raw_txt.encode("cp1252"))
    decoded, enc = read_text_auto_encoding(cp_srt)
    assert "Café" in decoded and enc != ""

    vtt = segments_to_vtt([SubtitleSegment(1, 1.5, 3.0, "Hi")])
    assert vtt.startswith("WEBVTT") and "00:00:01.500 --> 00:00:03.000" in vtt
    srt = segments_to_srt([SubtitleSegment(1, 1.5, 3.0, "Hi")])
    assert "00:00:01,500 --> 00:00:03,000" in srt


def test_sync_bundle_backup_restore_and_relocate(tmp_path: Path) -> None:
    app_dir = tmp_path / "appdata"
    store = ConfigStore(base_dir=app_dir)
    cfg = AppConfig()
    cfg.audio.volume = 133.0
    store.save(cfg)
    store.save_resume_map({r"C:\clip.mp4": 42.0})
    db = RvlDatabase(app_dir / "rvl.db")
    db.add_watched_folder(r"C:\Movies")
    db.close()

    zip_out = tmp_path / "backup.zip"
    export_local_backup_zip(zip_out, store, cfg)
    assert zip_out.is_file()
    with zipfile.ZipFile(zip_out, "r") as zf:
        assert {"config.json", "resume.json", "rvl.db"}.issubset(set(zf.namelist()))

    restore_dir = tmp_path / "restored"
    restore_store = ConfigStore(base_dir=restore_dir)
    restore_cfg = AppConfig()
    restored = import_local_backup_zip(zip_out, restore_store, restore_cfg)
    assert "config.json" in restored and "rvl.db" in restored
    assert restore_store.load().audio.volume == 133.0
    db2 = RvlDatabase(restore_dir / "rvl.db")
    assert len(db2.list_watched_folders()) == 1
    db2.close()

    moved = tmp_path / "onedrive_sync"
    relocate_data_folder(restore_dir, moved)
    assert (moved / "rvl.db").is_file()
