# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "shaders"), "shaders"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(ROOT / "README.md"), "."),
    *collect_data_files("faster_whisper"),
    *collect_data_files("sentencepiece"),
]

binaries = [
    (str(ROOT / "bin" / "libmpv-2.dll"), "."),
    (str(ROOT / "bin" / "ffmpeg.exe"), "bin"),
    *collect_dynamic_libs("ctranslate2"),
    *collect_dynamic_libs("onnxruntime"),
]

hiddenimports = [
    "mpv",
    "av",
    "PIL",
    "PySide6.QtSvg",
    "numpy",
    "charset_normalizer",
    "comtypes",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "tokenizers",
    "sentencepiece",
    "huggingface_hub",
    "winrt.runtime",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.media",
    "winrt.windows.media.playback",
    "winrt.windows.storage",
    "winrt.windows.storage.streams",
    "winrt.windows.ui.notifications",
    "winrt.windows.data.xml.dom",
]

a = Analysis(
    [str(ROOT / "rvl" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "scipy",
        "pandas",
        "hf_xet",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtPdf",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtBluetooth",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtPositioning",
        "torch",
    ],
    noarchive=False,
)

# Qt parts that come along with PySide6 but that RVL never loads (about 45 MB).
UNUSED_QT = ("opengl32sw", "qt6quick", "qt6qml", "qt6pdf", "qt6virtualkeyboard", "qpdf", "qtvirtualkeyboardplugin")


def _needed(entry) -> bool:
    name = entry[0].replace("\\", "/").lower()
    if not name.startswith("pyside6/"):
        return True
    return "/translations/" not in name and not name.rsplit("/", 1)[-1].startswith(UNUSED_QT)


a.binaries = [e for e in a.binaries if _needed(e)]
a.datas = [e for e in a.datas if _needed(e)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="RVL",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "icons" / "rvl.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="RVL",
)
