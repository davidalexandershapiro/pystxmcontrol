"""Which server a client talks to, and what that server said about itself.

A client (dashboard, MCP server, scripts) needs one thing before it can connect: the
command address.  Everything else — the data port, the motors, the instrument's name —
comes from the server.  The address is the first of:

1. ``$PYSTXM_SERVER_HOST`` / ``$PYSTXM_SERVER_PORT`` (what ``--server`` sets, for this
   process and the ones it starts);
2. ``$PYSTXM_MAIN_JSON``, a server's ``main.json``, for deployments that mount one;
3. the address saved by the dashboard's "Connect to server" dialog, per user;
4. this machine's own server configuration, if it is the server;
5. ``127.0.0.1:9999``.
"""

import json
import os
import sys
from dataclasses import dataclass

from pystxmcontrol.config_paths import config_file

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9999
HOST_ENV, PORT_ENV = "PYSTXM_SERVER_HOST", "PYSTXM_SERVER_PORT"
MAIN_JSON_ENV = "PYSTXM_MAIN_JSON"


@dataclass(frozen=True)
class ServerAddress:
    host: str
    port: int
    source: str = "given"          # environment | main.json | saved | this machine | default

    def __str__(self):
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


def parse_address(text, source="given"):
    """``host`` or ``host:port`` (``[v6]:port`` for IPv6).  Raises ``ValueError``."""
    text = str(text).strip()
    if text.startswith("tcp://"):
        text = text[len("tcp://"):]
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else rest
    elif text.count(":") == 1:
        host, port = text.split(":")
    else:
        host, port = text, ""
    if not host or any(c.isspace() or c == "/" for c in host):
        raise ValueError(f"{text!r} is not a server address; use host or host:port")
    try:
        number = int(port) if port else DEFAULT_PORT
    except ValueError:
        number = 0
    if not 0 < number < 65536:
        raise ValueError(f"{port!r} is not a port number")
    return ServerAddress(host, number, source)


def reachable_host(host):
    """*host*, or loopback when it is a wildcard a server binds to but nobody can call."""
    return DEFAULT_HOST if not host or host in ("*", "0.0.0.0", "::") else host


def _from_main_json(path, source):
    try:
        with open(path, encoding="utf-8") as f:
            server = json.load(f)["server"]
        return ServerAddress(reachable_host(server.get("stxm_address")),
                             int(server.get("command_port", DEFAULT_PORT)), source)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def saved_address_file():
    """The file holding this user's choices: the server and the scripts folder."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "pystxmcontrol", "client.json")


def _saved():
    try:
        with open(saved_address_file(), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _save(key, value):
    path = saved_address_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    saved = {**_saved(), key: value}
    with open(path, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in saved.items() if v is not None}, f, indent=4)


def _saved_address():
    try:
        return parse_address(_saved()["server"], "saved")
    except (ValueError, KeyError):
        return None


def server_address():
    """The server to connect to (see the module docstring).  Always gives an address."""
    host = (os.environ.get(HOST_ENV) or "").strip()
    if host:
        port = (os.environ.get(PORT_ENV) or "").strip()
        return ServerAddress(host, int(port or DEFAULT_PORT), "environment")
    main_json = os.environ.get(MAIN_JSON_ENV)
    return ((_from_main_json(main_json, "main.json") if main_json else None)
            or _saved_address()
            or _from_main_json(config_file("main.json"), "this machine")
            or ServerAddress(DEFAULT_HOST, DEFAULT_PORT, "default"))


def use_server(address):
    """Use *address* for the rest of this process, and for the processes it starts."""
    os.environ[HOST_ENV], os.environ[PORT_ENV] = address.host, str(address.port)


def save_server(address):
    """Remember *address* as this user's server.  Raises ``OSError`` if it can't."""
    _save("server", str(address))


def saved_scripts_dir():
    """The scripts folder this user chose on this computer, or None."""
    folder = _saved().get("scripts_dir")
    return folder if isinstance(folder, str) and folder.strip() else None


def save_scripts_dir(folder):
    """Remember *folder*; None goes back to the server's setting.  Raises ``OSError``."""
    _save("scripts_dir", folder)


def take_server_option(argv=None):
    """Apply a ``--server HOST[:PORT]`` option and return the remaining arguments."""
    import argparse
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--server", metavar="HOST[:PORT]")
    args, rest = parser.parse_known_args(sys.argv[1:] if argv is None else argv)
    if args.server:
        try:
            use_server(parse_address(args.server))
        except ValueError as e:
            sys.exit(f"--server: {e}")
    return rest


def ask(address, message, timeout_ms=2000):
    """Send one command on its own socket and return the reply.

    Raises ``TimeoutError`` if none comes.  For questions that must not queue behind a
    client's own command socket, which can be busy for as long as a move takes."""
    import zmq
    context = zmq.Context()
    sock = context.socket(zmq.REQ)
    sock.setsockopt(zmq.LINGER, 0)
    try:
        if ":" in address.host:
            sock.setsockopt(zmq.IPV6, 1)
        sock.connect(f"tcp://{address}")
        sock.send_pyobj(message)
        if not sock.poll(timeout_ms):
            raise TimeoutError(f"no answer from {address}")
        return sock.recv_pyobj()
    except zmq.ZMQError as e:
        raise ConnectionError(f"could not reach {address}: {e}") from e
    finally:
        sock.close()
        context.term()


# ── what the connected server said ──────────────────────────────────────────
_server_config = {}


def remember_config(main_config):
    """Record the ``main_config`` of the latest ``get_config`` reply."""
    global _server_config
    _server_config = main_config or {}


def fetch_config(timeout_ms=2000):
    """For an app that opens no connection of its own: ask the server for its
    ``main_config``.  Returns whether it answered; without an answer ``main_config`` keeps
    giving what it gave before."""
    try:
        reply = ask(server_address(), {"command": "get_main_config"}, timeout_ms)
    except (TimeoutError, ConnectionError):
        return False
    if not reply.get("status"):         # a server older than 1.2
        return False
    remember_config(reply["data"])
    return True


def main_config():
    """The server's ``main_config``: from the server once this process has connected to
    one; before that from this machine's own configuration, if any; else ``{}``."""
    if _server_config:
        return _server_config
    try:
        with open(config_file("main.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}
