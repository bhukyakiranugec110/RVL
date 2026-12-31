# RVL

A high-fidelity, strictly offline **Windows 10/11** desktop media player built with **Python 3.12**, **PySide6 (Qt 6)**, **libmpv (`vo=gpu-next` + `libplacebo`)**, **PyAV**, and bundled **GPL FFmpeg**.

## Download

- **[Download RVL v0.6.0 (`update.exe`, 242 MB)](https://github.com/bhukyakiranugec110/RVL/releases/latest/download/update.exe)** — direct download (always points to the latest release)
- **[All Releases & Checksums (`SHA256SUMS.txt`)](https://github.com/bhukyakiranugec110/RVL/releases)**
- **Platform:** Windows 10 / 11 (64-bit)
- **SHA-256 (`v0.6.0 update.exe`):** `B693415869E9F0F79C6D9EBBE126DB31617F585F946DADA6452923335F33DE79`

> **Note:** `update.exe` is an unsigned self-contained updater — Windows SmartScreen may show a warning on first run (**More info → Run anyway**). You can verify integrity against `SHA256SUMS.txt` on the Releases page.

## Feedback & Bug Reports

Have feedback, a bug report, or a feature request?
- **Email:** [rvlmediaplayer@gmail.com](mailto:rvlmediaplayer@gmail.com)
- **GitHub Issues:** [github.com/bhukyakiranugec110/RVL/issues](https://github.com/bhukyakiranugec110/RVL/issues)

---

## RVL vs VLC Comparison

| Feature / Aspect | RVL (`v0.6.0`) | VLC (`3.x`) |
| --- | --- | --- |
| **Rendering & HDR Engine** | 🟢 `libmpv` + `libplacebo` (`gpu-next`, D3D11/Vulkan), native HDR10/HLG/DV passthrough & calibrated tone-mapping | Basic HDR support; noticeably dimmer/flatter HDR tone-mapping |
| **Auto Display Profiling** | 🟢 Reads EDID + DisplayConfig ACI2 + DXGI + offline `panels_db.json` (10 verified panels, auto gamut/nits/contrast/WCG detection) | None (manual only) |
| **Tone-Mapping Curves** | 🟢 12 curves (`bt.2390`, `spline`, `bt.2446a`, `st2094-40`, `st2094-10`, `hable`, `mobius`, `reinhard`, etc.) with one-line descriptions | Basic fixed tone-mapping |
| **GPU Upscaling & Shaders** | 🟢 Built-in `FSR`, `FSRCNNX`, `ArtCNN`, `Anime4K`, `NVScaler`, `SSimSuperRes`, `SSimDownscaler`, `KrigBilateral`, `.cube` 3D LUTs | None built-in |
| **Color Correction & Looks** | 🟢 Live exposure, filmic contrast, vibrance, adaptive DR, shadows/highlights, temp/tint, RGB gains, named presets & saved looks | Basic brightness/contrast/hue/saturation sliders |
| **Black-Bar Crop Detection** | 🟢 Background `ffmpeg cropdetect` inside encoded bars, `Auto Remove Black Bars`, custom saved ratio menus | Manual crop ratios only |
| **Virtual Surround (Headphones)** | 🟢 Real-time binaural HRTF 5.1/7.1 (`sofalizer` + bundled MIT KEMAR + custom `.sofa`), room externalization, LFE 110 Hz LPF | Basic stereo downmix / Dolby Headphone (legacy) |
| **Equalizer & Audio DSP** | 🟢 32-bit float chain, 20-band ISO / 10-band VLC EQ (optional 2-Pass), auto headroom, compressor, DRC, dialogue boost, virtual bass, M/S widener / BS2B, `soxr` resampler, `-0.8 dBTP` true-peak limiter | 10-band EQ (2-Pass), basic compressor & spatializer |
| **Bit-Perfect Audio** | 🟢 WASAPI Exclusive mode + HDMI bitstream passthrough (`AC-3`, `E-AC-3`, `DTS`, `DTS-HD`, `TrueHD`) | WASAPI output; limited bit-perfect isolation |
| **Music View & Synced Lyrics** | 🟢 Adaptive Music/Video UI, Liquid Glass design, waveform seekbar, album-art backdrop, synced lyrics with duet alignment & Lyrics Focus mode, mini player | Minimal audio UI; no built-in synced lyrics |
| **Subtitles** | 🟢 Light-yellow default, `Ctrl+Wheel` resize (text & PGS/VobSub image subs via `sub-scale`), DPI/letterbox-aware drag, HDR peak cap, dual subtitles, encoding detection | Good subtitle support + online download extension |
| **Offline AI Subtitles** | 🟢 Optional `faster-whisper` transcription & `NLLB-200` offline translation (zero cloud APIs) | None built-in |
| **Diagnostics (Stats for Nerds)** | 🟢 Full 2-column live HUD (`Ctrl+Shift+I`, **305 fields** across 12 sections: peak/RMS/crest/clip, display profiler, HDR meta, DSP path, CPU/RAM) + live bitrate popup | Basic Codec/Statistics dialog |
| **Built-in Media Tools** | 🟢 Trim (`I`/`O`), Convert Queue (NVENC/QSV/AMF), Extract Audio, Frame Compare (`PSNR`/`SSIM`), Screen/Webcam Recording | Basic Convert/Stream & Record |
| **Library & Seek Previews** | 🟢 SQLite library, watched folders, favorites, Continue Watching, hover keyframe/sprite thumbnails | Basic media library; no hover seek thumbnails |
| **UI & Windows 11 Integration** | 🟢 Dark Windows 11 Acrylic/Mica glass + optional iOS Liquid Glass video style, SMTC, Taskbar progress & buttons, Jump Lists, Touch Mode | Classic Win32 UI |
| **Privacy** | 🟢 100% offline by design (no telemetry, no network playback, no online lookups) | Offline by default (optional network/metadata fetches) |
| **App Size (Installed)** | `566.1 MB` (`242.4 MB` updater; optional AI pack excluded) | 🟢 `~160–180 MB` |
| **Cold Launch / Idle RAM** | `2.43 s` cold launch / `109.3 MB` idle RAM | 🟢 Faster (~0.3–0.5 s) / lower RAM |
| **Streaming & Casting** | None (offline-only by design) | 🟢 HTTP/RTSP/HLS/Chromecast/DLNA |
| **DVD / Blu-ray Interactive Menus** | Not supported (direct title playback only) | 🟢 Full DVD & basic Blu-ray menu support |
| **Platforms** | Windows 10/11 (64-bit) only | 🟢 Windows, macOS, Linux, Android, iOS |
| **Code Signing / Adoption** | Unsigned updater (SHA-256 provided); new project | 🟢 Signed & battle-tested worldwide |

---

## Everything RVL Does

### 1. Video, HDR & Display Engine
- **Engine:** Native child HWND (`wid`) embedding with `vo=gpu-next` (`libplacebo`, Direct3D 11 default, Vulkan fallback) and selectable GPU adapter, supporting up to **8K** (`7680×4320` HEVC) playback and `0.25×`–`4×` speed (up to `16×` in Preferences) with pitch correction.
- **Auto Display Profiler (`display_profiler.py`):** Detects each monitor live (updates automatically when dragged across screens) using Windows `DisplayConfig` (`DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2` with v1 fallback), registry EDID parsing (CIE 1931 polygon gamut coverage for sRGB / DCI-P3 / AdobeRGB / NTSC, bit depth, physical size, CTA-861/DisplayID HDR luminance), `IDXGIOutput6::GetDesc1`, and offline `assets/panels_db.json` (10 verified LG, BOE, AUO, Innolux, and Samsung OLED panels). Distinguishes true HDR from Windows 11 24H2 WCG/ACM.
- **HDR & Tone-Mapping:** Native HDR10 / HDR10+ / HLG / Dolby Vision P5/P8 passthrough when Windows **Use HDR** is ON, or calibrated `libplacebo` tone-mapping when OFF. Supports **12 tone-mapping curves** with one-line descriptions in every dropdown, panel presets (`IPS Clarity Cinema`, `VA Deep Contrast`, `OLED Pure Cinema`, `Mini-LED Halo-Safe`), viewing-room targets (`Dark` / `Normal` / `Bright`), `Cinema Motion (smooth_24p)`, film-grain-safe debanding, and SDR-to-HDR PQ guard (never emits bogus PQ on SDR-only panels).
- **Upscaling, Denoising & Color:** Built-in `FSR`, `FSRCNNX`, `ArtCNN`, `Anime4K` (A/B/C), `NVScaler`, `SSimSuperRes`, `SSimDownscaler`, `KrigBilateral`, custom GLSL shader folder & chain editor, GPU `rvl_nlmeans.glsl` noise reduction (keeps hardware decode active, or `hqdn3d` CPU fallback), `rvl_color.glsl`, `rvl_hdr_boost.glsl`, `rvl_sharpen.glsl`, iGPU 4K fast-path auto-bypass, hardware screen backlight control, `.cube` 3D LUT + display calibration `target-lut`, 12 calibrated built-in color profiles (neutral **`Original / Reference`** default), and custom saved looks.
- **Smart Black-Bar Crop Detection:** Background `ffmpeg cropdetect` samples multiple points per file (cached per file), computes ratios inside the true picture area (not the encoded black bars), offers **`Auto Remove Black Bars`**, **`Fill Screen`**, customizable crop ratio presets, and notifies `"Already this shape"` when a ratio matches within 2%.

### 2. Audio DSP & Cinema Sound Engine
- **32-Bit Float Pipeline:** Full multichannel decoding (`AC-3`, `E-AC-3`, `DTS`, `DTS-HD`, `TrueHD`, `AAC 5.1`, `FLAC 5.1`) → DC/subsonic high-pass (`28 Hz` default) → Spatializer → EQ + automatic pre-amp headroom → optional Compressor / DRC / Dialogue boost / Virtual Bass → `soxr` sinc resampler → final `-0.8 dBTP` true-peak brickwall limiter.
- **Spatial & Cinema Audio:** Real-time binaural **Virtual 5.1/7.1 Cinema** (`sofalizer` with bundled MIT KEMAR or custom `.sofa` BRIR/HRTF files), 110 Hz low-passed LFE mixing, diffuse-field KEMAR tuning, symmetric early room externalization, dialogue boost (discrete center `FC` on 5.1/7.1 or calibrated stereo `dialoguenhance`), cinema dynamic modes (`Theatrical`, `Laptop Cinema`, `Night Whisper`), and missing-fundamental **Virtual Bass** (`Headphones` and `85 Hz`-protected `Laptop Speakers`).
- **Equalizer & Profiles:** Default **20-band ISO** (also **10-band VLC / ISO**) with optional **2-Pass**, log-frequency interpolation across band modes, built-in presets, **`RVK`**, **`Music Hi-Fi`**, **`Regular Video`**, Smart Auto EQ by content type, custom JSON profile import/export, Bass/Treble, symmetric L/R balance, M/S Stereo Widener / BS2B crossfeed, stereo/mono/left/right/reverse channel modes, and live `lavfi-complex` audio visualizations (`Spectrum`, `Waveform`, `Vectorscope`, `CQT`).
- **Bit-Perfect & Endpoint Awareness:** WASAPI Exclusive mode bypassing DSP & OS mixer, HDMI bitstream passthrough, automatic Bluetooth A2DP jitter buffering (`0.35 s`) and endpoint-aware **Headphones (BT/AUX)** vs **Speakers** profiles with manual override.

### 3. Music Player & Synced Lyrics
- **Adaptive Dual UI:** Automatically switches between Video Player and **Music Player** ("Liquid Glass" aesthetic over a drifting album-art blurred backdrop, cover/vinyl toggle, waveform seekbar, Up Next queue dock with reordering, and floating Mini Player).
- **Synced Lyrics:** Reads embedded and sidecar `.lrc` / synced lyrics with smooth auto-scroll, click-to-seek, ±0.5s sync offset pills, clean **duet alignment** (`v1:`/`v2:` tags stripped and aligned left/right), and a full-window **Lyrics Focus** mode.

### 4. Subtitles & Optional Offline AI Pack
- **Styling & Interaction:** Light-yellow default captions, live **drag-to-reposition** using DPI- and letterbox-aware `osd-dimensions` hitboxes (with hover `SizeVerCursor` cue and 1:1 tracking), **`Ctrl+Wheel` resizing** for both text subtitles (`sub-font-size`) and Blu-ray image subtitles (`PGS`/`VobSub` via `sub-scale`), HDR subtitle peak luminance cap (`203 nits` default, `100–400 nits`), black-bar placement (`sub-use-margins`), dual subtitles, encoding auto-detection (`UTF-8`/`UTF-16`/`charset-normalizer`), and conversion for `.sub` (MicroDVD/SubViewer), `.smi` (SAMI), and `.ttml`/`.dfxp`.
- **Optional Offline AI Pack (`faster-whisper` + `NLLB-200`):** Excluded from the base bundle to keep installs compact. When installed separately, supports local HuggingFace download or disk import, batch `.srt`/`.vtt` transcription, Whisper Translate-to-English, live ahead-of-playhead transcription, offline NLLB translation as dual subtitles, and an inline cue editor.

### 5. Telemetry, Tools, Library & Windows 11 Integration
- **Full Stats for Nerds (`Ctrl+Shift+I`):** Adaptive 2-column translucent glass HUD displaying **305 live telemetry fields across 12 sections** (Media & Container, Video Stream & Decoder, Timing/Drops/Sync, Display Profiler & Hardware, HDR/Colorimetry/Picture, Renderer/GPU/Shaders, Subtitles, Selected Audio Track, Audio Output & WASAPI, Audio DSP/EQ & live `@peak:astats` Peak/RMS/Crest/Clip meters, Cache/Demuxer, and Win32 Process/System CPU & RAM) — plus a compact status badge popup with live **video and audio output bitrates**.
- **Built-in FFmpeg Tools:** Lossless/re-encoded Trim (`I`/`O`), Convert Queue with NVENC/QSV/AMF auto-detection, Extract Audio, interactive **Frame Comparison** (Wipe / Difference / Heatmap / Blink + `PSNR`/`SSIM`), and Windows Screen/Webcam Recording (`ddagrab` / `gdigrab` / `dshow`).
- **Library & Privacy:** Strictly offline (no HTTP/HTTPS/RTSP/ytdl/telemetry), SQLite library (watched folders, search, sort, favorites, unwatched filter, Continue Watching, history, per-file settings), fast in-process **PyAV** stream probing, seek-bar hover thumbnails/sprite previews, multi-tab playlists, PiP mini-window, multi-window spawn (`Ctrl+N`) with sibling auto-pause/mute, **Private Mode**, portable mode (`portable.txt`), and local `.zip` backup/restore.
- **Windows 10/11 Integration:** Default **Acrylic** backdrop (`Acrylic` / `Mica` / `None` + optional iOS Liquid Glass video style), `ITaskbarList3` progress & thumb buttons, WinRT SMTC, Jump Lists, Toast notifications, Touch Mode, and rebindable hotkeys & mouse actions with conflict detection.

---

## Keyboard Shortcuts (Defaults, Rebindable in Preferences)
- `Space` Play/Pause | `S` Cycle Subtitle Track | `N` / `P` Next / Previous | `I` / `O` Trim In / Out
- `Left`/`Right` ±10s (`Shift` ±3s, `Alt` ±30s, `Ctrl` ±1m) | `[` / `]` / `=` Speed | `W` / `E` Frame Step | `Shift+H` Cycle HDR Mode | `Ctrl+Shift+I` Stats for Nerds
- `Up`/`Down` Volume | `M` Mute | `A` / `V` / `Shift+V` Cycle Audio / Primary Sub / Secondary Sub (`Shift+A` Aspect Ratio)
- `G`/`H` Subtitle Delay ±10 ms | `J`/`K` Audio Delay ±10 ms | `Shift+S` Snapshot
- `F` Fullscreen | `Ctrl+Shift+P` PiP | `Ctrl+L` Playlist | `Ctrl+Shift+L` Library | `Ctrl+Shift+T` Touch Mode
- `Ctrl+E` Effects | `Ctrl+I` Media Info | `Ctrl+J` Track Sync | `Ctrl+Shift+A` AI Subtitles | `Ctrl+Shift+C` Frame Compare | `Ctrl+N` New Window

## Portable Mode & Data Backup
- **Portable Mode:** Place an empty `portable.txt` next to `RVL.exe` (or in the repo root during dev). All settings (`config.json`), resume data (`resume.json`), SQLite DB (`rvl.db`), thumbnails, sprites, and AI models are stored in `./data` beside the executable, and Windows Registry writes / Jump List registration are skipped.
- **Local Sync & Backup:** Point **Data Storage Folder** to a synced folder (e.g., OneDrive/Dropbox) in **Preferences**, or use **Export / Import Local Backup (.zip)** for offline backup.

## Build & Run (Development)
```powershell
# 1. Create venv & install core dependencies (add ,ai for optional offline AI pack)
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

# 2. Ensure libmpv-2.dll and ffmpeg.exe are in bin\ and shaders in shaders\
# 3. Run RVL (supports --enqueue <file> to queue in active playlist)
.venv\Scripts\python.exe -m rvl

# 4. Run full automated test suite (85 / 85 passing in v0.6.0)
.venv\Scripts\python.exe -m pytest -v tests
```

## Packaging (.exe, Updater, Installer, MSIX)
```powershell
# Build PyInstaller onedir exe, RVL-Setup.exe, standalone update.exe, and SHA256SUMS.txt (zero .zip archives)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_release.ps1

# Stage MSIX package layout (and build .msix if Windows SDK makeappx.exe is installed)
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\msix\build_msix.ps1
```
Outputs in `dist\`:
- `dist\RVL\RVL.exe` (PyInstaller onedir bundle — `566.1 MB` total including `bin\ffmpeg.exe`, `libmpv-2.dll`, `shaders\`, `assets\`, `THIRD_PARTY_NOTICES.md`)
- `dist\update.exe` (Standalone self-contained updater executable, `242.4 MB`, also copied to your `Downloads` folder)
- `dist\RVL-Setup.exe` (Native Windows Setup wizard / uninstaller)
- `dist\SHA256SUMS.txt` (Published SHA-256 checksums for built artifacts)
- `installer\RVL.iss` (Inno Setup 6 script with file-association checkboxes and Explorer `'Play with RVL'` / `'Add to RVL playlist'` context menu verbs; compiled if `ISCC.exe` is installed)
- `packaging\msix\AppxManifest.xml` & `build\msix_stage\` (MSIX staging & manifest for `makeappx.exe`)
