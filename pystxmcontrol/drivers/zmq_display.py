"""Display-only DAQ driver: mirror a cosmic-spark (cosmicstreams-style) ZMQ
frame stream into the GUI live view.

Unlike ``fccd_control`` this driver commands no hardware and records nothing.
It subscribes to a PUB stream (cosmic-spark's publisher on tcp://<host>:37013)
and keeps the most-recently-received image in ``self.display_data`` (and
``self.data``) for the operator's live view.  Cosmic-spark owns the real frame
capture / CXI writing; pystxmcontrol only shows the picture.

Wire format expected (cosmic-spark / cosmicstreams PreprocessorStream):

    [ b'frame',   json(metadata), frame-bytes ]
    [ b'preview', json(metadata), frame-bytes ]
    [ b'start' | b'stop' | b'abort', json ]      # ignored

where ``metadata`` carries the array geometry.  Which topics are treated as
images, and which metadata keys describe the array, are configurable so this
driver is not welded to one schema -- see ``start()``.

Everything is driven from a background thread so ``display_data`` stays fresh
independent of when the controller polls ``getPoint``.

Example ``daq.json`` entry (deployed at <sys.prefix>/pystxmcontrol_cfg/daq.json)::

    "CCD": {
        "driver": "zmq_display",
        "address": "10.0.5.55",
        "port": 37013,
        "record": true,
        "ndim": 2, "type": "image", "name": "FCCD",
        "x label": "X Position", "y label": "Y Position",
        "topics": ["frame", "preview"],
        "shape_keys": ["shape_y", "shape_x"],
        "dtype_key": "dtype",
        "byteorder_key": "byteorder",
        "log_scale": false
    }

``record`` must be true for the controller to load the driver at all; the keys
below ``name`` are optional and default to the cosmic-spark schema.

Stream watchdog
---------------
Frames here are diagnostic only (missed or duplicated frames are fine), but a
scan must not run for hours after the cosmic-spark stream has died.  The
receiver thread therefore tracks the time of the last *fresh* frame: a message
whose raw bytes are identical to the previous one, or whose metadata frame
index (``index_key``, if configured and present) has not changed, is treated as
stale -- real CCD frames are never bit-identical because of read noise -- so a
publisher that keeps re-sending a cached image looks the same as silence.

``getPoint`` keeps returning the latest frame while the stream is fresh and
returns ``None`` (and sets ``self.data = None``) once no fresh frame has
arrived for the stall timeout.  The scan routines already treat ``None`` as a
dropped frame and terminate cleanly after several consecutive drops.  The
timeout is ``max(stall_timeout, 3 x longest configured dwell)`` seconds,
measured from the later of the last fresh frame and the last
``reset_watchdog()`` (called when a scan arms cosmic-spark), which gives each
scan a start-up grace period.

Optional watchdog keys in the daq.json entry::

    "stall_timeout": 10.0,        # seconds (default 10)
    "index_key": "frame_number"   # metadata key that advances per frame
"""

import json
import threading
import time

import numpy as np
import zmq

from pystxmcontrol.controller.daq import daq


