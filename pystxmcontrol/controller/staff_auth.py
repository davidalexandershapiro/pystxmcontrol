"""The staff-mode password: where it is stored, and how it is checked.

Split out of ``mainwindow``.  Staff mode unhides motors that users
should not drive by accident and lets the beamline parameter database be
edited, so the check is worth keeping in one place with tests around it rather
than inline among the dialogs that prompt for it.

The credential is a PBKDF2-HMAC-SHA256 hash with a per-installation random salt, both
stored in the server's ``main.json``.  The server checks it, so every dashboard on an
instrument shares one password wherever it runs.  A dashboard asks for the salt and sends
the hash: neither the password nor the stored hash travels.  This guards against
shoulder-surfing and casual use of a shared beamline account — it is not a security
boundary against someone who can write to the config file or reach the command port.

The functions here do no prompting: the window owns the dialogs, and passes the typed
string in.  That split is what lets the verification be tested.
"""

import hashlib
import hmac
import json
import os

from pystxmcontrol import connection

HASH_ITERATIONS = 260000
SALT_BYTES = 32

HASH_KEY = "staff_password_hash"
SALT_KEY = "staff_password_salt"


COMMAND = "staff_auth"
ASK_TIMEOUT_MS = 5000


class AuthError(RuntimeError):
    """The password could not be checked or changed; the message says why."""


def hash_password(password, salt):
    """PBKDF2-HMAC-SHA256 of ``password`` with ``salt`` (bytes), as hex."""
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, HASH_ITERATIONS).hex()


def has_password(cfg):
    """True when the config carries a usable hash *and* its salt.  Either one
    alone cannot verify anything, so both must be present."""
    return bool(cfg.get(HASH_KEY) and cfg.get(SALT_KEY))


# ── server side ─────────────────────────────────────────────────────────────
def without_credential(cfg):
    """*cfg* as clients may see it.  A shallow copy: the original is not changed."""
    return {k: v for k, v in cfg.items() if k not in (HASH_KEY, SALT_KEY)}


def _same(given, stored):
    return hmac.compare_digest(str(given or "").encode(), str(stored or "").encode())


def handle(controller, message):
    """Answer a ``staff_auth`` command; the return value is the reply's ``data``.

    ``info``: whether a password is set, and its salt.  ``verify``: whether ``hash``
    matches.  ``set``: store a new ``hash`` and ``salt``; ``current`` must match when a
    password is already set.  Raises ``AuthError`` for a refused or malformed request."""
    cfg = controller.main_config
    action = message.get("action")
    if action == "info":
        return {"set": has_password(cfg), "salt": cfg.get(SALT_KEY)}
    if action == "verify":
        return has_password(cfg) and _same(message.get("hash"), cfg[HASH_KEY])
    if action == "set":
        if has_password(cfg) and not _same(message.get("current"), cfg[HASH_KEY]):
            raise AuthError("The current staff password is not correct.")
        try:
            digest, salt = bytes.fromhex(message["hash"]), bytes.fromhex(message["salt"])
        except (KeyError, TypeError, ValueError):
            digest = salt = b""
        if len(digest) != hashlib.sha256().digest_size or len(salt) != SALT_BYTES:
            raise AuthError("Malformed password change.")
        _store(controller, {HASH_KEY: digest.hex(), SALT_KEY: salt.hex()})
        return True
    raise AuthError(f"Unknown staff_auth action {action!r}.")


def _store(controller, credential):
    """Save the credential in ``main.json``, then use it.  Starts from the file, so an
    edit made to it since the server last read it is kept."""
    with open(controller.mainConfigFile) as f:
        on_disk = json.load(f)
    on_disk.update(credential)
    text = json.dumps(on_disk, indent=4)       # before opening: "w" empties the file
    with open(controller.mainConfigFile, "w") as f:
        f.write(text)
    controller.main_config.update(credential)


# ── dashboard side ──────────────────────────────────────────────────────────
def _ask(address, **request):
    try:
        reply = connection.ask(address, {"command": COMMAND, **request}, ASK_TIMEOUT_MS)
    except (TimeoutError, ConnectionError) as e:
        raise AuthError(f"The server could not check the staff password: {e}") from e
    if reply.get("status"):
        return reply["data"]
    raise AuthError(reply.get("error") or
                    "This server is older than the dashboard and cannot check the staff "
                    "password. Upgrade the server to 1.2 or later.")


def password_is_set(address):
    return bool(_ask(address, action="info")["set"])


def _hash_for(address, password):
    """``password`` hashed with the server's current salt, or None if none is set."""
    info = _ask(address, action="info")
    if not password or not info["set"]:
        return None
    try:
        return hash_password(password, bytes.fromhex(info["salt"]))
    except (TypeError, ValueError):
        raise AuthError("The staff password stored on the server is damaged. Remove "
                        f"{HASH_KEY} and {SALT_KEY} from its main.json.") from None


def verify(address, password):
    """Whether *password* is the instrument's staff password.  False when none is set or
    the password is empty: neither may read as a successful login."""
    digest = _hash_for(address, password)
    return digest is not None and bool(_ask(address, action="verify", hash=digest))


def change(address, password, current=None):
    """Store *password* as the staff password; *current* is needed if one is set.

    A new salt every time means setting the same password twice does not produce the same
    stored hash."""
    salt = os.urandom(SALT_BYTES)
    _ask(address, action="set", hash=hash_password(password, salt), salt=salt.hex(),
         current=_hash_for(address, current))
