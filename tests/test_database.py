from pathlib import Path
import time

from rvl.storage.database import LumenDatabase, RvlDatabase, migrate_legacy_database


def test_library_search_sort_filters_and_folders(tmp_path: Path) -> None:
    db = RvlDatabase(tmp_path / "rvl.db")
    try:
        fid1 = db.add_watched_folder(r"C:\Media\Movies", recursive=True)
        fid2 = db.add_watched_folder(r"C:\Media\Anime", recursive=False)
        folders = db.list_watched_folders()
        assert len(folders) == 2

        db.upsert_library_item(
            path=r"C:\Media\Movies\Alpha_4K.mkv",
            folder_id=fid1,
            title="Alpha 4K",
            media_type="video",
            duration=3600.0,
            size_bytes=8_000_000_000,
            width=3840,
            height=2160,
            codec="hevc",
            date_modified=1700000100.0,
        )
        time.sleep(0.01)
        db.upsert_library_item(
            path=r"C:\Media\Anime\Beta_1080p.mkv",
            folder_id=fid2,
            title="Beta 1080p",
            media_type="video",
            duration=1400.0,
            size_bytes=1_500_000_000,
            width=1920,
            height=1080,
            codec="h264",
            date_modified=1700000300.0,
        )
        time.sleep(0.01)
        db.upsert_library_item(
            path=r"C:\Media\Movies\Zeta_8K.mp4",
            folder_id=fid1,
            title="Zeta 8K",
            media_type="video",
            duration=120.0,
            size_bytes=500_000_000,
            width=7680,
            height=4320,
            codec="av1",
            date_modified=1700000200.0,
        )

        # Search
        res_search = db.query_library_items(search="beta")
        assert [r.title for r in res_search] == ["Beta 1080p"]

        # Sort checks
        assert [r.title for r in db.query_library_items(sort_by="name", sort_desc=True)] == [
            "Zeta 8K",
            "Beta 1080p",
            "Alpha 4K",
        ]
        assert [r.title for r in db.query_library_items(sort_by="resolution", sort_desc=True)] == [
            "Zeta 8K",
            "Alpha 4K",
            "Beta 1080p",
        ]
        assert [r.title for r in db.query_library_items(sort_by="duration", sort_desc=False)] == [
            "Zeta 8K",
            "Beta 1080p",
            "Alpha 4K",
        ]
        assert [r.title for r in db.query_library_items(sort_by="size", sort_desc=True)] == [
            "Alpha 4K",
            "Beta 1080p",
            "Zeta 8K",
        ]
        assert [r.title for r in db.query_library_items(sort_by="date_modified", sort_desc=True)] == [
            "Beta 1080p",
            "Zeta 8K",
            "Alpha 4K",
        ]

        # Folder prefix
        movies_only = db.query_library_items(folder_prefix=r"C:\Media\Movies")
        assert {r.title for r in movies_only} == {"Alpha 4K", "Zeta 8K"}

        # Favorites filter
        db.set_favorite(r"C:\Media\Anime\Beta_1080p.mkv", True)
        favs = db.query_library_items(favorites_only=True)
        assert [r.title for r in favs] == ["Beta 1080p"]

        # History + unwatched filter + Continue Watching (5% - 95%)
        # Alpha at 1% -> still considered unwatched, NOT in Continue Watching
        db.record_history(r"C:\Media\Movies\Alpha_4K.mkv", "Alpha 4K", 36.0, 3600.0)
        # Beta at 50% -> watched, IN Continue Watching
        db.record_history(r"C:\Media\Anime\Beta_1080p.mkv", "Beta 1080p", 700.0, 1400.0)
        # Zeta at 96% -> completed, NOT in Continue Watching
        db.record_history(r"C:\Media\Movies\Zeta_8K.mp4", "Zeta 8K", 116.0, 120.0)

        cw = db.get_continue_watching()
        assert [c.path for c in cw] == [r"C:\Media\Anime\Beta_1080p.mkv"]

        unwatched = db.query_library_items(unwatched_only=True)
        assert [u.title for u in unwatched] == ["Alpha 4K"]

        db.remove_watched_folder(fid2)
        assert len(db.list_watched_folders()) == 1
    finally:
        db.close()


