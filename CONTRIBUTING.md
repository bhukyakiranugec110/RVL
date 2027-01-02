# Contributing to RVL

Thank you for helping. Bug reports, ideas, screen and device results, and code are all welcome.

## Report a bug or suggest something

Use the [issue forms](https://github.com/bhukyakiranugec110/RVL/issues/new/choose). For a security problem, follow the
[security policy](SECURITY.md) instead.

## Run RVL from source

You need Windows 10 or 11 (64-bit) and Python 3.12.

```powershell
git clone https://github.com/bhukyakiranugec110/RVL.git
cd RVL
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\scripts\fetch_binaries.ps1
.venv\Scripts\python.exe -m rvl
```

`fetch_binaries.ps1` downloads libmpv and FFmpeg and checks them against fixed checksums.

## Before you open a pull request

- Run the tests: `.venv\Scripts\python.exe -m pytest -q`
- Keep one pull request to one change, and add a test when you fix a bug
- Every button must do something, and every claim in the README must be true
- Do not add telemetry, or anything that goes online without the user choosing it
- Keep personal details such as names, emails and folder paths out of code, pictures and logs

## Where things are

| Folder | What it holds |
| --- | --- |
| `rvl/engine` | Playback, displays, sound and updates |
| `rvl/ui` | Windows, menus and controls |
| `rvl/config` | Settings, profiles and keyboard shortcuts |
| `rvl/ai` | Subtitles: speech to text, translation and sync |
| `shaders` | GPU upscaling and picture effects |
| `installer`, `scripts` | Installer, updater and build |
| `tests` | Automatic tests |

RVL is licensed under [GPLv3](LICENSE), and contributions are accepted under the same license.
