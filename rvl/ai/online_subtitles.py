"""Free subtitle library recommendations, filename parser, safe zip importer & optional OpenSubtitles API."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import struct
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl import __version__
from rvl.engine.subtitle_utils import read_text_auto_encoding

_MAX_SUB_BYTES = 15 * 1024 * 1024  # 15 MB zip-bomb safety cap
_SUPPORTED_SUB_EXTS = (".srt", ".vtt", ".ass", ".ssa", ".sub", ".smi", ".ttml", ".dfxp")

_NOISE_STOP_RE = re.compile(
    r"\b(?:"
    r"2160p|1080p|1080i|720p|480p|576p|4k|8k|uhd|fhd|hd|"
    r"hdr10\+?|hdr|hlg|dovi|dv|dolby\s*vision|sdr|"
    r"bluray|blu-ray|bdrip|brrip|bdremux|remux|webrip|web-dl|webdl|hdtv|dvdrip|dvdscr|hdcam|camrip|tc|ts|"
    r"x264|x265|h\.?264|h\.?265|hevc|avc|av1|xvid|divx|vp9|10bit|8bit|12bit|"
    r"aac|ac3|eac3|e-ac-3|ddp?5\.?1|ddp?2\.?0|ddp?7\.?1|dd5\.?1|ddp|dts-?hd(?:\.?ma)?|dts-?x|dts|truehd|atmos|flac|lpcm|pcm|opus|mp3|vorbis|"
    r"dual\s*audio|multi\s*audio|dual|multi|hybrid|proper|repack|internal|imax|extended|unrated|theatrical|directors?\s*cut|special\s*edition|"
    r"esub|esubs|msub|msubs|hcsub|subbed|dubbed|"
    r"yify|yts|rarbg|eztv|tgx|psa|ntb|framestor|tigole|qxr|amzn|nf|dsnp|hmax|atvp|hulu|pcok|4khdhub"
    r")\b",
    re.IGNORECASE,
)
_BRACKET_RE = re.compile(r"\[[^\]]*\]|\{[^}]*\}")
_URL_PREFIX_RE = re.compile(r"^(?:www\.)?[a-z0-9-]+\.(?:com|net|org|in|to|me|cc|co|io|xyz|pw|tv)\s*[-_.]*\s*", re.IGNORECASE)
_EPISODE_RE = re.compile(r"\bS(\d{1,2})\s*E(\d{1,3})\b|\b(\d{1,2})x(\d{2,3})\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?<!\d)(19[2-9]\d|20[0-3]\d)(?!\d)")


@dataclass(frozen=True)
class MediaQuery:
    raw_name: str
    title: str
    year: str
    season: int | None
    episode: int | None

    @property
    def query_str(self) -> str:
        parts = [self.title]
        if self.season is not None and self.episode is not None:
            parts.append(f"S{self.season:02d}E{self.episode:02d}")
        elif self.year:
            parts.append(self.year)
        return " ".join(p for p in parts if p).strip() or self.raw_name


@dataclass(frozen=True)
class SubtitleLibrary:
    lib_id: str
    name: str
    badge: str
    description: str
    url_template: str  # placeholders: {q}, {lang2}, {lang3}


SUBTITLE_LANGUAGES: tuple[tuple[str, str, str], ...] = (
    ("en", "eng", "English"),
    ("hi", "hin", "Hindi"),
    ("te", "tel", "Telugu"),
    ("ta", "tam", "Tamil"),
    ("ml", "mal", "Malayalam"),
    ("kn", "kan", "Kannada"),
    ("es", "spa", "Spanish"),
    ("fr", "fra", "French"),
    ("de", "deu", "German"),
    ("it", "ita", "Italian"),
    ("pt", "por", "Portuguese"),
    ("ja", "jpn", "Japanese"),
    ("ko", "kor", "Korean"),
    ("zh", "zho", "Chinese"),
    ("ar", "ara", "Arabic"),
    ("ru", "rus", "Russian"),
    ("all", "all", "All Languages"),
)

FREE_SUBTITLE_LIBRARIES: tuple[SubtitleLibrary, ...] = (
    SubtitleLibrary(
        lib_id="subdl",
        name="SubDL",
        badge="Recommended",
        description="Fast, clean .srt zips with no login required.",
        url_template="https://subdl.com/search/{q}",
    ),
    SubtitleLibrary(
        lib_id="subsource",
        name="Subsource",
        badge="4K / Remux",
        description="Strong match notes for Blu-ray & 4K remux releases.",
        url_template="https://subsource.net/search?q={q}",
    ),
    SubtitleLibrary(
        lib_id="opensubtitles_org",
        name="OpenSubtitles.org",
        badge="Largest Catalog",
        description="Huge free catalog with language-filtered search.",
        url_template="https://www.opensubtitles.org/en/search2/sublanguageid-{lang3}/moviename-{q}",
    ),
    SubtitleLibrary(
        lib_id="opensubtitles_com",
        name="OpenSubtitles.com",
        badge="API + Web",
        description="Modern site with optional free REST API key support.",
        url_template="https://www.opensubtitles.com/en/en/search-all/q-{q}/hearing_impaired-include/machine_translated-include/trusted_sources-include",
    ),
    SubtitleLibrary(
        lib_id="yify",
        name="YIFY Subtitles",
        badge="Movies",
        description="Simple one-click downloads for popular movies.",
        url_template="https://yifysubtitles.ch/search?q={q}",
    ),
    SubtitleLibrary(
        lib_id="podnapisi",
        name="Podnapisi",
        badge="Multi-Lang",
        description="Great European & international subtitle archives.",
        url_template="https://www.podnapisi.net/subtitles/search/?keywords={q}&language={lang2}",
    ),
    SubtitleLibrary(
        lib_id="tvsubtitles",
        name="TVsubtitles",
        badge="TV Shows",
        description="Dedicated archive for TV series season packs.",
        url_template="https://www.tvsubtitles.net/search.php?q={q}",
    ),
)


def parse_media_query(path: str | Path) -> MediaQuery:
    """Parse noisy movie/show filenames into a clean searchable query."""
    raw = Path(path).stem if path else ""
    s = _URL_PREFIX_RE.sub("", raw.strip())
    s = _BRACKET_RE.sub(" ", s)
    s = s.replace(".", " ").replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip()

    season: int | None = None
    episode: int | None = None
    ep_match = _EPISODE_RE.search(s)
    if ep_match:
        if ep_match.group(1) and ep_match.group(2):
            season, episode = int(ep_match.group(1)), int(ep_match.group(2))
        elif ep_match.group(3) and ep_match.group(4):
            season, episode = int(ep_match.group(3)), int(ep_match.group(4))
        s = s[: ep_match.start()].strip()

    # Trim release-noise tail (e.g., 1080p BluRay HEVC TrueHD...)
    noise_m = _NOISE_STOP_RE.search(s)
    if noise_m and noise_m.start() > 0:
        s = s[: noise_m.start()].strip()

    # Extract year without swallowing titles that begin with a year (e.g. "2001 A Space Odyssey", "1917")
    year = ""
    year_matches = list(_YEAR_RE.finditer(s))
    if year_matches:
        last_y = year_matches[-1]
        prefix = s[: last_y.start()].strip(" (-")
        if prefix:
            year = last_y.group(1)
            s = prefix

    # Strip trailing empty parens or separator chars
    s = re.sub(r"\(\s*\)", "", s)
    s = s.strip(" -_.,:()[]")
    s = re.sub(r"\s+", " ", s).strip()
    return MediaQuery(raw_name=raw, title=s or raw, year=year, season=season, episode=episode)


def build_library_url(
    lib: SubtitleLibrary,
    query: str,
    lang_iso2: str = "en",
    lang_iso3: str = "eng",
) -> str:
    """Build a safely URL-encoded search URL for the chosen free subtitle library."""
    q = urllib.parse.quote_plus((query or "").strip())
    l2 = "" if lang_iso2 == "all" else urllib.parse.quote_plus(lang_iso2)
    l3 = "all" if lang_iso3 == "all" else urllib.parse.quote_plus(lang_iso3)
    return lib.url_template.format(q=q, lang2=l2, lang3=l3)


def compute_opensubtitles_hash(path: str | Path) -> str | None:
    """Compute the standard 64-bit OpenSubtitles movie hash (16-char lowercase hex)."""
    p = Path(path)
    if not p.is_file():
        return None
    longlong_fmt = "<q"
    bytesize = struct.calcsize(longlong_fmt)
    block = 65536
    filesize = p.stat().st_size
    if filesize < block * 2:
        return None

    h = filesize
    with p.open("rb") as f:
        for _ in range(block // bytesize):
            buf = f.read(bytesize)
            (l_val,) = struct.unpack(longlong_fmt, buf)
            h = (h + l_val) & 0xFFFFFFFFFFFFFFFF
        f.seek(max(0, filesize - block), 0)
        for _ in range(block // bytesize):
            buf = f.read(bytesize)
            (l_val,) = struct.unpack(longlong_fmt, buf)
            h = (h + l_val) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def _is_safe_zip_member(member_name: str) -> bool:
    """Reject absolute paths, drive prefixes, and parent-directory traversal (zip-slip guard)."""
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or ":" in norm:
        return False
    parts = norm.split("/")
    if any(part == ".." for part in parts):
        return False
    return True


def _pick_best_zip_member(infos: list[zipfile.ZipInfo], lang_hint: str = "") -> zipfile.ZipInfo | None:
    candidates = [
        info
        for info in infos
        if not info.is_dir()
        and _is_safe_zip_member(info.filename)
        and Path(info.filename).suffix.lower() in _SUPPORTED_SUB_EXTS
        and info.file_size <= _MAX_SUB_BYTES
    ]
    if not candidates:
        return None

    lh = (lang_hint or "").lower()

    def _score(info: zipfile.ZipInfo) -> tuple[int, int, int, int]:
        name_l = Path(info.filename).name.lower()
        ext = Path(info.filename).suffix.lower()
        not_sample = 0 if ("sample" in name_l or "readme" in name_l) else 1
        lang_match = 1 if (lh and lh != "all" and lh in name_l) else 0
        prefer_srt = 2 if ext == ".srt" else (1 if ext in (".ass", ".vtt") else 0)
        return (not_sample, lang_match, prefer_srt, info.file_size)

    return max(candidates, key=_score)


def _unique_dest_path(target_dir: Path, stem: str, lang_tag: str, ext: str) -> Path:
    base = target_dir / f"{stem}.{lang_tag}{ext}"
    if not base.exists():
        return base
    for n in range(2, 100):
        cand = target_dir / f"{stem}.{lang_tag}.{n}{ext}"
        if not cand.exists():
            return cand
    return target_dir / f"{stem}.{lang_tag}.dl{ext}"


def import_downloaded_subtitle(
    src_path: str | Path,
    media_path: str | Path = "",
    lang_iso3: str = "eng",
    dest_dir: Path | None = None,
) -> Path:
    """Safely import a downloaded .zip/.srt/.vtt/.ass subtitle next to the movie as UTF-8 where applicable."""
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {src}")

    media = Path(media_path) if media_path else None
    if dest_dir is not None:
        out_dir = Path(dest_dir)
    elif media is not None and media.parent.is_dir():
        out_dir = media.parent
    else:
        out_dir = src.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = media.stem if media is not None and media.stem else src.stem
    lang_tag = (lang_iso3 or "eng").strip().lower()
    if lang_tag == "all":
        lang_tag = "sub"

    if src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src, "r") as zf:
            infos = zf.infolist()
            # Reject archive if ANY member attempts zip-slip traversal
            for info in infos:
                if not _is_safe_zip_member(info.filename):
                    raise ValueError(f"Unsafe archive path rejected (zip-slip protection): {info.filename}")
            chosen = _pick_best_zip_member(infos, lang_hint=lang_tag)
            if chosen is None:
                raise ValueError("No supported subtitle file (.srt/.vtt/.ass/.sub/.smi/.ttml) found in zip.")
            raw = zf.read(chosen)
            if len(raw) > _MAX_SUB_BYTES:
                raise ValueError("Extracted subtitle exceeds 15 MB safety limit.")
            ext = Path(chosen.filename).suffix.lower()
            out_path = _unique_dest_path(out_dir, stem, lang_tag, ext)
            out_path.write_bytes(raw)
    else:
        ext = src.suffix.lower()
        if ext not in _SUPPORTED_SUB_EXTS:
            raise ValueError(f"Unsupported subtitle extension: {ext}")
        if src.stat().st_size > _MAX_SUB_BYTES:
            raise ValueError("Subtitle file exceeds 15 MB safety limit.")
        out_path = _unique_dest_path(out_dir, stem, lang_tag, ext)
        out_path.write_bytes(src.read_bytes())

    # Normalize plain text subtitles (.srt/.vtt) to clean UTF-8 so libass renders accented/Indic glyphs accurately
    if out_path.suffix.lower() in (".srt", ".vtt"):
        text, enc = read_text_auto_encoding(out_path)
        if enc != "utf-8":
            out_path.write_text(text, encoding="utf-8")
    return out_path


# ---------------- Optional OpenSubtitles.com REST v1 API (Strictly Opt-In) ----------------


class OpenSubtitlesApiError(RuntimeError):
    """Raised when an explicit user-initiated OpenSubtitles REST API request fails."""


@dataclass(frozen=True)
class OnlineSubtitleResult:
    file_id: int
    file_name: str
    release: str
    language: str
    download_count: int
    fps: float
    hearing_impaired: bool
    from_trusted: bool
    feature_title: str


def search_opensubtitles_api(
    api_key: str,
    query: str,
    lang_iso2: str = "en",
    movie_hash: str | None = None,
    season: int | None = None,
    episode: int | None = None,
) -> list[OnlineSubtitleResult]:
    """Search OpenSubtitles.com REST v1 API using the user's own free API key."""
    key = (api_key or "").strip()
    if not key:
        raise OpenSubtitlesApiError("Enter your free OpenSubtitles.com API key in Preferences -> AI Pack first.")

    params: dict[str, str] = {}
    if query.strip():
        params["query"] = query.strip()
    if lang_iso2 and lang_iso2 != "all":
        params["languages"] = lang_iso2.strip().lower()
    if movie_hash:
        params["moviehash"] = movie_hash
    if season is not None:
        params["season_number"] = str(int(season))
    if episode is not None:
        params["episode_number"] = str(int(episode))
    if not params:
        raise OpenSubtitlesApiError("Enter a movie or show title to search.")

    url = "https://api.opensubtitles.com/api/v1/subtitles?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "Api-Key": key,
            "Accept": "application/json",
            "User-Agent": f"RVL v{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise OpenSubtitlesApiError(f"OpenSubtitles API HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise OpenSubtitlesApiError(f"OpenSubtitles API request failed: {exc}") from exc

    results: list[OnlineSubtitleResult] = []
    for item in payload.get("data") or []:
        attrs = item.get("attributes") or {}
        files = attrs.get("files") or []
        if not files:
            continue
        f0 = files[0]
        fid = int(f0.get("file_id") or 0)
        if fid <= 0:
            continue
        feat = attrs.get("feature_details") or {}
        results.append(
            OnlineSubtitleResult(
                file_id=fid,
                file_name=str(f0.get("file_name") or attrs.get("release") or f"sub_{fid}.srt"),
                release=str(attrs.get("release") or ""),
                language=str(attrs.get("language") or ""),
                download_count=int(attrs.get("download_count") or 0),
                fps=float(attrs.get("fps") or 0.0),
                hearing_impaired=bool(attrs.get("hearing_impaired")),
                from_trusted=bool(attrs.get("from_trusted")),
                feature_title=str(feat.get("title") or feat.get("movie_name") or ""),
            )
        )
    return results


