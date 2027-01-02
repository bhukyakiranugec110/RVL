"""Solid-opaque VLC-style in-app software update dialog (Check -> Download -> Verify SHA-256 -> Restart)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rvl import __version__
from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.updater import (
    RELEASES_PAGE_URL,
    ReleaseInfo,
    UpdateCheckWorker,
    UpdateDownloadWorker,
    is_newer_version,
    launch_installer_and_prepare_restart,
)
from rvl.ui.tokens import main_button_color, main_button_qss, small_text, surface, ui_font


class UpdateDialog(QDialog):
    """Checks GitHub Releases, downloads RVL-Setup.exe inside RVL, verifies SHA-256, and restarts cleanly."""

    restart_for_update = Signal()

    def __init__(
        self,
        config: AppConfig,
        store: ConfigStore,
        parent: QWidget | None = None,
        *,
        initial_info: ReleaseInfo | None = None,
        auto_check: bool = True,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.store = store
        self._info: ReleaseInfo | None = initial_info
        self._dl_worker: UpdateDownloadWorker | None = None
        self._check_worker: UpdateCheckWorker | None = None
        self.setWindowTitle("Check for Updates — RVL")
        self.resize(520, 390)
        self.setStyleSheet(
            f"QDialog {{ background-color: {surface('#141720')}; color: #FFFFFF; }}"
            f"QPlainTextEdit {{ background-color: {surface('#0E1118', 0.3)}; }}"
            f"QProgressBar::chunk {{ background-color: {main_button_color()}; border-radius: 5px; }}"
            """
            QLabel { background: transparent; color: #FFFFFF; }
            QPlainTextEdit {
                color: #E2E8F0;
                border: 1px solid rgba(255, 255, 255, 28);
                border-radius: 8px;
                padding: 8px;
                font-size: 12px;
            }
            QCheckBox { color: #CBD5E1; background: transparent; spacing: 8px; }
            QProgressBar {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 28);
                border-radius: 6px;
                height: 16px;
                text-align: center;
                color: #FFFFFF;
                font-size: 11px;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 16);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 34);
                border-radius: 8px;
                padding: 7px 14px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: rgba(255, 255, 255, 28); }
            QPushButton:disabled { color: rgba(255, 255, 255, 90); }
            """
            + main_button_qss("QPushButton#PrimaryBtn")
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        self.lbl_title = QLabel(f"RVL v{__version__}")
        self.lbl_title.setFont(ui_font(15, QFont.Weight.Bold))
        root.addWidget(self.lbl_title)

        self.lbl_status = QLabel("Ready to check GitHub Releases for updates.")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        root.addWidget(self.lbl_status)

        self.txt_notes = QPlainTextEdit()
        self.txt_notes.setReadOnly(True)
        self.txt_notes.setPlaceholderText("Release notes will appear here when an update is found.")
        root.addWidget(self.txt_notes, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        self.chk_auto = QCheckBox("Check for updates automatically on startup (optional)")
        self.chk_auto.setChecked(bool(getattr(self.config.interface, "auto_check_updates", False)))
        self.chk_auto.toggled.connect(self._on_auto_toggled)
        root.addWidget(self.chk_auto)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_releases = QPushButton("Open Releases Page")
        self.btn_releases.clicked.connect(self._open_releases)
        self.btn_check = QPushButton("Check Again")
        self.btn_check.clicked.connect(self.start_check)
        self.btn_cancel_dl = QPushButton("Cancel")
        self.btn_cancel_dl.setVisible(False)
        self.btn_cancel_dl.clicked.connect(self._cancel_download)
        self.btn_install = QPushButton("Download & Install")
        self.btn_install.setObjectName("PrimaryBtn")
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self.start_download_and_install)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)

        btns.addWidget(self.btn_releases)
        btns.addWidget(self.btn_check)
        btns.addStretch(1)
        btns.addWidget(self.btn_cancel_dl)
        btns.addWidget(self.btn_install)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

        if initial_info is not None:
            self._apply_release_info(initial_info)
        elif auto_check:
            self.start_check()

    def _on_auto_toggled(self, checked: bool) -> None:
        self.config.interface.auto_check_updates = bool(checked)
        self.store.save(self.config)

    def _open_releases(self) -> None:
        url = self._info.html_url if (self._info and self._info.html_url) else RELEASES_PAGE_URL
        QDesktopServices.openUrl(QUrl(url))

    def start_check(self) -> None:
        self.btn_check.setEnabled(False)
        self.btn_install.setEnabled(False)
        self.lbl_status.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        self.lbl_status.setText("Checking GitHub Releases for a newer version...")
        worker = UpdateCheckWorker()
        self._check_worker = worker
        worker.signals.finished.connect(self._on_check_finished)
        QThreadPool.globalInstance().start(worker)

    def _on_check_finished(self, info: ReleaseInfo | None, err: str) -> None:
        self.btn_check.setEnabled(True)
        if err or info is None:
            self.lbl_status.setStyleSheet("color: #FCA5A5; font-size: 12px;")
            self.lbl_status.setText(f"Could not check for updates: {err or 'Unknown error'}")
            return
        self._apply_release_info(info)

    def _apply_release_info(self, info: ReleaseInfo) -> None:
        self._info = info
        self.txt_notes.setPlainText(info.notes or f"Release {info.tag_name}")
        if is_newer_version(info.version, __version__):
            sz_mb = info.asset_size / (1024 * 1024) if info.asset_size > 0 else 0.0
            sz_note = f" ({sz_mb:.1f} MB)" if sz_mb > 0 else ""
            self.lbl_title.setText(f"Update available: v{info.version}")
            self.lbl_status.setStyleSheet("color: #86EFAC; font-size: 12px;")
            self.lbl_status.setText(
                f"You have v{__version__}. Latest is v{info.version}{sz_note} — verified with SHA-256 before installing."
            )
            self.btn_install.setEnabled(bool(info.download_url))
        else:
            self.lbl_title.setText(f"RVL v{__version__} is up to date")
            self.lbl_status.setStyleSheet(f"color: {small_text('#93C5FD')}; font-size: 12px;")
            self.lbl_status.setText(f"Latest release on GitHub is v{info.version}.")
            self.btn_install.setEnabled(False)

    def start_download_and_install(self) -> None:
        if self._info is None or self._dl_worker is not None:
            return
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.btn_install.setEnabled(False)
        self.btn_check.setEnabled(False)
        self.btn_cancel_dl.setVisible(True)
        self.lbl_status.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        worker = UpdateDownloadWorker(self._info)
        self._dl_worker = worker
        worker.signals.progress.connect(self._on_dl_progress)
        worker.signals.finished.connect(self._on_dl_finished)
        QThreadPool.globalInstance().start(worker)

    def _cancel_download(self) -> None:
        if self._dl_worker is not None:
            self._dl_worker.cancel_event.set()

    def _on_dl_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(max(0, min(100, pct)))
        self.lbl_status.setText(msg)

    def _on_dl_finished(self, ok: bool, local_path: str, msg: str) -> None:
        self._dl_worker = None
        self.btn_cancel_dl.setVisible(False)
        self.btn_check.setEnabled(True)
        if not ok:
            self.btn_install.setEnabled(bool(self._info and self._info.download_url))
            self.lbl_status.setStyleSheet("color: #FCA5A5; font-size: 12px;")
            self.lbl_status.setText(f"Update failed: {msg}")
            return

        launched, lmsg = launch_installer_and_prepare_restart(Path(local_path))
        if launched:
            self.lbl_status.setStyleSheet("color: #86EFAC; font-size: 12px;")
            self.lbl_status.setText("Verified! Restarting to apply update...")
            self.restart_for_update.emit()
            self.close()
            app = QApplication.instance()
            if app is not None:
                app.quit()
        else:
            self.btn_install.setEnabled(True)
            self.lbl_status.setStyleSheet("color: #FDE68A; font-size: 12px;")
            self.lbl_status.setText(lmsg)

    def closeEvent(self, event) -> None:
        if self._dl_worker is not None:
            self._dl_worker.cancel_event.set()
        super().closeEvent(event)
