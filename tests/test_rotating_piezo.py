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

    m.moveLine()
    u, v = m.positions
    assert np.allclose(v, 2.0)
    assert u[0] == pytest.approx(-5.0 - m.pad) and u[-1] == pytest.approx(5.0 + m.pad)


def test_scan_routine_interface():
    _, rot = make_pair(15.0)
    assert rot["RotX"].decompose_range(-4.0, 6.0) == (1, 0.0, -4.0, 6.0)
    rot["RotX"].move_coarse_to_fine_range(-4.0, 6.0)  # no-op, must not raise
    assert rot["RotX"].coarsePos == 0.0
