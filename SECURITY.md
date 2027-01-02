# Security policy

## Supported versions

Security fixes go into the newest release. Please update before you report a problem:
**Help → Check for Updates**, or the [latest release](https://github.com/bhukyakiranugec110/RVL/releases/latest).

| Version | Supported |
| --- | --- |
| Latest release | Yes |
| Older releases | No |

## Report a security problem

Please do **not** open a public issue for a security problem. Use one of these instead:

- [Report it privately on GitHub](https://github.com/bhukyakiranugec110/RVL/security/advisories/new)
- Email **rvlmediaplayer@gmail.com** with "Security" in the subject

Helpful details: your RVL version (**Help → About**), your Windows version, the steps to repeat the problem, and a
small sample file if one is needed. Please leave out personal files and passwords.

RVL is a small project, so an answer can take a few days.

## What counts

- A video, subtitle, playlist, archive or settings file that makes RVL run code, or write files where it should not
- A problem in how RVL checks or installs updates, AI models or display profiles
- RVL connecting to the internet without you choosing a feature that needs it

Crashes and playback bugs without a security risk belong in the [normal issues](https://github.com/bhukyakiranugec110/RVL/issues).
Problems in mpv, FFmpeg or Qt are best reported to those projects too, and RVL will move to the fixed version.

## How RVL protects you

- Updates are checked against the SHA-256 checksums published with the release before they can be installed
- AI models, libmpv and FFmpeg are checked against fixed SHA-256 checksums
- No account, telemetry or ads, and no internet streams. Network folders stay blocked until you allow them
- Every change to the code is tested, and GitHub scans the code, its packages and any leaked passwords or keys

The installer is not code-signed yet, so Windows may show a warning. Download RVL only from this page, and compare the
file with `SHA256SUMS.txt` if you are unsure.
