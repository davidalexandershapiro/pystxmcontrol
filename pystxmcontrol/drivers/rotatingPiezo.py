# -*- coding: utf-8 -*-
"""
Rotatable scan coordinate system on top of the MCL fine (piezo) stage.

Two motors of this driver (one per scan axis) are configured as *derived* motors over
the two physical piezo axes::

    "RotX": {"type": "derived", "driver": "rotatingPiezo",
             "axes": {"axis1": "FineX", "axis2": "FineY"},
             "scan_axis": "x", "angle": 0.0, ...}
    "RotY": {"type": "derived", "driver": "rotatingPiezo",
             "axes": {"axis1": "FineX", "axis2": "FineY"},
             "scan_axis": "y", "angle": 0.0, ...}

axis1 is always the physical X piezo and axis2 the physical Y piezo, for both motors.
``angle`` (degrees) rotates the scan frame (u, v) relative to the stage frame (x, y)::

    x = u cos(a) - v sin(a)        u =  x cos(a) + y sin(a)
    y = u sin(a) + v cos(a)        v = -x sin(a) + y cos(a)

about the piezo centre (0, 0 in the fine motors' GUI units).  A flyscan line along u
therefore moves the stage along (cos a, sin a): with a positive angle the image is
rotated counter-clockwise in the stage frame.  Both motors must carry the same angle;
a mismatch raises instead of scanning in a skewed frame.

Everything a scan routine sees (moveTo/getPos, trajectory start/stop, pads, trigger,
measured line positions) is in the scan frame, so the existing linear_image /
linear_focus / linear_spectrum routines and the dataHandler's line binning work
unchanged.  Only the fine stage is used for now: decompose_range reports a single block
with zero coarse offset, and move_coarse_to_fine_range does nothing.  The motor's own
"offset"/"units" config entries are not applied (leave them at 0 / 1); the physical
offsets/units of FineX/FineY are applied when talking to the controller.
"""

import math
import numpy as np

from pystxmcontrol.controller.motor import motor, SoftwareLimitError


def scan_to_stage(u, v, angle_deg):
    """Scan-frame (u, v) -> stage-frame (x, y).  Works on scalars or arrays."""
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return u * c - v * s, u * s + v * c


def stage_to_scan(x, y, angle_deg):
    """Stage-frame (x, y) -> scan-frame (u, v).  Works on scalars or arrays."""
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return x * c + y * s, -x * s + y * c


