"""Python client for scripting the pystxmcontrol server.

A script connects, edits the working scan definition and runs scans::

    from pystxmcontrol.controller.scripter import scripter

    S = scripter()                      # host/port from PYSTXM_HOST/PYSTXM_PORT, else localhost:9999
    S.update_scan(scan_type="Image", x_center=10, x_range=5, x_points=100,
                  y_center=-3, y_range=5, y_points=100, dwell=1.0)
    for angle in (-40, 0, 40):
        S.move_motor("CoarseR", angle)
        S.stxm_scan()                   # blocks until the scan finishes, returns the file name

Failures raise instead of returning a flag, so a script stops at the first thing that
went wrong instead of carrying on (e.g. scanning at the wrong angle after a failed move):

* the server refusing a scan (it is already scanning) raises :class:`ScanRejected`;
* a bad motor name, scan type or scan parameter raises ``ValueError``;
* a failed motor move raises ``RuntimeError``;
* no reply within *timeout* raises ``TimeoutError``, other socket failures ``ConnectionError``.
  The socket is rebuilt either way, so the scripter remains usable afterwards.

Interrupting a script (Ctrl-C, or SIGINT from the dashboard's Stop button) while it waits
for a scan cancels that scan on the server before the ``KeyboardInterrupt`` propagates.

:meth:`scripter.log` adds an entry to the logbook open in the dashboard, optionally with
a scan image or an image file attached.
"""

import os
import json
from time import time, sleep

import zmq

from pystxmcontrol.controller.scan_model import ScanModel
from pystxmcontrol.controller.scan_conversion import build_server_scan, build_scan_region

#: Environment variables a launcher (e.g. the dashboard's script tab) sets so that a
#: script's plain ``scripter()`` reaches the server the launcher is connected to.
HOST_ENV, PORT_ENV = "PYSTXM_HOST", "PYSTXM_PORT"
DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 9999

#: Prefixes of the lines the scan methods print.  A launcher can watch a script's output
#: for SCAN_FINISHED to learn which data files it produced.
SCAN_STARTED, SCAN_FINISHED = "Scan started:", "Scan finished:"

#: Prefix of the line log() prints, followed by a JSON request.  A launcher that owns a
#: logbook (the dashboard's script tab) watches for it and adds the entry; it sets
#: LOGBOOK_ENV so log() knows someone is listening.
LOGBOOK, LOGBOOK_ENV = "@@LOGBOOK", "PYSTXM_LOGBOOK"
LOGBOOK_ATTACH = ("none", "scan", "file")


class ScanRejected(RuntimeError):
    """The server refused to start a scan, normally because one is already running."""


class ScanFailed(RuntimeError):
    """The scan started but ended with an error on the server."""


class ScanCancelled(RuntimeError):
    """The scan was cancelled from another client (the GUI, the agent) while it ran."""


