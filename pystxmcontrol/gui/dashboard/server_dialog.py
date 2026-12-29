"""Asking for the server's address: at the first start, and from the dashboard's header."""

from PySide6.QtWidgets import QInputDialog, QLineEdit, QMessageBox

from pystxmcontrol import connection

TITLE = "Connect to server"


def server_answers(address):
    try:
        return isinstance(connection.ask(address, {"command": "getStatus"}), dict)
    except Exception:               # nothing there, or something that isn't our server
        return False


def ask_for_server(parent=None):
    """Ask for an address and remember it for this user.

    Returns ``(address, whether a server answered there)``, or None if cancelled.  An
    address nobody answers at is only kept if the user confirms it."""
    now = connection.server_address()
    text = "" if now.source == "default" else str(now)
    while True:
        text, ok = QInputDialog.getText(
            parent, TITLE, "Address of the computer running stxmserver (host or host:port):",
            QLineEdit.Normal, text)
        if not ok or not text.strip():
            return None
        try:
            address = connection.parse_address(text)
        except ValueError as e:
            QMessageBox.warning(parent, TITLE, str(e))
            continue
        answered = server_answers(address)
        if answered or QMessageBox.question(
                parent, TITLE, f"No STXM server answered at {address}. Use this address anyway?",
                QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            break
    try:
        connection.save_server(address)
    except OSError as e:
        QMessageBox.warning(parent, TITLE, f"Could not save the server address: {e}")
    return address, answered


def ensure_server_known():
    """Before an app builds its window: on a computer that has never been told where the
    server is, and isn't running one, ask.  The window is then built from that server's
    settings (tabs, name, agent) instead of catching up afterwards."""
    address = connection.server_address()
    if address.source != "default" or server_answers(address):
        return
    chosen = ask_for_server()
    if chosen:
        connection.use_server(chosen[0])
