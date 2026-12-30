"""The server's diagnostic log: what went wrong, when, and where in the code.

(What the instrument *did* — moves, scans, commands — is in the operations database, see
``controller.operation_logger``.)

``start`` opens two files in the log folder, for warnings and errors to be found without
searching through everything else:

* ``server.log`` — everything;
* ``errors.log`` — warnings and errors only.

They start afresh at midnight and 30 days are kept (``server.log.2026-12-29``).  A server
in simulation writes ``simulation.log`` / ``simulation-errors.log`` instead, so it can run
beside the real one.  ``crash.log`` gets a stack trace if a vendor library takes the whole
process down, which nothing in Python could log.

The folder is ``$PYSTXM_LOG_DIR``, else ``/var/log/stxm`` (``%PROGRAMDATA%\\stxm\\logs`` on
Windows), else one in the home folder, with a warning, if that is missing: a server
without its usual log is better than no server.

In code, use the standard module, and ``log.exception`` inside an ``except``::

    log = logging.getLogger(__name__)

For something polled over and over, use ``FaultLog``: it writes the first failure and the
recovery instead of a line per attempt.

``print`` still works, and is copied to the log with the name of the module that printed;
most drivers report that way.  A line that reads like a failure is logged as a warning.
"""

import faulthandler
import logging
import logging.handlers
import os
import re
import sys
import threading
import time

LOG_DIR_ENV = "PYSTXM_LOG_DIR"
LEVEL_ENV = "PYSTXM_LOG_LEVEL"
DAYS_KEPT = 30
FORMAT = "%(asctime)s %(levelname)-8s %(shortname)s%(scan)s: %(message)s"

log = logging.getLogger(__name__)


# ── where ───────────────────────────────────────────────────────────────────
def system_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "stxm", "logs")
    return "/var/log/stxm"


def fallback_dir():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "pystxmcontrol", "logs")


def log_dir():
    """``(folder, problem)``: where to write, and why it isn't the usual place, or None."""
    wanted = (os.environ.get(LOG_DIR_ENV) or "").strip()
    if wanted:
        try:
            os.makedirs(wanted, exist_ok=True)
        except OSError:
            pass
    wanted = wanted or system_dir()
    if os.path.isdir(wanted) and os.access(wanted, os.W_OK | os.X_OK):
        return wanted, None
    folder = fallback_dir()
    os.makedirs(folder, exist_ok=True)
    state = "is not writable by this account" if os.path.isdir(wanted) else "does not exist"
    return folder, (f"{wanted} {state}, so logging to {folder} instead. "
                    f"To create it: sudo install -d -o $USER {wanted}")


def module_name(module_globals):
    """A module's name, also when it is the one run with ``python -m``."""
    name = module_globals.get("__name__") or "print"
    spec = module_globals.get("__spec__") if name == "__main__" else None
    return getattr(spec, "name", None) or name


# ── context ─────────────────────────────────────────────────────────────────
_scan_id = None


def set_scan(scan_id):
    """Name the running scan in every line until called with None."""
    global _scan_id
    _scan_id = scan_id


class _Context(logging.Filter):
    """Adds the scan and a short module name, and thins out floods.

    The same message from the same line of code is written at most ``BURST`` times a
    minute; numbers don't count as a difference, names do.  One faulty device must not
    fill the disk or bury everything else."""

    BURST = 10
    WINDOW_S = 60.0
    MAX_KEYS = 2000

    def __init__(self):
        super().__init__()
        self._seen = {}
        self._lock = threading.Lock()

    def filter(self, record):
        # Every handler asks; decide once per record.
        if not hasattr(record, "stxm_keep"):
            record.scan = f" [scan {_scan_id}]" if _scan_id else ""
            record.shortname = record.name.removeprefix("pystxmcontrol.")
            record.stxm_keep = self._keep(record)
        return record.stxm_keep

    def _keep(self, record):
        text = record.getMessage()
        key = (record.pathname, record.lineno, re.sub(r"\d+", "#", text)[:300])
        now = time.monotonic()
        with self._lock:
            started, count = self._seen.get(key, (now, 0))
            dropped = 0
            if now - started > self.WINDOW_S:
                dropped = max(0, count - self.BURST)
                started, count = now, 0
            count += 1
            if len(self._seen) >= self.MAX_KEYS and key not in self._seen:
                self._seen = {k: v for k, v in self._seen.items()
                              if now - v[0] <= self.WINDOW_S}
                if len(self._seen) >= self.MAX_KEYS:
                    self._seen.clear()
            self._seen[key] = (started, count)
        if count > self.BURST:
            return False
        if count == self.BURST:
            text += "  (repeating: further ones are skipped for up to a minute)"
        elif dropped:
            text += f"  ({dropped} like this were skipped)"
        else:
            return True
        record.msg, record.args = text, None
        return True


