from pathlib import Path

from rvl.engine.disc_utils import detect_disc_source, find_matching_subtitles, parse_cue_sheet
from rvl.playlist.item import is_allowed_local_target, normalize_local_target, set_network_folders_allowed
from rvl.ui.dialogs.goto_dialog import parse_time_input


def test_strict_local_target_validation() -> None:
    # Blocked network / streaming schemes
    blocked = [
        "http://example.com/video.mp4",
        "https://youtube.com/watch?v=123",
        "rtsp://192.168.1.10/live",
        "rtmp://stream.local/app",
        "mms://server/stream",
        "udp://239.0.0.1:1234",
        "ytdl://abc",
        "smb://nas/share/movie.mkv",
        r"\\server\share\movie.mkv",
        "//server/share/movie.mkv",
    ]
    for url in blocked:
        assert not is_allowed_local_target(url), f"Should block {url}"

    # Allowed local & disc targets
    assert is_allowed_local_target(r"C:\Videos\movie.mkv")
    assert normalize_local_target("file:///C:/Videos/my%20movie.mkv") == r"C:\Videos\my movie.mkv"
    assert normalize_local_target("dvd://") == "dvd://"
    assert normalize_local_target("bd://0") == "bd://0"


def test_network_folders_open_only_when_allowed() -> None:
    share = r"\\nas\films\movie.mkv"
    try:
        set_network_folders_allowed(True)
        assert normalize_local_target(share) == share
        assert normalize_local_target("//nas/films/movie.mkv") == share
        for bad in ("http://example.com/v.mp4", "smb://nas/share/v.mkv", r"\\.\PhysicalDrive0", r"\\?\UNC\nas\x\y", r"\\nas"):
            assert not is_allowed_local_target(bad), bad
    finally:
        set_network_folders_allowed(False)
    assert not is_allowed_local_target(share)


def test_disc_folder_detection(tmp_path: Path) -> None:
    bd_root = tmp_path / "MyBluRay"
    (bd_root / "BDMV").mkdir(parents=True)
    assert detect_disc_source(str(bd_root)) == ("bluray", str(bd_root))
    assert detect_disc_source(str(bd_root / "BDMV")) == ("bluray", str(bd_root))

    dvd_root = tmp_path / "MyDVD"
    (dvd_root / "VIDEO_TS").mkdir(parents=True)
    assert detect_disc_source(str(dvd_root)) == ("dvd", str(dvd_root))


def test_external_subtitle_discovery_and_cue(tmp_path: Path) -> None:
    vid = tmp_path / "Episode 01.mkv"
    vid.write_bytes(b"0")
    srt_exact = tmp_path / "Episode 01.en.srt"
    srt_exact.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    subs_dir = tmp_path / "Subs"
    subs_dir.mkdir()
    srt_sub = subs_dir / "English.ass"
    srt_sub.write_text("", encoding="utf-8")

    found_exact = find_matching_subtitles(str(vid), mode="exact")
    assert str(srt_exact.resolve()) in found_exact
    found_fuzzy = find_matching_subtitles(str(vid), mode="fuzzy")
    assert str(srt_sub.resolve()) in found_fuzzy
    assert find_matching_subtitles(str(vid), mode="no") == []

    # CUE sheet test
    flac = tmp_path / "album.flac"
    flac.write_bytes(b"0")
    cue = tmp_path / "album.cue"
    cue.write_text(
        'PERFORMER "Artist"\n'
        'TITLE "Album"\n'
        'FILE "album.flac" WAVE\n'
        '  TRACK 01 AUDIO\n'
        '    TITLE "Intro"\n'
        '    INDEX 01 00:00:00\n'
        '  TRACK 02 AUDIO\n'
        '    TITLE "Main"\n'
        '    INDEX 01 01:30:00\n',
        encoding="utf-8",
    )
    items = parse_cue_sheet(str(cue))
    assert len(items) == 2
    assert items[0].start_time == 0.0
    assert items[0].end_time == 90.0
    assert items[1].start_time == 90.0


def test_parse_time_input() -> None:
    assert parse_time_input("90") == 90.0
    assert parse_time_input("02:30") == 150.0
    assert parse_time_input("1:02:03") == 3723.0
    assert parse_time_input("bad") is None
