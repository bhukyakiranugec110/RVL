"""Smart content classification engine routing Music Audio, Music Videos, Movies, and Regular Videos."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re
from typing import Any

from rvl.playlist.item import is_audio_only_extension


class ContentCategory(str, Enum):
    MUSIC_AUDIO = "music_audio"
    MUSIC_VIDEO = "music_video"
    MOVIE_CINEMA = "movie_cinema"
    REGULAR_VIDEO = "regular_video"

    @property
    def group(self) -> str:
        """Return coarse DSP category group: 'music' | 'movie' | 'regular'."""
        if self in (ContentCategory.MUSIC_AUDIO, ContentCategory.MUSIC_VIDEO):
            return "music"
        if self == ContentCategory.MOVIE_CINEMA:
            return "movie"
        return "regular"

    @property
    def badge_label(self) -> str:
        return {
            ContentCategory.MUSIC_AUDIO: "Music",
            ContentCategory.MUSIC_VIDEO: "Music Video",
            ContentCategory.MOVIE_CINEMA: "Movie Cinema",
            ContentCategory.REGULAR_VIDEO: "Regular Video",
        }[self]


@dataclass(frozen=True)
class ContentClassification:
    category: ContentCategory
    reason: str
    is_manual_override: bool = False

    @property
    def group(self) -> str:
        return self.category.group


_NEGATIVE_MV_RE = re.compile(
    r"\b(trailer|teaser|glimpse|promo|first[\s._-]*look|lecture|tutorial|course|lesson|"
    r"part[\s._-]*\d+|s\d+[\s._-]*e\d+|ep(?:isode)?[\s._-]*\d+|scene|clip|gameplay|"
    r"walkthrough|review|reaction|interview|podcast|unboxing)\b|"
    r"\[(sub|dual|dub)\]",
    re.IGNORECASE,
)

_POSITIVE_MV_TEXT_RE = re.compile(
    r"\b(feat\.?|ft\.?|official[\s._-]*(?:music[\s._-]*)?video|music[\s._-]*video|"
    r"video[\s._-]*song|lyrical|lyric[\s._-]*video|full[\s._-]*song|audio[\s._-]*song|"
    r"ost|bgm|theme[\s._-]*song|jukebox|mashup|remix|acoustic[\s._-]*version|mv)\b",
    re.IGNORECASE,
)

_MUSIC_FOLDER_RE = re.compile(
    r"[\\/](music|songs|music[\s._-]*videos?|spotiflac|albums?|audio|soundtracks?|mvs?)[\\/]",
    re.IGNORECASE,
)

_MUSIC_GENRES: frozenset[str] = frozenset({
    "pop", "rock", "hip-hop", "hip hop", "rap", "r&b", "soul", "electronic", "edm",
    "dance", "house", "techno", "trance", "metal", "jazz", "blues", "classical",
    "country", "folk", "indie", "alternative", "telugu", "hindi", "tamil",
    "malayalam", "kannada", "punjabi", "indian", "bollywood", "tollywood",
    "soundtrack", "score", "k-pop", "kpop", "lo-fi", "lofi", "ambient", "reggae",
})


def _max_audio_channels(tracks: list[dict[str, Any]] | None) -> int:
    max_ch = 0
    for tr in tracks or ():
        if tr.get("type") != "audio":
            continue
        for key in ("demux-channel-count", "audio-channels", "channel-count"):
            raw = tr.get(key)
            if isinstance(raw, (int, float)) and int(raw) > max_ch:
                max_ch = int(raw)
        ch_str = str(tr.get("demux-channels", "") or "").lower()
        if "7.1" in ch_str:
            max_ch = max(max_ch, 8)
        elif "5.1" in ch_str:
            max_ch = max(max_ch, 6)
        elif "quad" in ch_str:
            max_ch = max(max_ch, 4)
        elif "stereo" in ch_str:
            max_ch = max(max_ch, 2)
    return max_ch


def classify_media(
    media_path: str = "",
    *,
    disc_type: str = "",
    duration_sec: float = 0.0,
    tracks: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    is_audio_only: bool = False,
    is_hdr_content: bool = False,
    integrated_lufs: float | None = None,
    loudness_range: float | None = None,
    has_lyrics: bool = False,
    user_override: str = "",
) -> ContentClassification:
    """Classify local media into Music Audio, Music Video, Movie Cinema, or Regular Video."""
    meta_l = {str(k).strip().lower(): str(v).strip() for k, v in (metadata or {}).items() if v is not None}
    tracks_list = list(tracks or [])
    non_art_video = [t for t in tracks_list if t.get("type") == "video" and not t.get("albumart")]
    sub_count = sum(1 for t in tracks_list if t.get("type") == "sub")
    max_ch = _max_audio_channels(tracks_list)
    pure_audio = (
        not disc_type
        and not media_path.lower().startswith("av://")
        and (
            bool(is_audio_only)
            or (bool(media_path) and is_audio_only_extension(media_path))
            or (bool(tracks_list) and len(non_art_video) == 0)
        )
    )

    ov = str(user_override or "").strip().lower()
    if ov == "music":
        cat = ContentCategory.MUSIC_AUDIO if pure_audio else ContentCategory.MUSIC_VIDEO
        return ContentClassification(cat, "User override: Music", is_manual_override=True)
    if ov == "movie":
        return ContentClassification(ContentCategory.MOVIE_CINEMA, "User override: Movie Cinema", is_manual_override=True)
    if ov == "regular":
        return ContentClassification(ContentCategory.REGULAR_VIDEO, "User override: Regular Video", is_manual_override=True)

    # 1. Audio-only tracks -> dedicated Music App UI + Music EQ
    if pure_audio:
        return ContentClassification(ContentCategory.MUSIC_AUDIO, "Audio-only music stream")

    # 2. Disc / Multi-channel Surround / Feature Runtime / Long HDR -> Movie Cinema
    if disc_type in ("dvd", "bluray"):
        return ContentClassification(ContentCategory.MOVIE_CINEMA, "Optical disc feature")
    if max_ch >= 5:
        return ContentClassification(ContentCategory.MOVIE_CINEMA, f"{max_ch}-channel surround track")
    if duration_sec >= 2400.0:
        return ContentClassification(ContentCategory.MOVIE_CINEMA, "Feature-length runtime (>= 40 min)")
    if is_hdr_content and duration_sec >= 900.0:
        return ContentClassification(ContentCategory.MOVIE_CINEMA, "HDR Cinema feature/episode (>= 15 min)")

    # 3. Music Video detection (carefully guarded against trailers, lectures & anime episodes)
    norm_path = str(media_path or "").replace("\\", "/")
    fname = Path(media_path).name if media_path else meta_l.get("title", "")
    search_blob = f"{norm_path} {meta_l.get('title', '')}"
    has_negative_cue = bool(_NEGATIVE_MV_RE.search(fname) or _NEGATIVE_MV_RE.search(meta_l.get("title", "")))

    if (not has_negative_cue) and sub_count < 3 and max_ch <= 2 and duration_sec > 0.0:
        in_music_folder = bool(_MUSIC_FOLDER_RE.search(norm_path))
        has_mv_text = bool(_POSITIVE_MV_TEXT_RE.search(search_blob))
        genre_txt = meta_l.get("genre", "").lower()
        has_music_genre = any(g in genre_txt for g in _MUSIC_GENRES)
        has_isrc = bool(meta_l.get("isrc"))
        is_hot_music_mix = (
            integrated_lufs is not None
            and integrated_lufs >= -13.5
            and (loudness_range is None or loudness_range <= 7.5)
        )

        if 75.0 <= duration_sec <= 720.0:
            if in_music_folder or has_mv_text or has_lyrics or has_isrc or has_music_genre or is_hot_music_mix:
                return ContentClassification(ContentCategory.MUSIC_VIDEO, "Stereo video song cues matched")
        elif 720.0 < duration_sec <= 1800.0:
            if re.search(r"\b(jukebox|mashup|concert|full[\s._-]*album|live[\s._-]*set)\b", search_blob, re.I) or (
                in_music_folder and sub_count == 0
            ):
                return ContentClassification(ContentCategory.MUSIC_VIDEO, "Extended music video / jukebox")

    # 4. Regular Video (tutorials, trailers, short clips, anime episodes, screen captures)
    return ContentClassification(ContentCategory.REGULAR_VIDEO, "Standard video / clip / episode")
