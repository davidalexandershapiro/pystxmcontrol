"""Galil failures must be raised: the server and the scans only see an exception.

Uses a stand-in for gclib, so this says nothing about a real controller."""

import importlib
import logging
import sys
import types
from types import SimpleNamespace

import pytest

from pystxmcontrol.controller.motor import MotorError
from pystxmcontrol.drivers.galilMotor import galilMotor


class FakeGalil:
    """A gclib 2.x Controller.  Commands starting with anything in *broken* fail; those in
    *empty* get an empty reply, as from a controller that is gone; with *stuck* a move
    never ends."""

    error = None

    def __init__(self, address):
        self.sent, self.position, self.broken, self.stuck = [], 100, (), False
        self.empty = ("",) if address == "unreachable" else ()
        self._target, self._moving = 100, False

    def revision_information(self):
        return self.command("\x12\x16")

    def close(self):
        pass

    def command(self, command):
        self.sent.append(command)
        if self.broken and command.startswith(self.broken):
            raise self.error("no reply")
        if self.empty and command.startswith(self.empty):
            return ""
        if command.startswith("PA"):
            self._target = int(command.split("=")[1])
        elif command.startswith("PR"):
            self._target = self.position + int(command.split("=")[1])
        elif command.startswith("BG"):
            self._moving = self.stuck
            if not self.stuck:
                self.position = self._target
        elif command.startswith("ST"):
            self._moving = False
        elif command.startswith("TP"):
            return f" {self.position}"
        elif command.startswith("\x12"):
            return " DMC4143 Rev 1.3"
        elif command.startswith("MG"):
            return " 1.0000" if self._moving else " 0.0000"
        return ""


@pytest.fixture
def galil(monkeypatch):
    fake = types.ModuleType("gclib")
    fake.Error = type("Error", (Exception,), {})
    fake.Controller = type("Controller", (FakeGalil,), {"error": fake.Error})
    monkeypatch.setitem(sys.modules, "gclib", fake)
    monkeypatch.delitem(sys.modules, "pystxmcontrol.drivers.galilController", raising=False)
    module = importlib.import_module("pystxmcontrol.drivers.galilController")
    controller = module.galilController()
    assert controller.connect() == 0
    motor = galilMotor(controller, {"units": 0.1, "offset": 0, "minValue": -50, "maxValue": 50,
                                    "timeout": 0.05, "simulation": False})
    motor.connect(axis="A")
    controller.g.sent.clear()
    yield motor, controller.g
    sys.modules.pop("pystxmcontrol.drivers.galilController", None)


def moves(g):
    return [c for c in g.sent if c.startswith("BG")]


def test_moves_still_work(galil):
    motor, g = galil
    assert motor.getPos() == pytest.approx(10)
    assert motor.moveTo(20) == pytest.approx(20)
    assert motor.moveBy(-5) == pytest.approx(15)


@pytest.mark.parametrize("move", [lambda m: m.moveTo(20), lambda m: m.moveBy(1)])
def test_a_timeout_stops_the_motor_and_is_raised(galil, move):
    motor, g = galil
    g.stuck = True
    with pytest.raises(MotorError, match="not finished after 0.05 s, so it was stopped"):
        move(motor)
    assert "STA" in g.sent
    assert motor.getStatus() is False


def test_a_timeout_that_cannot_stop_says_so(galil):
    motor, g = galil
    g.stuck, g.broken = True, ("ST",)
    with pytest.raises(MotorError, match="MAY STILL BE MOVING"):
        motor.moveTo(20)


@pytest.mark.parametrize("move", [lambda m: m.moveTo(20), lambda m: m.moveBy(1)])
def test_a_rejected_move_is_raised(galil, move):
    motor, g = galil
    g.broken = ("BG",)
    with pytest.raises(MotorError, match="no reply"):
        move(motor)


def test_a_failed_read_is_raised_and_nothing_moves(galil):
    motor, g = galil
    motor.config["backlash enabled"] = True
    g.broken = ("TP",)
    for action in (motor.getPos, lambda: motor.moveBy(1), lambda: motor.moveTo(20)):
        with pytest.raises(MotorError, match="could not read"):
            action()
    assert moves(g) == []


def test_a_disconnected_controller_is_raised(galil):
    motor, _ = galil
    motor.controller.g = None
    with pytest.raises(MotorError, match="not connected"):
        motor.getPos()


def test_stop_is_not_a_failure(galil, monkeypatch):
    motor, g = galil
    g.stuck = True
    motor.config["timeout"] = 5
    import threading
    threading.Timer(0.1, motor.stop).start()
    motor.moveTo(20)
    assert "STA" in g.sent


def test_a_failed_backlash_leg_does_not_go_on(galil):
    motor, g = galil
    motor.config["backlash enabled"] = True
    g.stuck = True
    with pytest.raises(MotorError):
        motor.moveTo(20)
    assert len(moves(g)) == 1


def test_connecting_without_the_controller_does_not_raise(galil):
    motor, _ = galil
    motor.controller.g = None
    motor.connect(axis="A")


def test_an_unreachable_controller_is_not_connected(galil):
    motor, _ = galil
    motor.controller.disconnect()
    assert motor.controller.connect("unreachable") == -1
    assert not motor.controller.isConnected()


def test_losing_the_controller_during_a_move_is_not_a_finished_move(galil):
    motor, g = galil
    motor.config["timeout"] = 5
    g.stuck, g.empty = True, ("MG",)
    with pytest.raises(MotorError, match="stopped answering"):
        motor.moveTo(20)
    assert "STA" in g.sent


def test_one_empty_reply_during_a_move_is_tolerated(galil):
    motor, g = galil
    replies = iter(["", " 1.0000", "", " 0.0000"])
    answer = g.command
    g.command = lambda c: next(replies) if c.startswith("MG") else answer(c)
    assert motor.moveTo(20) == pytest.approx(20)
    assert "STA" not in g.sent
