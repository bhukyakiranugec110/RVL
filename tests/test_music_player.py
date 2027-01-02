"""Music player: names, queue controls, library pages, and no dead buttons."""

from __future__ import annotations

from pathlib import Path


import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtWidgets import QApplication

from rvl.storage.database import RvlDatabase
from rvl.ui.audio_view import AudioOnlyView
from rvl.ui.liquid_glass import ElidedLabel, LiquidMeshBackdrop
from rvl.ui.music_lists import clean_names


@pytest.fixture
def view():
    app = QApplication.instance() or QApplication([])
    v = AudioOnlyView()
    v.resize(1280, 740)
    v.show()
    app.processEvents()
    yield v
    v.track_info.stop()
    v.close()
    v.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _queue(view: AudioOnlyView, n: int = 5) -> list[dict]:
    """Queue wired the way the main window does it: a request changes the list, then the list is shown again."""
    rows = [{"path": f"C:/none/{i:02d} - Song {i}.flac", "title": f"{i:02d} - Song {i}.flac", "artist": "", "duration": 60.0} for i in range(n)]

    def move(src: int, dst: int) -> None:
        rows.insert(dst, rows.pop(src))
        view.set_queue_items([dict(r) for r in rows], 0, 1)

    def remove(idxs: list[int]) -> None:
        for i in sorted(idxs, reverse=True):
            rows.pop(i)
        view.set_queue_items([dict(r) for r in rows], 0, 1)

    view.queue_move_requested.connect(move)
    view.queue_remove_requested.connect(remove)
    view.set_queue_items([dict(r) for r in rows], 0, 1)
    return rows


@pytest.mark.parametrize(
    ("path", "title", "artist", "want"),
    [
        ("C:/m/02 - Slow Tide.flac", "02 - Slow Tide.flac", "", ("Slow Tide", "")),
        ("C:/m/01 - Aurora Kay - Lights.mp3", "01 - Aurora Kay - Lights", "", ("Lights", "Aurora Kay")),
        ("C:/m/99 Problems.mp3", "", "", ("99 Problems", "")),
        ("C:/m/1979.mp3", "", "", ("1979", "")),
        ("C:/m/x.flac", "Real Title", "Unknown Artist", ("Real Title", "")),
        ("C:/m/x.flac", "Real (feat. SZA)", "Justice", ("Real", "Justice, SZA")),
    ],
)
def test_song_names(path: str, title: str, artist: str, want: tuple[str, str]) -> None:
    assert clean_names(path, title, artist) == want


def test_queue_buttons_keep_working(view: AudioOnlyView) -> None:
    rows = _queue(view)
    assert not view.btn_q_up.isEnabled() and not view.btn_q_down.isEnabled() and not view.btn_q_rem.isEnabled()
    view.queue_list.select_rows([4])
    for _ in range(3):
        view.btn_q_up.click()
    assert rows[1]["path"].endswith("04 - Song 4.flac")
    assert view.queue_list.selected_rows() == [1]
    view.queue_list.select_rows([1, 2])
    view.btn_q_down.click()
    assert view.queue_list.selected_rows() == [2, 3]
    view.queue_list.select_rows([4])
    view.btn_q_rem.click()
    assert len(rows) == 4 and view.queue_list.selected_rows() == [3]
    assert view.queue_list.tracks.names(0)[0] == "Song 0"


def test_drop_moves_row(view: AudioOnlyView) -> None:
    rows = _queue(view)
    view._select_right_tab(1)
    QApplication.processEvents()
    lst = view.queue_list
    lst.select_rows([3])

    class Drop:
        def source(self):
            return lst

        def position(self):
            r = lst.visualRect(lst.tracks.index(0))
            return QPointF(r.center().x(), r.top() + 2)

        def setDropAction(self, _a):
            pass

        def accept(self):
            pass

    lst.dropEvent(Drop())
    QApplication.processEvents()
    assert rows[0]["path"].endswith("03 - Song 3.flac") and lst.selected_rows() == [0]


def test_library_pages_stay_in_the_player(view: AudioOnlyView) -> None:
    def row(t, a, al, fav=False):
        return {"path": f"C:/none/{t}.flac", "title": t, "artist": a, "album": al, "duration": 9.0, "favorite": fav, "added": 0.0}

    page = view.browse_page
    page.provider = lambda: [
        row("One", "Ann", "First"), row("Two", "Ann, Bob", "First"), row("Three", "Tyler, The Creator", "Igor", True),
    ]
    view.show_library("artists")
    assert [g["name"] for g in page.groups.groups] == ["Ann", "Bob", "Tyler, The Creator"]
    assert view._active_nav_key == "artists" and view.seek_row.isVisible()
    page.open_group("Ann")
    assert page.list.tracks.rowCount() == 2 and page.btn_back.isVisible()
    view.show_library("favorites")
    assert [r["title"] for r in page._rows] == ["Three"]
    view.show_library("all")
    page.search.setText("igor")
    assert [r["title"] for r in page._rows] == ["Three"]
    page.search.setText("zzz")
    assert page.stack.currentWidget() is page.lbl_empty and not page.btn_play.isVisible()
    got: list = []
    page.play_tracks_requested.connect(lambda p, i: got.append((len(p), i)))
    page.search.clear()
    page._play_from(2)
    assert got == [(3, 2)]
    view.show_now_playing()
    assert view._active_nav_key == "now_playing" and not view.seek_row.isVisible()


