import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time

import pytest

from rvl.storage.database import RvlDatabase

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
DIST_RVL_DIR = DIST_DIR / "RVL"
DIST_UPDATE_EXE = DIST_DIR / "update.exe"
DOWNLOADS_UPDATE_EXE = Path.home() / "Downloads" / "update.exe"

pytestmark = pytest.mark.skipif(not DIST_UPDATE_EXE.is_file(), reason="needs a finished build: run scripts/build_release.ps1")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def test_r5_no_zip_release_artifacts_and_downloads_updater() -> None:
    assert DIST_RVL_DIR.is_dir(), f"Missing PyInstaller dist dir: {DIST_RVL_DIR}"
    assert (DIST_RVL_DIR / "RVL.exe").is_file()
    assert DIST_UPDATE_EXE.is_file(), f"Missing built updater: {DIST_UPDATE_EXE}"
    assert DOWNLOADS_UPDATE_EXE.is_file(), f"Missing Downloads updater: {DOWNLOADS_UPDATE_EXE}"
    assert _sha256(DIST_UPDATE_EXE) == _sha256(DOWNLOADS_UPDATE_EXE)

    zips_in_dist = list(DIST_DIR.glob("*.zip"))
    assert zips_in_dist == [], f"Zero .zip files allowed in dist/, found: {zips_in_dist}"

    sums_file = DIST_DIR / "SHA256SUMS.txt"
    assert sums_file.is_file()
    sums_text = sums_file.read_text(encoding="utf-8")
    assert ".zip" not in sums_text.lower()
    assert "update.exe" in sums_text
    assert "RVL-Setup.exe" in sums_text
    setup_exe = DIST_DIR / "RVL-Setup.exe"
    assert setup_exe.is_file()
    assert setup_exe.stat().st_size > 200 * 1024 * 1024, "RVL-Setup.exe must embed the full standalone payload"


