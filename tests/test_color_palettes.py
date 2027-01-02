"""Colour palettes: saving, old settings, contrast, what follows the palette and what never changes."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QRadioButton, QWidget

from rvl.config.settings import COLOR_PALETTE_IDS, AppConfig, ConfigStore, apply_setup, capture_setup, migrate_config_dict
from rvl.storage.sync_bundle import export_local_backup_zip, import_local_backup_zip
from rvl.ui import tokens as T
from rvl.ui.ios_video_overlays import IosGlassMenuPopup, _KeycapRow
from rvl.ui.main_window import MainWindow
from rvl.ui.material import _MATERIALS, render_material, solid_bg
from rvl.ui.palette_dots import palette_icon

NEW = [p for p in T.COLOR_PALETTES if p.id != T.RVL_BLUE]
STYLES = ("windows", "ios")
BACKDROPS = ("mica", "acrylic", "frost", "none")
OLD_BLUE = re.compile(r"#(?:38bdf8|4fa3ff|2563eb|7dd3fc|0078d4|60a5fa|3b82f6)|(?:56, ?189, ?248|79, ?163, ?255)", re.IGNORECASE)


@pytest.fixture(autouse=True)
def _rvl_blue_again():
    yield
    T.set_look_choices("", 30)


@pytest.fixture
def win(tmp_path: Path):
    QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.remember_window = cfg.interface.start_fullscreen = False
    cfg.interface.reduce_motion = True
    store.save(cfg)
    w = MainWindow(store=store, config=store.load(), initial_files=[], spawn_new_window_cb=lambda _f: None)
    yield w
    w.close()
    w.deleteLater()
    QApplication.instance().processEvents()


def _over(top: str, below: str) -> str:
    """Solid colour of a see-through colour on top of a solid one."""
    m = re.match(r"rgba\((\d+), ?(\d+), ?(\d+), ?(\d+)\)", top)
    c = QColor(*map(int, m.groups())) if m else QColor(top)
    b, a = QColor(below), c.alphaF()
    return QColor(*(round(x * a + y * (1 - a)) for x, y in ((c.red(), b.red()), (c.green(), b.green()), (c.blue(), b.blue())))).name()


# ---------------- saving ----------------


def test_palette_names_in_settings_and_colours_match() -> None:
    assert tuple(p.id for p in T.COLOR_PALETTES) == COLOR_PALETTE_IDS
    assert [p.name for p in T.COLOR_PALETTES] == ["RVL Blue", "Terracotta", "Orange", "Lime", "Sunset"]
    assert AppConfig().interface.color_palette == T.RVL_BLUE == T.palette_by_id("no such palette").id


def test_old_settings_keep_their_highlight_and_background() -> None:
    old = {"interface": {"accent_color": "#34D399", "appearance_preset": "lagoon", "win11_backdrop": "mica"}}
    ic = AppConfig.from_dict(migrate_config_dict(old)).interface
    assert (ic.color_palette, ic.accent_color, ic.appearance_preset, ic.win11_backdrop) == (T.RVL_BLUE, "#34D399", "lagoon", "mica")


@pytest.mark.parametrize("bad", ["neon", "", None, 7, ["lime"]])
def test_unknown_palette_falls_back_to_rvl_blue(bad) -> None:
    data = AppConfig().to_dict()
    data["interface"]["color_palette"] = bad
    assert AppConfig.from_dict(data).interface.color_palette == T.RVL_BLUE


def test_palette_is_kept_after_a_restart_in_setups_and_by_the_look_reset(win, tmp_path: Path) -> None:
    win._set_color_palette("lime")
    assert ConfigStore(base_dir=tmp_path / "cfg").load().interface.color_palette == "lime"
    cfg = win.config
    cfg.interface.setups["Green"] = capture_setup(cfg, {}, ["look"])
    win._set_color_palette("sunset")
    assert "look" in apply_setup(cfg, "Green") and cfg.interface.color_palette == "lime"
    cfg.interface.setups["Green"]["look"].pop("color_palette")  # a setup saved before palettes existed
    assert apply_setup(cfg, "Green") and cfg.interface.color_palette == T.RVL_BLUE
    win._set_app_style("ios")
    win._set_color_palette("lime")
    win.save_setup("Lime phone")
    win._set_app_style("windows")
    win._set_color_palette("orange")
    win.use_setup("Lime phone")  # style and palette change together, at once
    assert (T.color_palette().id, cfg.interface.app_style) == ("lime", "ios")
    win.reset_defaults_area("look")
    assert T.color_palette().id == cfg.interface.color_palette == T.RVL_BLUE


def test_palette_is_part_of_the_settings_backup(tmp_path: Path) -> None:
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.color_palette = "terracotta"
    store.save(cfg)
    backup = tmp_path / "backup.zip"
    export_local_backup_zip(backup, store, cfg)
    store.save(AppConfig())
    import_local_backup_zip(backup, store, AppConfig())
    assert ConfigStore(base_dir=tmp_path / "cfg").load().interface.color_palette == "terracotta"


# ---------------- colours ----------------


def test_rvl_blue_is_the_look_people_know() -> None:
    T.set_look_choices("", 30)
    assert (T.accent_hex("windows"), T.accent_hex("ios"), T.main_button_color("windows")) == ("#38BDF8", "#4FA3FF", "#2563EB")
    for c in ("rgba(24, 26, 36, 120)", "#161820"):
        assert T.surface(c) == c
    assert (T.home_hint_color(), T.hint_text()) == ("#B8B2CC", "#94A3B8")
    for own in ("", "#34D399"):  # also with a highlight the user picked before palettes existed
        T.set_look_choices(own, 30)
        assert T.resolve_video_style_tokens("windows").accent_secondary == "#2563EB"


@pytest.mark.parametrize("pal", NEW, ids=lambda p: p.id)
@pytest.mark.parametrize("style", STYLES)
def test_text_and_icons_are_easy_to_see(pal, style: str) -> None:
    """Small text 4.5:1, icons and marks 3:1, on every panel and menu this palette can show."""
    T.set_look_choices("", 30, pal.id)
    for backdrop in BACKDROPS:
        for solid in (False, True):
            tok = T.resolve_video_style_tokens(style, reduce_transparency=solid, backdrop=backdrop)
            page = solid_bg(backdrop)
            panels = [page, pal.base, pal.panel, *(_over(c, page) for c in (tok.menu_bg, tok.dialog_bg, tok.bar_bg, tok.section_bg))]
            for bg in panels:
                where = (pal.id, style, backdrop, solid, bg)
                assert T.contrast(tok.text_primary, bg) >= 4.5, where
                assert T.contrast(_over(tok.text_secondary, bg), bg) >= 4.5, where
                assert T.contrast(tok.accent_text, bg) >= 4.5, where
                assert T.contrast(_over(T.hint_text(), bg), bg) >= 4.5, where
                assert T.contrast(tok.accent, bg) >= 3.0, where
                chosen = _over(tok.selected_bg, bg)
                assert T.contrast(tok.text_primary, chosen) >= 4.5, where
            assert T.contrast(tok.accent_ink, tok.accent) >= 4.5
            assert T.contrast(tok.accent_ink, tok.accent_secondary) >= 4.5
    assert T.contrast(*T.switch_colors()) >= 4.5
    assert pal.small != "#F54F1B" and T.contrast(pal.small, pal.panel) >= 4.5


@pytest.mark.parametrize("pal", NEW, ids=lambda p: p.id)
def test_white_wallpaper_behind_the_glass_stays_readable(pal) -> None:
    T.set_look_choices("", 30, pal.id)
    white = QImage(64, 36, QImage.Format.Format_RGB32)
    white.fill(QColor("#FFFFFF"))
    for name in _MATERIALS:
        bg = render_material(white, 640, 360, name).pixelColor(80, 45).name()
        assert T.contrast(pal.accent, bg) >= 3.0, (pal.id, name, bg)
        assert T.contrast(pal.small, bg) >= 4.5 and T.contrast(pal.text, bg) >= 4.5, (pal.id, name, bg)


@pytest.mark.parametrize("pal", NEW, ids=lambda p: p.id)
def test_no_old_blue_is_left(win, pal, monkeypatch) -> None:
    app = QApplication.instance()
    # the "W" dot shows the color Windows uses, and that is RVL's old blue on a fresh Windows
    monkeypatch.setattr("rvl.engine.win32_display.get_windows_accent_hex", lambda default="": "#7A7A7A")
    for style in STYLES:
        win._set_app_style(style)
        win._set_color_palette(pal.id)
        win.open_defaults_dialog("Look")
        win.open_effects_dialog(0)
        sheets = [("app", app.styleSheet()), *((f"{type(w).__name__} {w.objectName()}", w.styleSheet()) for w in win.findChildren(QWidget))]
        assert win._defaults_dialog in win.findChildren(QWidget) and win._effects_dialog in win.findChildren(QWidget)
        blue = [f"{name}: {m.group(0)}" for name, s in sheets for m in [OLD_BLUE.search(s)] if m]
        assert blue == [], style
        assert T.accent_hex(style) == pal.accent
        win._effects_dialog.hide()


def test_own_highlight_and_glow_stay_on_top_of_the_palette(win) -> None:
    win._set_accent_color("#34D399")
    win._set_appearance_preset("lagoon")
    lagoon = T.resolve_liquid_palette("lagoon").blobs
    win._set_color_palette("terracotta")
    ic = win.config.interface
    assert (ic.accent_color, ic.appearance_preset) == ("#34D399", "lagoon")
    assert T.resolve_video_style_tokens("ios").accent_text == "#34D399"  # easy to read, so small text takes it too
    assert T.accent_hex() == "#34D399" and T.resolve_liquid_palette("lagoon").blobs == lagoon
    win._set_appearance_preset("auto")
    assert tuple(T.resolve_liquid_palette("auto").blobs) == tuple(T.palette_by_id("terracotta").glow)
    win.open_defaults_dialog("Look")
    dlg = win._defaults_dialog
    assert not dlg.btn_palette_color.isHidden()
    dlg.btn_palette_color.click()
    assert ic.accent_color == "" and T.accent_hex() == "#D25A38" and dlg.btn_palette_color.isHidden()


def test_subtitles_and_picture_settings_are_not_touched(win) -> None:
    def rest() -> str:
        d = json.loads(json.dumps(win.config.to_dict(), default=str))
        d["interface"].pop("color_palette")
        return json.dumps(d, sort_keys=True)

    before = rest()
    for pid in COLOR_PALETTE_IDS:
        win._set_color_palette(pid)
        assert rest() == before


def test_glass_over_a_video_has_only_a_hint_of_colour() -> None:
    T.set_look_choices("", 30, "lime")
    plain = QColor("#181A24")
    light, full = (QColor(T.surface("#181A24", over_video=v)) for v in (True, False))

    def far(c: QColor) -> int:
        return sum(abs(a - b) for a, b in zip(c.getRgb()[:3], plain.getRgb()[:3]))

    assert 0 < far(light) < far(full) * 0.6


# ---------------- controls ----------------


def test_palette_circles_in_defaults_work_with_mouse_keys_and_screen_readers(win) -> None:
    win.open_defaults_dialog("Look")
    dots = win._defaults_dialog.palette_dots.dots
    assert list(dots) == list(COLOR_PALETTE_IDS)
    for pid, dot in dots.items():
        assert isinstance(dot, QRadioButton) and dot.accessibleName() == T.palette_by_id(pid).name
        QTest.mouseClick(dot, Qt.MouseButton.LeftButton)
        assert win.config.interface.color_palette == pid == T.color_palette().id
        assert [d.isChecked() for d in dots.values()].count(True) == 1 and dot.isChecked()
    dots["sunset"].setFocus()
    if QApplication.focusWidget() is dots["sunset"]:  # a window in the background gets no arrow keys
        QTest.keyClick(dots["sunset"], Qt.Key.Key_Left)
        assert win.config.interface.color_palette == "lime"
    win._set_color_palette("orange")  # changed in the menu: the circles follow
    assert dots["orange"].isChecked()


def test_palette_menu(win) -> None:
    menu = next(m for m in win.findChildren(QMenu) if m.title() == "Color Palette")
    assert [a.text() for a in menu.actions()] == [p.name for p in T.COLOR_PALETTES]
    for act, pid in zip(menu.actions(), COLOR_PALETTE_IDS):
        act.trigger()
        menu.aboutToShow.emit()
        assert win.config.interface.color_palette == pid
        assert [a.isChecked() for a in menu.actions()].count(True) == 1 and act.isChecked()
        assert not act.icon().isNull()
    off, on = (palette_icon(NEW[0]).pixmap(22, 22, mode=palette_icon(NEW[0]).Mode.Normal, state=s).toImage()
               for s in (palette_icon(NEW[0]).State.Off, palette_icon(NEW[0]).State.On))
    assert off != on


def test_ios_menus_work_with_the_arrow_keys(win) -> None:
    hits = []
    pop = IosGlassMenuPopup(win)
    pop.apply_video_tokens(win._current_video_tokens("ios"))
    for name in ("one", "two", "three"):
        pop.add_item("palette:lime", name, callback=lambda n=name: hits.append(n), checked=name == "two")
    pop.show()
    rows = pop.findChildren(_KeycapRow)
    assert [r.accessibleName() for r in rows] == ["one", "two", "three"]
    assert rows[1].accessibleDescription() == "selected"
    for key in (Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Up):
        assert pop._navigate(key)
    assert pop._key_row is rows[2] and not pop.grab().isNull()
    pop._navigate(Qt.Key.Key_Return)
    QApplication.instance().processEvents()
    assert hits == ["three"]
