from pathlib import Path

from rvl.playlist.item import PlaylistItem
from rvl.playlist.manager import PlaylistManager


def test_folder_scan_and_reorder(tmp_path: Path) -> None:
    (tmp_path / "a.mkv").write_bytes(b"0")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.flac").write_bytes(b"0")
    (sub / "ignore.txt").write_text("hi", encoding="utf-8")

    pm = PlaylistManager()
    added = pm.add_target(str(tmp_path), recursive=True)
    assert len(added) == 2
    assert [Path(i.path).name for i in pm.items] == ["a.mkv", "b.flac"]

    pm.current_index = 0
    new_cur = pm.move_item(0, 1)
    assert new_cur == 1
    assert [Path(i.path).name for i in pm.items] == ["b.flac", "a.mkv"]


def test_repeat_and_shuffle_modes(tmp_path: Path) -> None:
    files = []
    for name in ("1.mp4", "2.mp4", "3.mp4"):
        p = tmp_path / name
        p.write_bytes(b"0")
        files.append(p)

    pm = PlaylistManager()
    for p in files:
        pm.add_target(str(p))

    pm.current_index = 2
    pm.repeat_mode = "off"
    assert pm.next_index(manual=False) is None

    pm.repeat_mode = "one"
    assert pm.next_index(manual=False) == 2
    assert pm.next_index(manual=True) is None

    pm.repeat_mode = "all"
    assert pm.next_index(manual=False) == 0

    pm.set_shuffle(True)
    assert len(pm._shuffle_order) == 3


def test_m3u_save_and_load_filters_network_urls(tmp_path: Path) -> None:
    local_vid = tmp_path / "clip.mp4"
    local_vid.write_bytes(b"0")
    m3u_file = tmp_path / "list.m3u8"
    m3u_file.write_text(
        "#EXTM3U\n"
        "#EXTINF:12,Remote Stream\n"
        "https://example.com/stream.m3u8\n"
        "#EXTINF:5,Local Clip\n"
        "clip.mp4\n",
        encoding="utf-8",
    )

    pm = PlaylistManager()
    added = pm.add_target(str(m3u_file))
    assert len(added) == 1
    assert Path(added[0].path).resolve() == local_vid.resolve()
    assert added[0].title == "Local Clip"

    out_m3u = tmp_path / "saved.m3u8"
    pm.save_m3u(str(out_m3u))
    text = out_m3u.read_text(encoding="utf-8")
    assert "clip.mp4" in text
    assert "https://" not in text


def test_resume_position_tracking() -> None:
    pm = PlaylistManager()
    item = PlaylistItem(path=r"C:\media\movie.mkv")
    pm.record_position(item, 42.5, 120.0)
    assert pm.get_resume_position(item) == 42.5

    # Near EOF clears resume entry
    pm.record_position(item, 118.0, 120.0)
    assert pm.get_resume_position(item) == 0.0


def test_multi_row_reorder_enqueue_next_and_duration() -> None:
    pm = PlaylistManager()
    pm.items = [
        PlaylistItem(path="a.flac", title="A", duration=100.0),
        PlaylistItem(path="b.flac", title="B", duration=120.0),
        PlaylistItem(path="c.flac", title="C", duration=80.0),
        PlaylistItem(path="d.flac", title="D", duration=60.0),
    ]
    pm.current_index = 2  # Playing "C"
    assert pm.total_duration_sec() == 360.0

    # Multi-row drag [0, 1] ("A", "B") to end (slot 4), keeping current_index on "C" (now index 0)
    new_cur = pm.move_items([0, 1], 4)
    assert [it.title for it in pm.items] == ["C", "D", "A", "B"]
    assert new_cur == 0 and pm.current_item().title == "C"

    # Enqueue next inserts right after current_index (index 1)
    ins_idx = pm.enqueue_next([PlaylistItem(path="x.mp3", title="X", duration=40.0)])
    assert ins_idx == 1
    assert [it.title for it in pm.items] == ["C", "X", "D", "A", "B"]
    assert pm.total_duration_sec() == 400.0


def test_checkable_fs_model_multi_folder_and_track_selection(tmp_path: Path) -> None:
    import os
    import sys
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from rvl.playlist.item import AUDIO_EXTENSIONS
    from rvl.ui.media_picker_dialog import CheckableFileSystemModel

    QApplication.instance() or QApplication([])
    f1 = tmp_path / "Rock"
    f2 = tmp_path / "Jazz"
    f1.mkdir()
    f2.mkdir()
    s1 = f1 / "song1.flac"
    s2 = f1 / "song2.mp3"
    v1 = f1 / "clip.mp4"
    s3 = f2 / "song3.opus"
    for p in (s1, s2, v1, s3):
        p.write_bytes(b"0")

    model = CheckableFileSystemModel()
    model.set_allowed_extensions(AUDIO_EXTENSIONS)
    idx_rock = model.index(str(f1))
    idx_jazz_song = model.index(str(s3))
    assert idx_rock.isValid() and idx_jazz_song.isValid()

    model.setData(idx_rock, Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole)
    model.setData(idx_jazz_song, Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole)
    assert model.check_state_for_path(str(f1), is_dir=True) == Qt.CheckState.Checked
    assert model.check_state_for_path(str(f2), is_dir=True) == Qt.CheckState.PartiallyChecked

    # Uncheck one song inside already-checked folder expands siblings cleanly
    idx_s1 = model.index(str(s1))
    model.setData(idx_s1, Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)
    collected = model.collect_media_files(include_subfolders=True)
    names = [Path(p).name for p in collected]
    assert "song1.flac" not in names
    assert "song2.mp3" in names
    assert "song3.opus" in names
    assert "clip.mp4" not in names
