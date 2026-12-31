import sys
import zmq
try:
    from pystxmcontrol.controller.controller import controller
except ModuleNotFoundError as e:
    if (e.name or "").split(".")[0] not in ("usb", "usbtmc", "pylibftdi", "pyvisa", "epics",
                                            "serial", "pipython"):
        raise
    sys.exit(f"The hardware packages are not installed ({e.name} is missing), so this computer "
             "can run the dashboard but not the server.\nInstall them with "
             "'uv sync --locked --inexact' or \"pip install '.[hardware]'\".")
from pystxmcontrol.utils.logger import logger
from pystxmcontrol.controller import scan_files
from pystxmcontrol.controller import orbit_database
from pystxmcontrol.controller import staff_auth
from pystxmcontrol.controller.wire import RefusedRequest, decode
from pystxmcontrol.config_paths import ConfigError, check_server_config, init_config
from pystxmcontrol import logs
from pystxmcontrol.version import version_info
import time, datetime, logging
import asyncio
import atexit
import signal
from optparse import OptionParser
import zmq.asyncio

# Named, because this module is __main__ when run with python -m.
log = logging.getLogger("pystxmcontrol.controller.server")

parser = OptionParser()
parser.add_option('--simulation', dest = 'simulation', default = '0', help = 'use simulation motor moves and data. OFF by default.')
parser.add_option('--tty', dest = 'TTYNAME', default = '/dev/pts/0')
parser.add_option('--init-config', dest = 'init_config', action = 'store_true', default = False,
                  help = 'create any missing configuration files, then exit. Never overwrites.')
(options, args) = parser.parse_args()
options = vars(options)
TTYNAME = options['TTYNAME']
options['simulation'] = bool(int(options['simulation']))

