"""Subtitle format converters (SUB, SMI, TTML), encoding auto-detection, and segment editor."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import html
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET

from charset_normalizer import from_bytes


@dataclass
class SubtitleSegment:
    index: int
    start: float
    end: float
    text: str


def read_text_auto_encoding(path: str | Path) -> tuple[str, str]:
    """Read subtitle file bytes with automatic encoding detection (UTF-8 / BOM / charset-normalizer)."""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    match = from_bytes(raw).best()
    if match is not None:
        return str(match), match.encoding
    return raw.decode("cp1252", errors="replace"), "cp1252"


def format_srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_vtt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _parse_time_str(ts: str) -> float:
    s = ts.strip().replace(",", ".")
    if s.endswith("s") and ":" not in s:
        try:
            return float(s[:-1])
        except ValueError:
            return 0.0
    if s.endswith("ms"):
        try:
            return float(s[:-2]) / 1000.0
        except ValueError:
            return 0.0
    parts = s.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(parts[0])
    except ValueError:
        return 0.0


def segments_to_srt(segments: list[SubtitleSegment]) -> str:
    lines: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        lines.append(str(idx))
        lines.append(f"{format_srt_timestamp(seg.start)} --> {format_srt_timestamp(seg.end)}")
        lines.append(seg.text.strip())
        lines.append("")
    return "\n".join(lines)


def segments_to_vtt(segments: list[SubtitleSegment]) -> str:
    lines = ["WEBVTT", ""]
    for idx, seg in enumerate(segments, start=1):
        lines.append(str(idx))
        lines.append(f"{format_vtt_timestamp(seg.start)} --> {format_vtt_timestamp(seg.end)}")
        lines.append(seg.text.strip())
        lines.append("")
    return "\n".join(lines)


def parse_srt_segments(text: str) -> list[SubtitleSegment]:
    blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
    out: list[SubtitleSegment] = []
    ts_re = re.compile(r"(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3})")
    for block in blocks:
        lines = [ln.rstrip() for ln in block.splitlines() if ln.strip() != ""]
        if not lines:
            continue
        ts_idx = 0
        if "-->" not in lines[0] and len(lines) > 1 and "-->" in lines[1]:
            ts_idx = 1
        m = ts_re.search(lines[ts_idx])
        if not m:
            continue
        start = _parse_time_str(m.group(1))
        end = _parse_time_str(m.group(2))
        body = "\n".join(lines[ts_idx + 1 :]).strip()
        out.append(SubtitleSegment(len(out) + 1, start, end, body))
    return out


def parse_microdvd_or_subviewer(text: str, fps: float = 23.976) -> list[SubtitleSegment]:
    """Parse MicroDVD ({start}{end}line|line2) or SubViewer ([SUBTITLE] blocks)."""
    segments: list[SubtitleSegment] = []
    micro_re = re.compile(r"^\{(\d+)\}\{(\d+)\}(.+)$")
    lines = text.splitlines()
    for line in lines:
        m = micro_re.match(line.strip())
        if m:
            f1, f2, body = int(m.group(1)), int(m.group(2)), m.group(3)
            body_clean = re.sub(r"\{[^}]+\}", "", body).replace("|", "\n").strip()
            segments.append(
                SubtitleSegment(len(segments) + 1, f1 / max(fps, 1.0), f2 / max(fps, 1.0), body_clean)
            )
    if segments:
        return segments

    # SubViewer format: HH:MM:SS.cc,HH:MM:SS.cc followed by text until blank line
    sv_re = re.compile(r"^(\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}),(\d{1,2}:\d{2}:\d{2}[.,]\d{1,3})$")
    i = 0
    while i < len(lines):
        m = sv_re.match(lines[i].strip())
        if m:
            start = _parse_time_str(m.group(1))
            end = _parse_time_str(m.group(2))
            i += 1
            body_lines: list[str] = []
            while i < len(lines) and lines[i].strip() != "":
                body_lines.append(lines[i].strip().replace("[br]", "\n"))
                i += 1
            segments.append(SubtitleSegment(len(segments) + 1, start, end, "\n".join(body_lines)))
        i += 1
    return segments


def parse_sami_segments(text: str) -> list[SubtitleSegment]:
    """Parse SAMI (.smi) <SYNC Start=ms> entries into timed segments."""
    sync_re = re.compile(r"<SYNC\s+Start\s*=\s*['\"]?(\d+)['\"]?\s*>(.*?)(?=<SYNC\s+Start|\Z)", re.IGNORECASE | re.DOTALL)
    raw_entries: list[tuple[float, str]] = []
    for m in sync_re.finditer(text):
        start_sec = int(m.group(1)) / 1000.0
        body = m.group(2)
        body = re.sub(r"<br\s*/?>", "\n", body, flags=re.IGNORECASE)
        body = re.sub(r"<[^>]+>", "", body)
        body = html.unescape(body).replace("\xa0", " ").strip()
        raw_entries.append((start_sec, body))

    segments: list[SubtitleSegment] = []
    for idx, (start, body) in enumerate(raw_entries):
        if not body:
            continue
        end = raw_entries[idx + 1][0] if idx + 1 < len(raw_entries) else start + 3.0
        if end <= start:
            end = start + 2.0
        segments.append(SubtitleSegment(len(segments) + 1, start, end, body))
    return segments


def parse_ttml_segments(text: str) -> list[SubtitleSegment]:
    """Parse TTML / DFXP XML <p begin=... end=...> subtitle cues."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    segments: list[SubtitleSegment] = []
    for elem in root.iter():
        if elem.tag.split("}")[-1].lower() != "p":
            continue
        begin = elem.attrib.get("begin")
        if not begin:
            continue
        start = _parse_time_str(begin)
        end_attr = elem.attrib.get("end")
        dur_attr = elem.attrib.get("dur")
        if end_attr:
            end = _parse_time_str(end_attr)
        elif dur_attr:
            end = start + _parse_time_str(dur_attr)
        else:
            end = start + 3.0
        parts: list[str] = []
        if elem.text:
            parts.append(elem.text)
        for child in elem:
            if child.tag.split("}")[-1].lower() == "br":
                parts.append("\n")
            elif child.text:
                parts.append(child.text)
            if child.tail:
                parts.append(child.tail)
        body = "".join(parts).strip()
        if body:
            segments.append(SubtitleSegment(len(segments) + 1, start, max(end, start + 0.2), body))
    return segments


