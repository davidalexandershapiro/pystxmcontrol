"""Time-remaining estimates for long scripts.

    eta = Eta(total=25, per_step_s=90)       # a rough guess before anything is measured
    print(eta.plan())                        # "25 steps, about 38 min (rough estimate)..."
    for ...:
        eta.start()
        ...                                  # one step
        print(eta.done())                    # "3/25 done in 4.2 min; 1.4 min each; ..."

Before the first step finishes the estimate is the guess; after, it is the average of
the steps measured so far, so it corrects itself as the run goes.
"""

import time

# Time a scan costs beyond its pixels: setup, the first line, writing the file and the
# client's 1 s status polling.  From the simulation: 7-13 scan anchors at 1 ms took
# their pixel time plus 4.5-5 s a scan.
SCAN_OVERHEAD_S = 5.0


def scan_time_s(scan: dict, overhead_s: float = SCAN_OVERHEAD_S) -> float:
    """Rough duration of one scan (ScanModel fields): pixels x dwell plus overhead.

    A Focus scan's y_points are its ZonePlateZ steps, so x_points * y_points counts its
    pixels too.  Ptychography is counted the same way, so treat it as a lower bound.
    """
    pixels = int(scan.get("x_points", 1)) * max(int(scan.get("y_points", 1)), 1)
    energies = max(int(scan.get("energy_points", 1) or 1), 1)
    return pixels * energies * float(scan.get("dwell", 1.0)) / 1000.0 + overhead_s


def format_duration(seconds: float) -> str:
    """``45 s``, ``12.5 min`` or ``2 h 05 min``."""
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 90 * 60:
        return f"{seconds / 60:.1f} min"
    h, m = divmod(int(round(seconds / 60)), 60)
    return f"{h} h {m:02d} min"


def clock_time(seconds_from_now: float, now: float | None = None) -> str:
    """The wall-clock time *seconds_from_now* ahead, as ``HH:MM``."""
    now = time.time() if now is None else now
    return time.strftime("%H:%M", time.localtime(now + seconds_from_now))


class Eta:
    """Counts finished steps and estimates the time left.

    *per_step_s* is the guess used until a step has been timed (None: no estimate
    until then); *unit* names a step ("anchor", "angle").  *clock* and *wall* are for
    tests.
    """

    def __init__(self, total: int, per_step_s: float | None = None, unit: str = "step",
                 clock=time.monotonic, wall=time.time):
        self.total = int(total)
        self.unit = unit
        self.prior = per_step_s
        self.durations: list[float] = []
        self._clock, self._wall = clock, wall
        self._t0 = clock()
        self._step_t0 = None

    @property
    def finished(self) -> int:
        return len(self.durations)

    def per_step_s(self) -> float | None:
        """Average measured step time, else the guess."""
        if self.durations:
            return sum(self.durations) / len(self.durations)
        return self.prior

    def remaining_s(self) -> float | None:
        per = self.per_step_s()
        if per is None:
            return None
        left = max(self.total - self.finished, 0)
        # Credit the step in progress for the time it has already run.
        running = self._clock() - self._step_t0 if self._step_t0 is not None else 0.0
        return max(left * per - min(running, per), 0.0)

    def start(self) -> None:
        """Mark the start of a step."""
        self._step_t0 = self._clock()

    def done(self) -> str:
        """Mark the end of a step (timed from :meth:`start`, else from the last
        :meth:`done` or construction) and describe the progress."""
        now = self._clock()
        if self._step_t0 is not None:
            begin = self._step_t0
        else:
            begin = self._t0 + sum(self.durations)
        self.durations.append(now - begin)
        self._step_t0 = None
        line = (f"{self.finished}/{self.total} done in {format_duration(now - self._t0)}; "
                f"{format_duration(self.per_step_s())} each")
        left = self.remaining_s()
        if self.finished < self.total and left is not None:
            line += (f"; about {format_duration(left)} left, finishing around "
                     f"{clock_time(left, self._wall())}")
        return line

    def plan(self) -> str:
        """The estimate before starting."""
        n = f"{self.total} {self.unit}{'s' if self.total != 1 else ''}"
        if self.prior is None:
            return f"{n}; time estimate after the first"
        total = self.total * self.prior
        return (f"{n}, about {format_duration(total)} (rough estimate, "
                f"{format_duration(self.prior)} each; refined as they finish), "
                f"finishing around {clock_time(total, self._wall())}")
