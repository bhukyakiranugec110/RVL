"""The four player keys, the picture staying in the middle, and the frosted drop-down lists."""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

from rvl.ui.transport_keys import HOLD_MS, HoldKey, Winder


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class _Mpv:
    def __init__(self) -> None:
        self.props = {"speed": 1.0, "pause": False, "seeking": False}
        self.seeks: list[float] = []
        self.osd: list[str] = []

    def get_prop(self, name, default=None):
        return self.props.get(name, default)

    def set_prop(self, name, value):
        self.props[name] = value
        return True

    def seek_absolute(self, seconds):
        self.seeks.append(seconds)

    def show_osd(self, text):
        self.osd.append(text)


class _Window(QObject):
    def __init__(self, chapters=(), position=0.0, bit_perfect=False) -> None:
        super().__init__()
        self.mpv = _Mpv()
        self._idle = self._is_closing = self._paused = False
        self._position, self._duration = position, 600.0
        self._current_chapters = [{"time": t, "title": f"Part {i}"} for i, t in enumerate(chapters)]
        self.playlist = SimpleNamespace(current_item=lambda: object())
        self.config = SimpleNamespace(audio=SimpleNamespace(bit_perfect=bit_perfect), video=SimpleNamespace(profile="balanced"))
        self.skips: list[int] = []

    def _skip(self, direction):
        self.skips.append(direction)


@pytest.mark.parametrize(
    ("position", "direction", "target"),
    [(50.0, 1, 100.0), (150.0, -1, 100.0), (101.0, -1, 0.0), (1.0, -1, 0.0), (0.0, 1, 100.0)],
)
def test_a_click_jumps_between_chapters(app, position, direction, target) -> None:
    w = _Window((0.0, 100.0, 200.0), position)
    Winder(w).chapter(direction)
    assert w.mpv.seeks == [target] and not w.skips


def test_the_last_chapter_does_not_end_the_film(app) -> None:
    w = _Window((0.0, 100.0), 150.0)
    Winder(w).chapter(1)
    assert w.mpv.seeks == [] and "last chapter" in w.mpv.osd[-1]


def test_without_chapters_a_click_skips(app) -> None:
    w = _Window()
    winder = Winder(w)
    winder.chapter(1)
    winder.chapter(-1)
    assert w.skips == [1, -1]


def test_holding_forward_plays_at_four_times_and_gives_the_speed_back(app) -> None:
    w = _Window()
    w.mpv.props["speed"], w._paused = 1.5, True
    winder = Winder(w)
    winder.start(1)
    assert w.mpv.props["speed"] == 4.0 and w.mpv.props["pause"] is False
    winder.stop()
    assert w.mpv.props["speed"] == 1.5 and w.mpv.props["pause"] is True
    winder.stop()  # a second time does nothing
    assert not winder.winding


def test_holding_back_moves_at_four_times_and_stops_at_the_start(app) -> None:
    w = _Window(position=10.0)
    winder = Winder(w)
    winder.start(-1)
    winder._since -= 1.0
    winder._step()
    assert w.mpv.seeks[-1] == pytest.approx(6.0, abs=0.3)
    winder._since -= 60.0
    winder._step()
    assert w.mpv.seeks[-1] == 0.0 and not winder._tick.isActive()
    winder.stop()
    assert w.mpv.props["pause"] is False


def test_bit_perfect_sound_never_changes_speed(app) -> None:
    w = _Window(position=10.0, bit_perfect=True)
    winder = Winder(w)
    winder.start(1)
    assert w.mpv.props["speed"] == 1.0
    winder._since -= 1.0
    winder._step()
    assert w.mpv.seeks[-1] == pytest.approx(14.0, abs=0.3)
    winder.stop()


def test_a_hold_is_not_also_a_click(app) -> None:
    btn, seen = QPushButton(), []
    key = HoldKey(btn)
    key.tapped.connect(lambda: seen.append("tap"))
    key.hold_started.connect(lambda: seen.append("hold"))
    key.hold_ended.connect(lambda: seen.append("end"))
    assert key._wait.interval() == HOLD_MS
    btn.click()
    assert seen == ["tap"]
    btn.setDown(True)
    btn.pressed.emit()
    key._begin()
    btn.setDown(False)
    btn.released.emit()
    btn.clicked.emit()
    assert seen == ["tap", "hold", "end"]


