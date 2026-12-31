from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.audio_metadata import extract_palette_blobs, parse_lyrics
from rvl.engine.mpv_controller import MpvController
from rvl.storage.database import RvlDatabase
from rvl.ui.audio_view import AudioOnlyView
from rvl.ui.dialogs.preferences_dialog import PreferencesDialog
from rvl.ui.icons import line_icon
from rvl.ui.music_mini_card import MusicMiniCard
from rvl.ui.tokens import (
    APPEARANCE_PRESET_LABELS,
    LiquidThemePalette,
    resolve_liquid_palette,
    short_codec_name,
    split_song_title_and_subtitle,
)


def _synthetic_cover_bytes() -> bytes:
    im = Image.new("RGB", (256, 256))
    px = im.load()
    for y in range(256):
        for x in range(256):
            r = int(255 * (1.0 - x / 512.0))
            g = int(45 + 115 * (y / 256.0))
            b = int(120 + 135 * (x / 256.0))
            px[x, y] = (min(255, r), min(255, g), min(255, b))
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _rel_luminance(hx: str) -> float:
    c = QColor(hx)
    def _lin(u: float) -> float:
        return u / 12.92 if u <= 0.03928 else ((u + 0.055) / 1.055) ** 2.4
    return 0.2126 * _lin(c.redF()) + 0.7152 * _lin(c.greenF()) + 0.0722 * _lin(c.blueF())


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _rel_luminance(fg)
    l2 = _rel_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def test_duet_lyrics_strip_v1_v2_and_preserve_voices() -> None:
    lrc = """[ti:Flower In A Hurricane]
[00:10.00] v1: And in a moment, we'll be gone like a second chance
[00:15.50] v2: I'll leave it till the very last
[00:20.00] <00:20.00>v1: <00:20.40>Only <00:20.80>love <00:21.30>never hesitates
[00:25.00] <v Justice> Yeah, right here
[00:29.00] <v SZA> I'll wait by the neon tide
[00:32.00] v2: <v SZA> Second line by SZA
"""
    parsed = parse_lyrics(lrc, source="embedded")
    assert parsed.is_synced is True
    assert len(parsed.lines) == 6

    for ln in parsed.lines:
        assert "v1:" not in ln.text.lower()
        assert "v2:" not in ln.text.lower()
        assert "[v2]" not in ln.text.lower()
        assert "<v " not in ln.text.lower()

    assert parsed.lines[0].voice == "v1"
    assert parsed.lines[1].voice == "v2"
    assert parsed.lines[2].voice == "v1"
    assert len(parsed.lines[2].words) >= 3
    assert parsed.lines[3].voice == "v1"
    assert parsed.lines[3].singer_label == "Justice"
    assert parsed.lines[4].voice == "v2"
    assert parsed.lines[4].singer_label == "SZA"
    assert parsed.lines[5].voice == "v2"
    assert parsed.lines[5].singer_label == "SZA"

    # Unsynced fallback strips v1/v2 too
    plain = parse_lyrics("v1: Hello dark sky\nv2: Echo back to me", source="embedded")
    assert plain.is_synced is False
    assert plain.lines[0].text == "Hello dark sky"
    assert plain.lines[0].voice == "v1"
    assert plain.lines[1].text == "Echo back to me"
    assert plain.lines[1].voice == "v2"


def test_title_subtitle_split_and_palette_blobs() -> None:
    t, a, alb = split_song_title_and_subtitle(
        'Flower In A Hurricane (feat. SZA) [From "GTAVI"]',
        "Justice, Tame Impala",
        "",
        "2026-05-01",
    )
    assert t == "Flower In A Hurricane"
    assert "SZA" in a
    assert "Justice" in a
    assert alb == "GTAVI · 2026"

    blobs = extract_palette_blobs(_synthetic_cover_bytes())
    assert len(blobs) == 4
    assert all(b.startswith("#") and len(b) == 7 for b in blobs)


