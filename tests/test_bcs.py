"""BCS replies that can't be read must not become a position.

Uses a stand-in for the BCS server, so this says nothing about a real one."""

import logging
from threading import Lock
from types import SimpleNamespace

import pytest

from pystxmcontrol.controller.motor import MotorError
from pystxmcontrol.drivers.bcsMotor import bcsMotor
from pystxmcontrol.drivers.derivedEnergy import derivedEnergy


class FakeBCS:
    """Gives *replies* to a command in turn, repeating the last."""

    def __init__(self, **replies):
        self.replies = {"getpos": ["700.5!0"], "moveto": ["OK!0"], "getmotorstat": ["Move finished. "],
                        "getdoublevar": ["1.5!0"], "getintvar": ["3!0"], "SetDoubleVar": ["OK!0"]}
        self.replies.update(replies)
        self.sent = []

    def sendall(self, data):
        self.sent.append(data.decode())

    def recv(self, _size):
        replies = self.replies[self.sent[-1].replace("(", " ").split()[0]]
        return (replies.pop(0) if len(replies) > 1 else replies[0]).encode()


def bcs(**replies):
    sock = FakeBCS(**replies)
    m = bcsMotor(SimpleNamespace(lock=Lock(), controlSocket=sock, monitorSocket=sock))
    m.config = {"minValue": 0, "maxValue": 2000, "offset": 1.0, "units": 2.0, "timeout": 0.05,
                "simulation": False}
    m.connect("Mono")
    return m, sock


def test_good_replies():
    m, _ = bcs(getpos=["0!0"])
    assert m.getPos() == 1.0                    # a real zero is still a position
    m, sock = bcs()
    assert m.getPos() == 1402.0
    assert m.getVar("Double") == 1.5 and m.getVar("Int") == 3
    assert m.moveTo(101) is True and "moveto Mono 50.000000\r\n" in sock.sent
    assert m.setVar(2, "Double") is True


@pytest.mark.parametrize("reply", ["", "!0", "Error!-1", "nan!0", "12.5!3", "No such motor"])
def test_an_unreadable_reply_is_an_error(reply):
    m, sock = bcs(getpos=[reply + " "], getdoublevar=[reply + " "])
    with pytest.raises(MotorError, match="could not read Mono"):
        m.getPos()
    with pytest.raises(MotorError, match="could not read Mono"):
        m.getVar("Double")
    assert not m.lock.locked()


def test_one_garbled_reply_is_asked_for_again():
    m, sock = bcs(getpos=["7##", "700.5!0"])
    assert m.getPos() == 1402.0 and len(sock.sent) == 2


def test_a_closed_connection_is_an_error():
    m, _ = bcs(getpos=[""])
    with pytest.raises(MotorError, match="closed the connection"):
        m.getPos()


def test_a_failed_read_does_not_abandon_a_move(caplog):
    m, sock = bcs(getpos=["bad"], getmotorstat=["Moving. ", "Move finished. "])
    m.config["timeout"] = 5
    assert m.moveTo(101) is True
    assert len([c for c in sock.sent if c.startswith("getmotorstat")]) == 2
    assert m.getStatus() is False


def test_moves_that_do_not_finish_or_are_refused_are_logged(caplog):
    caplog.set_level(logging.WARNING)
    m, _ = bcs(getmotorstat=["Moving. "])
    m.moveTo(101)
    assert "not finished after 0.05 s" in caplog.text
    m, _ = bcs(moveto=["Error!-1"], SetDoubleVar=["Error!-1"])
    assert m.moveTo(101) is False and m.setVar(1, "Double") is False
    assert "did not accept the move" in caplog.text and "did not accept the value" in caplog.text


def test_a_move_that_ends_right_at_the_timeout_has_finished(caplog):
    m, _ = bcs(getmotorstat=["Moving. ", "Move finished. "])       # polled every 0.1 s
    assert m.moveTo(101) is True and "not finished" not in caplog.text


def test_the_energy_motor_is_not_left_moving():
    mono, _ = bcs(getpos=["bad"])
    zone_plate = SimpleNamespace(moveTo=lambda pos: pytest.fail("moved without knowing the energy"))
    energy = derivedEnergy()
    energy.config, energy.axes = {"A0": 0, "A1": 1}, {"axis1": mono, "axis2": zone_plate}
    with pytest.raises(MotorError):
        energy.moveTo(10)
    assert energy.getStatus() is False
