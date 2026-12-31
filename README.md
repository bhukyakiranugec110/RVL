# RVL

A high-fidelity, strictly offline Windows 10/11 desktop media player built with **Python 3.12**, **PySide6 (Qt 6)**, **libmpv (`vo=gpu-next` + `libplacebo`)**, and bundled **GPL FFmpeg**.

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

## Key Features

### Playback & Video Quality Engine
- **Strictly Local & Offline**: Plays local files, folders, CUE sheets, M3U/M3U8 playlists (local entries only), local DVD/Blu-ray ISO images or `VIDEO_TS`/`BDMV` folders, and local capture devices (`DirectShow` / screen recording). Network protocols (`http`, `https`, `rtsp`, `rtmp`, `ytdl`, online subtitle searches, telemetry, auto-updates) are disabled in both the UI and `libmpv`.
- **Native HDR & Color Engine**: Uses native child HWND (`wid`) embedding with `vo=gpu-next` (Direct3D 11 default, Vulkan fallback) and selectable DXGI/Vulkan GPU adapter for true HDR10, HDR10+, HLG, and Dolby Vision P5/P8 passthrough when Windows **Use HDR** is enabled, or automatic `libplacebo` tone-mapping (`BT.2390`, `spline`, `reinhard`, `mobius`, `hable`, `bt.2446a`, `st2094`) when Windows HDR is off.
- **GPU Upscaling, Denoising & Color Correction**: Includes `FSR`, `FSRCNNX`, `ArtCNN`, `Anime4K` (A/B/C), `NVIDIA Image Scaling (NVScaler)`, `SSimSuperRes`, `SSimDownscaler`, `KrigBilateral`, custom GLSL shader folder + chain editor, GPU `rvl_nlmeans.glsl` noise reduction (keeps hardware decoding active, or automatic `hqdn3d` CPU fallback), live temperature/tint/RGB gains/shadows/highlights, `.cube` 3D LUT loading, and saved named "looks".
- **Speed & 8K Playback**: Playback speed from `0.25x` to `4x` (expandable to `16x` in Preferences) with pitch correction, custom aspect ratios, and verified hardware/software 8K (`7680x4320` HEVC) playback.

### Bit-Perfect & Lossless Audio
- **Bit-Perfect Mode**: Bypasses all video shaders, color tweaks, audio DSP, EQ, visualizations, and volume scaling; uses WASAPI exclusive mode at the source sample rate, bit depth, and channel count, plus HDMI bitstream passthrough (`AC-3`, `E-AC-3`, `DTS`, `DTS-HD`, `TrueHD`).
- **Audio DSP, Presets & Visualizations**: Includes the default startup **`RVK`** audio profile (Preamp + 2-Pass 10-band EQ + Compressor + Stereo Widener) alongside switchable **10-band (VLC/ISO) / 20-band** Equalizer, built-in presets, custom JSON profile import/export, Bass/Treble sliders, L/R balance (`stereotools`), stereo/mono/left/right/reverse channel modes, 5.1/7.1 speaker-layout & downmix options, rich Dolby/channel/bitrate/sampling-rate track labels, and live FFmpeg `lavfi-complex` audio visualizations (`Spectrum`, `Waveform`, `Vectorscope`, `CQT`) for audio-only files.

### Subtitles & Optional Offline AI Pack
- **Full Subtitle Control**: Live vertical position, X/Y margins, background box opacity, shadow offset/color, dual subtitles (primary + independently positioned/styled secondary track), preferred audio/subtitle language lists, automatic encoding detection (`UTF-8`/`UTF-16`/`charset-normalizer`), and built-in conversion for `.sub` (MicroDVD/SubViewer), `.smi` (SAMI), and `.ttml`/`.dfxp`.
- **Offline AI Pack (`faster-whisper` + `CTranslate2` NLLB-200)**: User-initiated HuggingFace model download (showing file size, repo source, and SHA-256 checksum) or manual disk import. Supports batch `.srt`/`.vtt` transcription, Whisper **Translate to English**, **Live Ahead-of-Playhead** chunked transcription, **NLLB-200** offline translation loaded as dual subtitles, and an inline cue editor.

