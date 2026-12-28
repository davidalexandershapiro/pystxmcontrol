"""Limit checks before manual moves, and the record of how the last scan ended."""

import math
import threading
from types import SimpleNamespace

import pytest

from pystxmcontrol.controller.motor import SoftwareLimitError
from pystxmcontrol.controller.move_outcomes import ScanOutcome, check_move_limits


def _config(lo=-50.0, hi=50.0):
    return {"minValue": lo, "maxValue": hi, "offset": 0.0, "units": 1.0}


class BoolMotor:
    """Like most drivers: checkLimits returns a bool, moveTo prints and returns."""

    def __init__(self, config):
        self.config = config
        self.axis = "ctrl-axis-3"

    def checkLimits(self, pos):
        return self.config["minValue"] <= pos <= self.config["maxValue"]


class RaisingMotor(BoolMotor):
    """Like galil and xps: checkLimits raises, naming the controller's axis."""

    def checkLimits(self, pos):
        if super().checkLimits(pos):
            return True
        raise SoftwareLimitError(self.axis, pos, self.config["maxValue"], "upper")


class TestCheckMoveLimits:

    def test_a_move_inside_the_limits_passes(self):
        check_move_limits("SampleX", 10.0, BoolMotor(_config()))

    @pytest.mark.parametrize("pos,kind,limit", [(80.0, "upper", 50.0),
                                                (-80.0, "lower", -50.0)])
    def test_a_move_outside_the_limits_is_refused(self, pos, kind, limit):
        with pytest.raises(SoftwareLimitError) as err:
            check_move_limits("SampleX", pos, BoolMotor(_config()))
        assert str(err.value) == (f"Position {pos} exceeds {kind} limit of {limit} "
                                  "for axis SampleX")

    def test_a_driver_that_raises_is_restated_with_the_motor_name(self):
        with pytest.raises(SoftwareLimitError) as err:
            check_move_limits("SampleX", 80.0, RaisingMotor(_config()))
        assert "axis SampleX" in str(err.value)
        assert "ctrl-axis-3" not in str(err.value)

    def test_nan_is_refused(self):
        with pytest.raises(SoftwareLimitError):
            check_move_limits("SampleX", math.nan, BoolMotor(_config()))

    def test_a_refusal_without_configured_limits_still_says_why(self):
        motor = BoolMotor(_config())
        motor.checkLimits = lambda pos: False
        motor.config = {}
        with pytest.raises(SoftwareLimitError, match="outside the software limits"):
            check_move_limits("SampleX", 1.0, motor)

    def test_derived_motors_are_not_checked(self):
        """Their checkLimits tests the fine stage; moveTo then moves the coarse one."""
        motor = BoolMotor(_config())
        motor.axes = {"axis1": object()}
        check_move_limits("SampleX", 1e6, motor)

    def test_vartype_motors_are_not_checked(self):
        check_move_limits("Gate", 1e6, BoolMotor(_config()), {"varType": "int"})

    def test_motors_without_checklimits_are_not_checked(self):
        check_move_limits("Energy", 1e6, SimpleNamespace(config=_config()))


class TestRealDrivers:
    """The assumptions above hold for the real driver classes."""

    def test_epics_motor_is_refused_with_its_limits(self):
        from pystxmcontrol.drivers.epicsMotor import epicsMotor
        motor = epicsMotor(config=_config())
        with pytest.raises(SoftwareLimitError, match="upper limit of 50.0 for axis SampleX"):
            check_move_limits("SampleX", 60.0, motor)
        check_move_limits("SampleX", 40.0, motor)

    def test_galil_motor_is_refused_with_its_limits(self):
        from pystxmcontrol.drivers.galilMotor import galilMotor
        motor = galilMotor(config=_config())
        motor.axis = "A"
        with pytest.raises(SoftwareLimitError, match="lower limit of -50.0 for axis CoarseX"):
            check_move_limits("CoarseX", -60.0, motor)

    def test_derived_piezo_is_skipped(self):
        from pystxmcontrol.drivers.derivedPiezo import derivedPiezo
        motor = derivedPiezo.__new__(derivedPiezo)
        motor.axes = {}
        check_move_limits("SampleX", 1e6, motor)


class TestScanOutcome:

    def test_nothing_before_the_first_scan(self):
        assert ScanOutcome().snapshot() == {"status": None, "error": None,
                                            "scan_type": None}

    def test_a_scan_runs_then_fails(self):
        o = ScanOutcome()
        o.begin("Image")
        assert o.snapshot()["status"] == "running"
        o.finish("failed", ValueError("bad trajectory"))
        assert o.snapshot() == {"status": "failed", "error": "bad trajectory",
                                "scan_type": "Image"}

    def test_a_new_scan_clears_the_last_error(self):
        o = ScanOutcome()
        o.begin("Image")
        o.finish("failed", "boom")
        o.begin("Focus")
        assert o.snapshot() == {"status": "running", "error": None, "scan_type": "Focus"}

    def test_snapshot_is_a_copy(self):
        o = ScanOutcome()
        o.snapshot()["status"] = "tampered"
        assert o.snapshot()["status"] is None

    def test_finish_from_another_thread(self):
        o = ScanOutcome()
        o.begin("Image")
        t = threading.Thread(target=o.finish, args=("completed",))
        t.start()
        t.join()
        assert o.snapshot()["status"] == "completed"
