"""Unit & UI tests for RVL's opt-in VLC-style in-app GitHub Releases updater."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from rvl import __version__
from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.updater import (
    ReleaseInfo,
    UpdateDownloadWorker,
    fetch_latest_release,
    is_newer_version,
    parse_sha256sums_for_file,
    parse_version_tuple,
)
from rvl.ui.dialogs.update_dialog import UpdateDialog


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(body)
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False


def test_version_comparison_and_parsing() -> None:
    assert __version__ == "0.6.12"
    assert parse_version_tuple("v0.6.12") == (0, 6, 12)
    assert parse_version_tuple("0.6.12-beta.1") == (0, 6, 12)
    assert is_newer_version("v0.6.12", "0.6.7") is True
    assert is_newer_version("0.7", "0.6.99") is True
    assert is_newer_version("v0.6.12", "0.6.12") is False
    assert is_newer_version("v0.6.11", "0.6.12") is False


def test_parse_sha256sums_for_file() -> None:
    valid = "a" * 64
    other = "b" * 64
    text = "\n".join(
        [
            "\ufeff# comment line",
            f"{other}  download_ai_pack.ps1",
            f"{valid.upper()} *RVL-Setup.exe",
            "not-a-hash  broken.exe",
        ]
    )
    assert parse_sha256sums_for_file(text, "RVL-Setup.exe") == valid
    assert parse_sha256sums_for_file(text, "missing.exe") == ""


def test_fetch_latest_release_parses_assets_and_digest() -> None:
    digest_hex = "c" * 64
    payload = {
        "tag_name": "v0.6.99",
        "html_url": "https://github.com/bhukyakiranugec110/RVL/releases/tag/v0.6.99",
        "body": "Test release notes",
        "assets": [
            {
                "name": "RVL-Setup.exe",
                "browser_download_url": "https://example.test/RVL-Setup.exe",
                "size": 123456,
                "digest": f"sha256:{digest_hex}",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://example.test/SHA256SUMS.txt",
            },
        ],
    }
    with patch("rvl.engine.updater.urllib.request.urlopen", return_value=_FakeResponse(json.dumps(payload).encode())):
        info = fetch_latest_release("https://example.test/api")

    assert info.version == "0.6.99"
    assert info.tag_name == "v0.6.99"
    assert info.download_url == "https://example.test/RVL-Setup.exe"
    assert info.asset_size == 123456
    assert info.asset_digest_sha256 == digest_hex
    assert info.checksums_url == "https://example.test/SHA256SUMS.txt"


def test_download_worker_verifies_sha256_and_handles_failures(tmp_path: Path) -> None:
    data = b"RVL-FAKE-INSTALLER-BYTES" * 100
    good_sha = hashlib.sha256(data).hexdigest()

    # 1. Refuses missing checksum
    info_no_sha = ReleaseInfo(
        version="0.6.99",
        tag_name="v0.6.99",
        html_url="https://example.test/rel",
        notes="",
        asset_name="RVL-Setup.exe",
        download_url="https://example.test/RVL-Setup.exe",
        asset_size=len(data),
        asset_digest_sha256="",
        checksums_url="",
    )
    results: list[tuple[bool, str, str]] = []
    w = UpdateDownloadWorker(info_no_sha, dest_dir=tmp_path)
    w.signals.finished.connect(lambda ok, p, m: results.append((ok, p, m)))
    w.run()
    assert results == [(False, "", "Refusing to install: missing SHA-256 checksum on release.")]

    # 2. Rejects & deletes on SHA-256 mismatch
    info_bad = ReleaseInfo(
        version="0.6.99",
        tag_name="v0.6.99",
        html_url="https://example.test/rel",
        notes="",
        asset_name="RVL-Setup.exe",
        download_url="https://example.test/RVL-Setup.exe",
        asset_size=len(data),
        asset_digest_sha256="d" * 64,
        checksums_url="",
    )
    results.clear()
    w = UpdateDownloadWorker(info_bad, dest_dir=tmp_path)
    w.signals.finished.connect(lambda ok, p, m: results.append((ok, p, m)))
    with patch("rvl.engine.updater.urllib.request.urlopen", return_value=_FakeResponse(data)):
        w.run()
    assert len(results) == 1 and results[0][0] is False and "mismatch" in results[0][2].lower()
    assert not (tmp_path / "RVL-Setup-0.6.99.exe").exists()
    assert not (tmp_path / "RVL-Setup-0.6.99.exe.part").exists()

    # 3. Succeeds & verifies on matching SHA-256, then reuses cached verified file
    info_good = ReleaseInfo(
        version="0.6.99",
        tag_name="v0.6.99",
        html_url="https://example.test/rel",
        notes="",
        asset_name="RVL-Setup.exe",
        download_url="https://example.test/RVL-Setup.exe",
        asset_size=len(data),
        asset_digest_sha256=good_sha,
        checksums_url="",
    )
    results.clear()
    w = UpdateDownloadWorker(info_good, dest_dir=tmp_path)
    w.signals.finished.connect(lambda ok, p, m: results.append((ok, p, m)))
    with patch("rvl.engine.updater.urllib.request.urlopen", return_value=_FakeResponse(data)):
        w.run()
    dst = tmp_path / "RVL-Setup-0.6.99.exe"
    assert results[0][0] is True and Path(results[0][1]) == dst
    assert dst.read_bytes() == data

    results.clear()
    w2 = UpdateDownloadWorker(info_good, dest_dir=tmp_path)
    w2.signals.finished.connect(lambda ok, p, m: results.append((ok, p, m)))
    with patch("rvl.engine.updater.urllib.request.urlopen", side_effect=AssertionError("should reuse cache")):
        w2.run()
    assert results[0][0] is True and "ready" in results[0][2].lower()

    # 4. Respects cancel_event before reading body
    info_cancel = ReleaseInfo(
        version="0.7.0",
        tag_name="v0.7.0",
        html_url="https://example.test/rel",
        notes="",
        asset_name="RVL-Setup.exe",
        download_url="https://example.test/RVL-Setup.exe",
        asset_size=len(data),
        asset_digest_sha256=good_sha,
        checksums_url="",
    )
    results.clear()
    w3 = UpdateDownloadWorker(info_cancel, dest_dir=tmp_path)
    w3.cancel_event.set()
    w3.signals.finished.connect(lambda ok, p, m: results.append((ok, p, m)))
    with patch("rvl.engine.updater.urllib.request.urlopen", return_value=_FakeResponse(data)):
        w3.run()
    assert results[0][0] is False and "cancelled" in results[0][2].lower()


def test_update_dialog_and_opt_in_default(tmp_path: Path) -> None:
    _get_app()
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = store.load()
    assert cfg.interface.auto_check_updates is False

    older = ReleaseInfo(
        version=__version__,
        tag_name=f"v{__version__}",
        html_url="https://example.test/rel",
        notes="Same release",
        asset_name="RVL-Setup.exe",
        download_url="https://example.test/RVL-Setup.exe",
        asset_size=1024,
        asset_digest_sha256="a" * 64,
        checksums_url="",
    )
    dlg = UpdateDialog(cfg, store, initial_info=older, auto_check=False)
    assert dlg.btn_install.isEnabled() is False
    assert dlg.chk_auto.isChecked() is False

    dlg.chk_auto.setChecked(True)
    reloaded = store.load()
    assert reloaded.interface.auto_check_updates is True

    newer = ReleaseInfo(
        version="0.99.0",
        tag_name="v0.99.0",
        html_url="https://example.test/rel",
        notes="Big update",
        asset_name="RVL-Setup.exe",
        download_url="https://example.test/RVL-Setup.exe",
        asset_size=2 * 1024 * 1024,
        asset_digest_sha256="a" * 64,
        checksums_url="",
    )
    dlg._apply_release_info(newer)
    assert dlg.btn_install.isEnabled() is True
    assert "0.99.0" in dlg.lbl_title.text()
    dlg.close()


def test_main_window_help_menu_has_check_for_updates(tmp_path: Path) -> None:
    from rvl.ui.main_window import MainWindow

    app = _get_app()
    store = ConfigStore(base_dir=tmp_path / "cfg")
    cfg = AppConfig()
    cfg.interface.data_dir = str(tmp_path / "data")
    cfg.interface.remember_window = False
    cfg.interface.window_maximized = False
    cfg.interface.start_fullscreen = False
    store.save(cfg)

    win = MainWindow(store=store, config=cfg, initial_files=[], spawn_new_window_cb=lambda _f: None)
    try:
        assert win.config.interface.auto_check_updates is False
        help_actions = []
        for top in win._menu_bar.actions():
            if top.text().replace("&", "") == "Help" and top.menu() is not None:
                help_actions = [a.text() for a in top.menu().actions()]
        assert "Check for Updates..." in help_actions
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()
