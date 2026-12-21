"""rotatingPiezo: scan-frame moves and flyscan lines rotated onto the MCL piezos."""

import numpy as np
import pytest

from pystxmcontrol.controller.motor import SoftwareLimitError
from pystxmcontrol.drivers.mclController import mclController
from pystxmcontrol.drivers.mclMotor import mclMotor
from pystxmcontrol.drivers.rotatingPiezo import rotatingPiezo, scan_to_stage, stage_to_scan


class FakeMCL(mclController):
    """Live-path stand-in: records the loaded waveform and reads it back exactly."""

    def __init__(self):
        super().__init__(simulation=True)
        self.pos = {1: 50.0, 2: 50.0}  # controller units (0..100), axis ints
        self.writes = []

    def read(self, axis):
        return self.pos[axis]

    def write(self, axis, pos):
        self.writes.append((axis, pos))
        self.pos[axis] = pos
        return 0

    def setup_xy(self, ax1pos, ax2pos, dwell):
        self.ax1pos, self.ax2pos = ax1pos.astype(float), ax2pos.astype(float)
        return 0

    def acquire_xy(self, **kwargs):
        ax = (self.ax1pos, self.ax2pos)
        return ax[self.getAxis('x') - 1], ax[self.getAxis('y') - 1]

    def setup_1d_waveform(self, axis, npositions, dwell, positions):
        self.totalpositions = np.asarray(positions, dtype=float)
        return 0

    def trigger_1d_waveform(self, axis='x'):
        y = self.read(self.getAxis('y'))
        return [self.totalpositions.copy(), np.ones(self.totalpositions.shape) * y]


def make_pair(angle, controller=None, simulation=True):
    ctrl = controller or mclController(simulation=True)
    fine = {}
    for name, ax in (("FineX", "x"), ("FineY", "y")):
        m = mclMotor()
        m.controller = ctrl
        m.config = {"minValue": -50., "maxValue": 50., "offset": -50., "units": 1.,
                    "simulation": simulation}
        m.connect(axis=ax)
        fine[name] = m
    rot = {}
    for name, sa in (("RotX", "x"), ("RotY", "y")):
        r = rotatingPiezo()
        r.axes = {"axis1": fine["FineX"], "axis2": fine["FineY"]}
        r.config = {"scan_axis": sa, "angle": angle, "minValue": -45., "maxValue": 45.,
                    "offset": 0., "units": 1.}
        r.connect(axis=name)
        rot[name] = r
    return fine, rot


def test_transform_round_trip():
    u, v = np.array([1.0, -3.0]), np.array([2.0, 0.5])
    x, y = scan_to_stage(u, v, 33.0)
    uu, vv = stage_to_scan(x, y, 33.0)
    assert np.allclose(uu, u) and np.allclose(vv, v)
    assert np.allclose(scan_to_stage(1.0, 0.0, 90.0), (0.0, 1.0))


@pytest.mark.parametrize("angle", [0.0, 30.0, -45.0, 90.0])
def test_moves_hold_other_axis(angle):
    fine, rot = make_pair(angle)
    rot["RotX"].moveTo(5.0)
    rot["RotY"].moveTo(-2.0)
    x, y = scan_to_stage(5.0, -2.0, angle)
    assert fine["FineX"].getPos() == pytest.approx(x)
    assert fine["FineY"].getPos() == pytest.approx(y)
    assert rot["RotX"].getPos() == pytest.approx(5.0)
    assert rot["RotY"].getPos() == pytest.approx(-2.0)


def test_angle_zero_moves_one_axis_only():
    ctrl = FakeMCL()
    fine, rot = make_pair(0.0, controller=ctrl, simulation=False)
    rot["RotX"].moveTo(3.0)
    assert ctrl.writes == [(ctrl.getAxis('x'), 53.0)]


def test_mismatched_angles_refused():
    _, rot = make_pair(10.0)
    rot["RotY"].config["angle"] = 20.0
    with pytest.raises(RuntimeError):
        rot["RotX"].moveTo(1.0)


def test_rotated_target_outside_piezo_range_refused():
    # (40, 40) in the scan frame is ~56.6 µm along stage X at 45°: beyond ±50.
    _, rot = make_pair(45.0)
    rot["RotY"].moveTo(40.0)
    with pytest.raises(SoftwareLimitError):
        rot["RotX"].moveTo(40.0)


