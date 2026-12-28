"""Gate shutter driver with a tcp:// address: the Arduino status strings go to a
software camera over ZMQ instead of a serial port, even when the owning DAQ is
simulated, and a trigger with no camera listening does not block the scan."""

import time

import zmq

from pystxmcontrol.drivers.keysight53230A import keysight53230A
from pystxmcontrol.drivers.shutter import shutter


def _pull():
    sock = zmq.Context.instance().socket(zmq.PULL)
    port = sock.bind_to_random_port("tcp://127.0.0.1")
    return sock, f"tcp://127.0.0.1:{port}"


def _recv(sock, timeout_ms=2000):
    assert sock.poll(timeout_ms), "no status string arrived"
    return sock.recv_string()


def test_status_strings_go_to_socket_in_simulation():
    pull, addr = _pull()
    try:
        gate = shutter(addr)
        gate.connect(simulation=True)
        time.sleep(0.2)  # IMMEDIATE: wait for the connection before sending

        gate.dwell1 = 11
        gate.setStatus()  # setGateDwell: dwell only, no trigger
        assert _recv(pull) == "011,000,0,0"

        gate.setStatus(softGATE=1, shutterMASK=1)  # autoGateOpen during exposures
        assert _recv(pull) == "011,000,1,1"

        gate.mode = "close"  # background (dark) points
        gate.setStatus(softGATE=1, shutterMASK=1)
        assert _recv(pull) == "011,000,0,1"
    finally:
        pull.close(linger=0)


def test_no_camera_listening_does_not_block():
    pull, addr = _pull()
    pull.close(linger=0)  # nothing bound at addr any more
    gate = shutter(addr)
    gate.connect(simulation=True)
    t0 = time.monotonic()
    for _ in range(5000):  # far past any send high-water mark
        gate.setStatus(softGATE=1, shutterMASK=1)
    assert time.monotonic() - t0 < 5.0


def test_simulated_counter_drives_software_camera():
    """The config a simulated ptychography run uses: counter simulated, gate
    address pointing at the camera simulator."""
    pull, addr = _pull()
    try:
        counter = keysight53230A(simulation=True)
        counter.meta = {"gate": True, "gate address": addr, "channel": 1}
        counter.start()
        time.sleep(0.2)
        counter.setGateDwell(25, 0)
        # start()'s gate reset races the connection; it may or may not arrive.
        msg = _recv(pull)
        if msg == "000,000,0,0":
            msg = _recv(pull)
        assert msg == "025,000,0,0"
        counter.autoGateOpen()
        assert _recv(pull) == "025,000,1,1"
    finally:
        pull.close(linger=0)
