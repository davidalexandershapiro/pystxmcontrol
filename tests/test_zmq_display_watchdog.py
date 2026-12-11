"""Stream watchdog of the display-only zmq_display CCD driver.

Publishes cosmic-spark-style [topic, json, bytes] messages on a local PUB
socket and checks that getPoint reports a stall (None) when the stream goes
silent *or* keeps re-sending an identical frame, and recovers on fresh data.
"""

import asyncio
import json
import time

import numpy as np
import pytest
import zmq

from pystxmcontrol.drivers.zmq_display import zmq_display

SHAPE = (8, 10)


def _frame(value, index=None):
    img = np.full(SHAPE, value, dtype="<u2")
    md = {"shape_y": SHAPE[0], "shape_x": SHAPE[1], "dtype": "uint16", "byteorder": "<"}
    if index is not None:
        md["frame_number"] = index
    return [b"frame", json.dumps(md).encode(), img.tobytes()]


@pytest.fixture
def stream():
    ctx = zmq.Context.instance()
    pub = ctx.socket(zmq.PUB)
    port = pub.bind_to_random_port("tcp://127.0.0.1")
    drv = zmq_display(address="127.0.0.1", port=port, shape=SHAPE)
    drv.meta = {"stall_timeout": 0.5, "index_key": "frame_number"}
    drv.start()
    time.sleep(0.3)  # slow-joiner: let the SUB connect before publishing
    yield pub, drv
    drv.stop()
    pub.close(linger=0)


def _get(drv):
    return asyncio.run(drv.getPoint())


def _send(pub, parts):
    pub.send_multipart(parts)
    time.sleep(0.05)


def test_grace_period_returns_placeholder_then_stalls(stream):
    _, drv = stream
    out = _get(drv)
    assert out is not None and not out.any()   # blank placeholder, not a drop
    assert drv.display_data is not None
    time.sleep(0.6)
    assert _get(drv) is None                   # never received anything
    assert drv.data is None


def test_fresh_frames_keep_stream_healthy(stream):
    pub, drv = stream
    for i in range(1, 6):
        _send(pub, _frame(i, index=i))
        out = _get(drv)
        assert out is not None and out[0, 0] == i
    assert drv.status()["fresh_frames"] == 5


def test_repeated_identical_frame_counts_as_stall(stream):
    pub, drv = stream
    _send(pub, _frame(7))
    assert _get(drv)[0, 0] == 7
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.7:        # zombie publisher
        _send(pub, _frame(7))
    assert drv.status()["stale_frames"] > 0
    assert _get(drv) is None


def test_unchanged_index_counts_as_stale(stream):
    pub, drv = stream
    _send(pub, _frame(1, index=42))
    _send(pub, _frame(2, index=42))           # new bytes, same index
    assert drv.status()["stale_frames"] == 1
    assert _get(drv)[0, 0] == 1


def test_recovers_after_silence(stream):
    pub, drv = stream
    _send(pub, _frame(1, index=1))
    time.sleep(0.6)
    assert _get(drv) is None
    _send(pub, _frame(2, index=2))
    out = _get(drv)
    assert out is not None and out[0, 0] == 2


def test_reset_watchdog_restarts_grace(stream):
    pub, drv = stream
    _send(pub, _frame(1, index=1))
    time.sleep(0.6)
    assert _get(drv) is None
    drv.reset_watchdog()                       # scan arms cosmic_spark
    assert _get(drv) is not None


def test_timeout_scales_with_dwell(stream):
    _, drv = stream
    drv.config([1010.0, 110.0], count=1, samples=1, trigger="BUS")
    assert drv.effective_stall_timeout() == pytest.approx(3.03)
