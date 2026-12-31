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
check = [
    "sub-pos", "sub-margin-x", "sub-margin-y", "sub-back-color", "sub-shadow-offset",
    "sub-shadow-color", "sub-codepage", "secondary-sid", "secondary-sub-pos",
    "secondary-sub-visibility", "secondary-sub-delay", "alang", "slang",
    "lavfi-complex", "lut", "image-lut", "target-lut", "speed", "d3d11-adapter",
    "vulkan-device", "fs-screen", "screen", "audio-channels", "input-commands",
    "input-preprocess-wheel", "sub-ass-override", "sub-use-margins", "sub-bold",
    "sub-italic", "sub-scale", "sub-justify", "sub-align-y", "sub-align-x",
    "af", "vf", "hwdec", "demuxer-lavf-o", "stream-lavf-o",
]
for k in check:
    try:
        info = p._get_property("option-info/" + k)
        print(
            f"MPV OPT {k}: type={info.get('type')} default={info.get('default-value')!r} "
            f"min={info.get('min')} max={info.get('max')} choices={info.get('choices')}"
        )
    except Exception as e:
        print(f"MPV MISSING {k}: {e}")

for name in sorted(p.property_list):
    if any(w in name for w in ("secondary-sub", "lut", "vulkan", "screen", "d3d11-adapter", "lavfi", "sub-shadow", "sub-back")):
        print("  PROP:", name)

# Check if script-message / keybind works in python-mpv
@p.message_handler("rvl-input")
def _msg_handler(*args):
    print("MSG:", args)

p.terminate()