class stxmServer:
    def __init__(self, simulation = True):
        self.simulation = simulation
        # Asked once, before anything else: this is the code being loaded now, whatever
        # happens to the files on disk while the server runs.
        self.version = version_info()
        # Before the sockets and the hardware, so a bad configuration touches neither.
        self.config_dir = check_server_config()
        self.context = zmq.asyncio.Context()
        self.command_sock = self.context.socket(zmq.REP)
        self.controller = None
        self.listening = True
        self.running = True
        self._logger = logger()
        startup = "pystxmcontrol %s (commit %s) starting, Python %s" % (
            self.version["version"], self.version["commit"] or "unknown", sys.version.split()[0])
        log.info("%s%s", startup, " in SIMULATION" if simulation else "")
        log.info("configuration: %s", self.config_dir)
        self.controller = controller(self.simulation, self._logger)
        self.command_sock.bind("tcp://%s:%s" %(self.controller.main_config["server"].get("stxm_address","127.0.0.1"),\
                                                       self.controller.main_config["server"]["command_port"]))
        log.info("ready: %d motors, commands on port %s", len(self.controller.motors),
                 self.controller.main_config["server"]["command_port"])
        atexit.register(self.cleanup)

    def cleanup(self):
        """Clean shutdown of server and controller"""
        if not self.running:        # Ctrl-C calls this, and then so does atexit
            return
        self.running = False

        # Stop the controller monitor and cleanup
        if hasattr(self, 'controller') and self.controller is not None:
            try:
                self.controller.shutdown()
                if self._logger:
                    self._logger.log("Controller monitor stopped", level="info")
            except Exception as e:
                if self._logger:
                    self._logger.log(f"Error stopping controller monitor: {e}", level="error")

        # Close ZMQ socket
        if hasattr(self, 'command_sock') and self.command_sock is not None:
            try:
                self.command_sock.close(linger=0)
                if self._logger:
                    self._logger.log("Command socket closed", level="info")
            except Exception as e:
                if self._logger:
                    self._logger.log(f"Error closing command socket: {e}", level="error")

        # Terminate ZMQ context
        if hasattr(self, 'context') and self.context is not None:
            try:
                self.context.term()
                if self._logger:
                    self._logger.log("ZMQ context terminated", level="info")
            except Exception as e:
                if self._logger:
                    self._logger.log(f"Error terminating ZMQ context: {e}", level="error")

    async def run(self):
        """Handle commands until told to stop.  One that fails must not take the server
        down with it, along with whatever scan is running."""
        while self.running:
            try:
                await self.command_handler()
            except Exception as e:
                log.exception("a command failed; carrying on with the next one")
                try:
                    self.command_sock.send_pyobj({"command": None, "status": False,
                                                  "data": f"The command failed: {type(e).__name__}: {e}",
                                                  "time": str(datetime.datetime.now())})
                except zmq.ZMQError:
                    pass                        # it had been answered before it failed

    async def command_handler(self):
        while self.running:

            message={"command":None}
            try:
                message = decode(await self.command_sock.recv())
            except zmq.Again:
                # libzmq can flag POLLIN and then discard the frame (a malformed or
                # half-sent message, e.g. a port scanner or a client dropping
                # mid-send), so the non-blocking recv finds nothing.  The REP socket
                # is still waiting for a request; just wait again.
                self._logger.log("Spurious EAGAIN on command socket; ignoring", level="info")
                continue
            except RefusedRequest as e:
                # The REP socket now owes a reply, so send an error before receiving
                # again or every later recv would fail with EFSM.
                log.error("request refused: %s", e)
                self.command_sock.send_pyobj({"command": None, "status": False,
                                              "data": f"Request refused: {e}",
                                              "time": str(datetime.datetime.now())})
                continue

            # Record start time for command logging
            cmd_start_time = time.time()
            command_name = message.get("command")

            #recv_pyobj is blocking so we need to check the scan thread status after getting the message
            scanning = self.controller.scanThread.is_alive()
            if message["command"] == "get_config":
                self.controller.readConfig()
                self.controller.updateMotorConfig()
                message["status"] = True
                # Strip staff-password secrets from the outgoing config: clients check
                # a password with the "staff_auth" command instead.  Shallow
                # copy of the top level only — do not mutate the in-memory config.
                safe_main_config = staff_auth.without_credential(self.controller.main_config)
                message["data"] = self.controller.motorConfig, self.controller.scanConfig, \
                    self.controller.allMotorPositions,self.controller.daqConfig, safe_main_config
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "get_main_config":
                # The settings alone, as already loaded.  Unlike get_config this touches
                # neither the files nor the motors, so any app may ask at any time.
                message["status"] = True
                message["data"] = staff_auth.without_credential(self.controller.main_config)
                message["mode"] = "scanning" if scanning else "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "move_to_focus":
                if not scanning:
                    self.controller.move_to_focus()
                    message["status"] = True
                    message["data"] = None
                    message["mode"] = "idle"
                    message["time"] = str(datetime.datetime.now())
                    self.command_sock.send_pyobj(message)

                    # Log command
                    self.controller.operation_logger.log_command(
                        command=command_name,
                        parameters={},
                        status=message["status"],
                        mode=message["mode"],
                        duration=time.time() - cmd_start_time
                    )
            elif message["command"] == "moveMotor":
                message["status"] = True
                error_msg = None
                try:
                    # Most drivers only print when a move is out of limits; check
                    # first so the client gets the refusal (manual moves only, scans
                    # move through controller.moveMotor directly).
                    self.controller.check_move_limits(message["axis"], message["pos"])
                    message["data"] = self.controller.moveMotor(message["axis"], message["pos"])
                except Exception as e:
                    if not getattr(e, "stxm_logged", False):     # refused before it started
                        log.warning("move refused: %s to %s: %s: %s", message.get("axis"),
                                    message.get("pos"), type(e).__name__, e)
                    message['data'] = str(e)
                    message['status'] = False
                    error_msg = str(e)
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"axis": message.get("axis"), "pos": message.get("pos")},
                    status=message["status"],
                    mode=message["mode"],
                    error_message=error_msg,
                    duration=time.time() - cmd_start_time
                )
                # Intelligence: manual motor move (controller.moveMotor already records
                # key motors; this catches the user-initiated context explicitly)
                if not scanning:
                    self.controller.dataHandler.record_event(
                        "manual_motor_move",
                        motor=message.get("axis"), target=message.get("pos"),
                        success=message["status"],
                    )
            elif message["command"] == "stop_monitor":
                message["status"] = True
                error_msg = None
                try:
                    self.controller.stopMonitor()
                except Exception as e:
                    log.exception("%s failed", command_name)
                    message["status"] = False
                    error_msg = str(e)
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    error_message=error_msg,
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "start_monitor":
                message["status"] = True
                error_msg = None
                try:
                    self.controller.startMonitor()
                except Exception as e:
                    log.exception("%s failed", command_name)
                    message["status"] = False
                    error_msg = str(e)
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    error_message=error_msg,
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "get_data":
                if not(scanning):
                    message["status"] = True
                    message["data"] = await self.controller.read_daq(daq=message["daq"], dwell=message["dwell"],
                                                   shutter=message["shutter"])
                else:
                    message["status"] = False
                    message["data"] = None
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"daq": message.get("daq"), "dwell": message.get("dwell"), "shutter": message.get("shutter")},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
                # Intelligence: manual measurement records shutter state explicitly
                self.controller.dataHandler.record_event(
                    "manual_measurement",
                    daq=message.get("daq"),
                    dwell=message.get("dwell"),
                    shutter=message.get("shutter"),
                )
            elif message["command"] == "list_scans":
                # Metadata only: an agent can see what scans exist without moving any
                # image data, which matters because the client may be on another host.
                try:
                    data_dir = self.controller.main_config["server"]["data_dir"]
                    message["data"] = scan_files.list_scans(
                        data_dir, limit=int(message.get("limit", 20) or 20))
                    message["status"] = True
                except Exception as e:
                    message["status"] = False
                    message["data"] = f"Could not list scans: {e}"
                    log.exception("list_scans failed")
                message["mode"] = "scanning" if scanning else "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

            elif message["command"] == "get_scan_data":
                # The whole point: a client with no filesystem access to data_dir gets
                # the arrays from here. frames=None returns the full dataset; pass an
                # int for the last N energy frames when that is all that is needed.
                try:
                    path = message.get("path")
                    if not path:
                        data_dir = self.controller.main_config["server"]["data_dir"]
                        listing = scan_files.list_scans(data_dir, limit=1)
                        path = listing[0]["path"] if listing else None
                    result = scan_files.read_scan(
                        path, frames=message.get("frames"),
                        detector=message.get("detector", "default"),
                        region=int(message.get("region") or 0)) if path else None
                    message["status"] = result is not None
                    message["data"] = result if result is not None else \
                        f"No scan data available for {path!r}"
                except Exception as e:
                    message["status"] = False
                    message["data"] = f"Could not read scan data: {e}"
                    log.exception("get_scan_data failed for %r", message.get("path"))
                message["mode"] = "scanning" if scanning else "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

            elif message["command"] == "get_beam_quality":
                # Answered from the in-progress scan data, and answered IMMEDIATELY:
                # the caller polls n_filled_rows to decide when enough fresh lines have
                # arrived, so waiting here would hold the command socket (and therefore
                # every other client's commands) for the length of a scan line.
                stats = self.controller.dataHandler.beam_quality(
                    daq=message.get("daq", "default"),
                    lines=int(message.get("lines", 5) or 5))
                message["status"] = stats is not None
                message["data"] = stats
                message["mode"] = "scanning" if scanning else "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

            elif message["command"] == "getMotorPositions":
                message["status"] = True
                self.controller.getMotorPositions()
                message["data"] = self.controller.allMotorPositions
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "getStatus":
                if scanning:
                    message["status"] = False
                    message["mode"] = "scanning"
                    message["data"] = self.controller.scanDef
                else:
                    message["status"] = True
                    message["mode"] = "idle"
                    # How the last scan ended, so a client waiting on it can tell a
                    # failure from a finish: {"status", "error", "scan_type"}.
                    message["last_scan"] = self.controller.scan_outcome.snapshot()
                message["version"] = self.version
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "getMotorStatus":
                message["status"] = False
                message["mode"] = "scanning"
                message["data"] = self.controller.motors[message["axis"]]["motor"].getStatus()
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"axis": message.get("axis")},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "scan":
                if not(scanning):
                    message["status"] = True
                    if "Ptychography" in message["scan"]["scan_type"]:
                        ptychography = True
                    else:
                        ptychography = False
                    message["data"] = self.controller.getScanID(ptychography=ptychography)
                    message["mode"] = "scanning"
                    message["time"] = str(datetime.datetime.now())
                    self.controller.scan(message["scan"])
                else:
                    message["status"] = False
                    message["data"] = None
                    message["mode"] = "scanning"
                    message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                scan_params = message.get("scan", {})
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"scan_type": scan_params.get("scan_type"), "scan_id": message.get("data")},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "getZonePlateCalibration":
                message["status"] = True
                message["data"] = self.controller.motors["Energy"]["motor"].getZonePlateCalibration()
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "changeMotorConfig":
                message["status"] = True
                message["data"] = self.controller.changeMotorConfig(message["data"])
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"config_data": message.get("data")},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "getMotorConfig":
                message["status"] = True
                message["data"] = self.controller.getMotorConfig(message["data"])
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"config_data": message.get("data")},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "getScanID":
                message["status"] = True
                message["data"] = self.controller.getScanID()
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "cancel":
                if self.controller.scanning:
                    message["status"] = True
                    message["mode"] = "idle"
                    self.controller.dataHandler.record_event("scan_cancelled")
                    self.controller.end_scan()
                else:
                    message["status"] = False
                    message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "pause":
                if self.controller.scanning:
                    message["status"] = True
                    message["mode"] = "idle"
                    self.controller.pause = not (self.controller.pause)
                    if self.controller.pause:
                        self.controller._pause_start_time = time.time()
                    else:
                        self.controller._pause_start_time = None
                    self.controller.dataHandler.record_event(
                        "scan_paused" if self.controller.pause else "scan_resumed"
                    )
                else:
                    message["status"] = False
                    message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"pause_state": self.controller.pause if self.controller.scanning else None},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "getStatus":
                if self.controller.scanning:
                    message["status"] = True
                    message["mode"] = "scanning"
                    message["data"] = self.controller.scanDef
                else:
                    message["status"] = True
                    message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                # Log command (second getStatus handler)
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=message["status"],
                    mode=message["mode"],
                    duration=time.time() - cmd_start_time
                )
            elif message["command"] == "query_motor_history":
                motor_name = message.get("motor_name")
                start_time = message.get("start_time")
                end_time = message.get("end_time")
                limit = message.get("limit", 10000)
                try:
                    results = self.controller.operation_logger.query_motor_positions(
                        motor_name=motor_name,
                        start_time=start_time,
                        end_time=end_time,
                        limit=limit,
                    )
                    # Trim to just what the GUI needs for plotting
                    data = [
                        {
                            "timestamp": r["timestamp"],
                            "actual_position": r["actual_position"],
                            "motor_offset": r.get("motor_offset"),
                        }
                        for r in results
                        if r.get("actual_position") is not None
                    ]
                    message["status"] = True
                    message["data"] = data
                except Exception as e:
                    message["status"] = False
                    message["data"] = []
                    message["error"] = str(e)
                    log.exception("%s failed", command_name)
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

            elif message["command"] == "setGate":
                message["status"] = True
                if message["mode"] == "open":
                    self.controller.daq["default"].gate.mode = "open"
                elif message["mode"] == "closed":
                    self.controller.daq["default"].gate.mode = "close"
                elif message["mode"] == "auto":
                    self.controller.daq["default"].gate.mode = "auto"
                message["time"] = str(datetime.datetime.now())
                self.controller.daq["default"].gate.setStatus()
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"gate_mode": message.get("mode")},
                    status=True,
                    mode="idle",
                    duration=time.time() - cmd_start_time
                )
                self.controller.dataHandler.record_event(
                    "shutter_changed",
                    mode=message.get("mode"),
                    during_scan=scanning,
                )
            elif message["command"] == "beamline_db":
                # Server-side access to the beamline parameter database so remote GUIs
                # don't need filesystem access. action selects the operation.
                action = message.get("action")
                try:
                    db = self.controller.beamline_db
                    if action == "list_energies":
                        message["data"] = db.get_desired_energies()
                    elif action == "get_entry":
                        message["data"] = db.get_entry(message["energy"])
                    elif action == "upsert_entry":
                        db.upsert_entry(message["energy"],
                                        modified_by=message.get("modified_by", "staff"),
                                        **message.get("fields", {}))
                        message["data"] = True
                    elif action == "delete_entry":
                        db.delete_entry(message["energy"])
                        message["data"] = True
                    else:
                        raise ValueError(f"unknown beamline_db action '{action}'")
                    message["status"] = True
                except Exception as e:
                    message["status"] = False
                    message["data"] = None
                    message["error"] = str(e)
                    log.exception("%s %s failed", command_name, message.get("action"))
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"action": action, "energy": message.get("energy")},
                    status=message["status"],
                    mode="idle",
                    duration=time.time() - cmd_start_time,
                )
            elif message["command"] == "orbit_db":
                # Rotation-orbit database, reached remotely like beamline_db. The action is
                # an OrbitDatabase method from an allowlist; args are its keyword arguments.
                action = message.get("action")
                try:
                    message["data"] = orbit_database.dispatch(
                        self.controller.orbit_db, action, message.get("args"))
                    message["status"] = True
                except Exception as e:
                    message["status"] = False
                    message["data"] = None
                    message["error"] = str(e)
                    log.exception("%s %s failed", command_name, message.get("action"))
                message["mode"] = "scanning" if scanning else "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)

                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"action": action},
                    status=message["status"],
                    mode="idle",
                    duration=time.time() - cmd_start_time,
                )
            elif message["command"] == staff_auth.COMMAND:
                # A new dict: the request holds password hashes, which are not echoed.
                reply = {"command": command_name, "status": True, "data": None}
                try:
                    reply["data"] = staff_auth.handle(self.controller, message)
                except Exception as e:
                    reply["status"] = False
                    reply["error"] = str(e)
                    log.warning("staff_auth %s refused: %s", message.get("action"), e)
                reply["mode"] = "scanning" if scanning else "idle"
                reply["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(reply)

                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={"action": message.get("action")},
                    status=reply["status"],
                    mode=reply["mode"],
                    error_message=reply.get("error"),
                    duration=time.time() - cmd_start_time,
                )
            elif message["command"] == "agent_query":
                message["status"] = True
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)
                query_text = message.get("query", "")
                intel = getattr(self.controller.dataHandler, "intelligence", None)
                if intel and intel.enabled and intel._agent:
                    recent = intel.recorder.recent("events", 30)
                    publish_fn = self.controller.dataHandler.zmq_publisher.publish_stxm_data
                    asyncio.create_task(
                        intel._agent.query(query_text, recent, publish_fn=publish_fn)
                    )
            else:
                message["status"] = False
                message["mode"] = "idle"
                message["time"] = str(datetime.datetime.now())
                self.command_sock.send_pyobj(message)
            if message["command"] == "close":
                self.command_sock.send_pyobj(message)

                # Log command
                self.controller.operation_logger.log_command(
                    command=command_name,
                    parameters={},
                    status=True,
                    mode="idle",
                    duration=time.time() - cmd_start_time
                )
        else:
            print("Controller is not initialized.  Killing script socket.")
            message["status"] = False
            message["data"] = "Controller not initialized."
            message["time"] = str(datetime.datetime.now())
            self.command_sock.send_pyobj(message)

