from abc import ABC, abstractmethod


class SoftwareLimitError(Exception):
    """Raised when a motor movement would exceed software limits"""
    def __init__(self, axis, position, limit, limit_type="upper"):
        self.position = position
        self.limit = limit
        self.limit_type = limit_type
        message = f"Position {position} exceeds {limit_type} limit of {limit} for axis {axis}"
        super().__init__(message)


class MotorError(Exception):
    """Raised when a motor did not complete a move, or its position could not be read"""


class motor(ABC):

    def __init__(self, simulation = False):
        super.__init__()
        self.simulation = simulation

    def backlashOvershoot(self, current, target):
        """
        Where a backlash-corrected moveTo should stop before going to the target.

        Configured in the motor's motor.json entry:
            "backlash enabled":   false (default) turns the correction off
            "backlash direction": "negative" (default) or "positive", the side of the
                                  target the motor overshoots to; it then makes its
                                  final approach from that side
            "backlash step":      1.0 (default), overshoot distance in user units

        The driver remembers the direction of its last motion (see recordApproach).
        A move toward the target in the approach direction needs no overshoot when
        that last motion was also in the approach direction, because the backlash is
        already taken up: a sequence of +1 degree steps with a negative backlash
        direction overshoots at most once. When the last direction is unknown (after
        connect, stop, an error or homing) the move overshoots. The overshoot is
        clamped to the software limits.

        Args:
            current: Current position in user units
            target: Requested position in user units

        Returns:
            float or None: The overshoot position, or None to move straight to target
        """
        cfg = getattr(self, "config", None) or {}
        if not cfg.get("backlash enabled", False):
            return None
        step = abs(float(cfg.get("backlash step", 1.0)))
        if step == 0:
            return None
        sign = self.backlashSign()
        approach = -sign
        moving_toward_approach = (target - current) * approach >= 0
        if moving_toward_approach and getattr(self, "_last_approach", None) == approach:
            return None
        overshoot = target + sign * step
        lo, hi = cfg.get("minValue"), cfg.get("maxValue")
        if lo is not None:
            overshoot = max(overshoot, lo)
        if hi is not None:
            overshoot = min(overshoot, hi)
        if overshoot != target + sign * step:
            print(f"Backlash overshoot for {getattr(self, 'axis', None)} clamped to "
                  f"software limit at {overshoot}")
        if overshoot == target:
            return None
        return overshoot

    def backlashSign(self):
        """+1.0 if the configured backlash direction is positive, else -1.0."""
        cfg = getattr(self, "config", None) or {}
        direction = cfg.get("backlash direction", "negative")
        if isinstance(direction, str):
            return 1.0 if direction.strip().lower() in ("positive", "pos", "+") else -1.0
        return 1.0 if float(direction) > 0 else -1.0

    def recordApproach(self, start, end, ok=True):
        """
        Remember the direction of the motion just made from start to end.

        A stopped or failed move leaves the direction unknown, so the next
        backlash-corrected moveTo overshoots. A zero-length move keeps the last
        direction.
        """
        if not ok or getattr(self, "_stop_requested", False):
            self._last_approach = None
        elif end > start:
            self._last_approach = 1.0
        elif end < start:
            self._last_approach = -1.0

    @abstractmethod
    def moveTo(self, position, **kwargs):
        return self.getPos()

    @abstractmethod
    def moveBy(self, step, **kwargs):
        return self.getPos()

    @abstractmethod
    def getPos(self, **kwargs):
        return 1

    @abstractmethod
    def getStatus(self, **kwargs):
        return True

    @abstractmethod
    def connect(self, **kwargs):
        return True
