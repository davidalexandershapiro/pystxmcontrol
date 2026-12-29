"""The server's log files: that failures reach them, and that they stay readable."""

import logging
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from pystxmcontrol import logs


def run(tmp_path, body, name="server", **env):
    """Run *body* in a process that has started logging; returns (everything, errors)."""
    code = ("import logging, sys, threading\nfrom pystxmcontrol import logs\n"
            f"logs.start({name!r}, 'pystxmcontrol v9')\n"
            "log = logging.getLogger('pystxmcontrol.controller.thing')\n" + body)
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                            env=dict(os.environ, PYSTXM_LOG_DIR=str(tmp_path / "logs"), **env))
    errors = "errors" if name == "server" else name + "-errors"
    return ((tmp_path / "logs" / f"{name}.log").read_text(),
            (tmp_path / "logs" / f"{errors}.log").read_text(), result)


def test_levels_context_and_header(tmp_path):
    everything, errors, result = run(tmp_path, """
log.info('fine'); log.debug('detail')
logs.set_scan('NS_1'); log.warning('odd'); logs.set_scan(None)
logging.getLogger('otherpackage').info('chatter')
""")
    assert everything.startswith("# pystxmcontrol v9\n")
    assert "INFO     controller.thing: fine" in everything
    assert "WARNING  controller.thing [scan NS_1]: odd" in everything
    assert "detail" not in everything and "chatter" not in everything
    assert "odd" in errors and "fine" not in errors
    assert "fine" in result.stdout


def test_prints_are_kept_and_graded(tmp_path):
    everything, errors, result = run(tmp_path, """
print('Connecting to XPS', 5)
print('MCL write error code = ', -6)
print('no newline', end=''); print(' yet')
print('[bcsMotor] x timeout = 3')
""")
    assert "INFO     __main__: Connecting to XPS 5\n" in everything
    assert "WARNING  __main__: MCL write error code =  -6" in errors
    assert "no newline yet" in everything
    assert "timeout" not in errors
    assert result.stdout.count("Connecting to XPS 5") == 1        # not echoed twice


def test_unhandled_exceptions_are_logged(tmp_path):
    _, errors, result = run(tmp_path, """
t = threading.Thread(target=lambda: 1/0, name='worker'); t.start(); t.join()
raise RuntimeError('no hardware')
""")
    assert "thread worker" in errors and "ZeroDivisionError" in errors
    assert "RuntimeError: no hardware" in errors and "Traceback" in errors
    assert result.returncode == 1


def test_a_flood_is_thinned_but_different_devices_are_not(tmp_path):
    everything, _, _ = run(tmp_path, """
for i in range(5000): log.warning('frame %d lost', i)
for m in range(40): log.warning('motor %s stuck', chr(65 + m % 26) * (1 + m // 26))
""")
    assert everything.count("lost") == logs._Context.BURST
    assert "skipped for up to a minute" in everything
    assert everything.count("stuck") == 40


def test_simulation_has_its_own_files(tmp_path):
    everything, errors, _ = run(tmp_path, "log.error('x')", name="simulation")
    assert "x" in errors
    assert not (tmp_path / "logs" / "server.log").exists()


def test_logging_continues_when_the_terminal_is_gone(tmp_path):
    everything, _, _ = run(tmp_path, "sys.stdout._stream.close(); print('after'); log.info('too')")
    assert "after" in everything and "too" in everything


def test_a_new_day_starts_a_new_file_with_the_version(tmp_path):
    handler = logs._DailyFile(str(tmp_path / "server.log"), "pystxmcontrol v9")
    handler.emit(logging.makeLogRecord({"msg": "yesterday"}))
    handler.rolloverAt = 0
    handler.emit(logging.makeLogRecord({"msg": "today"}))
    handler.close()
    files = sorted(tmp_path.iterdir())
    assert len(files) == 2
    assert files[0].read_text() == "# pystxmcontrol v9\ntoday\n"
    assert files[1].read_text() == "# pystxmcontrol v9\nyesterday\n"