def _stop_requested(number, frame):
    log.info("told to stop (%s)", signal.Signals(number).name)
    if signal.getsignal(signal.SIGINT) is signal.SIG_IGN:       # started in the background
        raise KeyboardInterrupt
    signal.raise_signal(signal.SIGINT)


def stop_like_ctrl_c():
    """What systemd, ``kill`` or a closed terminal send ends the server as Ctrl-C does.
    Otherwise they end it at once, with the scan's file unfinished and the shutter open."""
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)                    # no SIGHUP on Windows
        if number is not None and signal.getsignal(number) is signal.SIG_DFL:   # nohup: no
            signal.signal(number, _stop_requested)


def main():
    try:
        if options['init_config']:
            init_config()
            return
        stop_like_ctrl_c()
        info = version_info()
        folder = logs.start("simulation" if options['simulation'] else "server",
                            "pystxmcontrol %s (commit %s)" % (info["version"], info["commit"] or "unknown"))
        log.info("log files: %s", folder)
        a = stxmServer(simulation = options['simulation'])
    except ConfigError as e:
        log.critical("not started: %s", e)
        sys.exit(1)
    except KeyboardInterrupt:
        log.warning("stopped while it was starting")
        sys.exit(1)
    try:
        asyncio.run(a.run())
    except KeyboardInterrupt:
        log.info("shutting down")
        a.cleanup()
        log.info("server stopped")
        sys.exit(0)

if __name__=="__main__":
    main()