def download_opensubtitles_file(
    api_key: str,
    file_id: int,
    media_path: str | Path = "",
    lang_iso3: str = "eng",
    dest_dir: Path | None = None,
) -> Path:
    """Download a single subtitle file via OpenSubtitles.com REST v1 API (user-initiated only)."""
    key = (api_key or "").strip()
    if not key:
        raise OpenSubtitlesApiError("Enter your free OpenSubtitles.com API key in Preferences -> AI Pack first.")

    body = json.dumps({"file_id": int(file_id)}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.opensubtitles.com/api/v1/download",
        data=body,
        method="POST",
        headers={
            "Api-Key": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"RVL v{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            meta = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise OpenSubtitlesApiError(f"Download token request HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise OpenSubtitlesApiError(f"Download token request failed: {exc}") from exc

    link = str(meta.get("link") or "").strip()
    if not link.startswith("https://"):
        raise OpenSubtitlesApiError("API did not return a valid HTTPS download link.")

    dl_req = urllib.request.Request(link, headers={"User-Agent": f"RVL v{__version__}"})
    with urllib.request.urlopen(dl_req, timeout=20) as resp:
        raw = resp.read(_MAX_SUB_BYTES + 1)
    if len(raw) > _MAX_SUB_BYTES:
        raise OpenSubtitlesApiError("Downloaded subtitle exceeds 15 MB safety limit.")

    remote_name = str(meta.get("file_name") or f"sub_{file_id}.srt")
    ext = Path(remote_name).suffix.lower()
    if ext not in _SUPPORTED_SUB_EXTS:
        ext = ".srt"

    media = Path(media_path) if media_path else None
    out_dir = Path(dest_dir) if dest_dir is not None else (media.parent if media and media.parent.is_dir() else Path.cwd())
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = media.stem if media and media.stem else Path(remote_name).stem
    out_path = _unique_dest_path(out_dir, stem, lang_iso3 if lang_iso3 != "all" else "sub", ext)
    out_path.write_bytes(raw)

    if ext in (".srt", ".vtt"):
        text, enc = read_text_auto_encoding(out_path)
        if enc != "utf-8":
            out_path.write_text(text, encoding="utf-8")
    return out_path


class _ApiSignals(QObject):
    finished = Signal(bool, object)


class OpenSubtitlesSearchWorker(QRunnable):
    def __init__(
        self,
        api_key: str,
        query: str,
        lang_iso2: str = "en",
        movie_hash: str | None = None,
        season: int | None = None,
        episode: int | None = None,
    ) -> None:
        super().__init__()
        self.api_key = api_key
        self.query = query
        self.lang_iso2 = lang_iso2
        self.movie_hash = movie_hash
        self.season = season
        self.episode = episode
        self.signals = _ApiSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            res = search_opensubtitles_api(
                self.api_key,
                self.query,
                lang_iso2=self.lang_iso2,
                movie_hash=self.movie_hash,
                season=self.season,
                episode=self.episode,
            )
            if not self.cancel_event.is_set():
                self.signals.finished.emit(True, res)
        except Exception as exc:
            if not self.cancel_event.is_set():
                self.signals.finished.emit(False, str(exc))


class OpenSubtitlesDownloadWorker(QRunnable):
    def __init__(
        self,
        api_key: str,
        file_id: int,
        media_path: str = "",
        lang_iso3: str = "eng",
    ) -> None:
        super().__init__()
        self.api_key = api_key
        self.file_id = file_id
        self.media_path = media_path
        self.lang_iso3 = lang_iso3
        self.signals = _ApiSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            out = download_opensubtitles_file(
                self.api_key,
                self.file_id,
                media_path=self.media_path,
                lang_iso3=self.lang_iso3,
            )
            if not self.cancel_event.is_set():
                self.signals.finished.emit(True, str(out))
        except Exception as exc:
            if not self.cancel_event.is_set():
                self.signals.finished.emit(False, str(exc))
