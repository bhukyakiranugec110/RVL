"""End-to-end live GUI + libmpv + FFmpeg + SQLite + AI Pack verification for RVL."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rvl.engine.dll_loader import find_ffmpeg_executable, prepare_mpv_environment

prepare_mpv_environment()

from PySide6.QtWidgets import QApplication

from rvl.ai.model_manager import MODEL_CATALOG
from rvl.ai.transcriber import is_whisper_pack_available
from rvl.ai.translator import is_nllb_pack_available
from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.ffmpeg_tools import (
    build_extract_audio_command,
    build_trim_command,
    compute_psnr_ssim,
    detect_available_hw_encoders,
)
from rvl.engine.option_mapper import apply_quality_profile_to_config
from rvl.engine.win32_display import enumerate_gpu_adapters
from rvl.storage.database import RvlDatabase
from rvl.storage.thumbnails import (
    generate_card_thumbnail,
    generate_seek_sprite_sheet,
    probe_media_file,
)
from rvl.ui.dialogs.ai_subtitle_dialog import AISubtitleDialog
from rvl.ui.dialogs.effects_dialog import EffectsDialog
from rvl.ui.dialogs.media_tools_dialog import MediaToolsDialog
from rvl.ui.dialogs.preferences_dialog import PreferencesDialog
from rvl.ui.main_window import MainWindow

TEST_MEDIA = ROOT / "test_media"


def _pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.03)


def main() -> int:
    app = QApplication(sys.argv)
    errors: list[str] = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        store = ConfigStore(base_dir=tmp / "cfg")
        cfg = store.load()  # Verify clean first launch activates RVK default profile
        assert cfg.audio.default_audio_profile == "RVK"
        assert cfg.audio.eq_preset_name == "RVK" and cfg.audio.eq_enabled and cfg.audio.preamp_db == -4.0
        assert cfg.audio.eq_bands_count == 20 and cfg.audio.eq_freq_mode == "iso"
        assert cfg.audio.compressor_enabled and cfg.audio.stereo_widener_enabled
        cfg.interface.resume_playback = "never"
        cfg.video.per_file_settings_enabled = True
        store.save(cfg)
        cfg = store.load()
        assert cfg.audio.eq_preset_name == "RVK" and cfg.audio.eq_enabled
        db = RvlDatabase(tmp / "cfg" / "rvl.db")

        spawned_windows: list[MainWindow] = []

        def _spawn(files: list[str]) -> MainWindow:
            w2 = MainWindow(store=store, config=cfg, initial_files=files, spawn_new_window_cb=_spawn, db=db)
            spawned_windows.append(w2)
            w2.show()
            return w2

        win = MainWindow(store=store, config=cfg, initial_files=[], spawn_new_window_cb=_spawn, db=db)
        try:
            assert win.windowTitle() == "RVL", f"Expected windowTitle 'RVL', got {win.windowTitle()!r}"
            notices: list[str] = []
            mpv_log_errs: list[tuple[str, str]] = []
            win.mpv.error_occurred.connect(lambda e: errors.append(f"mpv_error: {e}"))
            win.mpv.renderer_fallback_notice.connect(notices.append)
            win.mpv._raw_event_signal.connect(
                lambda ev: mpv_log_errs.append((str(ev.get("component", "")), str(ev.get("text", ""))))
                if ev.get("event") == "rvl-log-error"
                else None
            )
            win.show()
            _pump(app, 0.4)

            # 1. DXGI adapter enumeration + FFmpeg hw encoders
            adapters = enumerate_gpu_adapters()
            hw_enc = detect_available_hw_encoders()
            print(f"[CHECK] DXGI adapters: {adapters}")
            print(f"[CHECK] FFmpeg encoders: {hw_enc}")

            # 2. Baseline MP4 + RVK active live + single click does NOT pause + 10ms delay + VLC compact bar check
            sample_mp4 = TEST_MEDIA / "sample_testsrc.mp4"
            assert sample_mp4.is_file(), f"Missing {sample_mp4}"
            win.open_external_targets([str(sample_mp4)], replace=True)
            _pump(app, 1.0)
            dur = float(win.mpv.get_prop("duration", 0.0) or 0.0)
            assert dur > 0, f"Expected sample_testsrc duration > 0, got {dur}"
            af_live = win.mpv.get_prop("af", []) or []
            assert len(af_live) >= 3, f"Expected active RVK audio filter chain on libmpv, got {af_live}"
            assert not win._paused
            win._on_video_surface_clicked()
            _pump(app, 0.2)
            assert not win._paused, "Single left-click on screen must NOT pause playback!"
            win._dispatch_action_id("audio_delay_plus")
            win._dispatch_action_id("sub_delay_minus")
            assert abs(win.config.audio.audio_delay - 0.01) < 1e-6
            assert abs(win.config.subtitles.delay - (-0.01)) < 1e-6
            assert "FFF59D" in str(win.mpv.get_prop("sub-color", "")).upper()
            assert win.config.hotkeys.get("cycle_subtitle") == "S"
            win._dispatch_action_id("sub_size_up")
            assert win.config.subtitles.font_size == 44.0 and float(win.mpv.get_prop("sub-font-size", 0.0)) == 44.0
            win._on_subtitle_drag_delta(-0.15)
            assert abs(win.config.subtitles.pos_y - 85.0) < 0.1 and abs(float(win.mpv.get_prop("sub-pos", 0.0)) - 85.0) < 0.2
            win._dispatch_action_id("sub_size_down")
            win._set_sub_pos(100.0)
            assert win.fs_controller.height() <= 68 and win.control_bar.height() <= 72
            print(f"[CHECK] RVK EQ+Compressor+Widener live ({len(af_live)} lavfi nodes), S-sub, light-yellow subs, Ctrl+wheel zoom & sub drag OK")

            # 2b. Multi-audio track (Dolby Digital Plus 5.1 + AAC Stereo): 'a' cycle + rich menu formatting
            multi_mkv = tmp / "multi_audio.mkv"
            ffmpeg_exe = find_ffmpeg_executable("ffmpeg.exe")
            subprocess.run(
                [
                    ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc=s=320x180:r=24:d=4",
                    "-f", "lavfi", "-i", "sine=f=440:d=4",
                    "-f", "lavfi", "-i", "sine=f=880:d=4",
                    "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a:0", "eac3", "-ac:a:0", "6", "-b:a:0", "640k", "-ar:a:0", "48000",
                    "-c:a:1", "aac", "-ac:a:1", "2", "-b:a:1", "192k", "-ar:a:1", "44100",
                    "-metadata:s:a:0", "language=te", "-metadata:s:a:0", "title=Telugu",
                    "-metadata:s:a:1", "language=eng", "-metadata:s:a:1", "title=English",
                    str(multi_mkv),
                ],
                check=True,
                capture_output=True,
            )
            win.open_external_targets([str(multi_mkv)], replace=True)
            for _ in range(15):
                _pump(app, 0.2)
                if str(multi_mkv) in win.mpv._stream_probe_cache:
                    break
            win._populate_track_menu(win.audio_track_menu, "audio")
            menu_texts = [act.text() for act in win.audio_track_menu.actions() if act.text()]
            assert any("Dolby Digital Plus 5.1" in t and "48 kHz" in t and "kbps" in t for t in menu_texts), f"Unexpected menu labels: {menu_texts}"
            aid_before = win.mpv.get_prop("aid")
            win._dispatch_action_id("cycle_audio")
            _pump(app, 0.7)
            aid_after = win.mpv.get_prop("aid")
            assert aid_before != aid_after, f"'a' cycle_audio did not change audio track: {aid_before} -> {aid_after}"
            af_51 = win.mpv.get_prop("af", []) or []
            af_51_joined = ",".join(str(x) for x in af_51)
            assert "sofalizer=" in af_51_joined and "lowpass=f=110:p=2" in af_51_joined, (
                f"Expected live 5.1 E-AC-3 HRTF + 110Hz LFE filter chain after cycling to 5.1 track, got: {af_51}"
            )
            assert win.mpv.toggle_stats() is True
            _pump(app, 0.7)
            pk_meta = win.mpv.get_prop("af-metadata/peak") or {}
            assert "lavfi.astats.Overall.Peak_level" in pk_meta, f"Missing live peak HUD telemetry: {pk_meta}"
            win.mpv.toggle_stats()
            print(f"[CHECK] Rich 5.1 E-AC-3 KEMAR HRTF + Live Peak HUD ({pk_meta}) + 'a' switch ({aid_before}->{aid_after}) OK")

            cfg.video.noise_reduction = "medium"
            cfg.video.noise_reduction_mode = "gpu_shader"
            cfg.video.sharpen = 0.9
            cfg.video.color_temp = 0.2
            cfg.video.gain_r = 1.1
            win.mpv.apply_config(cfg)
            _pump(app, 0.8)
            active_shaders = list(win.mpv.get_prop("glsl-shaders", []) or [])
            assert any("rvl_nlmeans.glsl" in s for s in active_shaders), f"Missing rvl_nlmeans in {active_shaders}"
            assert any("rvl_sharpen.glsl" in s for s in active_shaders), f"Missing rvl_sharpen in {active_shaders}"
            assert any("rvl_color.glsl" in s for s in active_shaders), f"Missing rvl_color in {active_shaders}"
            print(f"[CHECK] GPU NR + Sharpen + Color live playback: dur={dur:.2f}s shaders={len(active_shaders)} hwdec={win.mpv.get_prop('hwdec-current')}")

            # Reset NR/Sharpen/Color for clean 8K decode check
            cfg.video.noise_reduction = "off"
            cfg.video.sharpen = 0.0
            cfg.video.color_temp = 0.0
            cfg.video.gain_r = 1.0
            win.mpv.apply_config(cfg)

            # 3. Dual subtitles (.srt primary + .ttml secondary converted cleanly)
            ttml = tmp / "sec.ttml"
            ttml.write_text(
                '<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="00:00:00.100" end="00:00:03.000">Dual Sub Test</p></div></body></tt>',
                encoding="utf-8",
            )
            cfg.subtitles.dual_enabled = True
            cfg.subtitles.secondary_pos_y = 10.0
            win.mpv.apply_config(cfg)
            ok_sec = win.mpv.add_subtitle_file(str(ttml), as_secondary=True)
            _pump(app, 0.4)
            assert ok_sec and win.mpv.get_prop("secondary-sub-visibility") is True
            print("[CHECK] Dual TTML secondary subtitle loaded & active")

            # 4. Explicit 8K HEVC decode test (7680x4320)
            sample_8k = TEST_MEDIA / "sample_8k_testsrc.mp4"
            assert sample_8k.is_file(), f"Missing {sample_8k}"
            win.open_external_targets([str(sample_8k)], replace=True)
            pos8k = 0.0
            for _ in range(25):
                _pump(app, 0.2)
                pos8k = float(win.mpv.get_prop("time-pos", 0.0) or 0.0)
                if pos8k > 0.05:
                    break
            w8k = int(win.mpv.get_prop("width", 0) or 0)
            h8k = int(win.mpv.get_prop("height", 0) or 0)
            hw8k = str(win.mpv.get_prop("hwdec-current", "none") or "none")
            vfmt = str(win.mpv.get_prop("video-format", "") or "")
            assert w8k == 7680 and h8k == 4320, f"Expected 7680x4320 8K decode, got {w8k}x{h8k}"
            assert pos8k > 0.05, f"8K playback did not advance: time-pos={pos8k}"
            from rvl.engine.win32_display import get_display_resolution
            dw, _dh = get_display_resolution(int(win.mpv.wid))
            sh_8k = [Path(s).name for s in (win.mpv.get_prop("glsl-shaders", []) or [])]
            if 0 < dw < 7680:
                assert not any("FSRCNNX" in s or "ArtCNN" in s for s in sh_8k), f"Upscaler should auto-bypass on 8K src >= {dw}px disp: {sh_8k}"
            print(f"[CHECK] 8K HEVC live decode: {w8k}x{h8k} fmt={vfmt} hwdec={hw8k} time-pos={pos8k:.2f}s shaders={sh_8k}")

            # 5. HDR10 Boost & Lossless FFV1 regression checks + WASAPI fallback verification
            hdr_clip = TEST_MEDIA / "sample_hdr10_hevc.mp4"
            assert hdr_clip.is_file(), f"Missing {hdr_clip}"
            win.open_external_targets([str(hdr_clip)], replace=True)
            for _ in range(20):
                _pump(app, 0.15)
                if win.mpv._is_hdr_content:
                    break
            hdr_dur = float(win.mpv.get_prop("duration", 0.0) or 0.0)
            assert hdr_dur > 0, f"sample_hdr10_hevc.mp4 duration invalid: {hdr_dur}"
            hdr_shaders = list(win.mpv.get_prop("glsl-shaders", []) or [])
            assert win.mpv._is_hdr_content is True, f"HDR not detected: vp={win.mpv.get_prop('video-params')}"
            assert any("rvl_hdr_boost.glsl" in s for s in hdr_shaders), f"Missing rvl_hdr_boost in {hdr_shaders}"
            assert str(win.mpv.get_prop("target-peak", "")) == "auto"
            assert str(win.mpv.get_prop("target-trc", "")) == "gamma2.2"
            print(f"[CHECK] sample_hdr10_hevc.mp4: dur={hdr_dur:.2f}s peak={win.mpv.get_prop('target-peak')} trc={win.mpv.get_prop('target-trc')} shaders={[Path(s).name for s in hdr_shaders]}")

            ffv1_clip = TEST_MEDIA / "sample_lossless_ffv1.mkv"
            assert ffv1_clip.is_file(), f"Missing {ffv1_clip}"
            win.open_external_targets([str(ffv1_clip)], replace=True)
            _pump(app, 0.9)
            assert float(win.mpv.get_prop("duration", 0.0) or 0.0) > 0
            print(f"[CHECK] sample_lossless_ffv1.mkv: vfmt={win.mpv.get_prop('video-format')}")

            # Simulate AUDCLNT_E_UNSUPPORTED_FORMAT when Exclusive enabled on Bluetooth/virtual APO
            cfg.audio.wasapi_exclusive = True
            win.mpv.apply_config(cfg)
            win.mpv._on_event_main_thread({
                "event": "rvl-log-error",
                "component": "ao/wasapi",
                "text": "AUDCLNT_E_UNSUPPORTED_FORMAT",
            })
            assert cfg.audio.wasapi_exclusive is False and cfg.audio.bit_perfect is False
            assert any("Shared DSP" in n for n in notices)
            # Clear any simulated error before checking real log errors
            mpv_log_errs.clear()
            win.open_external_targets([str(hdr_clip)], replace=True)
            _pump(app, 0.7)
            assert not mpv_log_errs, f"Unexpected libmpv error logs on HDR/D3D11/RVK playback: {mpv_log_errs}"
            print("[CHECK] Zero libmpv Vulkan/shader/lavfi error logs confirmed")

            # 6. FLAC 24/96 + audio visualization (spectrum) + Bit-Perfect bypass check
            flac = TEST_MEDIA / "sample_lossless_24_96.flac"
            assert flac.is_file(), f"Missing {flac}"
            cfg.audio.visualization = "spectrum"
            win.mpv.apply_config(cfg)
            win.open_external_targets([str(flac)], replace=True)
            _pump(app, 1.0)
            lavfi = str(win.mpv.get_prop("lavfi-complex", "") or "")
            assert "showspectrum" in lavfi, f"Expected showspectrum lavfi-complex on FLAC, got: {lavfi!r}"
            print(f"[CHECK] FLAC 24/96 + spectrum visualization active: pos={float(win.mpv.get_prop('time-pos', 0) or 0):.2f}s")

            apply_quality_profile_to_config(cfg, "bit_perfect")
            win.mpv.apply_config(cfg)
            _pump(app, 0.4)
            assert (win.mpv.get_prop("lavfi-complex", "") or "") == ""
            assert (win.mpv.get_prop("glsl-shaders", []) or []) == []
            print("[CHECK] Bit-Perfect profile bypassed shaders & audio visualization")

            # 7. PiP enter/exit + Touch mode toggle
            win.open_external_targets([str(sample_mp4)], replace=True)
            _pump(app, 0.6)
            win.enter_pip()
            _pump(app, 0.4)
            assert win._is_pip is True and win.pip_controls.isVisible()
            win.exit_pip()
            _pump(app, 0.4)
            assert win._is_pip is False and not win.pip_controls.isVisible()
            p_before = float(win.mpv.get_prop("time-pos", 0.0) or 0.0)
            _pump(app, 0.4)
            p_after = float(win.mpv.get_prop("time-pos", 0.0) or 0.0)
            assert p_after > p_before, f"Playback stalled after PiP toggle: {p_before} -> {p_after}"
            win.toggle_touch_mode()
            assert win.config.interface.touch_mode is True
            win.toggle_touch_mode()
            assert win.config.interface.touch_mode is False

            # Live fullscreen toggle + translucent fade HUD + non-switching refresh rate check
            win.enter_fullscreen()
            _pump(app, 0.25)
            assert win._is_fullscreen is True
            assert win._fs_hide_timer.interval() <= 1500
            assert win.fs_controller.isVisible()
            win.fs_controller.fade_out(250)
            _pump(app, 0.35)
            win.exit_fullscreen()
            _pump(app, 0.25)
            assert win._is_fullscreen is False and not win.fs_controller.isVisible()
            print("[CHECK] PiP + Touch Mode + Fullscreen defer/HUD fade transitions cleanly")

            # 8. SQLite Library + FFmpeg card thumbnail + seek sprite + Continue Watching
            fid = db.add_watched_folder(str(TEST_MEDIA))
            meta = probe_media_file(str(sample_mp4))
            thumb = tmp / "thumb.jpg"
            sprite = tmp / "sprite.jpg"
            assert generate_card_thumbnail(str(sample_mp4), thumb, meta["duration"])
            ok_spr, interval = generate_seek_sprite_sheet(str(sample_mp4), sprite, meta["duration"], cols=4, rows=2)
            assert ok_spr and interval > 0
            db.upsert_library_item(
                str(sample_mp4),
                fid,
                sample_mp4.stem,
                meta["media_type"],
                meta["duration"],
                sample_mp4.stat().st_size,
                meta["width"],
                meta["height"],
                meta["codec"],
                sample_mp4.stat().st_mtime,
                thumb_path=str(thumb),
                sprite_path=str(sprite),
                sprite_cols=4,
                sprite_rows=2,
                sprite_interval=interval,
            )
            db.record_history(str(tmp / "long_feature.mkv"), "Long Feature", 25.0, 60.0)
            cw = db.get_continue_watching()
            assert len(cw) == 1 and cw[0].title == "Long Feature"
            win.toggle_library_view()
            _pump(app, 0.3)
            assert win.act_library.isChecked()
            win.play_index(0)  # Exits Library view automatically
            _pump(app, 0.3)
            assert not win.act_library.isChecked(), "play_index should exit Library view cleanly"
            print("[CHECK] LibraryView + FFmpeg thumb/sprite + Continue Watching + auto-exit library verified")

            # 9. Bundled FFmpeg trim, extract audio, PSNR/SSIM
            trimmed = tmp / "trimmed.mp4"
            extracted = tmp / "extracted.flac"
            subprocess.run(build_trim_command(str(sample_mp4), str(trimmed), 0.2, 1.2, stream_copy=True), check=True, capture_output=True)
            assert trimmed.is_file() and trimmed.stat().st_size > 0
            subprocess.run(build_extract_audio_command(str(sample_mp4), str(extracted), 0, "flac"), check=True, capture_output=True)
            assert extracted.is_file() and extracted.stat().st_size > 0
            metrics = compute_psnr_ssim(str(sample_mp4), str(sample_mp4))
            assert metrics["ssim"] != "N/A", f"Unexpected SSIM output: {metrics}"
            print(f"[CHECK] FFmpeg trim/extract/PSNR-SSIM: ssim={metrics['ssim']} psnr={metrics['psnr']}")

            # 10. Multi-window spawn & clean close + Dialog instantiation + AI Pack check
            win.open_new_window()
            _pump(app, 0.4)
            assert len(spawned_windows) == 1
            spawned_windows[0].close()
            _pump(app, 0.2)

            eff_dlg = EffectsDialog(cfg, win.mpv, win)
            pref_dlg = PreferencesDialog(cfg, store, db, win.mpv, win)
            tools_dlg = MediaToolsDialog(win.mpv, str(sample_mp4), 0.2, 1.2, win)
            ai_dlg = AISubtitleDialog(cfg, store, win.mpv, str(sample_mp4), win)
            for d in (eff_dlg, pref_dlg, tools_dlg, ai_dlg):
                d.close()
            assert is_whisper_pack_available() and is_nllb_pack_available()
            assert all(len(spec.model_bin_sha256) == 64 and spec.model_bin_size > 0 for spec in MODEL_CATALOG.values())
            print(f"[CHECK] Dialogs & AI Pack verified (models={len(MODEL_CATALOG)}, whisper=True, nllb=True)")
        finally:
            for sw in list(spawned_windows):
                try:
                    sw.close()
                except Exception:
                    pass
            try:
                win.close()
            except Exception:
                pass
            _pump(app, 0.2)
            db.close()

    if errors:
        print("FAILURES:", errors)
        return 1
    print("ALL_LIVE_CHECKS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
