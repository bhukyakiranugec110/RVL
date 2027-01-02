<div align="center">

<img src="assets/icons/rvl_256.png" alt="RVL logo" width="112">

# RVL

**A private, high-quality video player for Windows 10 and 11.**

A picture tuned to your screen, AI upscaling, and subtitles made, translated and synced on your own PC.
It is a full music player too.

[![Latest release](https://img.shields.io/github/v/release/bhukyakiranugec110/RVL?label=release&color=7c5cff)](https://github.com/bhukyakiranugec110/RVL/releases/latest)
[![Platform](https://img.shields.io/badge/Windows-10%20%7C%2011%20(64--bit)-0078d4)](#requirements)
[![License](https://img.shields.io/badge/license-GPLv3-blue)](LICENSE)

[**Download for Windows**](https://github.com/bhukyakiranugec110/RVL/releases/latest/download/RVL-Setup.exe) · [Compare](#how-rvl-compares) · [Release notes](https://github.com/bhukyakiranugec110/RVL/releases/latest) · [AI subtitle guide](docs/AI_PACKS.md) · [Report a problem](https://github.com/bhukyakiranugec110/RVL/issues)

<img src="docs/images/video-player.jpg" alt="RVL playing a video with a subtitle and the floating control bar" width="860">

</div>

## What makes RVL special

**Picture**

- **Tuned to your screen.** RVL reads your monitor's details from Windows and adjusts HDR and tone mapping to suit IPS, VA, OLED or Mini-LED. Screens it doesn't recognise use estimates, which you can change.
- **Knows what is playing.** RVL tells movies, series, anime and short videos apart and gives each its own colors: a little richer and warmer for movies, vivid and sharp for anime, untouched for short videos. It can guess wrong, and you can correct it or turn it off.
- **AI upscaling included.** FSRCNNX, ArtCNN and Anime4K, plus AMD FSR and NVIDIA Image Scaling. They run on your graphics card with nothing extra to download. NVIDIA RTX and Intel cards can use their own AI upscaling instead.
- **HDR grading on the GPU.** Adjust exposure, contrast, shadows, midtones, highlights and saturation of HDR videos, or start from a preset.
- **Automatic black-bar removal.** Switch it on and RVL finds the bars and crops them, or pick a crop yourself.
- **Theatre Mode.** One click sets the picture, movie sound, subtitle brightness and full screen together.
- **Frame comparison.** Put two videos side by side with wipe, difference and heatmap views, and measure them with PSNR and SSIM.

**Subtitles, made on your PC**

- **Speech to subtitles** with Whisper, including live captions while you watch.
- **Offline translation** between 14 languages, including English, Hindi, Telugu and Tamil.
- **Auto-sync** listens to the movie and fixes subtitles that run early, late or drift.
- **Drag them anywhere,** and show two languages at once.

**Sound**

- **Movie sound on headphones.** Virtual surround for 5.1 and 7.1, dialogue boost, and a 20-band equalizer.
- **[Audiophile Mode](#audiophile-mode-optional)** shows whether your music is bit-perfect, and if not, why.

**Private by design.** No account, telemetry or ads. RVL goes online only for [features you choose to use](#privacy).

## New in 0.11

- **Video profiles.** RVL tells movies, TV series, anime and short videos apart and gives each its own picture. **None** switches every effect off.
- **Player keys.** Click for the previous or next file or chapter, and hold to wind at 4×.
- **Color palettes.** Five looks that change the whole app with one click.
- **Real output bitrate and Bluetooth codec** (0.11.1). Stats for Nerds shows what reaches your speakers or headphones, not only what the file holds. See [Sound output in the stats](#sound-output-in-the-stats).
- **More frosted glass.** Drop-down lists and hints now match the rest of RVL.
- **Fixed:** the picture could sit too high in full screen, a sound profile chosen for one file was forgotten, and the album cover could cover the song title in Touch Mode.

All changes are in the [release notes](https://github.com/bhukyakiranugec110/RVL/releases/latest).

## How RVL compares

✅ built in · ➕ needs an add-on or extra setup · ❌ not available · – not found in its official documentation

| | RVL | VLC 3.0 | mpv | MPC-HC | PotPlayer |
| --- | :---: | :---: | :---: | :---: | :---: |
| **Picture** | | | | | |
| HDR output and HDR-to-SDR tone mapping | ✅ | ✅ | ✅ | ✅ | ✅ |
| SDR-to-HDR | ✅ | ✅ ¹ | ✅ | ✅ ¹ | ✅ |
| Tuning by panel type (IPS, VA, OLED, Mini-LED) | ✅ | – | – | – | – |
| FSRCNNX, ArtCNN and Anime4K included | ✅ | – | ➕ | – | – |
| NVIDIA RTX / Intel driver upscaling | ✅ ⁴ | ✅ | ✅ | ✅ | ✅ |
| Automatic black-bar removal | ✅ | – | ➕ | – | – |
| Match the screen's refresh rate to the video | ✅ | – | ➕ | ✅ | ✅ |
| Frame comparison with PSNR and SSIM | ✅ | – | – | – | – |
| **Subtitles** | | | | | |
| Speech-to-text on your PC | ✅ | – ² | ➕ | – | ✅ |
| Offline translation | ✅ | – | ➕ | – | ➕ ³ |
| Auto-sync to the movie's audio | ✅ | – | ➕ | – | – |
| Two subtitles at once | ✅ | – | ✅ | ✅ | ✅ |
| **Sound** | | | | | |
| Virtual surround on headphones | ✅ | ✅ | ➕ | – | ✅ |
| Shows if playback is bit-perfect, and why not | ✅ | – | – | – | – |
| **Everything else** | | | | | |
| Network streams | ❌ | ✅ | ✅ | ✅ | ✅ |
| Chromecast | ❌ | ✅ | – | – | – |
| DVD menus | ❌ | ✅ | ✅ | ✅ | ✅ |
| 360° video | ❌ | ✅ | ➕ | – | ✅ |
| macOS and Linux | ❌ | ✅ | ✅ | ❌ | ❌ |
| Free and open source | ✅ | ✅ | ✅ | ✅ | ❌ |

¹ Needs a supported NVIDIA graphics card. ² VideoLAN has demonstrated offline AI subtitles, but has not put them in a stable release. ³ Online translation is built in; offline needs a community plugin. ⁴ Tested on Intel graphics. RTX support is experimental and not yet tested on an RTX card.

Checked in January 2027 against each project's own documentation, release notes and source code, with third-party guides for a few PotPlayer entries. Players change, so if something is wrong or out of date, please [open an issue](https://github.com/bhukyakiranugec110/RVL/issues).

**In short:** choose RVL for a picture matched to your screen and for AI subtitles that work without the cloud. Choose VLC or mpv if you need streaming, casting, disc menus, or macOS and Linux.

## Install

1. Download [`RVL-Setup.exe`](https://github.com/bhukyakiranugec110/RVL/releases/latest/download/RVL-Setup.exe) and run it.
2. Pick any AI subtitle models you want, or skip them. You can add them later.
3. Open a file, or drop a video, song, folder or disc image onto the window.

**Updating:** use **Help → Check for Updates**, or download [`update.exe`](https://github.com/bhukyakiranugec110/RVL/releases/latest/download/update.exe) and run it with RVL closed. Your settings and library are kept.

> [!NOTE]
> The installer is not code-signed yet, so Windows SmartScreen may warn you the first time. To check your download, compare the result of the command below with [`SHA256SUMS.txt`](https://github.com/bhukyakiranugec110/RVL/releases/latest/download/SHA256SUMS.txt), then choose **More info → Run anyway**.
>
> ```powershell
> Get-FileHash .\RVL-Setup.exe -Algorithm SHA256
> ```

### Requirements

- Windows 10 or 11, 64-bit
- About 700 MB of disk space, plus 75 MB to 2.9 GB for each optional AI model
- An HDR display with Windows HDR turned on for HDR output. Other displays use tone mapping.

## Features

Every feature by its name in RVL. New ones are marked **New**.

[Picture profiles](#picture-profiles) · [Video and HDR](#video-and-hdr) · [Playback](#playback) · [Subtitles and AI](#subtitles-and-offline-ai) · [Audio](#audio) · [Audiophile Mode](#audiophile-mode-optional) · [Music](#music-and-lyrics) · [Library](#library-and-playlists) · [Tools](#tools) · [Windows](#made-for-windows)

### Picture profiles

**New: Automatic.** RVL works out what is playing and picks the matching profile. If it guesses wrong, set it under **Video → Video Profile → This Video Is**, and RVL remembers it for that file.

| Profile | What it does |
| --- | --- |
| **None** (New) | Switches every video effect off |
| **Movie** (New) | Warm and rich, with deeper contrast and brighter highlights |
| **TV Series** (New) | A milder version of Movie |
| **Anime** (New) | Vibrant colors, sharp lines and smooth skies |
| **Short Video** (New) | Shown the way it was filmed |
| **Original / Reference** | No color changes. Your other video effects stay on |

More looks, all retuned in 0.11: **Cinema HDR Boost, Cinema Warm, Vivid / Punchy, Vivid HDR, Bright Room, Crisp Night, IPS Clarity Cinema, VA Deep Contrast, OLED Pure Cinema** and **Mini-LED Halo-Safe**. You can also save your own.

### Video and HDR

| Feature | What it does |
| --- | --- |
| **HDR modes** | Auto, SDR, HDR and SDR to HDR. Real HDR needs an HDR screen with Windows HDR on; on other screens HDR and SDR to HDR are an HDR-style look |
| **Tone mapping** | 11 curves plus Auto, each explained in plain language |
| **Display detection** | Reads each monitor and tunes for 8 panel types: three kinds of IPS, VA, Mini-LED, OLED, WOLED and QD-OLED. Screens it doesn't know use estimates |
| **AI upscaling** | FSRCNNX, ArtCNN and Anime4K (modes A, B and C), plus AMD FSR and NVIDIA Image Scaling |
| **Graphics card upscaling** | NVIDIA RTX Video Super Resolution or Intel Video Super Resolution, and RTX Video HDR. The RTX features are **experimental**: not yet tested on an RTX card |
| **HDR grading** | Exposure, contrast, shadows, midtones, highlights and saturation for HDR videos, with six presets |
| **Dark-Scene Lift, Highlight Boost, Contrast Recovery** | Bring out detail in SDR and HDR videos. Black stays black and white stays white |
| **Color correction** | Brightness, contrast, saturation, gamma, temperature and more, plus `.cube` 3D LUTs |
| **Clean-up** | Noise reduction in three strengths, debanding that keeps film grain, and deinterlacing |
| **Smoother motion** | Frame interpolation and refresh-rate matching |
| **Automatic black-bar removal** | Finds the bars and crops them |
| **Crop and shape** | 21 crop presets from 2.76:1 to 9:16, your own ratios, zoom, rotate, flip, aspect ratio and 1:1 pixels |
| **Quality profiles** | From battery saving to Ultra. RVL uses a lighter upscaler if the chosen one is too heavy, and tells you |
| **Windows color profile** | Uses your screen's ICC profile |
| **Theatre Mode** | Sets the picture, movie sound, subtitle brightness and full screen in one click |

Rendering uses libmpv and libplacebo with Direct3D 11, and Vulkan as a fallback.

<div align="center">
<img src="docs/images/video-settings.jpg" alt="RVL Effects window over a playing video, showing HDR, tone mapping and HDR grading" width="720">
</div>

### Playback

| Feature | What it does |
| --- | --- |
| **Player keys** (New) | Previous, back, forward and next. Click back or forward to change chapter, or hold to wind at 4×. See [Player keys](#keyboard-shortcuts) |
| **Speed** | 0.25× to 4×, or up to 16× if you enable it, without changing the pitch |
| **Resume** | Continue where you stopped, ask each time, or start from the beginning |
| **Seek previews** | Thumbnails when you hover over the seek bar |
| **Chapters and titles** | Marks on the seek bar and a chapter menu |
| **Frame step, Jump to Time, A-B loop** | Find or repeat an exact moment |
| **Snapshot** | Save the current frame as a picture |
| **Per-file settings** | Remembers tracks, delays, zoom and speed for each file |
| **Discs** | Blu-ray and DVD folders and ISO files: main titles, without disc menus |

### Subtitles and offline AI

| Feature | What it does |
| --- | --- |
| **Speech to subtitles** | Whisper models turn speech into subtitles on your PC |
| **Live captions** | Captions appear while you watch |
| **Offline translation** | 14 languages: English, Spanish, French, German, Italian, Portuguese, Russian, Arabic, Hindi, Telugu, Tamil, Chinese, Japanese and Korean |
| **Auto-Sync** | Compares subtitles with the audio and fixes timing and frame-rate drift |
| **Dual subtitles** | Two tracks at once |
| **Move and resize** | Drag subtitles, or use `Ctrl` + mouse wheel. Works with Blu-ray image subtitles too |
| **Styling with live preview** | Font, size, color, box, shadow and position |
| **Subtitle editor** | Correct lines and export them as SRT or WebVTT |
| **Online search** | Opens SubDL, Subsource, OpenSubtitles (.org and .com), YIFY Subtitles, Podnapisi or TVsubtitles, with safe `.zip` import |
| **Encoding detection** | Reads older subtitle files with the right characters |

### Audio

| Feature | What it does |
| --- | --- |
| **Equalizer** | 20 or 10 bands, with your own profiles and AutoEq import |
| **Equalizer presets** | Flat, Reference, Clean Bass, Vocal & Acoustic Clarity, Warm, Immersive Detail, RVK Cinema, Bass Boost, Vocal, Rock, Pop, Jazz, Classical, Movie and Night mode |
| **Smart Auto EQ** | Uses one sound for songs, one for movies and one for other videos |
| **Virtual surround** | 5.1 and 7.1 movies on headphones, with support for your own `.sofa` files. Stereo music stays stereo |
| **Dialogue Clarity and Night mode** | Clearer voices and softer loud scenes |
| **Compressor, Stereo Widener, Crossfeed** | Shape loudness and width |
| **Tone** | Bass, treble, virtual bass and left/right balance |
| **Volume tools** | Normalizer for movies, fuller sound at low volume, and ReplayGain |
| **Headphone and speaker profiles** | RVL can switch when you plug in headphones or connect Bluetooth |
| **Output** | WASAPI Exclusive, and HDMI passthrough for AC-3, E-AC-3, DTS, DTS-HD and TrueHD |
| **Output codec and bitrate** (New) | Shows what really reaches your device. For Bluetooth: the codec in use (such as SBC, AAC, aptX or LDAC), its limit and what your headphones support. Windows asks for administrator permission to read it |
| **Stereo modes and delay** | Mono, left, right or reversed stereo, and sound delay in 10 ms steps |
| **Visualizations** | Spectrum, waveform, vectorscope and musical CQT |

#### Sound output in the stats

Open **Stats for Nerds** (`Ctrl+Shift+I`) and choose **Sound**, or click the status badge.

| How the sound leaves | What RVL shows |
| --- | --- |
| **Shared with other apps** | The format Windows sends to the device, such as 2304 kbps for 48 kHz, 2 channels, 24-bit |
| **WASAPI Exclusive** | The format RVL sends straight to the device |
| **HDMI passthrough** | The format, such as Dolby TrueHD or DTS-HD, and its own bitrate |
| **Bluetooth: SBC and AAC** | The bitrate Windows reported, and the codec's limit (SBC about 345 kbps, AAC about 320 kbps) |
| **Bluetooth: aptX and aptX HD** | The codec's fixed bitrate (384 and 576 kbps at 48 kHz) |
| **Bluetooth: LDAC** | The bitrate, up to 990 kbps. Windows has no LDAC of its own, so this needs an alternative Bluetooth driver |
| **Bluetooth: LE Audio, aptX Adaptive, LHDC and others** | The codec only, because its bitrate is not available |

To read the Bluetooth codec, choose **Audio → Detect Bluetooth Codec** or the button in the stats. Windows asks for administrator permission and playback pauses for a few seconds. RVL remembers the result for that device. Until then it says "not read yet" instead of guessing. If another app sits between RVL and your headphones, such as a virtual sound device, RVL sees that app instead.

<div align="center">
<img src="docs/images/equalizer.jpg" alt="RVL Effects window over a playing video, showing the 20-band equalizer" width="720">
</div>

### Audiophile Mode (optional)

Off by default. It is made for lossless files and a wired DAC or headphones, and ordinary playback does not change unless you turn it on.

| Feature | What it does |
| --- | --- |
| **Untouched playback** | No loudness boost, limiter or effects, at each song's own sample rate where your device supports it |
| **Sound Path** | Shows every step from file to device, and says plainly whether playback is bit-perfect or why it is not |
| **Parametric EQ** | A curve you can drag, plus AutoEq import and export |
| **DSD** | Converted to PCM, or sent directly to a DAC that supports DoP |

Bit-perfect playback needs exclusive output, full volume and no equalizer. Bluetooth cannot be bit-perfect, because it compresses the sound again.

### Music and lyrics

| Feature | What it does |
| --- | --- |
| **Music player** | Album art or a spinning vinyl, and an Up Next queue you can drag to reorder |
| **Browse** | Songs, albums, artists and favorites without leaving the player |
| **Live EQ graph** | Shows the equalizer curve you are hearing |
| **Synced lyrics** | From `.lrc` files or the song itself. Click a line to jump to it, or adjust the timing |
| **Lyrics Focus** | Large lyrics that fill the window, with a duet layout |
| **Mini player** | A small card that can stay on top |
| **Sleep timer** | Stops the music after 15 to 90 minutes |

<div align="center">
<img src="docs/images/music-player.png" alt="RVL music player with album art, synced lyrics and the live equalizer curve" width="720">
</div>

<div align="center">
<img src="docs/images/lyrics-focus.png" alt="RVL Lyrics Focus mode showing large synced lyrics beside the album art" width="720">
</div>

### Library and playlists

| Feature | What it does |
| --- | --- |
| **Media Library** | Watched folders, search, favorites, history and Continue Watching |
| **Playlists** | Several tabs, drag to reorder, shuffle, repeat, and M3U loading and saving |
| **Backup** | Export and import your settings, playlists and history |
| **Private Mode** | Plays without remembering anything |

### Tools

| Feature | What it does |
| --- | --- |
| **Trim / Cut** | Save part of a video or song |
| **Convert** | MP4 (H.264, H.265, AV1), MKV (H.265) and WebM (VP9), one file or a queue, with NVIDIA, Intel or AMD hardware encoding where your card supports it |
| **Extract Audio** | FLAC, WAV, MP3, AAC, Opus or the original sound |
| **Record** | The whole screen, one window, part of the screen, or a webcam or capture card |
| **Frame Compare** | Wipe, difference, heatmap and blink views, with PSNR and SSIM scores |
| **Stats for Nerds** | Live video, sound, display and system details, with the real output bitrate |
| **Media Information** | Everything about the open file |

### Made for Windows

| Feature | What it does |
| --- | --- |
| **Color palettes** (New) | RVL Blue, Terracotta, Orange, Lime and Sunset. See [Make it yours](#make-it-yours) |
| **Frosted lists and hints** (New) | Drop-down lists and hints are frosted glass, also over a video |
| **Two styles** | Windows or iOS-inspired, with Frosted Glass, Acrylic or Mica |
| **Defaults and setups** | One window for how RVL starts, plays and looks, plus your own saved setups |
| **Quick Effects** | A small card with the everyday controls |
| **Command palette** | Press `Ctrl+K` and type what you want |
| **Picture-in-Picture and multiple windows** | Watch in a corner, or several videos at once |
| **Touch Mode** | Bigger buttons, with swipe, tap and pinch |
| **Minimal Interface** | Hides the menus and controls |
| **Windows integration** | Taskbar controls, Jump Lists, media controls and default player setup |
| **Your own keys** | Change any shortcut or mouse button, and export or import them |

## Make it yours

Pick a look and RVL keeps it. Everything here is under **Personalise** and **Defaults** in the menu.

**Two styles.** A Windows style with a slim control bar, or an iOS-inspired style with floating glass controls.

| Windows style | iOS-inspired style |
| :---: | :---: |
| <img src="docs/images/video-player.jpg" alt="RVL in the Windows style with a slim control bar" width="430"> | <img src="docs/images/video-player-ios.jpg" alt="RVL in the iOS-inspired style with floating glass controls" width="430"> |
| <img src="docs/images/video-settings.jpg" alt="Effects window in the Windows style" width="430"> | <img src="docs/images/video-settings-ios.jpg" alt="Effects window in the iOS-inspired style" width="430"> |

**Color palettes.** One click changes the whole look together: RVL Blue, Terracotta, Orange, Lime or Sunset.

**Your colors and glass.** Choose a highlight color, use the one from Windows, or mix your own. Set how clear or solid the glass is, and pick Frosted Glass, Acrylic or Mica behind it. Prefer no see-through at all? Turn on solid panels.

<div align="center">
<img src="docs/images/highlight-colors.png" alt="The same control bar with blue, green, pink and gold highlight colors" width="860">
</div>

**Defaults that make sense.** One window decides how RVL opens, what happens when a video starts and ends, and how the controls behave. Changes are saved as you make them, and you can reset one area without losing the rest.

| | |
| :---: | :---: |
| <img src="docs/images/defaults.jpg" alt="Defaults window: how RVL opens" width="430"><br>How RVL opens | <img src="docs/images/defaults-look.jpg" alt="Defaults window: style, backdrop, highlight color and glass" width="430"><br>Look |
| <img src="docs/images/defaults-controls.jpg" alt="Defaults window: skip length, volume step, touch mode and shortcuts" width="430"><br>Controls | <img src="docs/images/defaults-setups.jpg" alt="Defaults window: saved setups for movies, music and late evenings" width="430"><br>Your own setups |

**Setups.** Save your picture, sound, subtitle and look settings under a name, such as "Movie night" or "Late evening", and switch with one click.

**Quick Effects.** A small card with the everyday picture, sound and sync controls that stays out of the way while you watch.

<div align="center">
<img src="docs/images/quick-effects.jpg" alt="Quick Effects card over a playing video" width="720">
</div>

## Offline AI subtitles

The AI engine is included. Only the models are separate, so you download just what you need. Add them during setup or from **Tools → Preferences → AI Pack**.

| Goal | Suggested model | Download |
| --- | --- | ---: |
| Live captions on a modest laptop | `tiny` | 74.5 MB |
| Everyday use, many languages | `base` | 141 MB |
| English movies and TV | `small.en` | 464 MB |
| Accuracy with good speed | `large-v3-turbo` | 1.51 GB |
| Translation and dual subtitles | `nllb-200-distilled-600M` | 615 MB |

The [AI subtitle guide](docs/AI_PACKS.md) covers every model, manual installation and checksums. The NLLB translation model is not part of RVL. It is an optional download, licensed by Meta for **non-commercial use only** (CC BY-NC 4.0).

## Privacy

RVL has no telemetry and does not play internet streams. It can open files from a NAS or shared PC if you allow it; this is off by default. It connects to the internet only when you:

- check for updates, or turn on the optional check at startup (off by default)
- download an AI model or a display profile
- search for subtitles online

**Private Mode** stops RVL from remembering what you play. For **portable mode**, put an empty `portable.txt` next to `RVL.exe`, and settings, library and models are kept in a `data` folder beside it.

## Keyboard shortcuts

All of these can be changed in **Preferences**, and the skip length and volume step in **Defaults**.

| Playback | | View and tools | |
| --- | --- | --- | --- |
| `Space` | Play / pause | `F` | Fullscreen |
| `←` / `→` | Jump 10 s | `Ctrl+Shift+P` | Picture-in-Picture |
| `Shift` + `←` / `→` | Jump 3 s | `Ctrl+L` | Playlist |
| `Ctrl` + `←` / `→` | Jump 1 min | `Ctrl+Shift+L` | Library |
| `N` / `P` | Next / previous | `Ctrl+E` | Effects & Filters |
| `[` / `]` / `=` | Slower / faster / normal speed | `Ctrl+Shift+A` | AI subtitles |
| `W` / `E` | Frame forward / back | `Ctrl+Shift+I` | Stats for Nerds |
| `↑` / `↓` / `M` | Volume / mute | `Ctrl+K` | Command palette |
| `A` / `S` | Next audio / subtitle track | `Shift+S` | Snapshot |
| `G` / `H` | Subtitle timing ∓10 ms | `I` / `O` | Trim start / end |

**Player keys**

| Key | Click | Hold |
| :---: | --- | --- |
| ⏮ | Previous file. A single file starts again from 0 | |
| ⏪ | Previous chapter, or skip back if there are no chapters | Go back at 4× |
| ⏩ | Next chapter, or skip forward if there are no chapters | Go forward at 4× |
| ⏭ | Next file. A single file starts again from 0 | |

## Known limitations

- Windows only
- RVL guesses the kind of video from its name, length, shape and details, so an unusual file can get the wrong profile. Correct it under **Video → Video Profile → This Video Is**
- No internet streaming, Chromecast or DLNA. Files in a shared network folder do work once you allow them
- Graphics-card upscaling needs an NVIDIA RTX or Intel GPU and Direct3D 11. There is no AMD driver upscaling; use the built-in FSR instead
- While a video is paused, seeking and frame stepping use the card's normal scaling until you press play
- No interactive DVD or Blu-ray menus
- The installer is not code-signed yet
- Larger than most players, because the AI engine and FFmpeg are included

## Build from source

You need Python 3.12 and [uv](https://docs.astral.sh/uv/). The first command downloads the exact libmpv and FFmpeg builds RVL uses into `bin\` and checks their SHA-256.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\fetch_binaries.ps1
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements-lock.txt
.venv\Scripts\python.exe -m rvl
```

Run the tests. The installer tests are skipped until you have a finished build:

```powershell
.venv\Scripts\python.exe -m pytest
```

Build `RVL-Setup.exe`, `update.exe` and `SHA256SUMS.txt` into `dist\`:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

## Support

Found a bug or have an idea? [Open an issue](https://github.com/bhukyakiranugec110/RVL/issues) or email [rvlmediaplayer@gmail.com](mailto:rvlmediaplayer@gmail.com). For bugs, please include your RVL and Windows versions, your graphics card, and the steps to reproduce the problem.

Found a security problem? Please report it privately, as described in the [security policy](SECURITY.md). Want to help with code, ideas or testing? See [Contributing](CONTRIBUTING.md).

## License and credits

RVL is free software under the [GNU General Public License v3.0](LICENSE). It is built on [mpv](https://mpv.io/), [libplacebo](https://libplacebo.org/), [FFmpeg](https://ffmpeg.org/), [Qt for Python](https://www.qt.io/) and [faster-whisper](https://github.com/SYSTRAN/faster-whisper). See [Third-Party Notices](THIRD_PARTY_NOTICES.md) for the full list.
