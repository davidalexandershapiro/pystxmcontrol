"""Stopping the server: the scan ends properly, the shutter is closed, the process exits."""

import json
import os
import pty
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest
import zmq

from pystxmcontrol import config_paths, connection
from pystxmcontrol.drivers.shutter import shutter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLOSED = "000,000,0,0"

pytestmark = pytest.mark.skipif(os.name != "posix", reason="signals")


class Server:
    """A simulated server whose gate commands go to *gate* instead of an Arduino."""

    def __init__(self, folder, **popen):
        context = zmq.Context.instance()
        self.gate = context.socket(zmq.PULL)
        gate_port = self.gate.bind_to_random_port("tcp://127.0.0.1")
        ports = []
        for _ in range(3):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                ports.append(s.getsockname()[1])
        config = str(folder / "config")
        config_paths.init_config(config, config_paths.TEMPLATES_DIR, report=lambda _: None)
        self._edit(config, "main.json", lambda c: c["server"].update(
            stxm_address="127.0.0.1", command_port=ports[0], stxm_data_port=ports[1],
            stxm_file_port=ports[2], data_dir=str(folder)))
        self._edit(config, "daq.json", lambda c: c["default"].update(
            {"gate": True, "gate address": f"tcp://127.0.0.1:{gate_port}", "simulation": True}))
        self.address = connection.ServerAddress("127.0.0.1", ports[0])
        self.logs = folder / "logs"
        env = dict(os.environ, PYSTXM_CFG_DIR=config, PYTHONPATH=REPO,
                   PYSTXM_LOG_DIR=str(self.logs))
        self.process = subprocess.Popen(
            [sys.executable, "-m", "pystxmcontrol.controller.server", "--simulation", "1"],
            env=env, cwd=folder, **{"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                                    "stderr": subprocess.DEVNULL, "start_new_session": True, **popen})
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                self.ask("get_health", timeout=1000)
                return
            except (TimeoutError, ConnectionError):
                time.sleep(0.2)
        self.close()
        raise RuntimeError("the simulated server did not start")

    @staticmethod
    def _edit(folder, name, change):
        path = os.path.join(folder, name)
        with open(path) as f:
            config = json.load(f)
        change(config)
        with open(path, "w") as f:
            json.dump(config, f)

    def ask(self, command, timeout=8000, **message):
        return connection.ask(self.address, {"command": command, **message}, timeout)

    def scan(self, **changes):
        with open(os.path.join(REPO, "tests", "data", "dashboard_scans", "image.json")) as f:
            scan = {**json.load(f), **changes}
        path = self.ask("scan", scan=scan)["data"]
        self.wait_until_open()
        return path

    def wait_until_open(self):
        """Until the shutter is told to open for an exposure."""
        for _ in range(500):
            assert self.gate.poll(20000), "nothing was sent to the gate"
            if self.gate.recv_string().endswith("1,1"):
                return
        raise AssertionError("the shutter was never opened")

    def sent(self):
        found = []
        while self.gate.poll(300):
            found.append(self.gate.recv_string())
        return found

    def log(self):
        return (self.logs / "simulation.log").read_text()

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.gate.close(0)


@pytest.fixture
def server(tmp_path):
    started = []

    def start(**popen):
        started.append(Server(tmp_path, **popen))
        return started[-1]
    yield start
    for one in started:
        one.close()


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_stopped_during_a_scan(server, number):
    h5py = pytest.importorskip("h5py")
    s = server()
    path = s.scan()
    s.process.send_signal(number)
    assert s.process.wait(40) == 0
    assert s.sent()[-1] == CLOSED
    log = s.log()
    assert "scan cancelled after" in log and "shutter closed" in log and "server stopped" in log
    assert "Traceback" not in log
    with h5py.File(path, "r") as f:
        assert "entry0" in f


def test_stopped_while_paused(server):
    s = server()
    s.scan()
    s.ask("pause")
    s.process.send_signal(signal.SIGTERM)
    assert s.process.wait(40) == 0
    assert s.sent()[-1] == CLOSED and "scan cancelled after" in s.log()


def test_a_shutter_set_to_stay_open_is_closed(server):
    s = server()
    s.ask("setGate", mode="open")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and s.gate.poll(5000):
        if s.gate.recv_string()[8] == "1":
            break
    s.process.send_signal(signal.SIGTERM)
    assert s.process.wait(20) == 0
    assert s.sent()[-1] == CLOSED


def test_the_terminal_is_closed(server):
    ours, theirs = pty.openpty()
    s = server(stdin=theirs, stdout=theirs, stderr=theirs, preexec_fn=lambda: os.login_tty(theirs),
               start_new_session=False)
    os.close(theirs)
    stop = threading.Event()

    def read():
        while not stop.is_set():
            try:
                os.read(ours, 4096)
            except OSError:
                return
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    s.scan()
    s.process.send_signal(signal.SIGHUP)        # what the system does when it goes away
    assert s.process.wait(40) == 0
    stop.set()
    os.close(ours)
    assert s.sent()[-1] == CLOSED and "server stopped" in s.log()


# ── without a server ────────────────────────────────────────────────────────
@pytest.fixture
def controller(monkeypatch):
    module = pytest.importorskip("pystxmcontrol.controller.controller")
    c = module.controller.__new__(module.controller)
    c.events = []
    c.scanQueue, c.scanning, c.daq = None, True, {}
    monkeypatch.setattr(c, "stopMonitor", lambda: c.events.append("monitor"))
    monkeypatch.setattr(c, "close_shutter", lambda: c.events.append("shutter"))
    return c


def test_a_scan_that_does_not_end_is_not_waited_for_for_ever(controller):
    release = threading.Event()
    controller.scanThread = threading.Thread(target=release.wait, args=(20,), daemon=True)
    controller.scanThread.start()
    controller.SCAN_END_S = 0.3
    controller.shutdown()
    assert controller.events == ["monitor", "shutter"] and controller.closing
    release.set()


def test_ctrl_c_again_stops_the_waiting(controller):
    class Impatient:
        def is_alive(self):
            return True

        def join(self, timeout):
            raise KeyboardInterrupt
    controller.scanThread = Impatient()
    controller.shutdown()
    assert controller.events == ["monitor", "shutter"]


def test_the_close_command_keeps_its_distance(monkeypatch):
    """The Arduino never recovers from two commands arriving as one."""
    done = []

    class Serial:
        def write(self, data):
            done.append(data)

        def flush(self):
            done.append("flush")
    monkeypatch.setattr(sys.modules[shutter.__module__].time, "sleep", done.append)
    gate = shutter("/dev/none")
    gate.ser, gate.simulation, gate.mode, gate.dwell1 = Serial(), False, "open", 200
    gate.close()
    assert done == [pytest.approx(0.25), CLOSED.encode(), "flush", 0.05]


def test_a_gate_that_fails_does_not_stop_the_others():
    module = pytest.importorskip("pystxmcontrol.controller.controller")
    from types import SimpleNamespace
    closed = []

    def broken():
        raise OSError("unplugged")
    c = module.controller.__new__(module.controller)
    c.daq = {"a": SimpleNamespace(gate=SimpleNamespace(close=broken)), "b": SimpleNamespace(),
             "c": SimpleNamespace(gate=True), "d": SimpleNamespace(
                 gate=SimpleNamespace(close=lambda: closed.append("d")))}
    c.close_shutter()
    assert closed == ["d"]
