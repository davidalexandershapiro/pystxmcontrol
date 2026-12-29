"""Which pystxmcontrol is this?

``version_info()`` answers for the running process.  The sources, in order:

1. **A git clone** (editable install, or the clone on PYTHONPATH): ``git describe``.
   The installed package metadata is ignored here, because ``git pull`` changes the
   code without updating it.
2. **A plain install** (``pip install .``): the stamp ``setup.py`` writes into the
   package at build time, which records what ``git describe`` said then.
3. The package metadata, which gives the release number but not the commit.

The answer is cached on first use.  The server and the dashboard ask at startup, so
what they report afterwards is the code they loaded, even if the clone has since been
updated underneath them.

From a terminal::

    python -m pystxmcontrol.version

prints the version on disk and the version the running server reports.

Standard library only at import: ``setup.py`` loads this file by path.
"""

import functools
import json
import os
import subprocess
import sys

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
STAMP_NAME = "_build_info.json"
UNKNOWN = "unknown"


def _git(args, cwd):
    """Output of a git command, or None if it fails for any reason."""
    # git status would otherwise try to take the index lock, which could collide with
    # someone working in the clone.
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        out = subprocess.run(["git", *args], cwd=cwd, env=env, timeout=5,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def git_info(package_dir=PACKAGE_DIR):
    """Version from the clone containing *package_dir*, or None if it isn't in one."""
    root = os.path.dirname(package_dir)
    # Only a clone OF this package counts: an environment that happens to live inside
    # some other repository must not report that repository's version.
    if not os.path.exists(os.path.join(root, ".git")):
        return None
    commit = _git(["rev-parse", "HEAD"], root)
    # --match: only release tags name a version.  --always: a clone whose tags were
    # never fetched still reports its commit.
    described = _git(["describe", "--tags", "--always", "--match", "v[0-9]*"], root)
    if not commit or not described:
        return None
    # Not describe --dirty: the .egg-info directory is tracked and pip rewrites it, so
    # every clone that had been installed from would claim to have local edits.
    changes = _git(["status", "--porcelain", "--untracked-files=no", "--",
                    ".", ":(exclude)*.egg-info/*"], root)
    dirty = bool(changes)
    return {"version": described + ("-dirty" if dirty else ""), "commit": commit,
            "dirty": dirty, "source": "git"}


def _stamp_info(package_dir=PACKAGE_DIR):
    try:
        with open(os.path.join(package_dir, STAMP_NAME)) as f:
            stamp = json.load(f)
        return {"version": str(stamp["version"]), "commit": stamp.get("commit"),
                "dirty": bool(stamp.get("dirty")), "source": "build"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _metadata_info():
    from importlib import metadata
    try:
        release = metadata.version("pystxmcontrol")
    except metadata.PackageNotFoundError:
        return None
    return {"version": f"v{release}", "commit": None, "dirty": None,
            "source": "metadata"}


@functools.lru_cache(maxsize=1)
def _cached_info():
    return (git_info() or _stamp_info() or _metadata_info()
            or {"version": UNKNOWN, "commit": None, "dirty": None, "source": UNKNOWN})


def version_info():
    """``{"version", "commit", "dirty", "source"}`` for the running code.

    ``commit`` and ``dirty`` (uncommitted edits to tracked files) are None when they
    cannot be known.  Never raises: a version is never worth failing a startup for."""
    return dict(_cached_info())


def same_version(a, b):
    """Whether two ``version_info()`` dicts name the same code, as far as they can say."""
    if a.get("commit") and b.get("commit"):
        return a["commit"] == b["commit"] and bool(a.get("dirty")) == bool(b.get("dirty"))
    return a.get("version") == b.get("version")


def _ask_server(timeout_ms=2000):
    """The running server's version, as one line of text."""
    import zmq
    path = os.path.join(sys.prefix, "pystxmcontrol_cfg", "main.json")
    try:
        with open(path) as f:
            server = json.load(f)["server"]
        endpoint = "tcp://%s:%s" % (server.get("stxm_address", "127.0.0.1"),
                                    server["command_port"])
    except (OSError, ValueError, KeyError) as e:
        return f"unknown (could not read {path}: {e})"
    context = zmq.Context()
    sock = context.socket(zmq.REQ)
    sock.setsockopt(zmq.LINGER, 0)
    try:
        sock.connect(endpoint)
        sock.send_pyobj({"command": "getStatus"})
        if not sock.poll(timeout_ms):
            return f"no answer from {endpoint}"
        info = sock.recv_pyobj().get("version")
        return (f"{info['version']} at {endpoint}" if info else
                f"not reported by {endpoint} (older than version reporting)")
    except zmq.ZMQError as e:
        return f"unknown ({endpoint}: {e})"
    finally:
        sock.close()
        context.term()


def main():
    info = version_info()
    print(f"on disk:        {info['version']} ({PACKAGE_DIR})")
    print(f"commit:         {info['commit'] or UNKNOWN}")
    print(f"running server: {_ask_server()}")


if __name__ == "__main__":
    main()
