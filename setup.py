"""Build hook only — all packaging metadata lives in pyproject.toml.

This file used to duplicate the metadata (packages, entry points, dependencies, data
files) and had drifted from pyproject.toml, which silently wins: its package list had
not gained agent_tools, gui/controllers or gui/models; it declared console scripts that
were never installed; and it pinned numpy<2.0, which is not what gets applied. Reading
it gave a wrong picture of the build. What remains is what pyproject.toml cannot
express: a post-install hook for the Linux desktop launcher, stamping the git version
into the built package so an install can say which commit it came from, and refusing an
upgrade that would delete an instrument's configuration.
"""

import importlib.util
import json
import os
import subprocess
import sys

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.develop import develop
from setuptools.command.install import install

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))


def _install_desktop_file():
    """Install a freedesktop .desktop launcher.  Linux only, and never fatal.

    A .desktop file means nothing on macOS or Windows, and update-desktop-database does
    not exist there — check=False suppresses a non-zero exit but NOT the
    FileNotFoundError from a missing executable, which failed the whole wheel build.
    Installing the package must not depend on the desktop environment.
    """
    if not sys.platform.startswith("linux"):
        return
    try:
        icon_path = os.path.join(_REPO_ROOT, "pystxmcontrol", "gui", "icons",
                                 "pystxmcontrol_icon.png")
        desktop_dir = os.path.expanduser("~/.local/share/applications")
        os.makedirs(desktop_dir, exist_ok=True)
        desktop_path = os.path.join(desktop_dir, "pystxmcontrol.desktop")
        with open(desktop_path, "w") as f:
            f.write(
                "[Desktop Entry]\n"
                "Name=pystxmControl\n"
                # The console script from pyproject.toml, not a module path: python -m
                # would need the right interpreter on PATH, which a launcher has no way
                # to guarantee.
                "Exec=stxmcontrol\n"
                f"Icon={icon_path}\n"
                "Type=Application\n"
                "Categories=Science;\n"
            )
        subprocess.run(["update-desktop-database", desktop_dir], check=False)
        print(f"Installed desktop file: {desktop_path}")
    except Exception as e:                      # never fail an install over a launcher
        print(f"Skipped desktop file: {e}")


def _load(name):
    """A pystxmcontrol module loaded by path: importing the package would need its
    dependencies."""
    spec = importlib.util.spec_from_file_location(
        f"_pystxm_{name}", os.path.join(_REPO_ROOT, "pystxmcontrol", f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _protect_config():
    """Stop before pip deletes the live configuration (see config_paths.py).

    pip builds the new version before it removes the old one, so failing here leaves the
    working install as it was.  It cannot help when the build runs in another environment
    (uv, or a wheel built elsewhere)."""
    if os.environ.get("PYSTXM_DISCARD_CONFIG") == "1":
        return
    at_risk = _load("config_paths").unmigrated_config()
    if at_risk:
        raise SystemExit(
            f"\nNOT INSTALLED: this upgrade would delete the live configuration in {at_risk}\n"
            "Copy it to its new location first, then install again:\n\n"
            f"    {sys.executable} {os.path.join('pystxmcontrol', 'config_paths.py')} init\n\n"
            "On a computer that only runs the dashboard those files are not needed: set\n"
            "PYSTXM_DISCARD_CONFIG=1 for the install, and choose the server when it starts.\n")


class _StampedBuild(build_py):
    """Record the git version in the built package (see pystxmcontrol/version.py).

    Written to the build output only, never the source tree.  An editable install has
    no build output and needs no stamp: it runs from the clone, which git describes.
    """

    def run(self):
        _protect_config()
        super().run()
        if getattr(self, "editable_mode", False):
            return
        package = os.path.join(_REPO_ROOT, "pystxmcontrol")
        version = _load("version")
        target = os.path.join(self.build_lib, "pystxmcontrol", version.STAMP_NAME)
        # build/ is reused between builds, so never leave an earlier stamp behind.
        if os.path.exists(target):
            os.remove(target)
        info = version.git_info(package)
        if info:
            with open(target, "w") as f:
                json.dump(info, f)


class _PostInstall(install):
    def run(self):
        super().run()
        _install_desktop_file()


class _PostDevelop(develop):
    def run(self):
        super().run()
        _install_desktop_file()


setup(cmdclass={"build_py": _StampedBuild, "install": _PostInstall, "develop": _PostDevelop})