### Local Library, Multi-Tab Playlists & Windows 11 Integration
- **Library & Privacy**: SQLite-backed library (`watched folders`, search, sort by name/date/duration/size/resolution, favorites & unwatched filters), background FFmpeg thumbnails + seek-bar hover sprite previews, `Continue Watching` (5%–95%), playback history, per-file settings memory, **Private Mode**, and one-click clear actions.
- **Multi-Tab Playlists & PiP**: Multiple named playlist tabs, drag-and-drop reordering, Picture-in-Picture frameless top-most mini-window with corner snapping & opacity slider, multi-window spawn (`Ctrl+N`) with auto-pause/mute siblings, and **Touch Mode**.
- **Built-in FFmpeg/FFprobe Tools**: Lossless/re-encoded Trim (`I`/`O` marks), Convert Queue with NVENC/QSV/AMF auto-detection, Extract Audio, interactive **Frame Comparison** (Wipe / Difference / Heatmap / Blink + `PSNR`/`SSIM`), and Windows Screen/Webcam Recording (`ddagrab` / `gdigrab` / `dshow`).
- **Windows 10/11 Integration**: DWM Mica/Acrylic/dark titlebar styling, Windows accent color support, `ITaskbarList3` progress & thumb buttons, WinRT System Media Transport Controls (SMTC), Windows Toast notifications, Jump Lists, CoreAudio session volume linking (disabled automatically in WASAPI Exclusive), and custom hotkey + mouse map editor with conflict detection.

## Keyboard Shortcuts (Defaults, Rebindable in Preferences)
- `Space` Play/Pause | `S` Stop | `N` / `P` Next / Previous | `I` / `O` Trim In / Out
- `Left`/`Right` ±10s (`Shift` ±3s, `Alt` ±30s, `Ctrl` ±1m) | `[` / `]` / `=` Speed | `W` / `E` Frame Step | `Shift+H` Cycle HDR Mode | `Ctrl+Shift+I` Stats for Nerds
- `Up`/`Down` Volume | `M` Mute | `A` / `V` / `Shift+V` Cycle Audio Track / Primary Sub / Secondary Sub (`Shift+A` Aspect Ratio)
- `G`/`H` Subtitle Delay ±10 ms | `J`/`K` Audio Delay ±10 ms | `Shift+S` Snapshot
- `F` Fullscreen | `Ctrl+Shift+P` PiP | `Ctrl+L` Playlist | `Ctrl+Shift+L` Library | `Ctrl+Shift+T` Touch Mode
- `Ctrl+E` Effects | `Ctrl+I` Media Info | `Ctrl+J` Track Sync | `Ctrl+Shift+A` AI Subtitles | `Ctrl+Shift+C` Frame Compare | `Ctrl+N` New Window

## Portable Mode & Data Backup
- **Portable Mode**: Place an empty `portable.txt` next to `RVL.exe` (or in the repo root during dev). All settings (`config.json`), resume data (`resume.json`), SQLite DB (`rvl.db`), thumbnails, sprites, and AI models are stored in `./data` beside the executable, and Windows Registry writes / Jump List registration are skipped.
- **Local Sync & Backup**: Point **Data Storage Folder** to a synced folder (e.g., OneDrive/Dropbox) in **Preferences**, or use **Export / Import Local Backup (.zip)** for offline backup.

## HDR & Audio Setup Tips (Windows 10/11)
1. **HDR Passthrough**: Open **Windows Settings → System → Display → Use HDR** and turn it **ON**; leave **HDR Mode** on `Auto`. When Windows HDR is **OFF**, RVL displays a notice banner and tone-maps cleanly using `BT.2390` + contrast recovery & dark-scene lift.
2. **WASAPI Exclusive vs Windows Volume Mixer**: Linking Volume to Windows App Session only adjusts shared-mode volume; enabling **Bit-Perfect (WASAPI Exclusive)** bypasses the Windows audio mixer by design.

## Build & Run (Development)
```powershell
# 1. Create venv & install core + optional AI dependencies
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev,ai]"

# 2. Ensure libmpv-2.dll, ffmpeg.exe, ffprobe.exe are in bin\ and shaders in shaders\
# 3. Run RVL (supports --enqueue <file> to queue in active playlist)
.venv\Scripts\python.exe -m rvl

# 4. Run unit & integration test suite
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
- `dist\RVL\RVL.exe` (PyInstaller onedir bundle including `bin\`, `shaders\`, `assets\`, `THIRD_PARTY_NOTICES.md`)
- `dist\update.exe` (Standalone self-contained updater executable, also copied to your `Downloads` folder)
- `dist\RVL-Setup.exe` (Native Windows Setup wizard / uninstaller)
- `dist\SHA256SUMS.txt` (Published SHA-256 checksums for built artifacts)
- `installer\RVL.iss` (Inno Setup 6 script with file-association checkboxes and Explorer `'Play with RVL'` / `'Add to RVL playlist'` context menu verbs; compiled if `ISCC.exe` is installed)
- `packaging\msix\AppxManifest.xml` & `build\msix_stage\` (MSIX staging & manifest for `makeappx.exe`)
