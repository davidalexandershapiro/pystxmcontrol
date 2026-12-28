"""Backlash-corrected moveTo for the XPS and Galil coarse motor drivers."""
import pytest

from pystxmcontrol.drivers.galilMotor import galilMotor
from pystxmcontrol.drivers.xpsMotor import xpsMotor


class _FakeController:
    moving = False
    monitorSocket = None

    def abortMove(self, *args):
        return [0, "Move aborted"]


def _config(**backlash):
    cfg = {"units": 1.0, "offset": 0.0, "minValue": -87.0, "maxValue": 87.0,
           "simulation": True}
    cfg.update(backlash)
    return cfg


def _make(driver, start, **backlash):
    m = driver()
    m.controller = _FakeController()
    m.config = _config(**backlash)
    m.connect(axis="Group.Pos" if driver is xpsMotor else "A")
    m._controller_position = start
    legs = []
    real = m._moveToOnce

    def record(pos, *args, **kw):
        legs.append(pos)
        return real(pos, *args, **kw)

    m._moveToOnce = record
    return m, legs


DRIVERS = [xpsMotor, galilMotor]
ON = {"backlash enabled": True}


@pytest.mark.parametrize("driver", DRIVERS)
def test_off_by_default(driver):
    m, legs = _make(driver, 0.0)
    m.moveTo(10.0)
    m.moveTo(5.0)
    assert legs == [10.0, 5.0]
    assert m.getPos() == 5.0


@pytest.mark.parametrize("driver", DRIVERS)
def test_unknown_direction_overshoots(driver):
    # Right after connect the last direction is unknown, so even a move in
    # the approach direction overshoots.
    m, legs = _make(driver, 0.0, **ON)
    m.moveTo(10.0)
    assert legs == [9.0, 10.0]
    assert m.getPos() == 10.0


@pytest.mark.parametrize("driver", DRIVERS)
def test_positive_steps_overshoot_only_once(driver):
    m, legs = _make(driver, 0.0, **ON, **{"backlash step": 2.0})
    for target in (1.0, 2.0, 3.0, 4.0):
        m.moveTo(target)
    assert legs == [-1.0, 1.0, 2.0, 3.0, 4.0]


@pytest.mark.parametrize("driver", DRIVERS)
def test_negative_move_always_overshoots(driver):
    m, legs = _make(driver, 0.0, **ON)
    m.moveTo(10.0)
    legs.clear()
    m.moveTo(5.0)
    assert legs == [4.0, 5.0]
    legs.clear()
    m.moveTo(4.5)
    assert legs == [3.5, 4.5]


@pytest.mark.parametrize("driver", DRIVERS)
def test_move_by_sets_the_direction(driver):
    m, legs = _make(driver, 0.0, **ON)
    m.moveBy(1.0)
    m.moveTo(2.0)
    assert legs == [2.0]
    legs.clear()
    m.moveBy(-0.5)
    m.moveTo(2.0)
    assert legs == [1.0, 2.0]


@pytest.mark.parametrize("driver", DRIVERS)
def test_positive_direction_and_step(driver):
    m, legs = _make(driver, 0.0, **ON, **{"backlash direction": "positive",
                                          "backlash step": 2.5})
    m.moveTo(10.0)
    m.moveTo(9.0)
    assert legs == [12.5, 10.0, 9.0]


@pytest.mark.parametrize("driver", DRIVERS)
def test_overshoot_clamped_to_limit(driver):
    m, legs = _make(driver, 0.0, **ON)
    m.moveTo(-86.5)
    assert legs == [-87.0, -86.5]
    m, legs = _make(driver, 0.0, **ON)
    m.moveTo(-87.0)
    assert legs == [-87.0]


@pytest.mark.parametrize("driver", DRIVERS)
def test_stop_forgets_the_direction(driver):
    m, legs = _make(driver, 0.0, **ON)
    m.moveTo(10.0)
    m.stop()
    legs.clear()
    m.moveTo(11.0)
    assert legs == [10.0, 11.0]


@pytest.mark.parametrize("driver", DRIVERS)
def test_stop_during_overshoot_skips_final_leg(driver):
    m, legs = _make(driver, 20.0, **ON)
    recorded = m._moveToOnce

    def stop_after_first(pos, *args, **kw):
        result = recorded(pos, *args, **kw)
        m.stop()
        return result

    m._moveToOnce = stop_after_first
    m.moveTo(10.0)
    assert legs == [9.0]
    assert m._last_approach is None


@pytest.mark.parametrize("method", ["home", "disable"])
def test_galil_home_and_disable_forget_the_direction(method):
    m, legs = _make(galilMotor, 0.0, **ON)
    m.moveTo(10.0)
    getattr(m, method)()
    legs.clear()
    m.moveTo(11.0)
    assert legs == [10.0, 11.0]


@pytest.mark.parametrize("driver", DRIVERS)
def test_move_by_has_no_backlash(driver):
    m, legs = _make(driver, 20.0, **ON)
    m.moveBy(-10.0)
    assert legs == []
