# Third-Party Notices — RVL

RVL is licensed under the **GNU General Public License v3.0 (GPLv3)** (see `LICENSE`).
It bundles and dynamically links or invokes the following open-source libraries, CLI tools, and shaders:

## Source code for the GPL and LGPL parts
RVL ships unmodified builds made by the projects below. The exact source for each version is here:

| Shipped file | Version | Source | Build recipe |
| --- | --- | --- | --- |
| `libmpv-2.dll` | mpv `v0.42.0-248-g97f1d5071` | [mpv at 97f1d50712](https://github.com/mpv-player/mpv/tree/97f1d50712) | [shinchiro/mpv-winbuild-cmake 20261204](https://github.com/shinchiro/mpv-winbuild-cmake/releases/tag/20261204) |
| `ffmpeg.exe` | FFmpeg 9.1 (Gyan.dev full build) | [ffmpeg-9.1.tar.xz](https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz) | [GyanD/codexffmpeg 9.1](https://github.com/GyanD/codexffmpeg/releases/tag/9.1); `ffmpeg.exe -version` lists every build flag |
| Qt 6 and PySide6 DLLs | 6.12.1 | [Qt 6.12.1](https://download.qt.io/official_releases/qt/6.12/6.12.1/single/), [Qt for Python](https://download.qt.io/official_releases/QtForPython/pyside6/) | Official PyPI wheels |
| PyAV and its FFmpeg DLLs | 19.0.2 | [PyAV v19.0.2](https://github.com/PyAV-Org/PyAV/releases/tag/v19.0.2) | Official PyPI wheel |

The Qt DLLs are separate files next to `RVL.exe`, so you can replace them with your own build. If a link stops working,
please [open an issue](https://github.com/bhukyakiranugec110/RVL/issues).

## Core Playback, Encoding & Media Libraries
- **mpv / libmpv (`libmpv-2.dll`)** — GPLv2+ / LGPLv2.1+ (Windows GPL build from `shinchiro/mpv-winbuild-cmake`, `mpv v0.42.0-248-g97f1d5071`). https://mpv.io/
- **FFmpeg (`bin/ffmpeg.exe`, `bin/ffprobe.exe`, statically linked `libav*` inside `libmpv-2.dll`)** — GPLv3 (`Gyan.dev` FFmpeg 9.1 full GPL build + `N-129488`). https://ffmpeg.org/
- **libplacebo** — LGPLv2.1+ (Vulkan / Direct3D 11 GPU video renderer, HDR tone-mapping, 3D LUT, and GLSL shader pipeline). https://libplacebo.org/
- **libass** — ISC License (ASS/SSA/SRT subtitle rendering). https://github.com/libass/libass
- **libbluray & libdvdnav / libdvdread** — LGPLv2.1+ / GPLv2+ (Local Blu-ray and DVD ISO/folder playback).

## UI & Python Runtime
- **Python 3.12** — PSF License. https://www.python.org/
- **PySide6 / Qt 6** — LGPLv3 / GPLv3. https://www.qt.io/
- **python-mpv** — GPLv2+ / AGPLv3+ / LGPLv2.1+. https://github.com/jaseg/python-mpv
- **Pillow** — HPND License. https://python-pillow.org/
- **NumPy** — BSD-3-Clause License. https://numpy.org/
- **PyAV** — BSD-3-Clause License. https://github.com/PyAV-Org/PyAV
- **charset-normalizer** — MIT License. https://github.com/jawah/charset_normalizer
- **comtypes** — MIT License. https://github.com/enthought/comtypes
- **winrt (`winrt-runtime`, `winrt-Windows.*`)** — MIT License.

## Offline AI Runtime (bundled) and Models (optional downloads)
- **faster-whisper** — MIT License (CTranslate2 inference engine for Whisper models). https://github.com/SYSTRAN/faster-whisper
- **CTranslate2** — MIT License. https://github.com/OpenNMT/CTranslate2
- **ONNX Runtime** — MIT License. https://github.com/microsoft/onnxruntime
- **Silero VAD** — MIT License. https://github.com/snakers4/silero-vad
- **Tokenizers** — Apache-2.0 License. https://github.com/huggingface/tokenizers
- **SentencePiece** — Apache-2.0 License. https://github.com/google/sentencepiece
- **Whisper Models (Systran CTranslate2)** — MIT License (`https://huggingface.co/Systran`).
- **NLLB-200 Distilled 600M (Meta AI / CTranslate2 INT8)** — **not included in RVL**; an optional download that the user starts. CC-BY-NC-4.0, non-commercial use only (`https://huggingface.co/JustFrederik/nllb-200-distilled-600M-ct2-int8`).

## Bundled GLSL Shaders (`shaders/`) and HRTF Dataset (`assets/hrtf/`)
- **MIT KEMAR HRTF SOFA (`assets/hrtf/mit_kemar_normal_pinna.sofa`)** — Copyright (c) 1994 MIT Media Laboratory (Bill Gardner and Keith Martin); provided free of charge for any use with attribution.
- **RVL GPU NLMeans (`rvl_nlmeans.glsl`), Sharpen (`rvl_sharpen.glsl`), Color Correction (`rvl_color.glsl`), & HDR/Dynamic Range Boost (`rvl_hdr_boost.glsl`)** — GPLv3, RVL Contributors.
- **AMD FidelityFX Super Resolution (`FSR.glsl`)** — MIT License, Copyright (c) 2021-2024 Advanced Micro Devices, Inc.; mpv GLSL port by agyild.
- **NVIDIA Image Scaling (`NVScaler.glsl`)** — MIT License, Copyright (c) 2022 NVIDIA CORPORATION & AFFILIATES; mpv GLSL port by agyild.
- **FSRCNNX (`FSRCNNX_x2_8-0-4-1.glsl`)** — GPLv3, `igv/FSRCNN-TensorFlow` (`shaders/licenses/LICENSE_FSRCNNX.txt`).
- **ArtCNN (`ArtCNN_C4F16.glsl`)** — MIT License, `Artoriuz/ArtCNN` (`shaders/licenses/LICENSE_ArtCNN.txt`).
- **Anime4K v4.0 (`Anime4K_*.glsl`)** — MIT License, `bloc97/Anime4K` (`shaders/licenses/LICENSE_Anime4K.txt`).
- **KrigBilateral (`KrigBilateral.glsl`)**, **SSimSuperRes (`SSimSuperRes.glsl`)**, **SSimDownscaler (`SSimDownscaler.glsl`)** — LGPLv3, Shiandow / igv.
