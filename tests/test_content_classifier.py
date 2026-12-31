"""Tests for 4-way smart content classification (Music Audio, Music Video, Movie Cinema, Regular Video)."""

from __future__ import annotations

from rvl.engine.content_classifier import ContentCategory, classify_media


def test_audio_only_classified_as_music_audio() -> None:
    cls = classify_media(r"D:\Tracks\Song.flac", duration_sec=215.0, is_audio_only=True)
    assert cls.category == ContentCategory.MUSIC_AUDIO
    assert cls.group == "music"


def test_music_video_song_cues_vs_exclusions() -> None:
    # Folder / Official Music Video / Lyrics cues classify stereo 4m MV as MUSIC_VIDEO
    mv1 = classify_media(
        r"D:\Music\Artist - Hit Track (Official Music Video).mp4",
        duration_sec=245.0,
        tracks=[{"type": "video"}, {"type": "audio", "demux-channel-count": 2}],
    )
    assert mv1.category == ContentCategory.MUSIC_VIDEO
    assert mv1.group == "music"

    # Negative exclusion: 3m42s movie trailer MUST stay REGULAR_VIDEO despite matching MV length
    trailer = classify_media(
        r"D:\Movies\Action Hero (2026) Official Trailer.mkv",
        duration_sec=222.0,
        tracks=[{"type": "video"}, {"type": "audio", "demux-channel-count": 2}],
    )
    assert trailer.category == ContentCategory.REGULAR_VIDEO
    assert trailer.group == "regular"

    # Negative exclusion: 18m tutorial/lecture MUST stay REGULAR_VIDEO
    lecture = classify_media(
        r"D:\Music\DSP Tutorial Lesson 03.mp4",
        duration_sec=1080.0,
        tracks=[{"type": "video"}, {"type": "audio", "demux-channel-count": 2}],
    )
    assert lecture.category == ContentCategory.REGULAR_VIDEO

    # Negative exclusion: 24m anime episode with multiple sub tracks & fan tags MUST stay REGULAR_VIDEO
    anime = classify_media(
        r"D:\Anime\Show - S01E05 [Dual].mkv",
        duration_sec=1440.0,
        tracks=[
            {"type": "video"},
            {"type": "audio", "demux-channel-count": 2},
            {"type": "sub"},
            {"type": "sub"},
            {"type": "sub"},
        ],
    )
    assert anime.category == ContentCategory.REGULAR_VIDEO


def test_movie_cinema_classification_for_multichannel_hdr_and_runtime() -> None:
    # Hybrid 2h movie whose first track is stereo and second track is 5.1 surround
    hybrid = classify_media(
        r"D:\Films\Epic.mkv",
        duration_sec=7500.0,
        tracks=[
            {"type": "video"},
            {"type": "audio", "demux-channel-count": 2},
            {"type": "audio", "demux-channel-count": 6},
        ],
    )
    assert hybrid.category == ContentCategory.MOVIE_CINEMA
    assert hybrid.group == "movie"

    # Optical disc always Movie Cinema
    disc = classify_media("bd://", disc_type="bluray", duration_sec=600.0)
    assert disc.category == ContentCategory.MOVIE_CINEMA

    # 25m HDR presentation triggers Movie Cinema
    hdr_short = classify_media(
        r"D:\Demo\HDR_Showcase.mp4",
        duration_sec=1500.0,
        tracks=[{"type": "video"}, {"type": "audio", "demux-channel-count": 2}],
        is_hdr_content=True,
    )
    assert hdr_short.category == ContentCategory.MOVIE_CINEMA


def test_user_override_wins_over_heuristics() -> None:
    ov = classify_media(
        r"D:\Anime\Show - Ep01.mkv",
        duration_sec=1440.0,
        tracks=[{"type": "video"}, {"type": "audio", "demux-channel-count": 6}],
        user_override="music",
    )
    assert ov.category == ContentCategory.MUSIC_VIDEO
    assert ov.is_manual_override is True

    ov_mov = classify_media(r"D:\Songs\track.flac", is_audio_only=True, user_override="movie")
    assert ov_mov.category == ContentCategory.MOVIE_CINEMA
    assert ov_mov.is_manual_override is True