def test_standalone_rvl_setup_embedded_install_and_ai_skip(tmp_path: Path) -> None:
    setup_exe = DIST_DIR / "RVL-Setup.exe"
    assert setup_exe.is_file()

    # Copy RVL-Setup.exe alone into an isolated empty folder (no adjacent RVL\ directory!)
    solo_dir = tmp_path / "solo_download"
    solo_dir.mkdir(parents=True, exist_ok=True)
    solo_setup = solo_dir / "RVL-Setup.exe"
    shutil.copy2(setup_exe, solo_setup)

    install_dir = tmp_path / "installed_rvl"
    sm_dir = tmp_path / "start_menu"
    dt_dir = tmp_path / "desktop"
    fake_appdata = tmp_path / "appdata"
    fake_appdata.mkdir(parents=True, exist_ok=True)

    proc = subprocess.run(
        [
            str(solo_setup),
            "/S",
            f"/DIR={install_dir}",
            f"/STARTMENU={sm_dir}",
            f"/DESKTOP={dt_dir}",
            f"/APPDATA={fake_appdata}",
            "/AI=none",
            "/NO_REG",
            "/NO_LAUNCH",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"Standalone setup failed: {proc.stderr}"
    assert (install_dir / "RVL.exe").is_file()
    assert (install_dir / "install-manifest.json").is_file()
    uninst = install_dir / "RVL-Uninstaller.exe"
    assert uninst.is_file()
    assert uninst.stat().st_size < 2 * 1024 * 1024, "RVL-Uninstaller.exe should be the tiny stub, not 282 MB"
    assert (sm_dir / "RVL" / "RVL.lnk").is_file()
    assert (dt_dir / "RVL.lnk").is_file()
    # /AI=none skips model downloads and does not touch config.json
    assert not (fake_appdata / "models").exists()


def test_r5_standalone_updater_sandboxed_in_place_update(tmp_path: Path) -> None:
    assert DOWNLOADS_UPDATE_EXE.is_file(), f"Missing standalone updater: {DOWNLOADS_UPDATE_EXE}"
    assert (DIST_RVL_DIR / "RVL.exe").is_file()

    # 1. Missing-install guard: nonexistent dir & empty dir both exit 2 cleanly
    missing_dir = tmp_path / "does_not_exist"
    res_missing = subprocess.run(
        [str(DOWNLOADS_UPDATE_EXE), "/S", f"/DIR={missing_dir}", "/NO_REG", "/NO_LAUNCH"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res_missing.returncode == 2

    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir(parents=True, exist_ok=True)
    res_empty = subprocess.run(
        [str(DOWNLOADS_UPDATE_EXE), "/S", f"/DIR={empty_dir}", "/NO_REG", "/NO_LAUNCH"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res_empty.returncode == 2

    # 2. Construct an isolated v0.2.3 sandbox install (never touches %LOCALAPPDATA%\Programs\RVL)
    sandbox_dir = tmp_path / "sandbox_rvl"
    shutil.copytree(DIST_RVL_DIR, sandbox_dir)

    portable_txt = sandbox_dir / "portable.txt"
    portable_txt.write_text("portable=1\n", encoding="utf-8")

    data_dir = sandbox_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    data_cfg = data_dir / "config.json"
    data_cfg.write_text(
        json.dumps({"schema_version": 3, "interface": {"private_mode": True, "single_instance_mode": "new_window"}}),
        encoding="utf-8",
    )
    data_marker = data_dir / "user_marker.txt"
    data_marker.write_text("preserve_me\n", encoding="utf-8")
    data_db = data_dir / "rvl.db"
    seed_db = RvlDatabase(data_db)
    seed_db.add_watched_folder(r"C:\PreservedMedia", recursive=True)
    seed_db.close()

    uninstaller = sandbox_dir / "RVL-Uninstaller.exe"
    uninstaller.write_bytes(b"UNINSTALLER-PLACEHOLDER")

    manifest_path = sandbox_dir / "install-manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "app_name": "RVL",
                "app_version": "0.2.3",
                "install_dir": str(sandbox_dir),
                "start_menu_shortcut": r"C:\FakeStartMenu\RVL\RVL.lnk",
                "desktop_shortcut": r"C:\FakeDesktop\RVL.lnk",
                "reg_key": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL",
            }
        ),
        encoding="utf-8",
    )

    # Plant stale v0.2.3 lumen_* files & read-only root file that must be cleaned up
    stale_pkg = sandbox_dir / "_internal" / "lumen_player" / "legacy.py"
    stale_pkg.parent.mkdir(parents=True, exist_ok=True)
    stale_pkg.write_text("# stale v0.2.3 file\n", encoding="utf-8")

    stale_shader = sandbox_dir / "_internal" / "shaders" / "lumen_color.glsl"
    stale_shader.parent.mkdir(parents=True, exist_ok=True)
    stale_shader.write_text("// stale shader\n", encoding="utf-8")

    stale_icon = sandbox_dir / "_internal" / "assets" / "icons" / "lumen.ico"
    stale_icon.parent.mkdir(parents=True, exist_ok=True)
    stale_icon.write_bytes(b"ICO")

    stale_root = sandbox_dir / "stale_root.dll"
    stale_root.write_bytes(b"OLD")
    os.chmod(stale_root, stat.S_IREAD)

    # 3. Running-process lock guard (exit 3 without /KILL_RUNNING) + /KILL_RUNNING recovery
    sandbox_appdata = tmp_path / "sandbox_appdata"
    sandbox_appdata.mkdir(parents=True, exist_ok=True)
    rvl_env = {**os.environ, "APPDATA": str(sandbox_appdata)}
    running_rvl = subprocess.Popen([str(sandbox_dir / "RVL.exe")], env=rvl_env)
    try:
        time.sleep(1.5)
        assert running_rvl.poll() is None, f"Sandboxed RVL.exe exited prematurely with {running_rvl.returncode}"

        lock_proc = subprocess.run(
            [str(DOWNLOADS_UPDATE_EXE), "/S", f"/DIR={sandbox_dir}", "/NO_REG", "/NO_LAUNCH"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert lock_proc.returncode == 3
        # Stale files and v0.2.3 manifest remain untouched when aborted by lock guard
        assert stale_pkg.is_file()
        assert json.loads(manifest_path.read_text(encoding="utf-8"))["app_version"] == "0.2.3"

        update_proc = subprocess.run(
            [str(DOWNLOADS_UPDATE_EXE), "/S", f"/DIR={sandbox_dir}", "/KILL_RUNNING", "/NO_REG", "/NO_LAUNCH"],
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert update_proc.returncode == 0, f"Update failed: {update_proc.stderr}"
        running_rvl.wait(timeout=5)
    finally:
        if running_rvl.poll() is None:
            running_rvl.kill()
            running_rvl.wait(timeout=5)

    # 4. Verify preservation, stale cleanup, manifest update, and updated RVL.exe launchability
    assert portable_txt.read_text(encoding="utf-8") == "portable=1\n"
    assert data_marker.read_text(encoding="utf-8") == "preserve_me\n"
    assert json.loads(data_cfg.read_text(encoding="utf-8"))["interface"]["private_mode"] is True
    preserved_db = RvlDatabase(data_db)
    try:
        folders = preserved_db.list_watched_folders()
        assert len(folders) == 1 and folders[0]["path"].endswith("PreservedMedia")
    finally:
        preserved_db.close()
    assert uninstaller.read_bytes() == b"UNINSTALLER-PLACEHOLDER"

    assert not stale_pkg.exists()
    assert not (sandbox_dir / "_internal" / "lumen_player").exists()
    assert not stale_shader.exists()
    assert not stale_icon.exists()
    assert not stale_root.exists()
    assert not list(sandbox_dir.glob("._update_staging_*"))

    assert (sandbox_dir / "RVL.exe").is_file()
    assert (sandbox_dir / "_internal" / "shaders" / "rvl_color.glsl").is_file()
    assert (sandbox_dir / "_internal" / "shaders" / "rvl_hdr_boost.glsl").is_file()
    assert (sandbox_dir / "_internal" / "shaders" / "rvl_nlmeans.glsl").is_file()
    assert (sandbox_dir / "_internal" / "shaders" / "rvl_sharpen.glsl").is_file()
    assert (sandbox_dir / "_internal" / "assets" / "icons" / "rvl.ico").is_file()

    from rvl import __version__

    updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert updated_manifest["app_version"] == __version__
    assert updated_manifest["start_menu_shortcut"] == r"C:\FakeStartMenu\RVL\RVL.lnk"
    assert updated_manifest["desktop_shortcut"] == r"C:\FakeDesktop\RVL.lnk"
    assert updated_manifest["reg_key"] == r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL"

    # Launch updated RVL.exe in sandboxed APPDATA to confirm it starts cleanly
    relaunch_proc = subprocess.Popen([str(sandbox_dir / "RVL.exe")], env=rvl_env)
    try:
        time.sleep(1.5)
        assert relaunch_proc.poll() is None, f"Updated RVL.exe exited prematurely with {relaunch_proc.returncode}"
    finally:
        if relaunch_proc.poll() is None:
            relaunch_proc.terminate()
            try:
                relaunch_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                relaunch_proc.kill()
                relaunch_proc.wait(timeout=5)
