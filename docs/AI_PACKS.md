# RVL Offline AI Packs — Download, Integration & Model Guide

> **Runtime included:** The complete offline AI runtime (`faster-whisper`, `ctranslate2`, `onnxruntime`, `tokenizers`, `sentencepiece`, and `silero_vad_v6.onnx`) is **included with RVL**. You only need to download the model weights you want (once). Everything runs **100% offline** on your PC with zero cloud APIs.

Why aren't the model weights committed directly inside the Git repo or the installer? Because high-accuracy models are huge (`141 MB` to `2.88 GB` each — `large-v3` alone exceeds GitHub's `2 GB` release-asset cap). Keeping weights separate lets you install only the packs that match your PC and disk space.

---

## How to Download & Integrate AI Packs with RVL

### Option 1 — One-Click Inside RVL (Easiest, Recommended)
1. Install or update to the [latest RVL](https://github.com/bhukyakiranugec110/RVL/releases/latest). You can also pick models during setup.
2. Open **Tools → Preferences → AI Pack** (or click **Manage Models / API Key...** inside **Subtitle → AI Subtitles & Offline Translation...**).
3. Tick **Enable AI Subtitles & Offline Translation Pack**.
4. Select any model in the **Offline AI Models** table (start with **`Whisper Base.en`**, **`Whisper Base`**, or **`NLLB-200`**).
5. Click **Download Selected Model (Verified)**. RVL downloads straight from HuggingFace, verifies the exact `SHA-256` hash of `model.bin`, and marks the row **Installed**.
6. Click **OK**.

### Option 2 — One-Command PowerShell Script
Run [`scripts/download_ai_pack.ps1`](../scripts/download_ai_pack.ps1) from PowerShell (verifies every `SHA-256` automatically and skips already-installed models):

```powershell
# Recommended Starter Pack (~971 MB): tiny + base + base.en + nllb-200-distilled-600M
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\download_ai_pack.ps1 -Model starter

# Or download a single model (e.g., small.en or large-v3-turbo)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\download_ai_pack.ps1 -Model small.en
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\download_ai_pack.ps1 -Model large-v3-turbo

# Portable mode (stores models in .\data\models instead of %APPDATA%\RVL\models)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\download_ai_pack.ps1 -Model starter -Portable
```

*(Preview without downloading by adding `-DryRun`.)*

### Option 3 — Manual Download & Offline Disk Import (Air-Gapped / External Drive)
Download the required files for a model from its official HuggingFace repository in the table below into a folder, then either:
- Click **Preferences → AI Pack → Import Model Folder from Disk...** and pick that folder, **or**
- Copy the folder manually to:
  - **Normal install:** `%APPDATA%\RVL\models\<model_id>\` (e.g. `C:\Users\<You>\AppData\Roaming\RVL\models\base.en\`)
  - **Portable mode (`portable.txt`):** `<RVL_folder>\data\models\<model_id>\`

Required folder layout example:
```text
%APPDATA%\RVL\models\
├── tiny\
│   ├── config.json
│   ├── model.bin
│   ├── tokenizer.json
│   └── vocabulary.txt
├── base.en\
│   └── ...
├── large-v3-turbo\
│   ├── config.json
│   ├── model.bin
│   ├── preprocessor_config.json
│   ├── tokenizer.json
│   └── vocabulary.json
└── nllb-200-distilled-600M\
    ├── config.json
    ├── model.bin
    ├── sentencepiece.bpe.model
    ├── shared_vocabulary.txt
    └── tokenizer.json
```

---

## How RVL's Offline AI Pipeline Works

```text
Movie / Audio File
  └─> Bundled FFmpeg (16 kHz mono s16le WAV)
        └─> Direct float32 PCM loader (numpy)
              └─> Silero VAD v6 (ONNX) — removes silent gaps to cut hallucinations
                    └─> Whisper Encoder (log-Mel spectrogram -> audio features)
                          └─> CTranslate2 INT8 Decoder (beam search + optional glossary prompt)
                                └─> Smart Cue Upgrade (<=42 chars/line, 2 balanced lines,
                                    0.8 s min duration, anti-overlap 40 ms gap)
                                      ├─> Save .srt / .vtt & auto-load into RVL
                                      └─> Optional NLLB-200 CTranslate2 (14+ languages)
                                          -> load as Dual Subtitles
```

For **out-of-sync subtitles** (downloaded or embedded text tracks):
```text
Movie Audio -> FFmpeg 300–3400 Hz speech bandpass -> 100 Hz RMS activity envelope
Subtitle Cues -> 100 Hz binary activity vector
  └─> Mean-centered FFT cross-correlation + optional FPS drift check (23.976 / 24 / 25 fps)
        └─> Shift offset (ms) + confidence score -> Live sub-delay OR upgraded .synced.srt
```

---

## Complete AI Model Comparison (How Each Works, Best Use Case & Accuracy)

> **About Accuracy Numbers:** Word accuracy is shown as approximate **`100% − WER`** from **published OpenAI Whisper / LibriSpeech English benchmarks** (`Clean` studio speech vs. `Other` accented/noisy speech). Real movies with loud background music, whispering, overlapping speakers, or heavy accents will score lower than clean audiobook benchmarks. `NLLB-200` is a neural machine-translation model (not speech-to-text), so it is evaluated by translation quality rather than WER.

| Model ID | Parameters & Architecture | Download Size | Typical RAM (CPU INT8) | Relative Speed (vs `large-v3`) | Published Accuracy (`~100% − WER`, Clean / Noisy) | How It Works & Best Effective Use Case |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **`tiny`** | 39M params · 4 enc / 4 dec layers · Multilingual (99 langs) | **74.5 MB** | ~210 MB | ~10× | ~94.6% / ~89.0% | Smallest encoder-decoder transformer quantized to INT8. Ultra-fast on any laptop CPU. **Best for:** Live Ahead-of-Playhead preview, quick audio scans, and low-RAM laptops. |
| **`base`** | 74M params · 6 enc / 6 dec layers · Multilingual (99 langs) | **141 MB** | ~300 MB | ~7× | ~95.9% / ~92.0% | Deeper 6-layer encoder/decoder captures accents and non-English speech much better than `tiny` while staying fast on CPU. **Best for:** Everyday multilingual movies & anime, RVL's default balanced model. |
| **`base.en`** | 74M params · 6 enc / 6 dec layers · **English-only** | **140.9 MB** | ~300 MB | ~7× | ~96%+ / ~92.5% | Same footprint as `base` with all vocabulary/weights focused exclusively on English. **Best for:** Fast English movies, lectures, podcasts & YouTube clips when you don't need other languages. |
| **`small`** | 244M params · 12 enc / 12 dec layers · Multilingual (99 langs) | **464 MB** | ~750 MB | ~4× | ~97.0% / ~94.3% | Doubles depth to 12/12 layers — big jump in punctuation, rare names, and noisy movie dialogue handling. **Best for:** High-quality multilingual movies on modern 8–16 thread CPUs. |
| **`small.en`** | 244M params · 12 enc / 12 dec layers · **English-only** | **463.6 MB** | ~750 MB | ~4× | ~97.2%+ / ~94.8% | Dedicated English 12-layer model — sweet spot of CPU speed and near-studio punctuation/grammar. **Best for:** **Best CPU daily driver for English movies & TV shows.** |
| **`medium`** | 769M params · 24 enc / 24 dec layers · Multilingual (99 langs) | **1.43 GB** | ~1.9 GB | ~2× | ~97.3% / ~95.0% | Deep 24/24 transformer that resists overlapping dialogue and heavy film scores. **Best for:** Difficult foreign-language films, strong regional accents, and heavy background SFX (best with CUDA GPU or patient CPU batch runs). |
| **`large-v3-turbo`** | 809M params · **32 enc / 4 dec layers** · Multilingual (99+ langs) | **1.51 GB** | ~1.9 GB | ~8× | **~97.9–98.4% / ~95.8–96.3%** | Keeps the full 32-layer `large-v3` audio encoder (top-tier noise immunity) but prunes the decoder to 4 layers for ~8× speed. **Best for:** **Overall accuracy-to-speed champion** for transcription across 99+ languages. *(Note: tuned for transcription; use `large-v3` or `medium` + `NLLB-200` for translation.)* |
| **`large-v3`** | 1,550M params · 32 enc / 32 dec layers · Multilingual (99+ langs) | **2.88 GB** | ~3.5 GB+ | 1× (baseline) | **~98.2% / ~95.8%** | Full flagship Whisper model with maximum capacity for rare vocabulary, whispers, idioms, and direct speech-to-English `translate` mode. **Best for:** Maximum fidelity archival subtitles & CUDA GPUs (slow on CPU-only laptops). |
| **`nllb-200-distilled-600M`** | 600M params · Seq2Seq Transformer + SentencePiece · 200 languages (14 wired in RVL UI) | **615 MB** | ~1.1 GB | Fast CPU batches (16 cues/batch) | Machine Translation (BLEU/chrF, not WER) | Meta's No Language Left Behind distilled INT8 model. Translates already-timed `.srt` cues **offline** without touching timestamps, producing Dual Subtitles (English, Hindi, Telugu, Tamil, Spanish, French, German, Japanese, Korean, Chinese, Arabic, Russian, Italian, Portuguese). **Best for:** Watching foreign films with both original + native-language captions. |

### Measured RVL CPU Sanity Benchmark (Clean `29.23 s`, 54-Word English TTS, 16-Thread CPU INT8)
| Model | Time | Real-Time Speed | RTF | Measured Clean Accuracy (`100% − WER`) |
| :--- | :---: | :---: | :---: | :---: |
| **`tiny`** | `3.20 s` | **`9.13×`** | `0.110` | `98.15%` (`1.85% WER`) |
| **`base`** | `3.81 s` | **`7.67×`** | `0.130` | `100.00%` (`0.00% WER`) |
| **`base.en`** | `2.33 s` | **`12.56×`** | `0.080` | `100.00%` (`0.00% WER`) |

*(Clean synthetic speech is easier than movie dialogue with music/SFX; use the LibriSpeech Clean/Noisy column above when comparing movie fidelity across `small`, `medium`, `large-v3-turbo`, and `large-v3`.)*

> **License note:** The NLLB-200 model is licensed by Meta under CC BY-NC 4.0, for **non-commercial use only**.

### Quick Recommendations — Which Pack Should You Install?
- **Fastest Laptop Starter:** `base.en` (English) or `base` (Multilingual) + `tiny` (Live Ahead-of-Playhead)
- **Best English Movie Quality on CPU:** `small.en`
- **Best Overall Accuracy (Multilingual + Noisy Movies):** `large-v3-turbo`
- **Dual Subtitles / Translations:** Add `nllb-200-distilled-600M`

---

## Direct HuggingFace Downloads & SHA-256 Checksums

| Model ID | Official HuggingFace Repository | Size | `model.bin` SHA-256 |
| :--- | :--- | :---: | :--- |
| `tiny` | https://huggingface.co/Systran/faster-whisper-tiny | 74.5 MB | `dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1` |
| `base` | https://huggingface.co/Systran/faster-whisper-base | 141 MB | `d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9` |
| `base.en` | https://huggingface.co/Systran/faster-whisper-base.en | 140.9 MB | `2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef` |
| `small` | https://huggingface.co/Systran/faster-whisper-small | 464 MB | `3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671` |
| `small.en` | https://huggingface.co/Systran/faster-whisper-small.en | 463.6 MB | `62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a` |
| `medium` | https://huggingface.co/Systran/faster-whisper-medium | 1.43 GB | `9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae` |
| `large-v3-turbo` | https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo | 1.51 GB | `e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da` |
| `large-v3` | https://huggingface.co/Systran/faster-whisper-large-v3 | 2.88 GB | `69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1` |
| `nllb-200-distilled-600M` | https://huggingface.co/JustFrederik/nllb-200-distilled-600M-ct2-int8 | 615 MB | `ed1beaf75134de7505315a5223162f56acff397eff6b50638a500d3936fe707b` |

---

## Free Online Subtitle Libraries & Auto-Sync

Prefer downloading human-made subtitles instead of generating them? Open **Subtitle → Find / Download Subtitles Online...** (opt-in: nothing is searched or downloaded until you ask):
- **SubDL** (Recommended — fast `.srt` zips, no login required)
- **Subsource** (4K / Blu-ray remux sync notes)
- **OpenSubtitles.org** (Largest catalog, language-filtered)
- **OpenSubtitles.com** (Modern web + optional free REST API key inside RVL for direct in-app downloads)
- **YIFY Subtitles** (Quick movie downloads)
- **Podnapisi** (Multi-language archive)
- **TVsubtitles** (TV series packs)

Downloaded `.zip` or `.srt` files are imported safely (zip-slip blocked, 15 MB cap, UTF-8 normalized), copied beside the movie, loaded automatically, and optionally sent straight to **Auto-Sync & Repair**.

---

## Feedback & Support
- **Email:** [rvlmediaplayer@gmail.com](mailto:rvlmediaplayer@gmail.com)
- **Issues:** [github.com/bhukyakiranugec110/RVL/issues](https://github.com/bhukyakiranugec110/RVL/issues)
