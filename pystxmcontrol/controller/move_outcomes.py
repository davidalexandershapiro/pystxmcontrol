"""Turn silent motor and scan failures into errors a client can see.

Two gaps this closes, both for clients of the command socket (GUI, scripts, agent):

* Most motor drivers answer an out-of-limits ``moveTo`` by printing a message on the
  server and returning normally, so the ``moveMotor`` reply said ``status: True``.
  :func:`check_move_limits` runs before a manual move and raises
  :class:`~pystxmcontrol.controller.motor.SoftwareLimitError` instead.  It is applied
  only in the server's ``moveMotor`` handler, not in ``controller.moveMotor``, so moves
  made inside scans behave as before.

* A scan that raised in the scan thread just ended: ``getStatus`` reported idle and the
  client could not tell a failure from a finish.  :class:`ScanOutcome` records how the
  last scan ended so ``getStatus`` can return it.

Kept free of the controller's hardware imports so it can be tested directly.
"""

import math
import threading

from pystxmcontrol.controller.motor import SoftwareLimitError


def _limit_violation(axis, pos, config):
    """The SoftwareLimitError for *pos* against config's minValue/maxValue, or None."""
    lo, hi = config.get("minValue"), config.get("maxValue")
    if lo is None and hi is None:
        return None
    if isinstance(pos, float) and math.isnan(pos):
        return SoftwareLimitError(axis, pos, hi if hi is not None else lo,
                                  "upper" if hi is not None else "lower")
    if lo is not None and pos < lo:
        return SoftwareLimitError(axis, pos, lo, "lower")
    if hi is not None and pos > hi:
        return SoftwareLimitError(axis, pos, hi, "upper")
    return None


def check_move_limits(axis, pos, motor, motor_config=None):
    """Raise SoftwareLimitError if moving *motor* to *pos* would be refused for limits.

    Only checks motors whose own ``moveTo`` would refuse the move: single-axis drivers
    that call ``checkLimits(pos)`` on their own configured limits.  Skipped:

    * motors set through ``varType`` (``setVar``, not ``moveTo``);
    * derived motors (those with an ``axes`` dict): their ``checkLimits`` tests the
      fine stage's range, and ``moveTo`` falls back to the coarse stage instead of
      refusing, so a failed check there is not a refused move;
    * motors without ``checkLimits``.

    The message names the axis by its configured name, not the driver's controller
    address.
    """
    if motor_config and "varType" in motor_config:
        return
    if isinstance(getattr(motor, "axes", None), dict):
        return
    check = getattr(motor, "checkLimits", None)
    if not callable(check):
        return
    try:
        within = check(pos)
    except SoftwareLimitError as e:
        # Drivers that raise (galil, xps) name the controller axis; restate it with
        # the motor's name, keeping the driver's limit.
        raise SoftwareLimitError(axis, pos, getattr(e, "limit", None),
                                 getattr(e, "limit_type", "upper")) from e
    if within:
        return
    config = getattr(motor, "config", None) or {}
    error = _limit_violation(axis, pos, config)
    if error is None:
        error = SoftwareLimitError(axis, pos, None)
        error.args = (f"Position {pos} is outside the software limits for axis {axis}",)
    raise error


class ScanOutcome:
    """How the most recent scan ended, for ``getStatus`` to report.

    ``begin()`` when a scan is submitted, ``finish(status, error)`` when the scan thread
    ends.  ``snapshot()`` returns a plain dict safe to send over the socket.
    Statuses: ``"running"``, ``"completed"``, ``"cancelled"``, ``"failed"``, or None
    before any scan.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._state = {"status": None, "error": None, "scan_type": None}

    def begin(self, scan_type=None):
        with self._lock:
            self._state = {"status": "running", "error": None, "scan_type": scan_type}

    def finish(self, status, error=None):
        with self._lock:
            self._state = dict(self._state, status=status,
                               error=None if error is None else str(error))

    def snapshot(self):
        with self._lock:
            return dict(self._state)