def test_per_file_settings_playlists_and_privacy_cleanup(tmp_path: Path) -> None:
    db = RvlDatabase(tmp_path / "rvl.db")
    try:
        target = r"C:\Media\movie.mkv"
        db.save_per_file_settings(
            target,
            {
                "audio_track": "2",
                "sub_track": "1",
                "secondary_sub_track": "3",
                "audio_delay": -0.15,
                "sub_delay": 0.25,
                "zoom": 0.1,
                "aspect": "2.39:1",
                "rotate": 90,
                "speed": 1.25,
                "overrides": {"note": "dark_room"},
            },
        )
        loaded = db.get_per_file_settings(target)
        assert loaded is not None
        assert loaded["audio_track"] == "2"
        assert loaded["secondary_sub_track"] == "3"
        assert loaded["audio_delay"] == -0.15
        assert loaded["aspect"] == "2.39:1"
        assert loaded["rotate"] == 90
        assert loaded["overrides"] == {"note": "dark_room"}

        db.delete_per_file_settings(target)
        assert db.get_per_file_settings(target) is None

        # Multi-tab playlists CRUD
        tabs = [
            ("Default", [{"path": r"C:\a.mp4", "title": "A", "duration": 60.0}], False),
            (
                "Favorites",
                [
                    {"path": r"C:\b.flac", "title": "B", "duration": 200.0},
                    {"path": r"D:\DVD", "title": "DVD", "disc_type": "dvd", "disc_device": r"D:\DVD"},
                ],
                True,
            ),
        ]
        db.save_all_playlists(tabs)
        loaded_tabs = db.load_all_playlists()
        assert len(loaded_tabs) == 2
        assert loaded_tabs[0][0] == "Default"
        assert loaded_tabs[1][0] == "Favorites"
        assert loaded_tabs[1][2] is True
        assert [it["title"] for it in loaded_tabs[1][1]] == ["B", "DVD"]

        # Thumb metadata + history + privacy wipe
        db.upsert_library_item(target, None, "Movie", "video", 120.0, 1000, 1920, 1080, "h264", 10.0, thumb_path="t.jpg", sprite_path="s.jpg", sprite_cols=10, sprite_rows=4, sprite_interval=2.0)
        db.record_history(target, "Movie", 50.0, 120.0)
        db.clear_history()
        assert db.get_recent_history() == []

        db.clear_thumbnails_metadata()
        rec = db.get_library_item(target)
        assert rec is not None and rec.thumb_path == "" and rec.sprite_path == ""

        db.clear_all_data()
        assert db.query_library_items() == []
        assert db.load_all_playlists() == []
    finally:
        db.close()


def test_legacy_lumen_db_migration_and_alias(tmp_path: Path) -> None:
    assert LumenDatabase is RvlDatabase
    legacy_path = tmp_path / "lumen.db"
    old_db = RvlDatabase(legacy_path)
    old_db.add_watched_folder(r"C:\LegacyMedia", recursive=True)
    old_db.close()

    migrated_path = migrate_legacy_database(tmp_path)
    assert migrated_path == tmp_path / "rvl.db"
    assert migrated_path.is_file()

    new_db = RvlDatabase(migrated_path)
    try:
        folders = new_db.list_watched_folders()
        assert len(folders) == 1
        assert folders[0]["path"].endswith("LegacyMedia")
    finally:
        new_db.close()


def test_schema_v2_audio_metadata_columns_and_queries(tmp_path: Path) -> None:
    db_path = tmp_path / "audio_v2.db"
    db = RvlDatabase(db_path)
    try:
        s1 = str((tmp_path / "a.flac").resolve())
        s2 = str((tmp_path / "b.flac").resolve())
        v1 = str((tmp_path / "m.mkv").resolve())
        db.upsert_library_item(
            s1, None, "Zebra Song", "audio", 180.0, 5000, 0, 0, "flac", 10.0,
            artist="Miles Davis", album="Kind of Blue", genre="Jazz", has_lyrics=True,
        )
        db.upsert_library_item(
            s2, None, "Alpha Song", "audio", 200.0, 6000, 0, 0, "flac", 11.0,
            artist="A.R. Rahman", album="Roja", genre="Soundtrack", has_lyrics=False,
        )
        db.upsert_library_item(v1, None, "Action Movie", "video", 5400.0, 100000, 1920, 1080, "hevc", 12.0)

        db.update_library_audio_analysis(
            s1, integrated_lufs=-14.2, true_peak_db=-0.6, waveform_json='{"peaks":[0.5,0.8]}',
        )
        rec1 = db.get_library_item(s1)
        assert rec1 is not None and rec1.artist == "Miles Davis" and rec1.has_lyrics is True
        assert abs(float(rec1.integrated_lufs or 0.0) + 14.2) < 0.01
        assert "0.8" in rec1.waveform_json

        audio_by_artist = db.query_library_items(sort_by="artist", media_type_filter="audio")
        assert [r.title for r in audio_by_artist] == ["Alpha Song", "Zebra Song"]

        only_lyrics = db.query_library_items(has_lyrics_only=True)
        assert [r.title for r in only_lyrics] == ["Zebra Song"]
    finally:
        db.close()
