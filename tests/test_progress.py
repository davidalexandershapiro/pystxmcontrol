import pytest

from pystxmcontrol.controller.orbit_anchor import AnchorConfig
from pystxmcontrol.controller.tilt_series import TiltSeriesConfig
from pystxmcontrol.utils.progress import Eta, format_duration, scan_time_s


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


WALL = 1_800_000_000.0


def test_format_duration():
    assert format_duration(45) == "45 s"
    assert format_duration(750) == "12.5 min"
    assert format_duration(2 * 3600 + 5 * 60) == "2 h 05 min"
    assert format_duration(-3) == "0 s"


def test_eta_uses_the_guess_then_the_measured_steps():
    clock = Clock()
    eta = Eta(4, per_step_s=100.0, unit="anchor", clock=clock, wall=lambda: WALL)
    assert eta.remaining_s() == pytest.approx(400.0)
    assert eta.plan().startswith("4 anchors, about 6.7 min")
    assert "about 6.7 min" in eta.plan() and "rough estimate" in eta.plan()

    eta.start()
    clock.t = 30.0
    # The step in progress is credited for the time it has run.
    assert eta.remaining_s() == pytest.approx(370.0)
    clock.t = 200.0
    line = eta.done()
    assert line.startswith("1/4 done in 3.3 min; 3.3 min each")
    assert eta.remaining_s() == pytest.approx(600.0)

    eta.start()
    clock.t = 300.0
    eta.done()
    assert eta.per_step_s() == pytest.approx(150.0)
    assert eta.remaining_s() == pytest.approx(300.0)


def test_eta_without_a_guess_and_the_last_step():
    clock = Clock()
    eta = Eta(2, clock=clock, wall=lambda: WALL)
    assert eta.remaining_s() is None
    assert "after the first" in eta.plan()
    clock.t = 60.0
    assert "left" in eta.done()             # timed from construction without start()
    clock.t = 120.0
    last = eta.done()
    assert last.startswith("2/2 done") and "left" not in last


def test_scan_estimates():
    assert scan_time_s({"x_points": 100, "y_points": 100, "dwell": 1.0}) == \
        pytest.approx(15.0)
    # Matches the simulation: 7-scan anchors at 1 ms took 130 s, 10-scan ones 196 s.
    cfg = AnchorConfig(energy=708.0)
    assert cfg.estimate_s() == pytest.approx(130.0, rel=0.1)
    assert cfg.estimate_s(focus_measurements=2) == pytest.approx(196.0, rel=0.1)
    series = TiltSeriesConfig(
        stxm_scan={"scan_type": "Image", "dwell": 1.0, "energy_start": 708.0},
        coarse_points=100, fine_points=80)
    assert series.estimate_angle_s() == pytest.approx(10 + 6.4 + 10)
    series.ptycho_scan = {"scan_type": "Image", "x_points": 160, "y_points": 160,
                          "dwell": 2.0, "energy_start": 708.0}
    assert series.estimate_angle_s() == pytest.approx(26.4 + 51.2 + 5)
