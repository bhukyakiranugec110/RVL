"""Tell a movie, a TV series, anime and a short video apart, so each gets the colors that suit it.

Only what the file itself says is used (name, folder, length, shape, tracks); nothing is looked up online.
A video without clear signs, such as a lecture or a game recording, gets no kind and is shown as it is.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

KINDS: tuple[str, ...] = ("movie", "series", "anime", "short")


@dataclass(frozen=True)
class VideoKind:
    kind: str  # one of KINDS, or "" for anything else
    reason: str
    by_hand: bool = False


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_EPISODE = _rx(
    r"(?<![a-z0-9])(s\d{1,2}[ ._-]{0,2}e\d{1,4}|\d{1,2}x\d{2,3}(?!\d)|e(?:p|pisode)?[ ._-]{0,2}\d{1,4}|season[ ._-]?\d{1,2}|s\d{1,2}(?=[ ._-]?(?:complete|720p|1080p|2160p|web)))(?![a-z0-9])"
)
_SEASON_FOLDER = _rx(r"/(?:[^/]*[ ._-])?(?:season|series)[ ._-]?\d{1,2}[^/]*/|/s\d{1,2}/|/(?:tv|web)[ ._-]?(?:shows?|series)/")
_RELEASE = _rx(r"(?<![a-z0-9])(blu[ ._-]?ray|b[dr]rip|remux|web[ ._-]?(?:dl|rip)|hd[ ._-]?rip|dvd[ ._-]?rip|hdtv|x26[45]|h[ ._]?26[45]|hevc|dts|truehd|atmos|uhd|imax)(?![a-z0-9])")
_YEAR = re.compile(r"(?<!\d)(19[3-9]\d|20[0-4]\d)(?![\dp])")
_MOVIE_FOLDER = _rx(r"/(?:[^/]*[ ._-])?(?:movies?|films?|cinema|bollywood|hollywood|tollywood|kollywood)(?:[ ._-][^/]*)?/")
_TRAILER = _rx(r"(?<![a-z])(trailer|teaser)(?![a-z])")

# Groups that only release anime, and how their files are named: [Group] Title - 05 [1080p][A1B2C3D4].mkv
_ANIME_GROUP = _rx(r"(?<![a-z])(subsplease|erai-raws|horriblesubs|judas|ember|asw|commie|underwater|coalgirls|hi10|animetime|anime time|nyaa|animekaizoku|animepahe|9anime|gogoanime|hianime)(?![a-z])")
_FANSUB_NAME = re.compile(r"^\[[^\]]{2,30}\][ _.]?.+?(?:[ _]-[ _]\d{1,4}(?:v\d)?(?!\d)|\[[0-9A-Fa-f]{8}\])")
_ANIME_WORD = _rx(r"(?<![a-z])(anime|donghua|ova|ncop|nced|shippuu?den)(?![a-z])|アニメ")
_ANIME_TITLE = _rx(
    r"(?<![a-z])(naruto|boruto|one[ ._-]?piece|dragon[ ._-]?ball|demon[ ._-]?slayer|kimetsu[ ._-]no[ ._-]yaiba|jujutsu[ ._-]?kaisen|"
    r"attack[ ._-]on[ ._-]titan|shingeki[ ._-]no[ ._-]kyojin|my[ ._-]hero[ ._-]academia|boku[ ._-]no[ ._-]hero|fullmetal[ ._-]?alchemist|"
    r"hunter[ ._-]?x[ ._-]?hunter|tokyo[ ._-]ghoul|chainsaw[ ._-]?man|solo[ ._-]leveling|spy[ ._-]?x[ ._-]?family|black[ ._-]?clover|"
    r"vinland[ ._-]saga|code[ ._-]geass|steins[ ._;-]*gate|sword[ ._-]art[ ._-]online|evangelion|mob[ ._-]psycho|one[ ._-]punch[ ._-]man|"
    r"haikyuu+|blue[ ._-]lock|frieren|dandadan|re[ ._-]?zero|konosuba|overlord|dr[ ._-]*stone|fairy[ ._-]tail|cowboy[ ._-]bebop|"
    r"detective[ ._-]conan|doraemon|shin[ ._-]?chan|pok[eé]mon|digimon|beyblade|studio[ ._-]ghibli|spirited[ ._-]away|"
    r"princess[ ._-]mononoke|howl'?s[ ._-]moving[ ._-]castle|kimi[ ._-]no[ ._-]na[ ._-]wa|suzume|weathering[ ._-]with[ ._-]you)(?![a-z])"
)
_LIVE_ACTION = _rx(r"live[ ._-]?action")

_PHONE_NAME = _rx(
    r"^(?:vid|img|mov|pxl|mvimg|dji|gx|gh|wp|inshot|lv_0|snapchat|screen[ _-]?record(?:ing|er)?)[ _-]?\d{3,}|^\d{8}[_-]\d{4,6}|"
    r"vid-\d{8}-wa\d+|whatsapp[ ._-]video|ssstik|snaptik|snapinsta|(?<![a-z])(?:tiktok|instagram|reels?|#?shorts)(?![a-z])"
)
_SHORT_FOLDER = _rx(r"/(?:dcim|camera|camera roll|whatsapp[^/]*|instagram[^/]*|snapchat|tiktok|reels?|shorts|status(?:es)?|\.statuses)/")
_TALK = _rx(
    r"(?<![a-z])(lectures?|lec|tutorials?|course|lessons?|class(?:es|room)?|webinar|gameplay|walkthrough|let'?s[ ._-]play|podcast|interview|"
    r"review|reaction|unboxing|vlog|livestream|meeting|zoom|recordings?|syllabus|revision|gate[ ._-]?(?:20\d\d|exam|cse?|ece?|ee|me|ce))(?![a-z])"
)


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def detect_video_kind(
    path: str,
    *,
    disc_type: str = "",
    duration_sec: float = 0.0,
    tracks: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    is_hdr: bool = False,
    is_music: bool = False,
    override: str = "",
) -> VideoKind:
    """Say what is playing. *override* is the user's own answer for this file."""
    if override in KINDS:
        return VideoKind(override, "You chose this for this video", by_hand=True)
    if override == "other":
        return VideoKind("", "You chose this for this video", by_hand=True)
    full = "/" + str(path or "").replace("\\", "/").lstrip("/")
    folders, _slash, name = full.rpartition("/")
    folders += "/"
    stem = re.sub(r"\.[a-z0-9]{2,4}$", "", name, flags=re.IGNORECASE)
    title = str((metadata or {}).get("title") or "")
    near = "/".join(folders.rstrip("/").split("/")[-2:])  # the two folders around the file
    words = f"{near}/{stem} {title}"
    genre = " ".join(str(v) for k, v in (metadata or {}).items() if str(k).lower() == "genre").lower()

    tracks = list(tracks or [])
    video = next((t for t in tracks if t.get("type") == "video" and not t.get("albumart")), {})
    w, h = _number(video.get("demux-w")) * (_number(video.get("demux-par")) or 1.0), _number(video.get("demux-h"))
    if int(_number(video.get("demux-rotation"))) % 180:
        w, h = h, w
    fps = _number(video.get("demux-fps"))
    audio = [t for t in tracks if t.get("type") == "audio"]
    japanese = any(str(t.get("lang") or "").lower() in ("ja", "jpn", "jp", "ja-jp") for t in audio)
    styled_subs = any(t.get("type") == "sub" and str(t.get("codec") or "").lower() in ("ass", "ssa") for t in tracks)
    channels = max((_number(t.get("demux-channel-count") or t.get("audio-channels")) for t in audio), default=0.0)
    minutes = duration_sec / 60.0
    episode = bool(_EPISODE.search(stem) or _SEASON_FOLDER.search(folders))
    release = bool(_RELEASE.search(stem))

    if is_music:
        return VideoKind("", "Music video")

    # Anime first: its episodes also carry episode numbers, and its films are also feature length.
    if "anime" in genre or _ANIME_WORD.search(words):
        return VideoKind("anime", "The name or folder says anime")
    if _ANIME_GROUP.search(stem) or _FANSUB_NAME.search(stem):
        return VideoKind("anime", "Named the way anime releases are")
    if _ANIME_TITLE.search(words) and not _LIVE_ACTION.search(words) and not _TALK.search(stem):
        return VideoKind("anime", "A well-known anime title")
    if japanese and styled_subs and not _LIVE_ACTION.search(words):
        return VideoKind("anime", "Japanese sound with styled subtitles")

    if disc_type in ("dvd", "bluray"):
        return VideoKind("movie", "A disc")
    if _TALK.search(words) and not release:
        return VideoKind("", "A lesson, talk or recording")
    if _TRAILER.search(stem):
        return VideoKind("movie", "A trailer")

    if _PHONE_NAME.search(stem) and minutes < 30.0:
        return VideoKind("short", "Filmed on a phone or saved from an app")
    if _SHORT_FOLDER.search(folders) and minutes < 20.0:
        return VideoKind("short", "In a folder for phone or app videos")
    if w > 0 and h > w * 1.1 and minutes < 30.0:
        return VideoKind("short", "An upright video")
    if episode and minutes >= 3.0:
        return VideoKind("series", "The name or folder has an episode number")
    if 0.0 < minutes <= 3.0 and not release:
        return VideoKind("short", "Three minutes or less")

    if minutes >= 15.0 and release and _YEAR.search(stem):
        return VideoKind("movie", "Named like a movie")
    if minutes >= 40.0:
        for sign, why in (
            (release or _YEAR.search(stem), "Feature length and named like a movie"),
            (_MOVIE_FOLDER.search(folders), "Feature length, in a movie folder"),
            (channels >= 5, "Feature length with surround sound"),
            (is_hdr, "Feature length in HDR"),
            (h > 0 and w / h >= 1.82, "Feature length in a cinema shape"),
            (23.0 <= fps <= 24.5, "Feature length at cinema speed"),
        ):
            if sign:
                return VideoKind("movie", why)
    return VideoKind("", "No clear signs")
