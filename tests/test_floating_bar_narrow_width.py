from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from rvl.config.settings import ConfigStore
from rvl.ui.fullscreen_controller import FloatingControlBar
from rvl.ui.main_window import MainWindow


def test_r2_floating_bar_fits_narrow_width_after_prewarm_with_realistic_badge() -> None:
    app = QApplication.instance() or QApplication([])
    bar = FloatingControlBar(fullscreen_mode=False)
    try:
        bar.prewarm()
        bar.show()
        bar.set_status_badge_text("1080p | SDR to HDR | EAC3 Atmos 5.1 | 48 kHz")
        bar.position_over_area(QRect(0, 0, 460, 400))
        app.processEvents()
        assert bar.width() <= 460, (
            f"FloatingControlBar overflowed 460px narrow area: width={bar.width()}, "
            f"minSizeHint={bar.minimumSizeHint()}"
        )
        assert bar.status_badge.geometry().right() < bar.width()
    finally:
        bar.close()


def test_r2_mainwindow_control_bar_fits_media_stack_with_playlist_open(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = store.load()
    cfg.interface.remember_window = False
    cfg.interface.playlist_visible = False

    win = MainWindow(store, cfg)
    try:
        win.resize(840, 520)
        win.show()
        app.processEvents()
        win.toggle_playlist()
        win.splitter.setSizes([540, 300])
        win.control_bar.set_status_badge_text("1080p | SDR to HDR | EAC3 5.1 | 48 kHz")
        win._reposition_floating_overlays()
        app.processEvents()
        assert win.control_bar.width() <= win.media_stack.width(), (
            f"control_bar ({win.control_bar.width()}px) overflowed media_stack "
            f"({win.media_stack.width()}px) with playlist open at 760px window width"
        )
    finally:
        win.close()
        app.processEvents()
        win.db.close()
