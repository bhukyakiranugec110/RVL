import locale
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = str(ROOT / "bin")
os.environ["LC_NUMERIC"] = "C"
locale.setlocale(locale.LC_NUMERIC, "C")
os.environ["PATH"] = BIN_DIR + os.pathsep + os.environ.get("PATH", "")
os.add_dll_directory(BIN_DIR)

import mpv  # noqa: E402

p = mpv.MPV(vo="gpu-next", ao="wasapi", ytdl=False, config=False, load_scripts=False)
print("mpv_version:", p.mpv_version)
print("ffmpeg_version:", p.ffmpeg_version)
print("libass_version:", p._get_property("libass-version"))

opts = [
    "vo", "gpu-api", "gpu-context", "hwdec", "hwdec-codecs",
    "target-colorspace-hint", "target-colorspace-hint-mode",
    "tone-mapping", "tone-mapping-param", "tone-mapping-max-boost",
    "hdr-compute-peak", "hdr-peak-decay-rate", "hdr-scene-threshold-low",
    "hdr-scene-threshold-high", "gamut-mapping-mode", "target-peak",
    "target-trc", "target-prim", "icc-profile", "icc-profile-auto",
    "icc-contrast", "libplacebo-opts", "scale", "cscale", "dscale",
    "tscale", "correct-downscaling", "linear-downscaling", "sigmoid-upscaling",
    "glsl-shaders", "glsl-shader", "deband", "deband-iterations",
    "deband-threshold", "deband-range", "deband-grain", "sharpen",
    "deinterlace", "video-sync", "interpolation", "brightness", "contrast",
    "saturation", "gamma", "hue", "video-unscaled", "video-aspect-override",
    "video-crop", "video-rotate", "video-flip", "vf", "ao", "audio-device",
    "audio-device-list", "audio-exclusive", "audio-spdif", "audio-channels",
    "audio-pitch-correction", "gapless-audio", "replaygain",
    "replaygain-preamp", "replaygain-clip", "af", "audio-delay", "volume",
    "volume-max", "mute", "sub-auto", "sub-file-paths", "sub-font",
    "sub-font-size", "sub-color", "sub-border-color", "sub-border-size",
    "sub-delay", "sub-visibility", "dvd-device", "bluray-device",
    "demuxer-lavf-o", "stream-lavf-o", "ytdl", "load-scripts", "config",
    "ab-loop-a", "ab-loop-b", "keep-open", "save-position-on-quit",
    "hr-seek", "osd-level", "hwdec-current", "video-params",
    "audio-params", "audio-out-params", "video-zoom", "video-pan-x",
    "video-pan-y", "panscan", "ontop", "fullscreen", "window-scale",
    "protocol-whitelist",
]

for o in opts:
    try:
        info = p._get_property(f"option-info/{o}")
        t = info.get("type")
        dv = info.get("default-value")
        ch = info.get("choices")
        print(f"OPT {o}: type={t} default={dv!r} choices={ch}")
    except Exception:
        try:
            val = p._get_property(o)
            print(f"PROP {o}: type={type(val).__name__}")
        except Exception as e2:
            print(f"MISSING {o}: {e2}")

prop_list = p.property_list
print("Total properties:", len(prop_list))
for name in sorted(prop_list):
    if any(k in name for k in ("tone-map", "hdr", "gamut", "colorspace", "protocol", "whitel", "flip", "rotate", "crop", "aspect", "spdif", "exclusive", "placebo", "gpu", "d3d")):
        print("  MATCH:", name)

p.terminate()
