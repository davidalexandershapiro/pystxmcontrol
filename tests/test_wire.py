"""A request must not be able to run code on the server."""

import collections
import datetime
import os
import pickle

import numpy as np
import pytest

from pystxmcontrol.controller.wire import RefusedRequest, decode

PLAIN = {
    "none": None, "text": "µm", "numbers": [1, 2.5, 3j, 10**30, True], "tuple": (1, (2,)),
    "bytes": b"\x00\xff", "bytearray": bytearray(b"ab"), "sets": [{1}, frozenset({2})],
    "range": range(3), "slice": slice(1, 5), "ordered": collections.OrderedDict(a=1),
    "dates": [datetime.date(2026, 1, 2), datetime.datetime(2026, 1, 2, 3, 4),
              datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc)],
    "scalars": [np.float64(1.5), np.int32(4), np.bool_(True)],
}
ARRAYS = [np.arange(6.0).reshape(2, 3), np.asfortranarray(np.ones((2, 3))), np.zeros(0),
          np.array([1, "a", None], dtype=object), np.array(["ab", "c"]),
          np.zeros(2, dtype=[("x", "f8"), ("n", "i4")]), np.arange(10)[::3]]


@pytest.mark.parametrize("protocol", range(3, pickle.HIGHEST_PROTOCOL + 1))
def test_plain_data_arrives_unchanged(protocol):
    message = {"command": "scan", "scan": PLAIN}
    assert decode(pickle.dumps(message, protocol)) == message
    for array in ARRAYS:
        got = decode(pickle.dumps({"command": "x", "a": array}, protocol))["a"]
        assert got.dtype == array.dtype and got.tolist() == array.tolist()


def test_a_numpy_1_client_is_understood():
    data = pickle.dumps({"command": "x", "a": np.arange(3)}, 4)
    old = data.replace(b"\x8c\x16numpy._core.multiarray", b"\x8c\x15numpy.core.multiarray")
    # Framed pickles carry their length, which is now one less.
    if old != data:
        size = int.from_bytes(old[3:11], "little") - 1
        old = old[:3] + size.to_bytes(8, "little") + old[11:]
    assert decode(old)["a"].tolist() == [0, 1, 2]


class Call:
    def __init__(self, function, *args):
        self.function, self.args = function, args

    def __reduce__(self):
        return self.function, self.args


@pytest.mark.parametrize("function, args", [
    (os.system, ("touch {path}",)), (eval, ("open(r'{path}', 'w')",)),
    (exec, ("open(r'{path}', 'w')",)), (open, ("{path}", "w")), (getattr, ("a", "upper")),
    (np.load, ("{path}",)), (np.memmap, ("{path}", "u1", "w+", 0, 4)),
])
@pytest.mark.parametrize("protocol", [0, 2, 4, 5])
def test_code_is_refused_and_not_run(tmp_path, function, args, protocol):
    path = tmp_path / "ran"
    call = Call(function, *(a.format(path=path) if isinstance(a, str) else a for a in args))
    for message in ({"command": call}, {"command": "x", "deep": [{"a": (call,)}]},
                    {"command": "x", "a": np.array([call], dtype=object)}):
        with pytest.raises(RefusedRequest, match="only plain data"):
            decode(pickle.dumps(message, protocol))
    assert not path.exists()


@pytest.mark.parametrize("module, name", [
    ("builtins", "eval"), ("numpy", "ndarray.tofile"), ("datetime", "sys"),
    ("numpy", "dtype.__class__"), ("numpy._core.multiarray", "fromfile"),
    ("numpy._core.numeric", "_frombuffer.__globals__"), ("collections", "_sys.modules"),
])
def test_names_are_matched_whole(module, name):
    """Protocol 4 can ask for "a.b.c"; that must not reach through something allowed."""
    def text(s):
        return b"\x8c" + bytes([len(s)]) + s.encode()
    with pytest.raises(RefusedRequest, match="only plain data"):
        decode(b"\x80\x04" + text(module) + text(name) + b"\x93.")


@pytest.mark.parametrize("data", [
    b"", b"garbage", b"GET / HTTP/1.1\r\n", pickle.dumps([1]), pickle.dumps({}),
    pickle.dumps({"command": None}), pickle.dumps({"command": ["scan"]}),
    pickle.dumps({"command": "scan"})[:-4]])
def test_anything_else_is_refused_with_one_exception_type(data):
    with pytest.raises(RefusedRequest):
        decode(data)


def test_scan_drivers_are_looked_up_by_name():
    scans = pytest.importorskip("pystxmcontrol.controller.scans")
    from pystxmcontrol.config_paths import TEMPLATES_DIR
    import json
    with open(os.path.join(TEMPLATES_DIR, "scan.json")) as f:
        config = json.load(f)
    named = {s["driver"] for s in config.get("scans", config).values()
             if isinstance(s, dict) and "driver" in s}
    assert named
    for name in named | {"spiral_ptychography_image", "derived_ptychography_image"}:
        assert scans.scan_driver(name) is getattr(scans, name)
    for bad in ("", None, 3, "os.system", "BaseScan", "LinearImageScan", "inspect", "scan_driver",
                "__import__('os').system('x') or linear_image", "linear_image "):
        with pytest.raises(ValueError, match="unknown scan driver"):
            scans.scan_driver(bad)


@pytest.mark.parametrize("already_answered", [False, True])
def test_a_command_that_fails_does_not_stop_the_server(monkeypatch, already_answered):
    import asyncio
    zmq = pytest.importorskip("zmq")
    monkeypatch.setattr("sys.argv", ["stxmserver"])     # the module reads it on import
    server = pytest.importorskip("pystxmcontrol.controller.server")
    sent, calls = [], []

    class Socket:
        def send_pyobj(self, reply):
            if already_answered:
                raise zmq.ZMQError(zmq.EFSM)
            sent.append(reply)

    s = server.stxmServer.__new__(server.stxmServer)
    s.running, s.command_sock = True, Socket()

    async def command_handler():
        calls.append(1)
        if len(calls) == 1:
            raise KeyError("scan")
        s.running = False

    s.command_handler = command_handler
    asyncio.run(s.run())
    assert len(calls) == 2
    assert [r["status"] for r in sent] == ([] if already_answered else [False])
