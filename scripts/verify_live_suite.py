import sys
import time
from pathlib import Path

t0 = time.perf_counter()
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rvl.config.settings import ConfigStore
from rvl.engine.dll_loader import prepare_mpv_environment
from rvl.engine.option_mapper import apply_quality_profile_to_config

prepare_mpv_environment()
from rvl.ui.main_window import MainWindow

app = QApplication([])
store = ConfigStore(ROOT / "test_media" / "_tmp_cfg")
cfg = store.load()
win = MainWindow(store, cfg)
win.show()
cold_start = time.perf_counter() - t0
print(f"COLD_START_SEC={cold_start:.3f}")

MEDIA = ROOT / "test_media"
results: list[dict] = []


def step1_testsrc_srt() -> None:
    win.open_external_targets([str(MEDIA / "sample_testsrc.mp4")], replace=True)
    QTimer.singleShot(1400, check1_and_step2)


def check1_and_step2() -> None:
    tracks = win.mpv.get_prop("track-list", []) or []
    sub_tracks = [t for t in tracks if t.get("type") == "sub"]
    win.mpv.toggle_stats()
    results.append({
        "case": "testsrc+srt",
        "pos": win.mpv.get_prop("time-pos"),
        "sub_count": len(sub_tracks),
        "stats_visible": win.mpv.stats_visible,
    })
    win.mpv.toggle_stats()

    # Switch to Ultra profile (ArtCNN + KrigBilateral + SSimSuperRes + SSimDownscaler) and play HDR10
    apply_quality_profile_to_config(win.config, "ultra")
    win.mpv.apply_config(win.config)
    win.open_external_targets([str(MEDIA / "sample_hdr10_hevc.mp4")], replace=True)
    QTimer.singleShot(1800, check2_and_step3)


def check2_and_step3() -> None:
    vp = win.mpv.get_prop("video-params", {}) or {}
    shaders = win.mpv.get_prop("glsl-shaders", []) or []
    results.append({
        "case": "hdr10+ultra_shaders",
        "pos": win.mpv.get_prop("time-pos"),
        "hwdec": win.mpv.get_prop("hwdec-current"),
        "gamma": vp.get("gamma"),
        "primaries": vp.get("primaries"),
        "shader_count": len(shaders),
        "hdr_banner_visible": win.hdr_banner.isVisible(),
    })

    # Switch to Balanced and play 4K60 10-bit HEVC HDR10
    apply_quality_profile_to_config(win.config, "balanced")
    win.mpv.apply_config(win.config)
    win.open_external_targets([str(MEDIA / "sample_4k60_hevc_hdr10.mkv")], replace=True)
    QTimer.singleShot(2000, check3_and_step4)


def check3_and_step4() -> None:
    vp = win.mpv.get_prop("video-params", {}) or {}
    results.append({
        "case": "4k60_hevc_hdr10",
        "pos": win.mpv.get_prop("time-pos"),
        "w": vp.get("w"),
        "h": vp.get("h"),
        "hwdec": win.mpv.get_prop("hwdec-current"),
        "drops": win.mpv.get_prop("vo-drop-frame-count"),
    })

    # Bit-perfect FLAC 24/96
    apply_quality_profile_to_config(win.config, "bit_perfect")
    win.mpv.apply_config(win.config)
    win.open_external_targets([str(MEDIA / "sample_lossless_24_96.flac")], replace=True)
    QTimer.singleShot(1400, check4_and_step5)


def check4_and_step5() -> None:
    ap = win.mpv.get_prop("audio-params", {}) or {}
    results.append({
        "case": "flac_24_96_bitperfect",
        "pos": win.mpv.get_prop("time-pos"),
        "audio_view_active": win.media_stack.currentWidget() is win.audio_view,
        "samplerate": ap.get("samplerate"),
        "audio_exclusive": win.mpv.get_prop("audio-exclusive"),
        "volume": win.mpv.get_prop("volume"),
        "title_lbl": win.audio_view.title_lbl.text(),
    })

    # FFV1 10-bit 4:4:4
    win.open_external_targets([str(MEDIA / "sample_lossless_ffv1.mkv")], replace=True)
    QTimer.singleShot(1400, check5_and_finish)


def check5_and_finish() -> None:
    vp = win.mpv.get_prop("video-params", {}) or {}
    results.append({
        "case": "ffv1_10bit_444",
        "pos": win.mpv.get_prop("time-pos"),
        "pixelformat": vp.get("pixelformat"),
        "codec": win.mpv.get_prop("video-codec"),
    })
    for r in results:
        print("RESULT:", r)
    win.close()
    app.quit()


QTimer.singleShot(100, step1_testsrc_srt)
app.exec()
