"""One GEE-Assist at a time.

Closing the window leaves the app running in the background, so starting it again (the desktop
shortcut, the Start menu) must bring that copy back rather than start a second one that would
work on the same downloads. The first copy listens on a local socket; a later one connects, asks
it to show its window, and exits.

The socket is closed as the app starts quitting, so a restart (after choosing a layout, or an
update) can start the new copy straight away.
"""

from __future__ import annotations

import getpass

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

SHOW = b"show"
CONNECT_MS = 500


def _server_name() -> str:
    try:
        user = getpass.getuser()
    except Exception:   # noqa: BLE001 - no user name: one name for everyone on this computer
        user = "user"
    return f"GEE-Assist-{''.join(c for c in user if c.isalnum()) or 'user'}"


def ask_running_copy_to_show(name: str | None = None) -> bool:
    """True if another copy of the app is running (it has been asked to show its window)."""
    socket = QLocalSocket()
    socket.connectToServer(name or _server_name())
    if not socket.waitForConnected(CONNECT_MS):
        return False
    socket.write(SHOW)
    socket.flush()
    socket.waitForBytesWritten(CONNECT_MS)
    socket.disconnectFromServer()
    return True


class SingleInstance(QObject):
    """Listens for later copies of the app; ``show_requested`` when one starts."""

    show_requested = pyqtSignal()

    def __init__(self, name: str | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self._name = name or _server_name()
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)
        if not self._server.listen(self._name):
            # a copy that crashed may have left its name behind (not on Windows, but elsewhere)
            QLocalServer.removeServer(self._name)
            self._server.listen(self._name)

    def close(self) -> None:
        self._server.close()

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.readyRead.connect(lambda socket=socket: self._read(socket))
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read(socket)

    def _read(self, socket: QLocalSocket) -> None:
        if bytes(socket.readAll()).strip() == SHOW:
            self.show_requested.emit()