def test_folder_choice(tmp_path, monkeypatch):
    monkeypatch.delenv(logs.LOG_DIR_ENV)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(logs, "system_dir", lambda: str(tmp_path / "var"))
    folder, problem = logs.log_dir()
    assert folder.startswith(str(tmp_path / "home")) and os.path.isdir(folder)
    assert "sudo install -d" in problem
    (tmp_path / "var").mkdir()
    assert logs.log_dir() == (str(tmp_path / "var"), None)


@pytest.fixture
def messages(caplog):
    caplog.set_level(logging.INFO, "pystxmcontrol")
    return lambda: [(r.levelname, r.getMessage()) for r in caplog.records]


def test_a_lasting_fault_is_reported_once_with_its_recovery(messages):
    faults = logs.FaultLog(logging.getLogger("pystxmcontrol.test"))
    for _ in range(500):
        faults.failed("reading X", OSError("no route"))
    faults.failed("reading Y", OSError("no route"))
    faults.ok("reading X")
    faults.ok("reading X")
    got = messages()
    assert got[0] == ("ERROR", "reading X failed: OSError: no route")
    assert got[1][1].startswith("reading Y failed")
    assert "works again" in got[2][1] and "500 failures" in got[2][1]
    assert len(got) == 3


def test_faults_are_repeated_while_they_last(messages):
    faults = logs.FaultLog(logging.getLogger("pystxmcontrol.test"), remind_s=0)
    faults.failed("reading X", OSError("a"))
    faults.failed("reading X", OSError("b"))
    assert "still failing" in messages()[1][1]


def test_the_shared_logger_no_longer_drops_errors(messages):
    from pystxmcontrol.utils.logger import logger
    shared = logger("pystxmcontrol.test")
    for level in ("info", "warning", "error"):
        shared.log("100% " + level, level=level)
    assert messages() == [("INFO", "100% info"), ("WARNING", "100% warning"),
                          ("ERROR", "100% error")]


def test_a_failed_read_is_not_recorded_as_a_position(messages):
    """The last good value used to be written again, as if freshly measured."""
    controller = pytest.importorskip("pystxmcontrol.controller.controller").controller

    class Motor:
        config = {"offset": 0}
        broken = False

        def getPos(self):
            if self.broken:
                raise ConnectionError("cable")
            return 1.5

        def getStatus(self):
            return False

    recorded = []
    c = controller.__new__(controller)
    motor = Motor()
    c.motors, c.motorConfig = {"X": {"motor": motor}}, {"X": {}}
    c.allMotorPositions = {"status": {}}
    c._faults = logs.FaultLog(logging.getLogger("pystxmcontrol.test"))
    c.operation_logger = SimpleNamespace(log_motor_position=lambda m, p, **k: recorded.append(p))
    c.getMotorPositions()
    motor.broken = True
    c.getMotorPositions()
    assert recorded == [1.5] and c.allMotorPositions["X"] == 1.5
    assert messages() == [("ERROR", "reading X failed: ConnectionError: cable")]


@pytest.mark.parametrize("earlier", [None, SimpleNamespace(file_name="/data/previous.stxm")])
def test_a_scan_that_fails_early_is_cleaned_up(monkeypatch, earlier):
    """The clean-up used to crash on the first scan, leaving the server "scanning", and on
    later ones to record the previous scan's file as this one's."""
    import asyncio
    controller = pytest.importorskip("pystxmcontrol.controller.controller").controller
    ended, restarted, outcome = [], [], []
    c = controller.__new__(controller)
    c.dataHandler = SimpleNamespace(**({"data": earlier} if earlier else {}))
    c.daq, c.scanQueue = {}, None
    c.scan_outcome = SimpleNamespace(finish=lambda status, error: outcome.append(status))
    c.operation_logger = SimpleNamespace(log_scan_end=lambda **k: ended.append(k))
    monkeypatch.setattr(c, "stopMonitor", lambda: None)
    monkeypatch.setattr(c, "startMonitor", lambda: restarted.append(1))
    with pytest.raises(KeyError, match="loop_scan"):
        asyncio.run(c.scan_helper({"scan_type": "Image", "driver": "linear_image"}))
    assert c.scanning is False and restarted == [1] and outcome == ["failed"]
    assert ended[0]["file_path"] is None and ended[0]["status"] == "failed"