@pytest.mark.parametrize("make", ["bar", "dock", "lyrics"])
def test_the_keys_stand_in_order_without_a_middle_key(app, make) -> None:
    if make == "bar":
        from rvl.ui.fullscreen_controller import FloatingControlBar

        bar = FloatingControlBar()
    elif make == "dock":
        from rvl.ui.ios_video_overlays import IosBottomDock

        bar = IosBottomDock(None)
    else:
        from rvl.ui.lyrics_focus_view import ImmersiveLyricsFocusView

        bar = ImmersiveLyricsFocusView()
    keys = [bar.btn_prev, bar.btn_back, bar.btn_forward, bar.btn_next]
    row = next(lay for lay in bar.findChildren(QHBoxLayout) if lay.indexOf(bar.btn_prev) >= 0)
    places = [row.indexOf(b) for b in keys]
    assert places == list(range(places[0], places[0] + 4))  # side by side: nothing between them
    assert 0 <= row.indexOf(bar.btn_play) < places[0]  # play and pause stays, outside the group
    assert [b.accessibleName() for b in keys] == ["Previous", "Previous chapter", "Next chapter", "Next"]
    sent: list = []
    chapter = getattr(bar, "chapter_clicked", None) or bar.chapter_requested
    chapter.connect(sent.append)
    bar.btn_back.click()
    bar.btn_forward.click()
    assert sent == [-1, 1]


def test_a_picture_drawn_at_the_old_size_is_drawn_again(app, monkeypatch) -> None:
    from rvl.ui import video_fit

    drawn, sizes = [(1920, 991)], []
    monkeypatch.setattr(video_fit, "_sizes", lambda _w: (7, 1920, 1080))

    def resize(_child, w, h):
        sizes.append((w, h))
        drawn[0] = (w, h)

    monkeypatch.setattr(video_fit.VideoFit, "_resize", staticmethod(resize))
    surface = QWidget()
    fit = video_fit.VideoFit(surface, lambda: drawn[0])
    fit._check()
    assert fit.repairs == 1 and sizes == [(1920, 1079)]
    fit._restore()
    fit._check()
    fit.stop()
    assert sizes == [(1920, 1079), (1920, 1080)] and fit.repairs == 1  # right size: nothing more to do


class _Looks:
    """Just enough of the main window to paint a list or a hint."""

    def __init__(self, see_through: bool) -> None:
        self.tok = SimpleNamespace(effective_transparency=see_through, menu_radius=14)


@pytest.mark.parametrize(("see_through", "low", "high"), [(True, 120, 250), (False, 255, 255)])
@pytest.mark.parametrize("name", ["LIST", "HINT"])
def test_lists_and_hints_are_glass(app, monkeypatch, name, see_through, low, high) -> None:
    from rvl.ui import frosted_popups as fp

    glass = fp.FrostedPopups.__new__(fp.FrostedPopups)
    QObject.__init__(glass)
    glass._win = SimpleNamespace(_current_video_tokens=lambda: _Looks(see_through).tok, _is_closing=False)
    glass._glass = {}
    clear = QImage(160, 90, QImage.Format.Format_ARGB32_Premultiplied)
    clear.fill(Qt.GlobalColor.transparent)
    monkeypatch.setattr(fp.FrostedPopups, "_what_is_behind", lambda self, _p: clear)

    class Popup(QWidget):
        def paintEvent(self, _event):
            glass._paint(self)

    popup = Popup()
    popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    popup.resize(160, 90)
    img = QImage(160, 90, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    popup.render(img, QPoint(0, 0), renderFlags=QWidget.RenderFlag(0))
    middle = img.pixelColor(80, 45)
    assert low <= middle.alpha() <= high  # see-through glass, or solid where transparency is off
    assert middle.lightness() < 90  # dark enough for white text
    assert img.pixelColor(0, 0).alpha() < 60  # round corners
    assert "transparent" in fp._CLEAR_QSS[getattr(fp, name)]