def test_liquid_glass_presets_contrast_and_accessibility() -> None:
    custom_blobs = ["#AA1155", "#5511AA", "#FF8822", "#1166DD"]
    p_auto = resolve_liquid_palette("auto", album_blobs=custom_blobs, album_accent="#FF3D9A")
    assert tuple(p_auto.blobs) == tuple(custom_blobs)
    assert p_auto.accent.upper() == "#FFFFFF"
    assert not p_auto.is_light

    t_dedup, a_dedup, _ = split_song_title_and_subtitle(
        "Flower In A Hurricane (feat. Tame Impala, SZA)",
        "Justice, Tame Impala, SZA",
    )
    assert t_dedup == "Flower In A Hurricane"
    assert a_dedup.count("SZA") == 1
    assert a_dedup.count("Tame Impala") == 1
    assert short_codec_name("flac (Free Lossless Audio Codec)") == "FLAC"

    for pid, _lbl in APPEARANCE_PRESET_LABELS:
        pal = resolve_liquid_palette(pid, reduce_transparency=True, reduce_motion=True)
        assert isinstance(pal, LiquidThemePalette)
        assert pal.reduce_transparency is True
        assert pal.reduce_motion is True
        if pid == "frost":
            assert pal.is_light is True
            assert pal.text_primary == "#111827"
            assert pal.accent == "#0A84FF"
            assert _contrast_ratio(pal.text_primary, pal.solid_panel_bg) >= 12.0
        else:
            assert pal.is_light is False
            assert _contrast_ratio(pal.text_primary, pal.canvas_base) >= 15.0


def test_vector_line_icons_render_non_empty() -> None:
    _ = QApplication.instance() or QApplication([])
    names = (
        "now_playing", "songs", "albums", "artists", "heart", "heart_filled",
        "lyrics", "sliders", "video", "search", "headphones", "speaker",
        "moon", "mini_player", "shuffle", "prev", "next", "play", "pause",
        "repeat", "repeat_one", "volume", "mute", "expand", "collapse",
        "close", "pin", "pin_filled", "folder", "up", "down", "stop", "pip", "menu",
    )
    for n in names:
        ic = line_icon(n, 20, "#FFFFFF")
        pm = ic.pixmap(20, 20)
        assert not pm.isNull(), f"Icon {n} returned null pixmap"


