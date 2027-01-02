from pathlib import Path
import os
import subprocess
import time

from PySide6.QtWidgets import QApplication

from rvl.config.settings import ConfigStore
from rvl.ui.main_window import MainWindow

ROOT = Path(__file__).resolve().parent.parent
TEST_MEDIA = ROOT / "test_media"


# A cloud machine draws without a graphics card, so only hangs matter there.
SLOW = 8.0 if os.environ.get("CI") else 1.0


def _pick_sample_media(tmp_path: Path) -> Path:
    hdr_4k = TEST_MEDIA / "sample_4k60_hevc_hdr10.mkv"
    if hdr_4k.is_file():
        return hdr_4k
    fallback = TEST_MEDIA / "sample_testsrc.mp4"
    if fallback.is_file():
        return fallback
    made = tmp_path / "sample.mkv"
    source = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=8"]
    subprocess.run([str(ROOT / "bin" / "ffmpeg.exe"), "-y", "-v", "error", *source, "-c:v", "mpeg4", str(made)], check=True)
    return made


def _run_toggle_benchmark(
    tmp_path: Path,
    *,
    start_maximized: bool,
    toggles: int = 8,
) -> list[tuple[int, bool, float, float]]:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(base_dir=tmp_path)
    cfg = store.load()
    cfg.interface.remember_window = True
    cfg.interface.window_maximized = start_maximized
    cfg.interface.window_width = 960
    cfg.interface.window_height = 540
    cfg.interface.window_x = 80
    cfg.interface.window_y = 60

    win = MainWindow(store, cfg)
    results: list[tuple[int, bool, float, float]] = []
    apply_durations_ms: list[float] = []
    orig_apply = win.mpv.apply_config

    def _tracked_apply(*args, **kwargs):
        t0 = time.perf_counter()
        try:
            return orig_apply(*args, **kwargs)
        finally:
            apply_durations_ms.append((time.perf_counter() - t0) * 1000.0)

    win.mpv.apply_config = _tracked_apply  # type: ignore[method-assign]

    try:
        win.show()
        app.processEvents()

        media = _pick_sample_media(tmp_path)
        win.open_external_targets([str(media)], replace=True)
        win.mpv.set_prop("loop-file", "inf")

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and (win._duration <= 0 or win._idle or win._position < 0.25):
            app.processEvents()
            time.sleep(0.02)
        assert win._duration > 0 and not win._idle, f"Timed out loading {media}"
        app.processEvents()
        pre_geom = win.normalGeometry() if start_maximized else win.geometry()
        apply_durations_ms.clear()

        for idx in range(toggles):
            t0 = time.perf_counter()
            win.toggle_fullscreen()
            sync_ms = (time.perf_counter() - t0) * 1000.0

            settle_deadline = time.monotonic() + 2.0
            while win._fs_transitioning and time.monotonic() < settle_deadline:
                app.processEvents()
                time.sleep(0.002)
            app.processEvents()
            settled_ms = (time.perf_counter() - t0) * 1000.0

            assert not win._fs_transitioning, f"Toggle {idx} hung in _fs_transitioning"
            assert not win.mpv._fs_transitioning, f"Toggle {idx} hung in mpv._fs_transitioning"
            results.append((idx, win._is_fullscreen, sync_ms, settled_ms))
            print(
                f"[R3][max={start_maximized}] toggle #{idx}: "
                f"fs={win._is_fullscreen} sync={sync_ms:.1f}ms settled={settled_ms:.1f}ms"
            )

            assert sync_ms < 200.0 * SLOW, f"Toggle {idx} synchronous call stalled: {sync_ms:.1f}ms >= 200ms"
            assert settled_ms < 450.0 * SLOW, f"Toggle {idx} settled drain stalled: {settled_ms:.1f}ms >= 450ms"

        assert all(d < 1000.0 * SLOW for d in apply_durations_ms), f"apply_config >1s stall detected: {apply_durations_ms}"
        assert win._is_fullscreen is False

        # Verify clean geometry / maximized state restoration
        if start_maximized:
            assert win.isMaximized()
        else:
            assert not win.isMaximized()
            assert win.geometry() == pre_geom

        assert win._menubar_host.isVisible()
        assert win.control_bar.isVisible()
        assert not win.fs_controller.isVisible()

        # Rapid back-to-back toggle race safety (enter + immediate exit before 30ms settle timer)
        win.enter_fullscreen()
        win.exit_fullscreen()
        win.enter_fullscreen()
        win.exit_fullscreen()
        race_deadline = time.monotonic() + 1.0
        while win._fs_transitioning and time.monotonic() < race_deadline:
            app.processEvents()
            time.sleep(0.005)
        app.processEvents()
        assert win._is_fullscreen is False
        assert win._fs_transitioning is False
        assert win.mpv._fs_transitioning is False
        return results
    finally:
        win.close()
        app.processEvents()
        win.db.close()


def test_r3_smooth_fullscreen_toggle_windowed_and_maximized(tmp_path: Path) -> None:
    res_norm = _run_toggle_benchmark(tmp_path / "normal", start_maximized=False, toggles=8)
    assert len(res_norm) == 8

    res_max = _run_toggle_benchmark(tmp_path / "maximized", start_maximized=True, toggles=6)
    assert len(res_max) == 6