class rotatingPiezo(motor):

    def __init__(self, controller=None, simulation=False):
        self.controller = controller
        self.simulation = simulation
        self.axes = {}
        self.axis = None
        self.scan_axis = "x"
        self.position = 0.
        self.offset = 0.
        self.units = 1.
        self.coarsePos = 0.  # no coarse stage yet; read by the ptychography routines
        self.moving = False
        self.config = {"minValue": -50, "maxValue": 50, "offset": 0, "units": 1., "angle": 0.}
        self.lineMode = "raster"
        self.trajectory_start = (0., 0.)
        self.trajectory_stop = (0.1, 0.)
        self.trajectory_pixel_count = 10  # integer number of pixels in a trajectory
        self.trajectory_pixel_dwell = 1  # millisecond dwell time per trajectory pixel
        self.trajectory_x_positions = None  # scan frame, for lineMode 'arbitrary'
        self.trajectory_y_positions = None
        self.trajectory_trigger = (0., 0.)
        self.trigger_axis = 1  # 1 for X and 2 for Y (scan frame)
        self.velocity = 0.2  # microns/millisecond
        self.pad = 0.2  # microns
        self.xpad = 0.
        self.ypad = 0.
        self.acceleration = 0.05
        self._padMaximum = 5.0
        self._padMinimum = 0.4
        self.dim = 2
        self._loaded_direction = "forward"     # as last passed to update_trajectory
        self._loaded_include_return = False
        self.npositions = 0
        self.positions = (np.zeros(0), np.zeros(0))

    # ------------------------------------------------------------------ setup
    def connect(self, axis=None, **kwargs):
        if "logger" in kwargs:
            self.logger = kwargs["logger"]
        # A derived motor inherits the simulation mode of the piezo it drives.
        self.simulation = self.axes["axis1"].simulation
        self.axis = axis  # motor name, e.g. "RotX"
        self.scan_axis = str(self.config.get("scan_axis", "x")).lower()
        if self.scan_axis not in ("x", "y"):
            raise ValueError(f"[rotatingPiezo] {axis}: scan_axis must be 'x' or 'y', "
                             f"got {self.scan_axis!r}")
        # Both scan axes share the same physical piezo controller.  Hang a small shared
        # state off it so each motor can find its partner and the commanded scan-frame
        # setpoint (which keeps readback noise from leaking into the other coordinate).
        ctrl = self._piezo_controller
        state = getattr(ctrl, "_rotating_piezo_state", None)
        if state is None:
            state = {"motors": {}, "setpoint": None}
            ctrl._rotating_piezo_state = state
        state["motors"][self.scan_axis] = self
        self._state = state
        self.position = self.getPos()

    @property
    def _piezo_controller(self):
        return self.axes["axis1"].controller

    def _partner(self):
        other = "y" if self.scan_axis == "x" else "x"
        return self._state["motors"].get(other)

    @property
    def angle(self):
        """Rotation angle in degrees, checked against the partner axis."""
        a = float(self.config.get("angle", 0.0))
        partner = self._partner()
        if partner is not None:
            b = float(partner.config.get("angle", 0.0))
            if abs(a - b) > 1e-9:
                raise RuntimeError(
                    f"[rotatingPiezo] {self.axis} angle ({a} deg) differs from "
                    f"{partner.axis} angle ({b} deg); set the same angle on both")
        return a

    # ------------------------------------------------------- physical helpers
    def _stage_pos(self):
        """Measured stage position (x, y) in the fine motors' GUI units."""
        return self.axes["axis1"].getPos(), self.axes["axis2"].getPos()

    def _stage_scale2controller(self, x, y):
        return self.axes["axis1"].scale2controller(x), self.axes["axis2"].scale2controller(y)

    def _stage_scale2gui(self, x, y):
        return self.axes["axis1"].scale2gui(x), self.axes["axis2"].scale2gui(y)

    def _stage_in_limits(self, x, y):
        return self.axes["axis1"].checkLimits(x) and self.axes["axis2"].checkLimits(y)

    def _check_stage(self, x, y, requested):
        if not self.axes["axis1"].checkLimits(x):
            c = self.axes["axis1"].config
            raise SoftwareLimitError(
                self.axis, requested, c["maxValue"] if x > c["maxValue"] else c["minValue"],
                "upper" if x > c["maxValue"] else "lower")
        if not self.axes["axis2"].checkLimits(y):
            c = self.axes["axis2"].config
            raise SoftwareLimitError(
                self.axis, requested, c["maxValue"] if y > c["maxValue"] else c["minValue"],
                "upper" if y > c["maxValue"] else "lower")

    def _scan_setpoint(self):
        """Current scan-frame position (u, v).

        Uses the last commanded setpoint when the stage is still there (within
        ``setpoint_tolerance`` µm, default 0.05) at the same angle, else the readback.
        """
        ang = self.angle
        x, y = self._stage_pos()
        sp = self._state["setpoint"]
        if sp is not None and sp["angle"] == ang:
            cx, cy = scan_to_stage(sp["u"], sp["v"], ang)
            if math.hypot(cx - x, cy - y) <= self.config.get("setpoint_tolerance", 0.05):
                return sp["u"], sp["v"]
        return stage_to_scan(x, y, ang)

    # --------------------------------------------------------------- motion
    def checkLimits(self, pos, axis=1):
        """True if moving this scan axis to *pos* keeps both piezos within limits."""
        if not (self.config.get("minValue", -np.inf) <= pos <= self.config.get("maxValue", np.inf)):
            return False
        u, v = self._scan_setpoint()
        if self.scan_axis == "x":
            u = pos
        else:
            v = pos
        return self._stage_in_limits(*scan_to_stage(u, v, self.angle))

    def moveTo(self, pos=None, **kwargs):
        """Move this scan axis to *pos*, holding the other scan axis fixed.

        coarse_only / fine_only keywords from the scan routines are accepted and
        ignored (there is no coarse stage yet).
        """
        ang = self.angle
        u0, v0 = self._scan_setpoint()
        u, v = (pos, v0) if self.scan_axis == "x" else (u0, pos)
        if not (self.config.get("minValue", -np.inf) <= pos <= self.config.get("maxValue", np.inf)):
            raise SoftwareLimitError(
                self.axis, pos,
                self.config["maxValue"] if pos > self.config["maxValue"] else self.config["minValue"],
                "upper" if pos > self.config["maxValue"] else "lower")
        x0, y0 = scan_to_stage(u0, v0, ang)
        x, y = scan_to_stage(u, v, ang)
        self._check_stage(x, y, pos)
        self.moving = True
        try:
            # Only command a physical axis whose setpoint changes, so at angle 0 this
            # behaves exactly like moving a single piezo axis.
            if abs(x - x0) > 1e-6:
                self.axes["axis1"].moveTo(x)
            if abs(y - y0) > 1e-6:
                self.axes["axis2"].moveTo(y)
            self._state["setpoint"] = {"angle": ang, "u": u, "v": v}
            self.position = pos
        finally:
            self.moving = False

    def moveBy(self, step=None):
        self.moveTo(self.getPos() + step)

    def getPos(self, **kwargs):
        """Measured position along this scan axis."""
        u, v = stage_to_scan(*self._stage_pos(), self.angle)
        self.position = u if self.scan_axis == "x" else v
        return self.position

    def getStatus(self, **kwargs):
        return self.moving

    def stop(self):
        return

    def servoState(self, servo=True):
        pass

    def setPosToZero(self):
        pass

    def getPID(self):
        return self.axes["axis1"].getPID()

    def setPID(self, pid):
        self.axes["axis1"].setPID(pid)

    def setPositionTriggerOn(self, pos, **kwargs):
        # The MCL can't trigger on position; this is a no-op there but kept for parity.
        self.axes["axis1"].setPositionTriggerOn(pos)

    def setPositionTriggerOff(self):
        self.axes["axis1"].setPositionTriggerOff()

    # ------------------------------------------- coarse/fine (fine only for now)
    def decompose(self, pos):
        return pos, 0.

    def decompose_range(self, pmin, pmax):
        """One block, no coarse offset: the whole range is done on the piezos."""
        return 1, 0., pmin, pmax

    def move_coarse_to_fine_range(self, pmin, pmax):
        pass

    # ---------------------------------------------------------- trajectories
    def update_trajectory(self, direction="forward", include_return=False):
        """Build the flyscan line in the scan frame and load it on the MCL rotated.

        trajectory_start/stop, the pads and trajectory_trigger stay in the scan frame
        (the scan routines use them that way); only what goes to the controller is in
        stage coordinates.
        """
        ang = self.angle
        ctrl = self._piezo_controller
        self._loaded_direction = direction
        self._loaded_include_return = include_return

        if self.lineMode == 'arbitrary':
            u = np.asarray(self.trajectory_x_positions, dtype=float)
            v = np.asarray(self.trajectory_y_positions, dtype=float)
            x, y = scan_to_stage(u, v, ang)
            if not (self._stage_in_limits(x.min(), y.min()) and self._stage_in_limits(x.max(), y.max())):
                raise SoftwareLimitError(self.axis, float(u.max()), None)
            cx, cy = self._stage_scale2controller(x, y)
            ax1pos, ax2pos = [[cx, cy][i] for i in (ctrl.getAxis('x') - 1, ctrl.getAxis('y') - 1)]
            if not self.simulation:
                ctrl.setup_xy(ax1pos, ax2pos, self.trajectory_pixel_dwell)
            self.npositions = len(u)
            self.trajectory_trigger = u[0], v[0]
            return

        self.pad = 0.5 * self.velocity ** 2 / self.acceleration
        self.pad = min(self.pad, self._padMaximum)
        self.pad = max(self.pad, self._padMinimum)

        u0, v0 = self.trajectory_start
        u1, v1 = self.trajectory_stop
        self.direction = np.array([u1 - u0, v1 - v0]) / np.linalg.norm([u1 - u0, v1 - v0])
        self.xpad = self.pad * self.direction[0]
        self.ypad = self.pad * self.direction[1]
        self.trigger_axis = 2 if abs(v1 - v0) > abs(u1 - u0) else 1

        if direction == "forward":
            start = u0 - self.xpad, v0 - self.ypad
            stop = u1 + self.xpad, v1 + self.ypad
            self.trajectory_trigger = u0, v0
        elif direction == "backward":
            start = u1 + self.xpad, v1 + self.ypad
            stop = u0 - self.xpad, v0 - self.ypad
            self.trajectory_trigger = u1, v1
        else:
            raise ValueError(f"direction must be 'forward' or 'backward', got {direction!r}")

        # Rotate the padded endpoints into the stage frame; a line stays a line, so the
        # endpoints are enough for the limit check.
        xs, ys = scan_to_stage(start[0], start[1], ang)
        xe, ye = scan_to_stage(stop[0], stop[1], ang)
        for px, py in ((xs, ys), (xe, ye)):
            self._check_stage(px, py, self.trajectory_stop[0] if self.scan_axis == "x"
                              else self.trajectory_stop[1])
        self.stage_start = xs, ys
        self.stage_stop = xe, ye
        self.start = self._stage_scale2controller(xs, ys)
        self.stop = self._stage_scale2controller(xe, ye)

        if include_return:
            # The MCL 1-D mode only drives physical X, so it is valid only when the
            # rotated line has no physical Y extent.
            if abs(ye - ys) < 0.001:
                mode = "1d_line_with_return"
                self.dim = 1
            else:
                mode = "2d_line_with_return"
                self.dim = 2
        else:
            mode = "line"
            self.dim = 2

        if not self.simulation:
            ctrl.setup_trajectory(self.trigger_axis, self.start, self.stop,
                                  self.trajectory_pixel_dwell, self.trajectory_pixel_count,
                                  mode=mode)
            self.npositions = ctrl.npositions
        else:
            self.npositions = self.trajectory_pixel_count

    def _measured_to_scan(self, measured, offset):
        x, y = self._stage_scale2gui(np.asarray(measured[0]), np.asarray(measured[1]))
        u, v = stage_to_scan(x, y, self.angle)
        return u + offset[0], v + offset[1]

    def _reanchor_line(self):
        """Shift the loaded line onto the stage's current position before running it.

        The image routine loads the line once per region, at the first line's v, and
        then steps v with RotY between lines.  With no rotation that is harmless: the
        line has no physical Y extent and the MCL runs it as a 1-D X waveform, leaving
        Y where the move put it.  Rotated, the waveform drives physical Y as well, so a
        line loaded at the first v would drag Y back there on every line.  Here the
        line is moved, perpendicular to itself, by however far the stage now sits from
        it, and reloaded.  A routine that places the stage on its line (focus, line
        spectrum) has no offset, and nothing is reloaded.
        """
        (u0, v0), (u1, v1) = self.trajectory_start, self.trajectory_stop
        length = math.hypot(u1 - u0, v1 - v0)
        if length == 0:
            return
        nu, nv = -(v1 - v0) / length, (u1 - u0) / length   # unit normal to the line
        u, v = self._scan_setpoint()
        off = (u - u0) * nu + (v - v0) * nv
        if abs(off) < 1e-4:                                  # 0.1 nm
            return
        self.trajectory_start = (u0 + off * nu, v0 + off * nv)
        self.trajectory_stop = (u1 + off * nu, v1 + off * nv)
        self.update_trajectory(direction=self._loaded_direction,
                               include_return=self._loaded_include_return)

    def moveLine(self, **kwargs):
        """Run the loaded line; self.positions = measured (u, v) in the scan frame."""
        offset = kwargs.get("coarse_offset", (0., 0.))
        ctrl = self._piezo_controller
        if self.lineMode == 'continuous':
            self._reanchor_line()
            if not self.simulation:
                measured = ctrl.trigger_1d_waveform() if self.dim == 1 else ctrl.acquire_xy()
                self.positions = self._measured_to_scan(measured, offset)
            else:
                u = np.linspace(self.trajectory_start[0], self.trajectory_stop[0], self.trajectory_pixel_count)
                v = np.linspace(self.trajectory_start[1], self.trajectory_stop[1], self.trajectory_pixel_count)
                self.positions = u + offset[0], v + offset[1]
        elif self.lineMode == 'arbitrary':
            if not self.simulation:
                self.positions = self._measured_to_scan(ctrl.acquire_xy(), offset)
            else:
                self.positions = (np.asarray(self.trajectory_x_positions) + offset[0],
                                  np.asarray(self.trajectory_y_positions) + offset[1])
