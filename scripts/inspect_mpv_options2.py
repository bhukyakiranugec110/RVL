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
print("protocols:", p._get_property("protocol-list"))
for k in [
    "d3d11-output-csp",
    "d3d11-output-format",
    "d3d11-output-mode",
    "hdr-reference-white",
    "target-colorspace-hint-strict",
    "audio-spdif",
    "screenshot-directory",
    "screenshot-format",
    "demuxer-lavf-o",
    "stream-lavf-o",
    "icc-force-contrast",
]:
    try:
        print(k, "->", p._get_property("option-info/" + k))
    except Exception as e:
        print(k, "ERROR:", e)

p.set_option("demuxer-lavf-o", {"protocol_whitelist": "file,crypto,data,pipe,fd,bluray,dvd"})
p.set_option("stream-lavf-o", {"protocol_whitelist": "file,crypto,data,pipe,fd,bluray,dvd"})
print("demuxer-lavf-o after set:", p._get_property("demuxer-lavf-o"))
print("stream-lavf-o after set:", p._get_property("stream-lavf-o"))

for name in sorted(p.property_list):
    if name.startswith(("icc-", "screenshot", "chapter", "disc", "dvd", "bluray")):
        print(" ", name)

p.terminate()