@pytest.mark.parametrize("angle", [0.0, 25.0, -60.0])
def test_flyscan_line_rotated_and_read_back_in_scan_frame(angle):
    ctrl = FakeMCL()
    _, rot = make_pair(angle, controller=ctrl, simulation=False)
    m = rot["RotX"]
    m.trajectory_start, m.trajectory_stop = (-5.0, 2.0), (5.0, 2.0)
    m.trajectory_pixel_count, m.trajectory_pixel_dwell = 50, 1.0
    m.lineMode = "continuous"
    m.update_trajectory(include_return=False)

    # Loaded waveform (controller units -> GUI) lies on the rotated padded line.
    xs, ys = ctrl.xpositions - 50.0, ctrl.ypositions - 50.0
    exs, eys = scan_to_stage(-5.0 - m.pad, 2.0, angle)
    exe, eye = scan_to_stage(5.0 + m.pad, 2.0, angle)
    assert (xs[0], ys[0], xs[-1], ys[-1]) == pytest.approx((exs, eys, exe, eye))
    # Pads and trigger stay in the scan frame for the scan routines.
    assert (m.xpad, m.ypad) == pytest.approx((m.pad, 0.0))
    assert m.trajectory_trigger == (-5.0, 2.0)

    # As every scan routine does, put the stage on the line's padded start first.
    m.moveTo(-5.0 - m.xpad)
    rot["RotY"].moveTo(2.0)
    m.moveLine()
    u, v = m.positions
    assert np.allclose(v, 2.0)
    assert u[0] == pytest.approx(-5.0 - m.pad) and u[-1] == pytest.approx(5.0 + m.pad)


def test_scan_routine_interface():
    _, rot = make_pair(15.0)
    assert rot["RotX"].decompose_range(-4.0, 6.0) == (1, 0.0, -4.0, 6.0)
    rot["RotX"].move_coarse_to_fine_range(-4.0, 6.0)  # no-op, must not raise
    assert rot["RotX"].coarsePos == 0.0


def _run_image_lines(angle, line_vs, include_return=True):
    """Drive the motors the way LinearImageScan does: the trajectory is loaded
    once per region at the first line's v, then each line moves RotX to the
    padded start, RotY to the line's v, and runs the line.  Returns the
    scan-frame positions the stage was driven through on each line."""
    ctrl = FakeMCL()
    _, rot = make_pair(angle, controller=ctrl, simulation=False)
    m, my = rot["RotX"], rot["RotY"]
    m.trajectory_start, m.trajectory_stop = (-5.0, line_vs[0]), (5.0, line_vs[0])
    m.trajectory_pixel_count, m.trajectory_pixel_dwell = 50, 1.0
    m.lineMode = "continuous"
    m.update_trajectory(include_return=include_return)
    start_u = m.trajectory_start[0] - m.xpad
    lines = []
    for v in line_vs:
        m.moveTo(start_u)
        my.moveTo(v)
        m.moveLine()
        lines.append(m.positions)
    return lines


@pytest.mark.parametrize("include_return", [True, False])
@pytest.mark.parametrize("angle", [0.2, 25.0, -60.0])
def test_image_lines_are_driven_at_their_own_v(angle, include_return):
    """Regression: the line waveform was loaded once per region, so at a
    non-zero angle (where it drives physical Y too) every line was run at the
    first line's v, displacing Y by a growing amount each line."""
    line_vs = [-4.0, -2.0, 0.0, 2.0, 4.0]
    for v_line, (u, v) in zip(line_vs, _run_image_lines(angle, line_vs, include_return)):
        n = 50   # the scanned part of the waveform; the return follows it
        assert np.allclose(v[:n], v_line, atol=1e-9), (v_line, v[:n].min(), v[:n].max())
        assert u[0] < u[n - 1]


def test_image_lines_at_angle_zero_unchanged():
    """At angle 0 the line has no physical Y extent: the 1-D path, as before."""
    line_vs = [-1.0, 0.0, 1.0]
    for v_line, (u, v) in zip(line_vs, _run_image_lines(0.0, line_vs)):
        assert np.allclose(v, v_line)


@pytest.mark.parametrize("angle", [0.0, 25.0])
def test_line_the_stage_is_on_is_not_reloaded(angle, monkeypatch):
    """Focus and line-spectrum scans move the stage onto the padded start of
    their (possibly angled) line before each run: the line must run as loaded."""
    ctrl = FakeMCL()
    _, rot = make_pair(angle, controller=ctrl, simulation=False)
    m = rot["RotX"]
    m.trajectory_start, m.trajectory_stop = (-3.0, -1.0), (4.0, 2.5)   # angled line
    m.trajectory_pixel_count, m.trajectory_pixel_dwell = 40, 1.0
    m.lineMode = "continuous"
    m.update_trajectory(include_return=False)
    m.moveTo(m.trajectory_start[0] - m.xpad)
    rot["RotY"].moveTo(m.trajectory_start[1] - m.ypad)
    calls = []
    monkeypatch.setattr(ctrl, "setup_trajectory",
                        lambda *a, **k: calls.append(a))
    loaded = (m.trajectory_start, m.trajectory_stop)
    m.moveLine()
    assert calls == []
    assert (m.trajectory_start, m.trajectory_stop) == loaded
