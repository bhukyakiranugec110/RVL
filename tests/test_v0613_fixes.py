"""Regression tests for the ten v0.6.13 fixes (freeze, dead controls, materials, window fit, GPU detection)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, QSize
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialog

from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.win32_display import GpuAdapterInfo, is_integrated_gpu_active
from rvl.ui import material, tokens
from rvl.ui.main_window import MainWindow
from rvl.ui.window_fit import visible_window_rect

SCREEN = QRect(0, 0, 1536, 816)
LEFT = QRect(-1920, 0, 1920, 1040)


@pytest.fixture
def win(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.remember_window = False
    store.save(cfg)
    w = MainWindow(store=store, config=cfg, initial_files=[], spawn_new_window_cb=lambda _f: None)
    yield w
    tokens.set_force_transparency(False)
    w.close()
    w.deleteLater()
    app.processEvents()


def _flush() -> None:
    QCoreApplication.sendPostedEvents(None, int(QEvent.Type.DeferredDelete.value))


def test_closed_dialogs_are_freed_and_theme_is_not_reapplied(win) -> None:
    app = QApplication.instance()
    names = ("PreferencesDialog", "AboutDialog", "GoToDialog", "OpenDiscDialog")

    def count() -> int:
        _flush()
        return sum(type(w).__name__ in names for w in app.allWidgets())

    before = count()
    with patch.object(QDialog, "exec", lambda self: 0):
        for _ in range(3):
            win.open_preferences_dialog()
        win.open_about_dialog()
        win.open_goto_dialog()
        win.open_disc_dialog()
    assert count() == before

    win._apply_runtime_appearance(reapply_qss=True)
    with patch.object(QApplication, "setStyleSheet") as sheet, patch.object(QApplication, "setStyle") as style:
        win._apply_runtime_appearance(reapply_qss=True)
    assert sheet.call_count == 0 and style.call_count == 0


def test_toggle_actions_save_their_setting(win) -> None:
    ic = win.config.interface
    for act, name in (
        (win.act_start_fullscreen, "start_fullscreen"),
        (win.act_def_start_fullscreen, "start_fullscreen"),
        (win.act_auto_load_defaults, "apply_startup_defaults"),
    ):
        before = getattr(ic, name)
        act.trigger()
        assert getattr(ic, name) is (not before)
        assert act.isChecked() is (not before)
    assert win.act_start_fullscreen.isChecked() == win.act_def_start_fullscreen.isChecked()


def test_quick_effects_sound_preset_is_applied(win) -> None:
    win.toggle_quick_effects()
    cmb = win._quick_effects.cmb_eq
    for name in ("Clean Bass / Controlled V-Shape", "Flat"):
        i = cmb.findText(name)
        cmb.setCurrentIndex(i)
        cmb.activated.emit(i)
        assert win.config.audio.eq_preset_name == name


def test_panel_scan_result_refreshes_the_effects_window(win) -> None:
    from types import SimpleNamespace

    win.open_effects_dialog(0)
    dlg = win._effects_dialog
    res = SimpleNamespace(
        message="ok", panel_class="ips", peak_nits=300, tone_mapping="bt.2390", target_trc="gamma2.2", refresh_hz=60.0
    )
    with patch("rvl.engine.panel_catalog.apply_panel_profile_to_config"), patch.object(
        dlg, "refresh_from_config"
    ) as refresh:
        dlg._on_panel_scan_done(True, res)
    assert refresh.call_count == 1
    assert "300 nits" in dlg.lbl_panel_scan_status.text()


def test_material_is_visible_tinted_and_readable() -> None:
    QApplication.instance() or QApplication([])
    wall = QImage(480, 270, QImage.Format.Format_RGB32)
    wall.fill(QColor("white"))
    p = QPainter(wall)
    p.fillRect(0, 0, 240, 270, QColor("#C02020"))
    p.end()
    out = {b: material.render_material(wall, 1536, 864, b) for b in ("mica", "acrylic")}
    for img in out.values():
        left, right = img.pixelColor(20, 100), img.pixelColor(img.width() - 20, 100)
        assert left.red() > left.blue() + 10, "the wallpaper colour must show through"
        assert right.lightness() > left.lightness()
        assert right.lightness() <= 110, "white text must stay readable on a white wallpaper"
    assert out["acrylic"].pixelColor(360, 100).lightness() > out["mica"].pixelColor(360, 100).lightness()


def test_solid_fallback_and_glass_override(win) -> None:
    mat = material.window_material()
    with patch.object(tokens, "windows_transparency_enabled", lambda: False):
        win._set_window_backdrop("mica")
        assert not mat.active
        assert not win._current_video_tokens().effective_transparency
        win._set_force_transparency(True)
        assert mat.active and mat.backdrop == "mica"
        assert win.act_force_glass.isChecked()
        win._set_force_transparency(False)
        assert not mat.active
    # "Solid" became Frosted Glass; an old saved "none" must land there too
    win._set_window_backdrop("none")
    assert mat.active and mat.backdrop == "frost"


def test_window_position_is_always_visible() -> None:
    size = QSize(1280, 720)
    # Saved on a monitor that is gone: centred on the remaining one.
    for pos in (QPoint(3000, 200), QPoint(-1500, 100), QPoint(100, 2000)):
        assert SCREEN.contains(visible_window_rect(pos, size, [SCREEN]))
    # A real monitor on the left keeps its negative position.
    assert visible_window_rect(QPoint(-1500, 100), size, [SCREEN, LEFT]) == QRect(QPoint(-1500, 100), size)
    # A normal position is left alone; an oversized window is shrunk to the screen.
    assert visible_window_rect(QPoint(80, 60), size, [SCREEN]) == QRect(QPoint(80, 60), size)
    assert SCREEN.contains(visible_window_rect(QPoint(100, 100), QSize(2400, 1400), [SCREEN]))


def test_large_windows_can_shrink_to_small_laptop_screens(win) -> None:
    from rvl.ui.dialogs.ai_subtitle_dialog import AISubtitleDialog
    from rvl.ui.dialogs.effects_dialog import EffectsDialog
    from rvl.ui.dialogs.preferences_dialog import PreferencesDialog

    dialogs = (
        EffectsDialog(win.config, win.mpv, None),
        PreferencesDialog(win.config, win.store, win.db, win.mpv, win),
        AISubtitleDialog(win.config, win.store, win.mpv, "", win),
    )
    for dlg in dialogs:
        labels = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
        assert all(labels), type(dlg).__name__
        assert dlg.minimumSizeHint().height() <= 560, type(dlg).__name__
        dlg.close()
        dlg.deleteLater()


@pytest.mark.parametrize(
    ("adapters", "expected"),
    [
        ([("Intel(R) Iris(R) Xe Graphics", 128)], True),
        ([("Intel(R) UHD Graphics", 128), ("NVIDIA GeForce RTX 3050 Laptop GPU", 3962)], True),
        ([("NVIDIA GeForce RTX 3050 Laptop GPU", 3962), ("Intel(R) UHD Graphics", 128)], False),
        ([("AMD Radeon(TM) Graphics", 2048)], True),
        ([("AMD Radeon 780M Graphics", 4096)], True),
        ([("AMD Radeon(TM) RX Vega 10 Graphics", 2048)], True),
        ([("Radeon RX Vega 56", 8176)], False),
        ([("AMD Radeon RX 6600M", 8176)], False),
        ([("AMD Radeon RX 7800 XT", 16368)], False),
        ([("Intel(R) Arc(TM) 140V GPU (16GB)", 128)], True),
        ([("Intel(R) Arc(TM) A370M Graphics", 4096)], False),
        ([("Intel(R) Arc(TM) B580 Graphics", 12288)], False),
        ([("Snapdragon(R) X Elite - X1E80100 - Qualcomm(R) Adreno(TM) GPU", 0)], True),
        ([("NVIDIA GeForce RTX 4070", 12288)], False),
    ],
)
def test_gpu_that_draws_the_video_is_classified(monkeypatch, adapters, expected) -> None:
    from rvl.engine import win32_display

    ads = [GpuAdapterInfo(i, d, v, False) for i, (d, v) in enumerate(adapters)]
    monkeypatch.setattr(win32_display, "enumerate_gpu_adapters", lambda: ads)
    assert is_integrated_gpu_active() is expected


def test_chosen_gpu_wins_over_the_default(monkeypatch) -> None:
    from rvl.engine import win32_display

    ads = [GpuAdapterInfo(0, "Intel(R) UHD Graphics", 128, False), GpuAdapterInfo(1, "NVIDIA GeForce RTX 3050", 3962, False)]
    monkeypatch.setattr(win32_display, "enumerate_gpu_adapters", lambda: ads)
    assert is_integrated_gpu_active("NVIDIA GeForce RTX 3050") is False


def test_mini_player_is_small_and_on_screen(win) -> None:
    app = QApplication.instance()
    area = (win.screen() or app.primaryScreen()).availableGeometry()
    win.show()
    for saved in ([5000, 5000, 400, 225], [area.x(), area.y(), 861, 440]):
        win.config.interface.pip_geometry = saved
        win.enter_pip()
        app.processEvents()
        assert win.width() <= 640 and area.contains(win.geometry())
        win.exit_pip()
        app.processEvents()
    win.config.interface.pip_geometry = [area.x() + 20, area.y() + 20, 400, 225]
    win.enter_pip()
    assert win.geometry().getRect() == (area.x() + 20, area.y() + 20, 400, 225)
    win.exit_pip()