def test_audio_view_duet_focus_and_preferences_persistence(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    view = AudioOnlyView()
    mini = MusicMiniCard()
    try:
        view.resize(1360, 860)
        view.show()
        cover_raw = _synthetic_cover_bytes()
        lrc = parse_lyrics(
            "[00:05.00] v1: And in a moment, we'll be gone like a second chance\n"
            "[00:10.00] v2: I'll leave it till the very last\n"
            "[00:15.00] v1: Only love never hesitates\n",
            source="embedded",
        )
        view.update_metadata(
            media_path=str(tmp_path / "song.flac"),
            media_title="Flower In A Hurricane (feat. SZA)",
            metadata={"title": "Flower In A Hurricane (feat. SZA)", "artist": "Justice, Tame Impala, SZA", "album": "GTAVI: Original Score", "date": "2026"},
            audio_params={"samplerate": 44100, "channels": "stereo", "format": "floatp"},
            audio_codec="flac (Free Lossless Audio Codec)",
            bit_perfect=False,
        )
        view.apply_rich_art_and_lyrics(
            media_path=str(tmp_path / "song.flac"),
            cover_bytes=cover_raw,
            lyrics=lrc,
            title="Flower In A Hurricane (feat. SZA)",
            artist="Justice, Tame Impala, SZA",
            album="GTAVI: Original Score · 2026",
        )
        view.set_playback_state(paused=False, position=11.0, duration=224.0)
        app.processEvents()

        assert view.title_lbl.text() == "Flower In A Hurricane"
        assert view.artist_lbl.text().count("SZA") == 1
        assert view.chip_tier.text() == "Lossless"
        # Decoder floatp must NOT lie and display '32-bit' before source bit depth is measured!
        assert "32-bit" not in view.chip_spec.text()
        assert view.chip_spec.text() == "FLAC · 44.1 kHz"

        # Applying true measured 24-bit source spec shows 24-bit even when runtime audio_params is floatp
        view.apply_measured_source_specs(media_path=str(tmp_path / "song.flac"), bits_per_sample=24, sample_rate=44100, codec="flac")
        assert view.chip_spec.text() == "FLAC · 24-bit · 44.1 kHz"
        view.update_metadata(
            media_path=str(tmp_path / "song.flac"),
            media_title="Flower In A Hurricane",
            metadata={"title": "Flower In A Hurricane", "artist": "Justice"},
            audio_params={"samplerate": 44100, "channels": "stereo", "format": "floatp"},
            audio_codec="flac (Free Lossless Audio Codec)",
            bit_perfect=False,
        )
        assert view.chip_spec.text() == "FLAC · 24-bit · 44.1 kHz"

        view.update_metadata(
            media_path=str(tmp_path / "song.flac"),
            media_title="Flower In A Hurricane (feat. SZA)",
            metadata={"title": "Flower In A Hurricane (feat. SZA)", "artist": "Justice, Tame Impala, SZA", "album": "GTAVI: Original Score", "date": "2026"},
            audio_params={"samplerate": 44100, "channels": "stereo", "format": "floatp"},
            audio_codec="flac (Free Lossless Audio Codec)",
            bit_perfect=False,
            track_bit_depth=16,
        )
        assert view.chip_spec.text() == "FLAC · 16-bit · 44.1 kHz"
        assert view.chip_tier.isVisible() is False
        assert view.chip_channels.isVisible() is False
        assert view.album_lbl.isVisible() is False
        assert view.brand_lbl.isVisible() is False
        assert "v2:" not in view.active_lyric_text().lower()
        assert view.active_lyric_text() == "I'll leave it till the very last"

        # Lossy MP3 must show bitrate instead of fake 32-bit
        view.update_metadata(
            media_path=str(tmp_path / "song.mp3"),
            media_title="Lossy Test",
            metadata={"title": "Lossy Test", "artist": "Artist"},
            audio_params={"samplerate": 48000, "channels": "stereo", "format": "floatp"},
            audio_codec="mp3",
            bit_perfect=False,
            track_bitrate_bps=320000,
        )
        assert "32-bit" not in view.chip_spec.text()
        assert view.chip_spec.text() == "MP3 · 320 kbps · 48.0 kHz"
        view.update_metadata(
            media_path=str(tmp_path / "song.flac"),
            media_title="Flower In A Hurricane (feat. SZA)",
            metadata={"title": "Flower In A Hurricane (feat. SZA)", "artist": "Justice, Tame Impala, SZA", "album": "GTAVI: Original Score", "date": "2026"},
            audio_params={"samplerate": 44100, "channels": "stereo", "format": "floatp"},
            audio_codec="flac (Free Lossless Audio Codec)",
            bit_perfect=False,
            track_bit_depth=16,
        )
        view.apply_rich_art_and_lyrics(
            media_path=str(tmp_path / "song.flac"),
            cover_bytes=cover_raw,
            lyrics=lrc,
            title="Flower In A Hurricane (feat. SZA)",
            artist="Justice, Tame Impala, SZA",
            album="GTAVI: Original Score · 2026",
        )
        view.set_playback_state(paused=False, position=11.0, duration=224.0)
        app.processEvents()

        # Verify collapsed sidebar icon + menu toggle do not collide & cover never overlaps title on laptop 1366x768
        view.set_sidebar_collapsed(True)
        for sz in ((1366, 700), (1440, 860)):
            view.resize(*sz)
            app.processEvents()
            assert not view.logo_tile.geometry().intersects(view.btn_sidebar_toggle.geometry())
            assert view.hero_cover.geometry().bottom() <= view.title_lbl.geometry().top() + view.title_lbl.parentWidget().pos().y() + 2
            assert view.spectrum_bar.height() >= 30

        # Toggle Lyrics Focus
        assert not view.is_lyrics_focus_active()
        view._set_focus_mode(True)
        app.processEvents()
        assert view.is_lyrics_focus_active()
        assert view.lyrics_focus_view.title_lbl.text() == "Flower In A Hurricane"

        # Render canvas to ensure zero paint exceptions across dark + Frost light modes
        img = QImage(view.size(), QImage.Format.Format_ARGB32)
        view.render(img)
        assert not img.isNull()

        view._set_focus_mode(False)
        pal_frost = view.apply_appearance(preset_id="frost", reduce_transparency=True, reduce_motion=True)
        assert pal_frost.is_light is True
        assert not view.backdrop._drift_timer.isActive()
        mini.apply_palette(pal_frost)
        app.processEvents()

        # PreferencesDialog persistence for appearance fields
        store = ConfigStore(base_dir=tmp_path / "cfg")
        cfg = store.load()
        db = RvlDatabase(tmp_path / "cfg" / "rvl.db")
        try:
            mpv = MpvController(int(view.winId()), cfg)
            try:
                pref = PreferencesDialog(cfg, store, db, mpv)
                idx = pref.cmb_appearance.findData("lagoon")
                assert idx >= 0
                pref.cmb_appearance.setCurrentIndex(idx)
                pref.chk_reduce_transparency.setChecked(True)
                pref.chk_reduce_motion.setChecked(True)
                pref._save_and_accept()
                assert cfg.interface.appearance_preset == "lagoon"
                assert cfg.interface.reduce_transparency is True
                assert cfg.interface.reduce_motion is True

                store.save(cfg)
                reloaded = store.load()
                assert isinstance(reloaded, AppConfig)
                assert reloaded.interface.appearance_preset == "lagoon"
                assert reloaded.interface.reduce_transparency is True
                assert reloaded.interface.reduce_motion is True
            finally:
                mpv.shutdown()
        finally:
            db.close()
    finally:
        mini.close()
        view.close()
