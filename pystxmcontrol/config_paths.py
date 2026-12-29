"""Where the instrument's live configuration is, and how it gets there.

The live files (``main.json``, ``motor.json``, ``daq.json``, ``scan.json``, ...) belong
to the instrument, not to the installed software, so installing never touches them.  The
package carries templates; ``stxmserver --init-config`` copies the ones that are missing.

The folder is, in order:

1. ``$PYSTXM_CFG_DIR``, if set;
2. ``/etc/stxm`` (``%PROGRAMDATA%\\stxm`` on Windows), if it holds a ``main.json``;
3. ``<sys.prefix>/pystxmcontrol_cfg``, where releases up to 1.1 kept it, if it holds one.

Upgrading from 1.1 with pip DELETES the files in (3), because pip installed them and the
new version no longer ships them.  Copy them first, from the new source tree, with the
instrument's own Python::

    python pystxmcontrol/config_paths.py init

Standard library only, and importable by path: that command runs before the new version
is installed, and setup.py uses ``unmigrated_config`` to refuse an upgrade that would
lose the files.
"""

import argparse
import glob
import os
import shutil
import sys
import sysconfig

CFG_DIR_ENV = "PYSTXM_CFG_DIR"
MAIN = "main.json"
REQUIRED = ("main.json", "motor.json", "daq.json", "scan.json")
LEGACY_NAME = "pystxmcontrol_cfg"
TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config_templates")
_NOT_CONFIG = ("log.txt",)


class ConfigError(RuntimeError):
    """The configuration is missing or unusable; the message says what to do."""


def system_dir():
    """The standard folder for this machine's configuration."""
    if os.name == "nt":
        return os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "stxm")
    return "/etc/stxm"


def legacy_dir():
    """Where releases up to 1.1 kept the configuration: inside the Python environment."""
    return os.path.join(sys.prefix, LEGACY_NAME)


def _override():
    return (os.environ.get(CFG_DIR_ENV) or "").strip() or None


def config_dir():
    """The folder the configuration is read from (see the module docstring).

    An override is returned even if nothing is there, so a wrong path is reported rather
    than another folder being used silently.  With no configuration anywhere this is the
    standard folder, which is where one should be created."""
    override = _override()
    if override:
        return override
    for path in (system_dir(), legacy_dir()):
        if os.path.isfile(os.path.join(path, MAIN)):
            return path
    return system_dir()


def config_file(name):
    return os.path.join(config_dir(), name)


def check_server_config():
    """The folder, once it is known to be complete and writable; else ``ConfigError``.

    The server saves motor offsets and the last scan here, so an unwritable folder would
    otherwise only show up as a failed scan."""
    path = config_dir()
    missing = [n for n in REQUIRED if not os.path.isfile(os.path.join(path, n))]
    if missing:
        raise ConfigError(
            f"No usable configuration in {path}: missing {', '.join(missing)}.\n"
            "Create the missing files with:  stxmserver --init-config")
    locked = [n for n in ("main.json", "motor.json")
              if not os.access(os.path.join(path, n), os.W_OK)]
    if locked:
        raise ConfigError(
            f"The server must be able to write {', '.join(locked)} in {path}, and this "
            "account cannot. Give the account that runs the server write access.")
    return path


def init_config(target=None, source=None, report=print):
    """Create the configuration in *target*, copying only files that are not there.

    They come from *source* (default: the folder in the Python environment used up to
    1.1), then from the templates for whatever is still missing.  Nothing is overwritten
    or removed.  Returns the files created."""
    target = os.path.abspath(target or _override() or system_dir())
    if source is not None and not os.path.isdir(source):
        raise ConfigError(f"{source} is not a folder.")
    source = os.path.abspath(source or legacy_dir())
    try:
        os.makedirs(target, exist_ok=True)
        if not os.access(target, os.W_OK):
            raise PermissionError(target)
    except PermissionError:
        raise ConfigError(
            f"This account cannot write to {target}. Create it once, owned by the account "
            f"that runs the server:\n\n    sudo install -d -o $USER {target}\n\n"
            "then run this command again.") from None
    created = []
    for origin, label in ((source, source), (TEMPLATES_DIR, "template")):
        if not os.path.isdir(origin) or os.path.realpath(origin) == os.path.realpath(target):
            continue
        for folder, _, names in os.walk(origin):
            relative = os.path.relpath(folder, origin)
            for name in sorted(names):
                dest = os.path.normpath(os.path.join(target, relative, name))
                if name in _NOT_CONFIG or os.path.lexists(dest):
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                # Copy beside it, then rename: an interrupted copy must not leave half
                # a file that the next run would take for the real one.
                shutil.copy2(os.path.join(folder, name), dest + ".partial")
                os.replace(dest + ".partial", dest)
                created.append(dest)
                report(f"created {dest}  (from {label})")
    if not created:
        report(f"nothing to do: {target} already has every file")
    return created


def unmigrated_config():
    """The old configuration folder if upgrading with pip would delete the live files.

    That is when pip installed them (they are in the installed version's RECORD) and they
    are still the ones in use.  Otherwise None."""
    path = legacy_dir()
    if (not os.path.isfile(os.path.join(path, MAIN))
            or os.path.realpath(config_dir()) != os.path.realpath(path)):
        return None
    site = sysconfig.get_path("purelib")
    for record in glob.glob(os.path.join(site, "pystxmcontrol-*.dist-info", "RECORD")):
        with open(record, encoding="utf-8") as f:
            if f"{LEGACY_NAME}/{MAIN}" in f.read():
                return path
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Locate or create the pystxmcontrol configuration.")
    parser.add_argument("action", choices=("show", "init"), nargs="?", default="show",
                        help="show: print the folder in use. init: create missing files")
    parser.add_argument("--to", metavar="DIR", help=f"folder to create (default {system_dir()})")
    parser.add_argument("--from", metavar="DIR", dest="source",
                        help=f"folder to copy from (default {legacy_dir()})")
    args = parser.parse_args(argv)
    if args.action == "show":
        print(config_dir())
        return 0
    try:
        init_config(args.to, args.source)
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
