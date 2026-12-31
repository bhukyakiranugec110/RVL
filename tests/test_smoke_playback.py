from pathlib import Path
import time

from rvl.config.settings import AppConfig
from rvl.engine.dll_loader import prepare_mpv_environment
from rvl.engine.option_mapper import apply_quality_profile_to_config, build_mpv_options

ROOT = Path(__file__).resolve().parent.parent
TEST_MEDIA = ROOT / "test_media"


def test_libmpv_offline_and_sample_clips() -> None:
    dll_dir = prepare_mpv_environment()
    assert dll_dir is not None and (dll_dir / "libmpv-2.dll").is_file()

    import mpv

    cfg = AppConfig()
    player = mpv.MPV(
        vo="null",
        ao="null",
        ytdl=False,
        config=False,
        load_scripts=False,
        load_unsafe_playlists=False,
        volume_max=200.0,
    )
    player["demuxer-lavf-o"] = {"protocol_whitelist": "file,crypto,data,pipe,fd,bluray,dvd"}
    player["stream-lavf-o"] = {"protocol_whitelist": "file,crypto,data,pipe,fd,bluray,dvd"}

    try:
        assert player._get_property("ytdl") is False
        assert player._get_property("demuxer-lavf-o")["protocol_whitelist"] == "file,crypto,data,pipe,fd,bluray,dvd"

        # Play generated test clips if present
        sample = TEST_MEDIA / "sample_testsrc.mp4"
        if sample.is_file():
            player.play(str(sample))
            player.wait_for_property("duration", lambda v: v is not None and v > 0, timeout=5.0)
            assert (player._get_property("duration") or 0) > 0

        # Apply Ultra profile options cleanly
        apply_quality_profile_to_config(cfg, "ultra")
        opts = build_mpv_options(cfg, ROOT / "shaders")
        assert len(opts["glsl-shaders"]) >= 3
    finally:
        player.terminate()
