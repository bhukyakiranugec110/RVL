"""VLC-style in-app GitHub Releases updater with SHA-256 verification (opt-in, zero forced network)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl import __version__

GITHUB_REPO = "bhukyakiranugec110/RVL"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"
INSTALLER_ASSET_NAME = "RVL-Setup.exe"
CHECKSUMS_ASSET_NAME = "SHA256SUMS.txt"


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    html_url: str
    notes: str
    asset_name: str
    download_url: str
    asset_size: int
    asset_digest_sha256: str
    checksums_url: str


def parse_version_tuple(raw: str) -> tuple[int, ...]:
    """Parse 'v0.6.12', '0.6.12', '0.6.12-beta.1' into a comparable integer tuple."""
    cleaned = str(raw or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", cleaned.split("-")[0])]
    return tuple(nums) if nums else (0,)


def is_newer_version(remote: str, current: str = __version__) -> bool:
    rt = parse_version_tuple(remote)
    ct = parse_version_tuple(current)
    width = max(len(rt), len(ct))
    return rt + (0,) * (width - len(rt)) > ct + (0,) * (width - len(ct))


def parse_sha256sums_for_file(text: str, filename: str) -> str:
    """Extract lowercase 64-hex SHA-256 for *filename* from SHA256SUMS.txt content."""
    target = filename.strip().lower()
    for line in str(text or "").splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        digest = parts[0].strip().lower()
        name = parts[-1].strip().lstrip("*").lower()
        if name == target and re.fullmatch(r"[0-9a-f]{64}", digest):
            return digest
    return ""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest().lower()


def fetch_latest_release(api_url: str = LATEST_RELEASE_API, timeout_sec: int = 15) -> ReleaseInfo:
    """Fetch latest GitHub release metadata (called only on user click or opt-in auto-check)."""
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": f"RVL-Updater/{__version__}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag = str(data.get("tag_name") or "").strip()
    ver = tag.lstrip("vV")
    html_url = str(data.get("html_url") or RELEASES_PAGE_URL)
    notes = str(data.get("body") or "")

    dl_url = ""
    asset_size = 0
    digest_hex = ""
    checksums_url = ""
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        if name.lower() == INSTALLER_ASSET_NAME.lower():
            dl_url = str(asset.get("browser_download_url") or "")
            asset_size = int(asset.get("size") or 0)
            raw_d = str(asset.get("digest") or "")
            if raw_d.lower().startswith("sha256:"):
                cand = raw_d.split(":", 1)[1].strip().lower()
                if re.fullmatch(r"[0-9a-f]{64}", cand):
                    digest_hex = cand
        elif name.lower() == CHECKSUMS_ASSET_NAME.lower():
            checksums_url = str(asset.get("browser_download_url") or "")

    return ReleaseInfo(
        version=ver,
        tag_name=tag,
        html_url=html_url,
        notes=notes,
        asset_name=INSTALLER_ASSET_NAME,
        download_url=dl_url,
        asset_size=asset_size,
        asset_digest_sha256=digest_hex,
        checksums_url=checksums_url,
    )


def fetch_expected_sha256(info: ReleaseInfo, timeout_sec: int = 15) -> str:
    """Resolve expected SHA-256 from SHA256SUMS.txt (preferred) or GitHub asset digest."""
    if info.checksums_url:
        try:
            req = urllib.request.Request(
                info.checksums_url,
                headers={"User-Agent": f"RVL-Updater/{__version__}"},
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                txt = resp.read().decode("utf-8", errors="replace")
            parsed = parse_sha256sums_for_file(txt, info.asset_name)
            if parsed:
                return parsed
        except Exception:
            pass
    return info.asset_digest_sha256


def launch_installer_and_prepare_restart(installer_path: Path) -> tuple[bool, str]:
    """Launch downloaded standalone RVL-Setup.exe detached to perform an in-place upgrade."""
    if not installer_path.is_file():
        return False, f"Installer not found: {installer_path}"
    if sys.platform != "win32":
        return False, "In-place auto-update is supported on Windows only."
    if not getattr(sys, "frozen", False):
        # Running from source checkout: open installer folder rather than overwriting .venv
        try:
            subprocess.Popen(["explorer.exe", f"/select,{installer_path}"])
        except Exception:
            pass
        return False, "Running from source — downloaded & verified installer shown in Explorer."

    install_dir = Path(sys.executable).resolve().parent
    args = [
        str(installer_path),
        "/S",
        f"/DIR={install_dir}",
        "/KILL_RUNNING",
        "/AI=none",
    ]
    if (install_dir / "portable.txt").is_file():
        args.append("/NO_REG")

    creationflags = 0x00000208  # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
    try:
        subprocess.Popen(args, cwd=str(installer_path.parent), creationflags=creationflags, close_fds=True)
        return True, "Update installer launched."
    except Exception as exc:
        return False, f"Failed to launch installer: {exc}"


class _CheckSignals(QObject):
    finished = Signal(object, str)  # ReleaseInfo | None, error message


class UpdateCheckWorker(QRunnable):
    def __init__(self, api_url: str = LATEST_RELEASE_API) -> None:
        super().__init__()
        self.api_url = api_url
        self.signals = _CheckSignals()

    def run(self) -> None:
        try:
            info = fetch_latest_release(self.api_url)
            self.signals.finished.emit(info, "")
        except Exception as exc:
            self.signals.finished.emit(None, str(exc))


class _DownloadSignals(QObject):
    progress = Signal(int, str)  # 0..100, status text
    finished = Signal(bool, str, str)  # ok, local_path_or_empty, message


class UpdateDownloadWorker(QRunnable):
    def __init__(self, info: ReleaseInfo, dest_dir: Path | None = None) -> None:
        super().__init__()
        self.info = info
        self.dest_dir = dest_dir or (Path(tempfile.gettempdir()) / "RVL_Update")
        self.signals = _DownloadSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        if not self.info.download_url:
            self.signals.finished.emit(False, "", f"{INSTALLER_ASSET_NAME} not found on release {self.info.tag_name}.")
            return
        try:
            self.signals.progress.emit(1, "Fetching SHA-256 checksum...")
            expected_sha = fetch_expected_sha256(self.info)
            if not expected_sha:
                self.signals.finished.emit(
                    False,
                    "",
                    "Refusing to install: missing SHA-256 checksum on release.",
                )
                return

            self.dest_dir.mkdir(parents=True, exist_ok=True)
            safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", self.info.version or "latest")
            dst = self.dest_dir / f"RVL-Setup-{safe_ver}.exe"
            tmp = dst.with_suffix(".exe.part")

            # Reuse already-downloaded verified installer if present
            if dst.is_file():
                try:
                    if sha256_file(dst) == expected_sha:
                        self.signals.progress.emit(100, "Verified installer ready.")
                        self.signals.finished.emit(True, str(dst), "Verified installer ready.")
                        return
                except Exception:
                    pass

            req = urllib.request.Request(
                self.info.download_url,
                headers={"User-Agent": f"RVL-Updater/{__version__}"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp, tmp.open("wb") as out_f:
                total = int(resp.headers.get("Content-Length") or self.info.asset_size or 0)
                done = 0
                last_pct = -1
                while True:
                    if self.cancel_event.is_set():
                        out_f.close()
                        tmp.unlink(missing_ok=True)
                        self.signals.finished.emit(False, "", "Download cancelled.")
                        return
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = min(94, 2 + int((done / total) * 92))
                        if pct != last_pct:
                            last_pct = pct
                            mb_done = done / (1024 * 1024)
                            mb_total = total / (1024 * 1024)
                            self.signals.progress.emit(
                                pct,
                                f"Downloading {self.info.asset_name} ({mb_done:.1f} / {mb_total:.1f} MB)...",
                            )

            self.signals.progress.emit(96, "Verifying SHA-256 checksum...")
            actual_sha = sha256_file(tmp)
            if actual_sha != expected_sha:
                tmp.unlink(missing_ok=True)
                self.signals.finished.emit(
                    False,
                    "",
                    f"SHA-256 mismatch! Expected {expected_sha[:12]}…, got {actual_sha[:12]}…. File deleted.",
                )
                return

            if dst.exists():
                dst.unlink(missing_ok=True)
            tmp.replace(dst)
            self.signals.progress.emit(100, "Download verified — installing update...")
            self.signals.finished.emit(True, str(dst), "Download verified.")
        except Exception as exc:
            self.signals.finished.emit(False, "", str(exc))