def prepare_subtitle_for_mpv(sub_path: str, auto_detect_encoding: bool = True, fps: float = 23.976) -> str:
    """Convert .sub/.smi/.ttml or non-UTF8 text subtitles into a clean UTF-8 .srt for libmpv."""
    p = Path(sub_path)
    ext = p.suffix.lower()
    if ext in (".sup", ".idx"):
        return str(p)

    text, enc = read_text_auto_encoding(p) if auto_detect_encoding else (p.read_text(encoding="utf-8", errors="replace"), "utf-8")

    if ext == ".sub":
        segs = parse_microdvd_or_subviewer(text, fps=fps)
        if not segs:
            return str(p)
        content = segments_to_srt(segs)
    elif ext == ".smi":
        segs = parse_sami_segments(text)
        content = segments_to_srt(segs)
    elif ext in (".ttml", ".dfxp", ".xml"):
        segs = parse_ttml_segments(text)
        content = segments_to_srt(segs)
    elif auto_detect_encoding and enc not in ("utf-8", "utf-8-sig"):
        content = text
    else:
        return str(p)

    cache_dir = Path(tempfile.gettempdir()) / "rvl_subs"
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(str(p.resolve()).encode("utf-8")).hexdigest()[:12]
    out_ext = ".srt" if ext in (".sub", ".smi", ".ttml", ".dfxp", ".xml") else ext
    out_path = cache_dir / f"{p.stem}_{digest}{out_ext}"
    out_path.write_text(content, encoding="utf-8")
    return str(out_path)
