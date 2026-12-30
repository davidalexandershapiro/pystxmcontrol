#!/usr/bin/env python3
"""Standalone entry point for the acquisition dashboard main window.

Run with:

    python -m pystxmcontrol.gui.dashboard.main            # connect to server if present
    python -m pystxmcontrol.gui.dashboard.main --offline  # force placeholder mode
    python -m pystxmcontrol.gui.dashboard.main --server stxm-control:9999

By default the window tries to connect to the live server (via MainController)
and subscribe to its signals; if no server answers on the command port it falls
back automatically to placeholder mode.  ``--offline`` skips the probe entirely.

The server is the one last chosen in the header's "Connect to server" dialog, or this
machine's own; ``--server`` picks another for one run (see pystxmcontrol.connection).

The window carries its own stylesheet (theme.build_stylesheet), so it
does NOT load qdarktheme.  The palette is the theme saved from the header's
Theme menu (dark by default); ``--theme dark|grey|als`` or $PYSTXM_THEME overrides it
for one run.
"""

import sys
import os
import argparse

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon

from pystxmcontrol import connection
from pystxmcontrol.gui.dashboard import theme
from pystxmcontrol.gui.splash import show_splash, finish_splash

_ICONS_DIR = os.path.join(os.path.dirname(__file__), "..", "icons")


def main():
    parser = argparse.ArgumentParser(description="STXM Control acquisition dashboard")
    parser.add_argument("--offline", action="store_true",
                        help="run in placeholder mode without contacting the server")
    parser.add_argument("--theme", choices=sorted(theme.PALETTES),
                        help="colour theme for this run (default: the saved choice)")
    parser.add_argument("--server", metavar="HOST[:PORT]",
                        help="server to use for this run (default: the saved choice)")
    args, _ = parser.parse_known_args()
    if args.server:
        try:
            connection.use_server(connection.parse_address(args.server))
        except ValueError as e:
            parser.error(f"--server: {e}")

    # The theme must be in place before the window modules are imported: some
    # read the palette at import time.
    if args.theme:
        theme.set_theme(args.theme)
    from pystxmcontrol.gui.dashboard.mainwindow import MainWindowDashboard
    from pystxmcontrol.gui.dashboard.scan_files import window_title
    from pystxmcontrol.gui.dashboard.server_dialog import ensure_server_known

    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(os.path.join(_ICONS_DIR, "pystxmcontrol_icon.png")))
    app.setApplicationName(window_title())
    if not args.offline:
        ensure_server_known()

    # Shown before the window is built: in live mode the constructor probes the
    # control server, which is exactly the delay the splash exists to cover.
    splash = show_splash(app)

    window = MainWindowDashboard(live=not args.offline)
    window.showMaximized()
    finish_splash(splash, window)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