class FaultLog:
    """Reports things that are polled: the first failure, a reminder now and then while
    it lasts, and the recovery.  Safe to use from several threads."""

    def __init__(self, logger, remind_s=600.0):
        self._log = logger
        self._remind_s = remind_s
        self._faults = {}               # what -> [first failure, last report, count]
        self._lock = threading.Lock()

    def failed(self, what, error):
        """*what* (e.g. "position of SampleX") could not be had because of *error*."""
        now = time.monotonic()
        with self._lock:
            first, reported, count = self._faults.get(what, (now, None, 0))
            count += 1
            report = reported is None or now - reported >= self._remind_s
            self._faults[what] = (first, now if report else reported, count)
        if not report:
            return
        reason = f"{type(error).__name__}: {error}" if isinstance(error, Exception) else error
        if count == 1:
            self._log.error("%s failed: %s", what, reason)
        else:
            self._log.error("%s still failing after %.0f s (%d times): %s",
                            what, now - first, count, reason)

    def ok(self, what):
        if what not in self._faults:            # the usual case, kept cheap
            return
        with self._lock:
            fault = self._faults.pop(what, None)
        if fault:
            self._log.warning("%s works again, after %.0f s and %d failures",
                              what, time.monotonic() - fault[0], fault[2])


# ── print ───────────────────────────────────────────────────────────────────
_FAILURE = re.compile(
    r"\b(fail\w*|errors?|warning|timed out|timeout(?!\s*[=:])|exceed\w*|abort\w*|lost|"
    r"could not|couldn't|cannot|unable|not connected|exception|traceback)\b", re.IGNORECASE)


class _PrintToLog:
    """Stands in for ``sys.stdout``: passes everything on, and logs each finished line."""

    def __init__(self, stream):
        self._stream = stream
        self._local = threading.local()

    def write(self, text):
        try:
            written = self._stream.write(text)
        except (OSError, ValueError):           # the terminal it was started from is gone
            written = len(text)
        local = self._local
        if getattr(local, "busy", False):       # printed while logging: never recurse
            return written
        local.text = getattr(local, "text", "") + text
        if local.text.endswith("\n"):
            message, local.text = local.text.strip(), ""
            if message:
                local.busy = True
                try:
                    self._record(message, sys._getframe(1))
                finally:
                    local.busy = False
        return written

    @staticmethod
    def _record(message, frame):
        level = logging.WARNING if _FAILURE.search(message) else logging.INFO
        record = logging.LogRecord(
            module_name(frame.f_globals), level, frame.f_code.co_filename,
            frame.f_lineno, message, None, None, frame.f_code.co_name)
        record.printed = True
        logging.getLogger().handle(record)

    def flush(self):
        try:
            self._stream.flush()
        except (OSError, ValueError):
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


# ── files ───────────────────────────────────────────────────────────────────
class _DailyFile(logging.handlers.TimedRotatingFileHandler):
    """A file per day; each says at the top which version wrote it."""

    def __init__(self, path, header):
        self._header = header
        super().__init__(path, when="midnight", backupCount=DAYS_KEPT, encoding="utf-8",
                         delay=False)

    def _open(self):
        stream = super()._open()
        if stream.tell() == 0:
            stream.write(f"# {self._header}\n")
            stream.flush()
        return stream


def _uncaught(kind, value, trace, where="the server"):
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, value, trace)
        return
    if not getattr(value, "stxm_logged", False):
        log.critical("unhandled exception in %s", where, exc_info=(kind, value, trace))


def _uncaught_in_thread(args):
    if args.exc_type is not SystemExit:
        _uncaught(args.exc_type, args.exc_value, args.exc_traceback,
                  f"thread {args.thread.name if args.thread else '?'}")


def start(name="server", header=""):
    """Send this process's log messages, prints and unhandled exceptions to the log files
    and the terminal.  *name* is the file name.  Call once.  Returns the folder."""
    folder, problem = log_dir()
    context = _Context()
    layout = logging.Formatter(FORMAT)
    level = getattr(logging, os.environ.get(LEVEL_ENV, "INFO").upper(), logging.INFO)

    errors = "errors" if name == "server" else f"{name}-errors"
    everything = _DailyFile(os.path.join(folder, f"{name}.log"), header)
    problems = _DailyFile(os.path.join(folder, f"{errors}.log"), header)
    problems.setLevel(logging.WARNING)
    terminal = logging.StreamHandler(sys.stdout)            # the real one: not logged twice
    terminal.addFilter(lambda record: not hasattr(record, "printed"))
    root = logging.getLogger()
    for handler in (everything, problems, terminal):
        handler.addFilter(context)
        handler.setFormatter(layout)
        root.addHandler(handler)
    root.setLevel(logging.WARNING)                          # other packages
    logging.getLogger("pystxmcontrol").setLevel(level)

    sys.stdout = _PrintToLog(sys.stdout)
    sys.excepthook = _uncaught
    threading.excepthook = _uncaught_in_thread
    faulthandler.enable(open(os.path.join(folder, "crash.log"), "a"))
    if problem:
        log.warning(problem)
    return folder