class zmq_display(daq):
    def __init__(self, address="127.0.0.1", port=37013, simulation=False, shape=(1040, 1152)):
        self.address = address
        self.port = port
        self.addr = "tcp://%s:%s" % (self.address, self.port)
        self.simulation = simulation
        self.shape = tuple(shape)
        # display_data/data must exist up front: dataHandler.getPoint reads
        # display_data (and gates scan points on data) before the first frame
        # can possibly arrive.  None == "no frame yet".
        self.display_data = None
        self.data = None
        self._framenum = 0
        self._stop = threading.Event()
        self._thread = None
        # Watchdog state.  _latest is written only by the receiver thread;
        # self.data is written only by getPoint (latest frame, or None when
        # the stream is stalled), so the two never race on the same attribute.
        self._latest = None
        self._last_buf = None
        self._last_index = None
        self._last_fresh_time = None   # time.monotonic() of last fresh frame
        self._watch_start = time.monotonic()
        self._stale_count = 0
        self._stalled = False
        self._stall_timeout = 10.0
        self._index_key = None
        self._max_dwell_ms = 0.0
        # Overwritten by the controller with the daq.json entry, but keep a
        # sane default so the driver is usable standalone / in tests.
        self.meta = {"ndim": 2, "type": "image", "name": "FCCD",
                     "x label": "X Position", "y label": "Y Position",
                     "oversampling_factor": 1}

    # -- lifecycle -------------------------------------------------------------

    def start(self):
        """Read stream config from self.meta and spawn the SUB thread."""
        cfg = getattr(self, "meta", None) or {}
        topics = cfg.get("topics", ["frame", "preview"])
        self._image_topics = [t.encode() if isinstance(t, str) else t for t in topics]
        shape_keys = cfg.get("shape_keys", ["shape_y", "shape_x"])
        self._shape_keys = (shape_keys[0], shape_keys[1])
        self._dtype_key = cfg.get("dtype_key", "dtype")
        self._byteorder_key = cfg.get("byteorder_key", "byteorder")
        self._log_scale = bool(cfg.get("log_scale", False))
        self._stall_timeout = float(cfg.get("stall_timeout", 10.0))
        self._index_key = cfg.get("index_key")
        self.reset_watchdog()
        if self.simulation:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="zmq_display", daemon=True
        )
        self._thread.start()
        print("[zmq_display] Subscribed to %s topics=%s"
              % (self.addr, [t.decode() for t in self._image_topics]))

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # -- background receiver ---------------------------------------------------

    def _run(self):
        ctx = zmq.Context.instance()
        sock = ctx.socket(zmq.SUB)
        sock.setsockopt(zmq.MAXMSGSIZE, 2 ** 34)
        sock.set_hwm(10000)
        for topic in self._image_topics:
            sock.setsockopt(zmq.SUBSCRIBE, topic)
        sock.connect(self.addr)
        poller = zmq.Poller()
        poller.register(sock, zmq.POLLIN)
        try:
            while not self._stop.is_set():
                if dict(poller.poll(timeout=200)).get(sock) != zmq.POLLIN:
                    continue
                try:
                    parts = sock.recv_multipart()
                except zmq.ZMQError:
                    continue
                self._handle(parts)
        finally:
            poller.unregister(sock)
            sock.close(linger=0)

    def _handle(self, parts):
        # Only [topic, json, bytes] image messages carry a frame; control
        # messages (start/stop/abort) are filtered out at the SUB socket, but
        # guard the shape anyway so a stray message can never crash the thread.
        if len(parts) != 3:
            return
        topic, meta_bytes, buf = parts
        if topic not in self._image_topics:
            return
        try:
            md = json.loads(meta_bytes.decode())
        except Exception as e:
            print("[zmq_display] dropping frame with bad metadata on topic %r: %s" % (topic, e))
            return
        # Freshness check before decoding: a repeat of the previous message is
        # not evidence that the stream is alive, and needs no re-display.
        index = md.get(self._index_key) if self._index_key else None
        if buf == self._last_buf or (index is not None and index == self._last_index):
            self._stale_count += 1
            return
        self._last_buf = buf
        self._last_index = index
        self._last_fresh_time = time.monotonic()
        try:
            dt = np.dtype(md[self._dtype_key])
            bo = md.get(self._byteorder_key)
            if bo in ("<", ">"):
                dt = dt.newbyteorder(bo)
            ny = int(md[self._shape_keys[0]])
            nx = int(md[self._shape_keys[1]])
            # .astype gives us a writable, owned array (frombuffer is a
            # read-only view over the zmq frame's memory).
            img = np.frombuffer(buf, dtype=dt).reshape((ny, nx)).astype(np.float32)
            if self._log_scale:
                img = np.log(np.clip(img, 0.0, None) + 1e-4)
        except Exception as e:  # never let one bad frame kill the receiver
            print("[zmq_display] dropping bad frame on topic %r: %s" % (topic, e))
            return
        # Single attribute store is atomic in CPython, so the GUI reader never
        # sees a torn array -- no lock needed for latest-frame-wins.
        self.display_data = img
        self._latest = img
        self._framenum += 1

    # -- watchdog --------------------------------------------------------------

    def reset_watchdog(self):
        """Start a fresh grace period (call when the frame source is armed)."""
        self._watch_start = time.monotonic()

    def effective_stall_timeout(self):
        return max(self._stall_timeout, 3.0 * self._max_dwell_ms / 1000.0)

    def stream_age(self):
        """Seconds since the last fresh frame, or since the last watchdog
        reset if that is more recent (the grace period)."""
        ref = self._watch_start
        if self._last_fresh_time is not None and self._last_fresh_time > ref:
            ref = self._last_fresh_time
        return time.monotonic() - ref

    def stream_healthy(self):
        return self.stream_age() < self.effective_stall_timeout()

    def status(self):
        age = None
        if self._last_fresh_time is not None:
            age = time.monotonic() - self._last_fresh_time
        return {
            "address": self.addr,
            "fresh_frames": self._framenum,
            "stale_frames": self._stale_count,
            "seconds_since_fresh_frame": age,
            "stall_timeout": self.effective_stall_timeout(),
            "healthy": self.stream_healthy(),
        }

    # -- daq interface (display-only: acquisition methods are no-ops) ----------

    async def getPoint(self, mode="full"):
        if self.simulation:
            img = (2.0 * np.random.random(self.shape)).astype(np.float32)
            self.display_data = img
            self.data = img
            return img
        # Non-blocking: hand back whatever the receiver thread last cached,
        # unless the stream has gone stale, in which case report a dropped
        # frame (None) so the scan's drop handling can end the scan.
        if self.stream_healthy():
            if self._stalled:
                self._stalled = False
                print("[zmq_display] CCD stream from %s recovered." % self.addr)
            if self._latest is None:
                # Within the grace period but no frame has arrived yet: hand
                # back a blank placeholder so start-up latency is not counted
                # as dropped frames.  The data is diagnostic only.
                self._latest = np.zeros(self.shape, dtype=np.float32)
                if self.display_data is None:
                    self.display_data = self._latest
            self.data = self._latest
        else:
            if not self._stalled:
                self._stalled = True
                print("[zmq_display] CCD stream from %s stalled: no fresh frame "
                      "for %.1f s (timeout %.1f s)."
                      % (self.addr, self.stream_age(), self.effective_stall_timeout()))
            self.data = None
        return self.data

    async def getLine(self, *args, **kwargs):
        return await self.getPoint()

    def config(self, dwell=None, *args, **kwargs):
        """No hardware to configure -- this driver only mirrors a stream.
        Remember the longest dwell (ms) so the stall timeout can never be
        shorter than a few exposures."""
        try:
            dwells = dwell if isinstance(dwell, (list, tuple)) else [dwell]
            self._max_dwell_ms = max(float(d) for d in dwells if d is not None)
        except (TypeError, ValueError):
            pass

    def init(self):
        pass

    def set_dwell(self, dwell):
        self.dwell = dwell