class scripter:
    def __init__(self, host: str = None, port: int = None, timeout: int = 30000):
        """Connect to the pystxmcontrol server.

        :param host: server address; defaults to ``$PYSTXM_HOST``, else 127.0.0.1.
        :param port: command port; defaults to ``$PYSTXM_PORT``, else 9999.
        :param timeout: milliseconds to wait for each reply before raising TimeoutError.

        The server's configuration (motors, scan types, DAQs) is fetched on first use;
        call :meth:`get_config` to fetch it explicitly.
        """
        self.host = host or os.environ.get(HOST_ENV) or DEFAULT_HOST
        self.port = int(port or os.environ.get(PORT_ENV) or DEFAULT_PORT)
        self.timeout = timeout
        self._context = zmq.Context()
        self.sock = None
        self._connect()

        # Server configuration, filled in by get_config().
        self.MOTORS = self.SCANS = self.POSITIONS = self.DAQS = self.CONFIG = None

        #: The working scan definition (ScanModel fields), edited with update_scan()
        #: and used by every scan method.
        self.scan = ScanModel().model_dump()

        #: Data file of the last scan this scripter finished, for log(attach="scan").
        self.last_scan_file = None

    # ── connection ──────────────────────────────────────────────────────────
    def _connect(self):
        self.sock = self._context.socket(zmq.REQ)
        self.sock.setsockopt(zmq.RCVTIMEO, self.timeout)
        self.sock.setsockopt(zmq.SNDTIMEO, self.timeout)
        self.sock.setsockopt(zmq.LINGER, 0)
        self.sock.connect("tcp://%s:%s" % (self.host, self.port))

    def _reset_socket(self):
        # A REQ socket whose request got no reply refuses to send again, so after any
        # interrupted exchange the only way back is a fresh socket.
        try:
            self.sock.close(linger=0)
        except Exception:
            pass
        self._connect()

    def send(self, message: dict) -> dict:
        """Send one command dict to the server and return its reply dict.

        This is the low-level call every other method uses; scripts rarely need it.
        """
        try:
            self.sock.send_pyobj(message)
            return self.sock.recv_pyobj()
        except zmq.Again as e:
            self._reset_socket()
            raise TimeoutError(
                f"Timeout waiting for response from pystxmcontrol server "
                f"({message.get('command')!r} to {self.host}:{self.port})") from e
        except zmq.ZMQError as e:
            self._reset_socket()
            raise ConnectionError(f"ZMQ error communicating with server: {e}") from e
        except BaseException:
            # e.g. KeyboardInterrupt while waiting for the reply.
            self._reset_socket()
            raise

    def _config(self, name: str):
        """One of MOTORS/SCANS/POSITIONS/DAQS/CONFIG, fetching the config if needed."""
        if getattr(self, name) is None:
            self.get_config()
        return getattr(self, name)

    # ── configuration and status ───────────────────────────────────────────
    def get_config(self):
        """Fetch the server configuration.

        Returns ``[MOTORS, SCANS, POSITIONS, DAQS, CONFIG]`` and also stores each on the
        scripter (``S.MOTORS`` etc.): the motor definitions, the scan types the server
        offers, the motor positions at the time of the call, the DAQ definitions and
        the server's main configuration.
        """
        response = self.send({"command": "get_config"})
        self.MOTORS, self.SCANS, self.POSITIONS, self.DAQS, self.CONFIG = response["data"]
        return response["data"]

    def get_status(self) -> dict:
        """The server's raw status reply: ``status`` is True when idle, ``mode`` is
        "idle" or "scanning", and while scanning ``data`` holds the running scan."""
        return self.send({"command": "getStatus"})

    def is_scanning(self) -> bool:
        """True while the server is running a scan."""
        return not self.get_status()["status"]

    def help(self):
        """Print the working scan definition and the motors, scan types and DAQs available."""
        motors, scans = self._config("MOTORS"), self._config("SCANS")
        positions, daqs = self._config("POSITIONS"), self._config("DAQS")
        print('=' * 40)
        print("Current scan definition")
        print('=' * 40)
        for key in self.scan.keys():
            print(f"{key}: \t{self.scan[key]}")
        print('=' * 40)
        print("Available Motors and positions")
        print('=' * 40)
        for key in motors.keys():
            if key != 'status':
                print(f"{key}: \t{positions.get(key)}")
        print('=' * 40)
        print("Available Scans")
        print('=' * 40)
        for key in scans.keys():
            print(f"{key}")
        print('=' * 40)
        print("Available daqs")
        print('=' * 40)
        for key in daqs.keys():
            print(f"{key}")
        print('=' * 40)

    # ── motors and detectors ───────────────────────────────────────────────
    def move_motor(self, axis: str, pos: float) -> dict:
        """Move motor *axis* to *pos* and return the server's reply.

        Raises ValueError for a motor the server doesn't have and RuntimeError if the
        move fails.
        """
        motors = self._config("MOTORS")
        if axis not in motors:
            names = ", ".join(m for m in motors if m != "status")
            raise ValueError(f"Unknown motor {axis!r}. Available motors: {names}")
        response = self.send({"command": "moveMotor", "axis": axis, "pos": pos})
        if not response.get("status"):
            raise RuntimeError(f"Moving {axis} to {pos} failed: {response.get('data')}")
        return response

    def get_motor_position(self, motor: str) -> float:
        """The current position of *motor*."""
        positions = self.send({"command": "getMotorPositions"})['data']
        if motor not in positions:
            raise ValueError(f"Unknown motor {motor!r}. Available motors: "
                             + ", ".join(m for m in positions if m != "status"))
        return positions[motor]

    def read_daq(self, daq: str, dwell: float, shutter: bool = True):
        """Read detector *daq* for *dwell* milliseconds and return the data.

        :param shutter: open the shutter for the reading (True) or keep it closed (False).
        """
        response = self.send({"command": "get_data", "daq": daq, "dwell": dwell,
                              "shutter": shutter})
        return response["data"]

    def start_monitor(self) -> bool:
        """Resume the server's idle detector monitor."""
        return self.send({"command": "start_monitor"})["status"]

    def stop_monitor(self) -> bool:
        """Pause the server's idle detector monitor."""
        return self.send({"command": "stop_monitor"})["status"]

    # ── scan definition ────────────────────────────────────────────────────
    def update_scan(self, **kwargs) -> str:
        """Change fields of the working scan definition (``S.scan``) used by the scan methods.

        Only the fields given change; called with no arguments it just reports the
        current definition.  Raises ValueError for an unknown field or an invalid value,
        leaving the definition unchanged.

        Fields (units: positions and ranges in µm, energies in eV, dwell in ms):

        * scan_type: a scan type from the server config, e.g. "Image", "Focus",
          "Line Spectrum", "Ptychography Image" (see ``S.SCANS`` or ``S.help()``)
        * x_motor, y_motor, z_motor: motors for the scan axes, from the config
        * x_center, x_range, x_points (and y_, z_): the scan field
        * energy_start, energy_stop, energy_points: one evenly spaced energy region
        * energy_list: explicit energies; overrides start/stop/points
        * energy_regions: list of {"start", "stop", "n_energies", "dwell"} regions,
          each with its own dwell; overrides the other energy fields
        * dwell: dwell time per point
        * daq_list: detectors to record, e.g. ["default"]
        * proposal, experimenters, sample_description, comment
        * spiral, autofocus, defocus, double_exposure, loop_scan, retract, tiled,
          coarse_only: True/False flags

        Returns a one-line description of the change.
        """
        unknown = sorted(set(kwargs) - set(ScanModel.model_fields))
        if unknown:
            raise ValueError(f"Unknown scan field(s): {', '.join(unknown)}. "
                             f"Valid fields: {', '.join(ScanModel.model_fields)}")
        if not kwargs:
            return "The current scan definition is: " + json.dumps(self.scan)
        try:
            updated = ScanModel(**{**self.scan, **kwargs})
        except Exception as e:
            raise ValueError(f"Invalid scan parameters: {e}") from e
        self.scan = updated.model_dump()
        return "Scan definition updated: " + ", ".join(
            f"{k}={self.scan[k]!r}" for k in kwargs)

    def _server_scan(self, **overrides) -> dict:
        """The outbound scan dict for the working definition, with *overrides* applied
        (they do not change ``S.scan``)."""
        scans = self._config("SCANS")
        definition = {**self.scan, **overrides}
        scan_type = definition["scan_type"]
        if scan_type not in scans:
            raise ValueError(f"Unknown scan type {scan_type!r}. "
                             f"Available scan types: {', '.join(scans)}")
        return build_server_scan(definition, scans)

    def _regions(self, regions, pixel_size: float = None) -> dict:
        """``scan_regions`` for a list of ``(x_start, x_stop, y_start, y_stop)`` fields."""
        if pixel_size is None:
            pixel_size = self.scan["x_range"] / self.scan["x_points"]
        if not pixel_size or pixel_size <= 0:
            raise ValueError(f"pixel_size must be > 0, got {pixel_size}")
        out = {}
        for i, region in enumerate(regions):
            x_start, x_stop, y_start, y_stop = region
            if x_stop <= x_start or y_stop <= y_start:
                raise ValueError(f"Region {i + 1} {tuple(region)} must have "
                                 "x_stop > x_start and y_stop > y_start")
            x_range, y_range = x_stop - x_start, y_stop - y_start
            out[f"Region{i + 1}"] = build_scan_region(
                (x_start + x_stop) / 2.0, x_range, max(1, round(x_range / pixel_size)),
                (y_start + y_stop) / 2.0, y_range, max(1, round(y_range / pixel_size)),
                ndigits=4,
            )
        if not out:
            raise ValueError("No regions given")
        return out

    # ── scans ──────────────────────────────────────────────────────────────
    def _run_scan(self, scan: dict) -> str:
        """Submit *scan*, wait for it to finish and return its file name.

        A KeyboardInterrupt (Ctrl-C, or SIGINT from a launcher's Stop) cancels the
        scan on the server, then propagates so the script stops.  Raises ScanFailed if
        the scan ended with an error on the server, ScanCancelled if another client
        cancelled it.
        """
        scan_type = scan["scan_type"]
        try:
            response = self.send({"command": "scan", "scan": scan})
            if not response.get("status"):
                raise ScanRejected(f"The server did not start the {scan_type} scan: "
                                   "it is already running a scan.")
            file_name = response["data"]
            print(f"{SCAN_STARTED} {scan_type} -> {file_name}", flush=True)
            t0 = time()
            while True:
                sleep(1)
                status = self.send({"command": "getStatus"})
                if status["status"]:
                    break
        except KeyboardInterrupt:
            print("Interrupted: cancelling the scan on the server", flush=True)
            try:
                self.cancel()
            except Exception as e:
                print(f"Could not cancel the scan: {e}", flush=True)
            raise
        # Servers that predate last_scan send none: treat the scan as finished.
        outcome = status.get("last_scan") or {}
        if outcome.get("status") == "failed":
            raise ScanFailed(f"The {scan_type} scan ({file_name}) failed on the server: "
                             f"{outcome.get('error') or 'no reason given'}")
        if outcome.get("status") == "cancelled":
            raise ScanCancelled(f"The {scan_type} scan ({file_name}) was cancelled "
                                "on the server.")
        print(f"{SCAN_FINISHED} {file_name} ({time() - t0:.0f} s)", flush=True)
        self.last_scan_file = file_name
        return file_name

    def stxm_scan(self) -> str:
        """Run the working scan definition (``S.scan``) and wait for it to finish.

        Runs any scan type in the server config: set ``scan_type`` and the matching
        motors with :meth:`update_scan` first.  The geometry is built exactly as the GUI
        builds it.  Returns the data file name; raises ScanRejected if the server is busy,
        ScanFailed if the scan fails on the server.
        """
        return self._run_scan(self._server_scan())

    def ptychography_scan(self) -> str:
        """Run a ptychography scan over the working scan definition's field.

        Uses the definition's geometry, energies and dwell with scan type
        "Ptychography Image" on SampleX/SampleY; ``S.scan`` itself is not changed.
        Returns the data file name.
        """
        return self._run_scan(self._server_scan(
            scan_type="Ptychography Image", x_motor="SampleX", y_motor="SampleY",
            spiral=False, tiled=False))

    def multi_region_stxm_scan(self, regions, pixel_size: float = None) -> str:
        """Run one scan of the working definition over several fields.

        :param regions: list of ``(x_start, x_stop, y_start, y_stop)`` tuples, in µm.
        :param pixel_size: pixel size in µm, the same for every region; defaults to the
            working definition's ``x_range / x_points``.

        Energies, dwell, detectors and scan type come from ``S.scan``.  Returns the data
        file name.
        """
        scan = self._server_scan()
        scan["scan_regions"] = self._regions(regions, pixel_size)
        return self._run_scan(scan)

    def multi_region_ptychography_scan(self, regions, pixel_size: float = None) -> str:
        """Run one ptychography scan over several fields.

        Arguments as for :meth:`multi_region_stxm_scan`; the scan type is
        "Ptychography Image" on SampleX/SampleY.  Returns the data file name.
        """
        scan = self._server_scan(scan_type="Ptychography Image", x_motor="SampleX",
                                 y_motor="SampleY", tiled=False)
        scan["scan_regions"] = self._regions(regions, pixel_size)
        return self._run_scan(scan)

    def cancel(self) -> bool:
        """Cancel the scan the server is running.  Returns False if nothing was running."""
        return self.send({"command": "cancel"})["status"]

    # ── logbook ─────────────────────────────────────────────────────────────
    def log(self, text: str, attach: str = "none", file: str = None) -> None:
        """Add an entry to the logbook open in the dashboard.

        :param text: the entry body (Markdown, as in the logbook input line).
        :param attach: ``"none"`` (default) for text only; ``"scan"`` to attach a scan
            image — *file* names the ``.stxm`` data file, default the last scan this
            scripter ran; ``"file"`` to attach the image file *file* (PNG, JPEG, …).
        :param file: the data or image file for *attach*.

        The entry is added by the dashboard's Scripts tab, stamped author "script".  Run
        any other way, the text is just printed.  A logbook problem (none open, an
        unreadable file) is reported in the output and never stops the script.
        """
        text = str(text or "").strip()
        if not text:
            raise ValueError("log() needs some text")
        attach = (attach or "none").lower()
        if attach not in LOGBOOK_ATTACH:
            raise ValueError(f"attach must be one of {', '.join(LOGBOOK_ATTACH)}, "
                             f"not {attach!r}")
        if attach == "scan" and not file:
            file = self.last_scan_file
            if not file:
                raise ValueError('log(attach="scan") needs file=, or a scan run '
                                 "by this scripter first")
        if attach == "file" and not file:
            raise ValueError('log(attach="file") needs file=')
        if attach != "none":
            # The launcher runs elsewhere; resolve against the script's directory.
            file = os.path.abspath(os.path.expanduser(str(file)))
        if not os.environ.get(LOGBOOK_ENV):
            print(f"Logbook (not recorded: not run from the dashboard): {text}",
                  flush=True)
            return
        request = {"text": text, "attach": attach}
        if attach != "none":
            request["file"] = file
        print(f"{LOGBOOK} {json.dumps(request)}", flush=True)

    def toggle_pause(self) -> bool:
        """Pause the running scan, or resume it if it is paused.

        Returns False if no scan is running.  The server does not report whether a
        scan is paused, so track that yourself if you need it.
        """
        return self.send({"command": "pause"})["status"]