@pytest.mark.parametrize("size", [(720, 440), (760, 520), (900, 600), (1280, 740), (1920, 1040)])
@pytest.mark.parametrize("collapsed", [True, False])
def test_nothing_overlaps(view: AudioOnlyView, size: tuple[int, int], collapsed: bool) -> None:
    _queue(view)
    view.set_sidebar_collapsed(collapsed)
    view.resize(*size)
    for _ in range(3):
        QApplication.processEvents()
    assert view.sidebar_frame.width() == (60 if collapsed else 210)
    view._set_names("A Very Long Song Title That Needs Two Lines To Be Read In Full", "Someone")
    QApplication.processEvents()
    hero = view.hero_frame

    def box(w):
        return w.rect().translated(w.mapTo(hero, w.rect().topLeft()))

    parts = [box(w) for w in (view.hero_cover, view.title_lbl, view.artist_lbl, view.hero_seek, view._times_holder) if w.isVisible()]
    for above, below in zip(parts, parts[1:]):
        assert above.bottom() <= below.top() + 1, (size, parts)
    assert parts[-1].bottom() <= hero.height() and parts[0].top() >= 0
    bar = [w.geometry() for w in (view.btn_shuffle, view.btn_play, view.btn_prev, view.btn_back, view.btn_forward, view.btn_next, view.btn_repeat)]
    for a, b in zip(bar, bar[1:]):
        assert a.right() < b.left()
    last = view._nav_buttons[-1][1]
    assert last.mapTo(view.sidebar_frame, last.rect().bottomLeft()).y() <= view.sidebar_frame.height()


def test_lyrics_queue_eq_reachable_when_narrow(view: AudioOnlyView) -> None:
    view.resize(740, 480)
    QApplication.processEvents()
    assert view.hero_frame.isVisible() and not view.right_drawer.isVisible()
    view.btn_panel.click()
    assert view.right_drawer.isVisible() and not view.hero_frame.isVisible()
    view.btn_panel.click()
    assert view.hero_frame.isVisible()


def test_sleep_and_device_labels(view: AudioOnlyView) -> None:
    view.setMinimumWidth(1280)  # labels turn into icons on narrow screens
    QApplication.processEvents()
    view.set_sleep_remaining(29 * 60 + 5)
    assert view.btn_sleep.text() == "30 min"
    view.set_sleep_remaining(0)
    assert view.btn_sleep.text() == "Sleep"
    view.set_content_and_device_badges(content_label="", eq_preset="Flat", device_label="Headphones (USB DAC)", eq_engine="fir")
    assert view.device_pill.text() == "Headphones (USB DAC)"
    assert any("&&" in b.text() for b in view._eq_buttons.values())


def test_backdrop_rests_while_paused(view: AudioOnlyView) -> None:
    b: LiquidMeshBackdrop = view.backdrop
    view.set_playback_state(paused=False, position=1.0, duration=90.0)
    assert b._drift_timer.isActive()
    view.set_playback_state(paused=True, position=1.0, duration=90.0)
    assert not b._drift_timer.isActive()


def test_elided_label_lines() -> None:
    QApplication.instance() or QApplication([])
    lbl = ElidedLabel("word " * 40, max_lines=2)
    lines = lbl.lines_for_width(200)
    assert len(lines) == 2 and lines[1].endswith("…")
    assert lbl.minimumSizeHint().width() == 0


def test_favourite_song_is_stored_as_audio(tmp_path: Path) -> None:
    db = RvlDatabase(tmp_path / "rvl.db")
    try:
        db.set_favorite("C:/none/song.flac", True)
        assert [r.path for r in db.query_library_items(media_type_filter="audio", favorites_only=True)] == ["C:/none/song.flac"]
    finally:
        db.close()


def test_window_buttons_appear_in_full_screen(view):
    buttons = view.window_buttons
    assert not buttons.btn_full.isHidden()
    assert buttons.btn_min.isHidden() and buttons.btn_close.isHidden()
    view.set_fullscreen(True)
    for bar in (buttons, view.lyrics_focus_view.window_buttons):
        assert not any(b.isHidden() for b in (bar.btn_min, bar.btn_full, bar.btn_close))
    view.set_fullscreen(False)
    assert buttons.btn_min.isHidden() and buttons.btn_close.isHidden()


def test_every_way_out_is_wired(view):
    heard = []
    view.home_requested.connect(lambda: heard.append("home"))
    view.open_menu_requested.connect(lambda: heard.append("open"))
    view.more_menu_requested.connect(lambda: heard.append("more"))
    view.fullscreen_requested.connect(lambda: heard.append("full"))
    view.minimize_requested.connect(lambda: heard.append("min"))
    view.set_fullscreen(True)
    for button in (view.btn_home, view.btn_open, view.btn_more, view.window_buttons.btn_full, view.window_buttons.btn_min):
        button.click()
    view.set_fullscreen(False)
    assert heard == ["home", "open", "more", "full", "min"]


def test_eq_graph_shows_the_chosen_curve(view):
    view.set_sound_curve("Bass", [(60.0, 6.0), (1000.0, 0.0), (8000.0, -3.0)], True)
    curve = view.eq_curve.curve()
    assert max(curve) > 4.0 and min(curve) < -1.0
    assert view.lbl_dsp_preset.text() == "Bass"
    view.set_sound_curve("Equalizer Off", [], False)
    assert not any(view.eq_curve.curve())


def test_lyrics_away_from_the_live_line_are_dim(view):
    canvas = view.lyrics_widget.canvas
    assert all(canvas._rest_alpha(i) <= 100 for i in range(6))
