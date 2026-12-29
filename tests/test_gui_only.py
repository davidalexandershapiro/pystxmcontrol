"""The dashboard must work on a computer without the hardware packages."""

import os
import subprocess
import sys

import pytest

HARDWARE = ("usb", "usbtmc", "pylibftdi", "pyvisa", "epics", "serial", "pipython")
BLOCK = f"""
import sys
class Missing:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {HARDWARE!r}:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
sys.meta_path.insert(0, Missing())
sys.argv = ["app"]
"""


def run(code):
    return subprocess.run([sys.executable, "-c", BLOCK + code], capture_output=True, text=True,
                          timeout=100, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))


def test_the_clients_do_not_need_the_hardware_packages():
    pytest.importorskip("PySide6")
    result = run("""
import importlib
for name in ("controller.client", "controller.scripter", "controller.script_runner",
             "gui.dashboard.mainwindow", "gui.dashboard.browser_app",
             "gui.dashboard.analysis_app", "gui.dashboard.script_app",
             "gui.controllers.main_controller", "gui.mainwindow_mvc", "mcp.server"):
    importlib.import_module("pystxmcontrol." + name)
print("drivers loaded:", [m for m in sys.modules if m.startswith("pystxmcontrol.drivers")])
""")
    assert result.returncode == 0, result.stderr[-2000:]
    assert "drivers loaded: []" in result.stdout


def test_the_server_says_what_is_missing():
    result = run("import pystxmcontrol.controller.server")
    assert result.returncode == 1
    assert "hardware packages are not installed" in result.stderr
    assert "Traceback" not in result.stderr
