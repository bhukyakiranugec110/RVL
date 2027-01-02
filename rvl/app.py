"""Application bootstrap, multi-window + single-instance IPC, portable mode, and Windows 11 theme."""

from __future__ import annotations

import json
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from rvl import __app_name__, __org_name__
from rvl.config.settings import ConfigStore
from rvl.engine.dll_loader import prepare_mpv_environment
from rvl.storage.database import RvlDatabase, migrate_legacy_database
from rvl.ui.themes import apply_theme
from rvl.ui.tokens import set_force_transparency, set_look_choices

IPC_SERVER_NAME = "RVL_SingleInstance_v1"
_OPEN_WINDOWS: list = []


def try_forward_to_running_instance(files: list[str]) -> bool:
    """If another RVL instance is listening, forward CLI files and return True."""
    sock = QLocalSocket()
    sock.connectToServer(IPC_SERVER_NAME)
    if not sock.waitForConnected(250):
        return False
    payload = json.dumps({"files": files}).encode("utf-8")
    sock.write(payload)
    sock.flush()
    sock.waitForBytesWritten(500)
    sock.disconnectFromServer()
    return True


def run_app(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    prepare_mpv_environment()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication([sys.argv[0], *args])
    app.setApplicationName(__app_name__)
    app.setOrganizationName(__org_name__)

    store = ConfigStore()
    config = store.load()

    if config.interface.single_instance_mode == "reuse" and try_forward_to_running_instance(args):
        return 0

    set_force_transparency(bool(getattr(config.interface, "force_transparency", False)))
    set_look_choices(config.interface.accent_color, config.interface.glass_solidity, config.interface.color_palette)
    apply_theme(
        app,
        config.interface.theme,
        config.interface.win11_backdrop,
        config.interface.touch_mode,
        app_style=getattr(config.interface, "app_style", "windows"),
        appearance_preset=getattr(config.interface, "appearance_preset", "auto"),
        reduce_transparency=bool(getattr(config.interface, "reduce_transparency", False)),
        reduce_motion=bool(getattr(config.interface, "reduce_motion", False)),
    )

    from rvl.ui.main_window import MainWindow

    db_path = migrate_legacy_database(store.data_dir_for(config))
    shared_db = RvlDatabase(db_path)

    def _on_sibling_started_playing(active_win: MainWindow) -> None:
        for win in list(_OPEN_WINDOWS):
            if win is active_win:
                continue
            if config.interface.auto_pause_other_windows and not win._paused and not win._idle:
                win.mpv.set_paused(True)
            if config.interface.auto_mute_other_windows and not win.config.audio.muted:
                win.mpv.set_prop("mute", True)

    def _spawn_window(files: list[str]) -> MainWindow:
        win = MainWindow(
            store=store,
            config=config,
            initial_files=files,
            spawn_new_window_cb=_spawn_window,
            db=shared_db,
        )
        def _on_win_destroyed(_obj: object = None, w: MainWindow = win) -> None:
            for idx, existing in enumerate(list(_OPEN_WINDOWS)):
                if existing is w:
                    _OPEN_WINDOWS.pop(idx)
                    break

        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        _OPEN_WINDOWS.append(win)
        win.playback_started_broadcast.connect(_on_sibling_started_playing)
        win.destroyed.connect(_on_win_destroyed)
        win.show()
        if bool(getattr(config.interface, "start_fullscreen", True)):
            win.enter_fullscreen()
        return win

    primary = _spawn_window(args)
    if not args:
        QTimer.singleShot(0, primary.open_first_screen)

    # Single-instance local IPC server (when reuse mode is enabled)
    server = QLocalServer(app)
    if config.interface.single_instance_mode == "reuse":
        QLocalServer.removeServer(IPC_SERVER_NAME)
        if server.listen(IPC_SERVER_NAME):

            def _on_new_connection() -> None:
                conn = server.nextPendingConnection()
                if not conn:
                    return

                # Large multi-file selections can arrive in several chunks: buffer until the
                # JSON parses (or the sender disconnects) instead of trusting the first read.
                state = {"buf": bytearray(), "done": False}

                def _handle(raw: str, data: object) -> None:
                    target_win = _OPEN_WINDOWS[0] if _OPEN_WINDOWS else primary
                    if not raw:
                        target_win.raise_()
                        target_win.activateWindow()
                        return
                    raw_files: list[str] = []
                    if isinstance(data, dict):
                        raw_files = [str(f) for f in data.get("files", []) if isinstance(f, str)]
                    enqueue = any(f.lower() in ("--enqueue", "-e") for f in raw_files)
                    files = [f for f in raw_files if f.lower() not in ("--enqueue", "-e")]
                    if files:
                        target_win.open_external_targets(files, replace=not enqueue)
                    else:
                        target_win.raise_()
                        target_win.activateWindow()

                def _finish(force: bool) -> None:
                    if state["done"]:
                        return
                    raw = bytes(state["buf"]).decode("utf-8", errors="replace").strip()
                    data: object = None
                    if raw:
                        try:
                            data = json.loads(raw)
                        except ValueError:
                            if not force:
                                return  # incomplete payload; wait for more bytes
                    state["done"] = True
                    conn.close()
                    conn.deleteLater()
                    _handle(raw, data)

                def _read_ready() -> None:
                    state["buf"] += bytes(conn.readAll())
                    _finish(force=False)

                def _disconnected() -> None:
                    state["buf"] += bytes(conn.readAll())
                    _finish(force=True)

                conn.readyRead.connect(_read_ready)
                conn.disconnected.connect(_disconnected)

            server.newConnection.connect(_on_new_connection)

    rc = app.exec()
    try:
        server.close()
        QLocalServer.removeServer(IPC_SERVER_NAME)
    except Exception:
        pass
    shared_db.close()
    return rc
