"""Application entry point: CLI dispatch, single instance, Qt app setup."""
from __future__ import annotations

import getpass
import json
import os
import sys

from folio import APP_ID, APP_NAME, APP_ORG, __version__


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from folio import cli
    if argv and (argv[0] in cli.COMMANDS or argv[0] in ("-h", "--help", "--version")):
        return cli.main(argv)
    return run_gui(argv)


def _server_name() -> str:
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return f"{APP_ID}-{user}"


def _send_to_running_instance(files: list[str]) -> bool:
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(_server_name())
    if not sock.waitForConnected(300):
        return False
    sock.write(json.dumps({"open": files}).encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _start_server(win):
    from PySide6.QtNetwork import QLocalServer
    name = _server_name()
    QLocalServer.removeServer(name)
    server = QLocalServer(win)
    server.listen(name)

    def on_connection():
        conn = server.nextPendingConnection()
        buf = bytearray()

        def on_read():
            buf.extend(bytes(conn.readAll()))

        def on_done():
            try:
                msg = json.loads(bytes(buf).decode("utf-8") or "{}")
            except ValueError:
                return
            win.activate_from_other_instance()
            files = [f for f in msg.get("open", []) if isinstance(f, str)]
            if files:
                win.open_paths(files)

        conn.readyRead.connect(on_read)
        conn.disconnected.connect(on_done)

    server.newConnection.connect(on_connection)
    return server


def run_gui(argv: list[str]) -> int:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0]] + argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORG)
    app.setApplicationVersion(__version__)
    files = [os.path.abspath(a) for a in argv if not a.startswith("-")]
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    try:
        os.chdir(os.path.expanduser("~"))     # do not keep the PDF's folder (a USB stick) busy
    except OSError:
        pass
    if "--new-instance" not in argv and _send_to_running_instance(files):
        return 0
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass

    from folio.settings import Settings
    from folio.ui import i18n, theme
    from folio.ui.appicon import app_icon
    from folio.ui.main_window import MainWindow

    settings = Settings()
    theme.apply_theme(app, settings.get("theme", "system"))
    app.setWindowIcon(app_icon())
    i18n.install(app, settings.get("language", "system"))
    win = MainWindow(settings)
    server = _start_server(win)  # noqa: F841 - keep a reference
    if settings.get("window/maximized", False):
        win.showMaximized()
    else:
        win.show()
    if files:
        QTimer.singleShot(0, lambda: win.open_paths(files))
    return app.exec()
