"""RVL tells movies, series, anime and short videos apart by what the file itself says."""
import pytest

from rvl.engine.video_kind import detect_video_kind


def _tracks(w=1920, h=1080, fps=23.976, ch=2, lang="eng", subs="", rot=0):
    out = [
        {"type": "video", "demux-w": w, "demux-h": h, "demux-fps": fps, "demux-rotation": rot},
        {"type": "audio", "lang": lang, "demux-channel-count": ch},
    ]
    return out + ([{"type": "sub", "codec": subs}] if subs else [])


CASES = [
    # path, minutes, tracks, expected
    (r"D:\Movies\Dune Part Two (2024) 2160p BluRay x265.mkv", 166, _tracks(3840, 1600, ch=8), "movie"),
    (r"D:\Downloads\RRR.2022.1080p.WEB-DL.DDP5.1.H.264.mkv", 182, _tracks(1920, 804, ch=6), "movie"),
    (r"D:\Videos\Interstellar.mkv", 169, _tracks(1920, 800), "movie"),
    (r"D:\Videos\Pushpa 2 - Official Trailer.mp4", 2.8, _tracks(fps=24), "movie"),
    (r"D:\TV\Breaking Bad\Season 1\Breaking.Bad.S01E03.1080p.BluRay.x264.mkv", 48, _tracks(ch=6), "series"),
    (r"D:\TV\Friends\friends.2x07.mkv", 22, _tracks(), "series"),
    (r"D:\Web Series\Panchayat\Season 2\03 - Kranti.mkv", 35, _tracks(fps=25), "series"),
    (r"D:\Mirzapur S02 Complete 1080p\Mirzapur S02E01.mkv", 50, _tracks(), "series"),
    (r"D:\x\[SubsPlease] Sousou no Frieren - 05 (1080p) [A1B2C3D4].mkv", 24, _tracks(lang="jpn", subs="ass"), "anime"),
    (r"D:\x\[GroupX] Some Show - 12 [1080p].mkv", 24, _tracks(), "anime"),
    (r"D:\Anime\Movie Night\Your Name.mkv", 107, _tracks(), "anime"),
    (r"D:\x\Naruto Shippuden S05E12 Hindi Dubbed.mkv", 23, _tracks(lang="hin"), "anime"),
    (r"D:\x\Episode 7.mkv", 24, _tracks(lang="jpn", subs="ass"), "anime"),
    (r"C:\Users\me\Videos\VID-20260812-WA0007.mp4", 0.6, _tracks(1280, 720, 30), "short"),
    (r"C:\Users\me\Pictures\Camera Roll\holiday.mp4", 4, _tracks(1920, 1080, 30), "short"),
    (r"D:\x\funny cat.mp4", 1.2, _tracks(1080, 1920, 30), "short"),
    (r"D:\x\dance.mp4", 8, _tracks(1920, 1080, 30, rot=90), "short"),
    (r"D:\x\funny dog.mp4", 2, _tracks(1920, 1080, 30), "short"),
    (r"D:\GATE 2027\Operating Systems\Lecture 12 - Deadlocks.mp4", 95, _tracks(1920, 1080, 24), ""),
    (r"D:\Courses\Python Course\Episode 5.mp4", 25, _tracks(1920, 1080, 30), ""),
    (r"D:\x\Elden Ring gameplay.mp4", 120, _tracks(1920, 1080, 60), ""),
    (r"D:\x\DBMS normalization full.mp4", 180, _tracks(1920, 1080, 30), ""),
    (r"D:\x\cooking pasta.mp4", 11, _tracks(1920, 1080, 30), ""),
    (r"D:\x\One Piece Live Action 2023 1080p WEB-DL.mkv", 60, _tracks(ch=6), "movie"),
]


@pytest.mark.parametrize(("path", "minutes", "tracks", "kind"), CASES)
def test_kind_is_recognised(path, minutes, tracks, kind) -> None:
    got = detect_video_kind(path, duration_sec=minutes * 60, tracks=tracks)
    assert got.kind == kind, got


def test_the_users_answer_always_wins() -> None:
    for answer, kind in (("anime", "anime"), ("short", "short"), ("other", "")):
        got = detect_video_kind(r"D:\Movies\Dune (2024) BluRay.mkv", duration_sec=9000, tracks=_tracks(), override=answer)
        assert got.kind == kind and got.by_hand


def test_music_videos_and_discs() -> None:
    assert detect_video_kind(r"D:\x\song.mp4", duration_sec=200, tracks=_tracks(), is_music=True).kind == ""
    assert detect_video_kind("", disc_type="bluray").kind == "movie"
