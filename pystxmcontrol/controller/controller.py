import json, time, logging
import threading
from pystxmcontrol.drivers import *
import os
from pystxmcontrol.drivers.derivedEnergy import derivedEnergy
from pystxmcontrol.controller.dataHandler import dataHandler
from pystxmcontrol.controller.scans import *
from pystxmcontrol.controller.scans import scan_driver
from pystxmcontrol.controller.operation_logger import OperationLogger
from pystxmcontrol.controller.intelligence import IntelligenceModule, EventRecorder
from pystxmcontrol.controller.beamline_database import BeamlineDatabase
from pystxmcontrol.controller.orbit_database import OrbitDatabase
from pystxmcontrol.controller.move_outcomes import ScanOutcome, check_move_limits
from pystxmcontrol.config_paths import check_server_config
from pystxmcontrol.controller.motor import MotorError, SoftwareLimitError
from pystxmcontrol.logs import FaultLog, set_scan
import asyncio
import atexit
import numpy as np
import pprint
from copy import deepcopy


# Not "log": several methods here have an argument of that name.
diag = logging.getLogger(__name__)

class controller:
    def __init__(self, simulation = False, logger = None):
        """
        :param simulation: simulation mode
        :type simulation: boolean

        Reads required configuration files, initializes motors, controllers and daqs and manages
        all hardware communication.  Also manages the calibration of the zone plate position for a given
        photon energy.
        """
        self.simulation = simulation
        self.config_dir = check_server_config()
        self.motorConfigFile = os.path.join(self.config_dir, "motor.json")
        self.daqConfigFile = os.path.join(self.config_dir, "daq.json")
        self.scanConfigFile = os.path.join(self.config_dir, "scan.json")
        self.mainConfigFile = os.path.join(self.config_dir, "main.json")
        self.scanThread = threading.Thread(target=self.scan, args=(None,))
        self.motors = {}
        self.controllers = {}
        self.allMotorPositions = {}
        self.allMotorPositions["status"] = {}
        self.scanQueue = None ##for the Abort signal - will be created lazily
        self.status = "Idle"
        self.dataSocket = None
        self.scanDef = None
        self.scanning = False
        # How the last scan ended, reported by getStatus (see move_outcomes).
        self.scan_outcome = ScanOutcome()
        self.pause = False
        self.closing = False            # the server is stopping: don't start the monitor again
        self._pause_start_time: float | None = None
        self.pause_timeout_seconds: float = 120
        self.autoZonePlate = True
        self.lock = asyncio.Lock()
        self._log_motors = True
        self._logger = logger
        self._faults = FaultLog(diag)
        self.readConfig()
        self.pause_timeout_seconds = self.main_config.get("scan", {}).get("pause_timeout_seconds", 120)
        self.initialize()
        self.operation_logger = OperationLogger(db_path = self.main_config["server"]["data_dir"], logger=logger,readonly=False)
        self.operation_logger.start()
        # Beamline parameter database lives server-side so remote GUIs can read/write it
        # over the network (via the "beamline_db" command) instead of needing filesystem
        # access to the server machine.
        self.beamline_db = BeamlineDatabase(data_dir = self.main_config["server"]["data_dir"])
        # Rotation-orbit history for non-eucentric tomography; same arrangement ("orbit_db").
        self.orbit_db = OrbitDatabase(data_dir = self.main_config["server"]["data_dir"])
        intel_cfg = self.main_config.get("intelligence", {})
        self._event_recorder = EventRecorder(
            channels=intel_cfg.get("channels", None)
        )
        self.dataHandler.intelligence = IntelligenceModule(
            self.main_config,
            self._event_recorder,
            publish_fn=self.dataHandler.zmq_publisher.publish_stxm_data,
        )
        time.sleep(1)
        self._confirm_motor_positions()
        self.startMonitor()
        self.getMotorPositions()
        unread = [m for m in self.motors if m not in self.allMotorPositions
                  and "variable" not in self.motorConfig[m]]
        if unread:
            # Left out of the positions, so a scan that needs one of these motors fails.
            diag.error("starting without a position for %s", ", ".join(unread))

        self._motor_logger_thread = threading.Thread(target=self._motor_logger, args=(), daemon=True)
        self._motor_logger_thread.start()

        # Register cleanup handler for graceful shutdown
        atexit.register(self.cleanup)

    def _motor_logger(self):
        while self._log_motors:
            # One bad pass must not end position logging for good.
            try:
                self.getMotorPositions()
            except Exception as e:
                self._faults.failed("logging motor positions", e)
            else:
                self._faults.ok("logging motor positions")
            time.sleep(self.main_config["server"]["motor log period"])

    def _ensure_scan_queue(self):
        """Ensure scanQueue exists in the current event loop"""
        if self.scanQueue is None:
            self.scanQueue = asyncio.Queue()
        return self.scanQueue

    def readConfig(self):
        """
        Reads the required JSON config files into dictionaries.
        They are motor.json, scan.json, main.json and daq.json in the configuration
        folder (see pystxmcontrol.config_paths).
        """
        self.motorConfig = json.loads(open(self.motorConfigFile).read())
        self.scanConfig = json.loads(open(self.scanConfigFile).read())
        self.main_config = json.loads(open(self.mainConfigFile).read())
        self.daqConfigFromFile = json.loads(open(self.daqConfigFile).read())
        self.daqConfig = {}
        for daq in self.daqConfigFromFile.keys():
            if self.daqConfigFromFile[daq]["record"]:
                self.daqConfig[daq] = self.daqConfigFromFile[daq]
        self.backupConfig()

    def updateMotorConfig(self):
        for key in self.motorConfig.keys():
            setattr(self.motors[key]["motor"], "config", self.motorConfig[key])

    def addController(self, config, simulation=True):
        """
        :param config: motor configuration dictionary
        :type config: dict
        :param simulation: whether the controller should run in simulation mode
        :type simulation: bool
        :return: None
        Adds to an existing dictionary with a newly defined controller.  For
        | controller = config["controller"]
        | address = config['controllerID']
        | port = config['port']
        | This executes: controllerType(address = address, port = port) which initializes the controller class
        and communication with the device.

        A controller runs live if *any* motor on it is live; it is only simulated when
        every one of its axes is simulated.  The caller computes this and passes it in.
        """
        print("Adding controller type %s with ID %s (simulation=%s)" %(config["controller"],config["controllerID"],bool(simulation)))
        self.controllers[config["controllerID"]] = {}
        self.controllers[config["controllerID"]]["device"] = eval("%s(address = '%s', port = %i, simulation = %i)" \
                                      %(config["controller"], config["controllerID"], config["port"], int(simulation)))

    def initialize(self):
        # Simulation is per-axis.  Fold the global CLI --simulation flag into each motor's
        # config (global sim forces every axis simulated; when the server runs live each
        # axis' own config decides) and default a missing entry to True (safe default).
        for key, mc in self.motorConfig.items():
            if mc["type"] == "primary":
                mc["simulation"] = bool(self.simulation) or bool(mc.get("simulation", True))

        # A controller is simulated only if ALL of its primary motors are simulated;
        # if any axis is live the controller must open its real connection.
        controller_sim = {}
        for mc in self.motorConfig.values():
            if mc["type"] == "primary":
                cid = mc["controllerID"]
                controller_sim[cid] = controller_sim.get(cid, True) and bool(mc["simulation"])

        for key in self.motorConfig.keys():
            if self.motorConfig[key]["type"] == "primary":
                cid = self.motorConfig[key]["controllerID"]
                ##for this motor, add the controller if it doesn't exist
                if cid not in self.controllers.keys():
                    self.addController(self.motorConfig[key], simulation=controller_sim[cid])
                    self.controllers[cid]["device"].initialize(simulation=controller_sim[cid])
                else:
                    diag.debug("controller %s already available", cid)

                ##initialize the motor driver and add the controller
                self.motors[key] = {"motor": eval(self.motorConfig[key]["driver"] + '()')} #{"motor":xpsMotor()}
                self.motors[key]["motor"].controller = self.controllers[cid]["device"]

                ##add the config to the motor, then connect
                setattr(self.motors[key]["motor"], "config", self.motorConfig[key])
                self.motors[key]["motor"].connect(axis = self.motorConfig[key]["axis"])
        for key in self.motorConfig.keys():
            if self.motorConfig[key]["type"] == "derived":
                self.motors[key] = {"motor": eval(self.motorConfig[key]["driver"] + '()')}
                for axis in self.motorConfig[key]["axes"]:
                    self.motors[key]["motor"].axes[axis] = self.motors[self.motorConfig[key]["axes"][axis]]["motor"]
                setattr(self.motors[key]["motor"], "config", self.motorConfig[key])
                try:
                    self.motors[key]["motor"].connect(axis=key) #derived motor needs a name and "axes" is a list
                except MotorError as e:
                    # One device that is switched off must not keep the server from starting.
                    diag.error("%s will not work until the server is restarted: %s", key, e)
        #I think this is redundant.  setattr above should set all config items
        for motor in self.motors.keys():
            self.motors[motor]["motor"].offset = self.motors[motor]["motor"].config["offset"]
            self.motors[motor]["motor"].units = self.motors[motor]["motor"].config["units"]

        self.daq = {}
        for daq in self.daqConfig.keys():
            meta = self.daqConfig[daq]
            simulation = meta["simulation"]
            driver = meta["driver"]
            address = meta["address"]
            record = meta["record"]
            port = meta.get("port",0)
            self.daq[daq] = eval(f"{driver}(address = '{address}', port = {port}, simulation = {simulation})")
            self.daq[daq].meta = meta
            self.daq[daq].start()
        self.dataHandler = dataHandler(self, self.lock, self._logger)
        self.monitorThread = threading.Thread(target=self.dataHandler.monitor, args=())

    def updateMotorStatus(self):
        pass

    def getMotorPositions(self, log=True, monitor_only=False):
        """Read positions for all motors (or only monitored ones).

        :param log:          Write positions to the operation logger.
        :param monitor_only: When True, skip any motor whose config has
                             ``"monitor": false``.  Motors that lack the key
                             are treated as ``"monitor": true`` so existing
                             configs require no changes.
        """
        for motor in self.motors:
            if monitor_only and not self.motorConfig[motor].get("monitor", True):
                continue
            if "variable" in self.motorConfig[motor].keys():
                try:
                    self.allMotorPositions[motor] = self.motors[motor]["motor"].getVar(self.motorConfig[motor]["varType"])
                    self._faults.ok(f"reading {motor}")
                except Exception as e:
                    self._faults.failed(f"reading {motor}", e)
                self.allMotorPositions["status"][motor] = False
            else:
                read = False
                try:
                    self.allMotorPositions[motor] = self.motors[motor]["motor"].getPos()
                    read = True
                    self._faults.ok(f"reading {motor}")
                except Exception as e:
                    self._faults.failed(f"reading {motor}", e)
                try:
                    self.allMotorPositions["status"][motor] = self.motors[motor]["motor"].getStatus()
                    self._faults.ok(f"status of {motor}")
                except Exception as e:
                    self._faults.failed(f"status of {motor}", e)
                # Not the last good value again, which would look like a fresh reading.
                if log and read:
                    self.operation_logger.log_motor_position(motor,self.allMotorPositions[motor],
                                                         motor_offset = self.motors[motor]["motor"].config["offset"])

    # Motors worth recording to the intelligence event log regardless of scan state.
    # Fine piezos (SampleX/Y) are excluded — they move every line during a scan.
    _INTEL_MOTORS = {"Energy", "ZonePlateZ", "SampleZ"}

    def moveMotor(self, axis, pos, log=True, **kwargs):

        # Determine if we should log this move
        # If log is explicitly set, use that. Otherwise, auto-detect: log if NOT scanning
        should_log = log if log is not None else not self.scanning or self.main_config["server"]["log motors while scanning"]

        # Log the move start
        if should_log:
            self.operation_logger.log_motor_move(axis, pos)

        # Record start time for duration calculation
        start_time = time.time() if should_log else None

        try:
            if "varType" in self.motorConfig[axis].keys():
                self.motors[axis]["motor"].setVar(pos, self.motorConfig[axis]["varType"])
            else:
                self.motors[axis]["motor"].moveTo(pos, **kwargs)

            # Log successful completion with actual position
            if should_log:
                try:
                    actual_pos = self.motors[axis]["motor"].getPos()
                except:
                    actual_pos = None
                duration = time.time() - start_time
                self.operation_logger.log_motor_move(
                    axis, pos, actual_position=actual_pos,
                    duration=duration, success=True
                )
                self.operation_logger.log_motor_position(
                    axis, actual_position=actual_pos,
                    motor_offset = self.motors[axis]["motor"].config.get("offset",0)
                )

            # Record to intelligence event log for key motors and all manual moves
            record_intel = axis in self._INTEL_MOTORS or not self.scanning
            if record_intel:
                try:
                    actual_pos = self.motors[axis]["motor"].getPos()
                except Exception:
                    actual_pos = None
                self.dataHandler.record_event(
                    "motor_moved",
                    motor=axis, target=pos, actual=actual_pos,
                    during_scan=self.scanning,
                )

        except Exception as e:
            # Log failed move
            if isinstance(e, SoftwareLimitError):
                diag.warning("move refused: %s to %s: %s", axis, pos, e)
            else:
                diag.exception("moving %s to %s failed", axis, pos)
            e.stxm_logged = True
            if should_log:
                duration = time.time() - start_time
                self.operation_logger.log_motor_move(
                    axis, pos, duration=duration,
                    success=False, error_message=str(e)
                )
            raise

    def check_move_limits(self, axis, pos):
        """Raise SoftwareLimitError if a manual move of *axis* to *pos* would be
        refused for limits; the server calls this before a ``moveMotor`` command."""
        check_move_limits(axis, pos, self.motors[axis]["motor"], self.motorConfig.get(axis))

    def changeMotorConfig(self, c):
        key = c["config"]
        if key == "offset":
            self.motors[c["motor"]]["motor"].offset = c["value"]
        self.motorConfig[c["motor"]][key] = round(c["value"],3)
        self.motors[c["motor"]]["motor"].config[key] = c["value"]
        self.write_config()
        return c

    def write_config(self):
        with open(self.motorConfigFile,'w') as fp:
            json.dump(self.motorConfig,fp,indent=4)
        with open(self.mainConfigFile,'w') as fp:
            json.dump(self.main_config,fp,indent=4)

    def backupConfig(self):
        basedir = os.path.join(self.main_config["server"]["data_dir"],"pystxmcontrol_data")
        os.makedirs(basedir, exist_ok=True)
        motorConfigFile = os.path.join(basedir,os.path.split(self.motorConfigFile)[1])
        with open(motorConfigFile,'w') as fp:
            json.dump(self.motorConfig,fp,indent=4)       
        mainConfigFile = os.path.join(basedir,os.path.split(self.mainConfigFile)[1])
        with open(mainConfigFile,'w') as fp:
            json.dump(self.main_config,fp,indent=4)  
        daqConfigFile = os.path.join(basedir,os.path.split(self.daqConfigFile)[1])
        with open(daqConfigFile,'w') as fp:
            json.dump(self.daqConfigFromFile,fp,indent=4)
        scanConfigFile = os.path.join(basedir,os.path.split(self.scanConfigFile)[1])
        with open(scanConfigFile,'w') as fp:
            json.dump(self.scanConfig,fp,indent=4)  

    def getMotorConfig(self, motor):
        return self.motors[motor]["motor"].config

    def startMonitor(self):
        if self.closing:
            return
        #the monitor is now a coroutine so that the queues can be asyncio.Queues.  Need a helper function to 
        #run that in a thread
        self._ensure_scan_queue()
        for daq in self.daq.keys():
            self.daq[daq].start()
            if self.daq[daq].meta['type'] == "spectrum":
                #The spectrum detector is slow so we set it up to collect many samples and just poll it.
                self.daq[daq].config(dwell = self.main_config["monitor"]["dwell"],samples = 10000)
            else:
                self.daq[daq].config(dwell=self.main_config["monitor"]["dwell"])


        self.dataHandler.monitorDaq = True
        def run_monitor():
            asyncio.run(self.dataHandler.monitor(self.scanQueue))
        if not self.monitorThread.is_alive():
            self.monitorThread = threading.Thread(target=run_monitor, args=(), daemon=True)
            self.monitorThread.start()
        if self.scanQueue is not None:
            while not self.scanQueue.empty():
                try:
                    self.scanQueue.get_nowait()
                except asyncio.QueueEmpty:
                    break #stopMonitor adds to the queue so that needs to be cleared
        time.sleep(1) #it seems to take a while for the monitor to start and passing too soon affects the scripts

    def stopMonitor(self):
        if self.scanQueue is not None:
            self.scanQueue.put_nowait('end')
        if self.monitorThread.is_alive():
            self.monitorThread.join(timeout=2)
        for daq in self.daq.keys():
            self.daq[daq].stop()
        self.scanQueue = None
        self.dataHandler.dataQueue = None

    def getScanID(self, ptychography = False):
        self.currentScanID = self.dataHandler.getScanName(dir = self.main_config["server"]["data_dir"], \
                                                      prefix = self.main_config["server"]["file_prefix"],\
                                                      ptychography = ptychography)
        return self.currentScanID

    async def scan_helper(self, scan):
        self.scanning = True
        scan_start_time = time.time()
        scan_id = None
        scan_status = "started"
        scan_error = None
        previous_data = getattr(self.dataHandler, 'data', None)

        # Log scan start
        scan_params = {
            "driver": scan.get("driver"),
            "scan_type": scan.get("scan_type"),
            "x_motor": scan.get("x_motor"),
            "y_motor": scan.get("y_motor"),
            "energy_motor": scan.get("energy_motor"),
            "dwell": scan.get("dwell"),
            "oversampling_factor": scan.get("oversampling_factor"),
            "proposal": scan.get("proposal"),
            "experimenters": scan.get("experimenters"),
            "sample": scan.get("sample"),
            "comment": scan.get("comment"),
            "nx_file_version": scan.get("nx_file_version"),
            "daq_list": scan.get("daq_list"),
        }

        try:
            self.stopMonitor()              # first: the clean-up below starts it again
            driver = scan_driver(scan.get("driver"))
            self._ensure_scan_queue()
            while not self.scanQueue.empty():
                try:
                    self.scanQueue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            for daq in self.daq.keys():
                self.daq[daq].start()
            self.scanDef = scan

            ##start scan loop here
            if scan["loop_scan"]:
                loop_points = scan["loop_points"]
                motor = scan["loop_motor"]
                c = scan["loop_center"]
                r = scan["loop_range"]
                p = scan["loop_points"]
                s = scan["loop_step"]
                positions = np.linspace(c-r/2,c+r/2,p)
            else:
                loop_points = 1
            for i in range(loop_points):
                if not self.scanning:
                    break
                if scan["loop_scan"]:
                    #move loop_scan motor
                    self.moveMotor(motor,positions[i])
                scan["synch_event"] = asyncio.Event()

                # Get scan ID after data file is created
                self.getScanID()
                scan_id = getattr(self, 'currentScanID', None)
                set_scan(os.path.splitext(os.path.basename(str(scan_id)))[0])
                diag.info("scan started: %s", scan.get("scan_type"))
                self.operation_logger.log_scan_start(
                    scan_id=scan_id,
                    scan_type=scan.get("scan_type", "unknown"),
                    parameters=scan_params
                )

                scan_tasks = []
                scan_tasks.append(self.dataHandler.startScanProcess(scan))
                scan_tasks.append(driver(scan, self.dataHandler, self, self.scanQueue))
                await asyncio.gather(*scan_tasks)

                #close the data file and send the zmq event to downstream processing
                self.dataHandler.data.close()
                file_path = self.dataHandler.data.file_name

                # cache thumbnail while arrays are still in memory
                try:
                    from pystxmcontrol.utils.thumbnail_cache import ThumbnailCache
                    _d = self.dataHandler.data
                    _daq = _d.daq_list[0]
                    _arr = _d.interp_counts[_daq][0]  # first scan region
                    _xpos = _d.xPos[0]
                    _x_range = float(_xpos.max() - _xpos.min()) if _xpos.size > 1 else 0.0
                    ThumbnailCache().put(
                        file_path,
                        _arr,
                        _d.scan_dict.get("scan_type", ""),
                        str(_d.start_time),
                        _x_range,
                    )
                except Exception as e:
                    diag.warning("could not cache the thumbnail: %s: %s", type(e).__name__, e)
                #end scan loop here

            # Only the cancel command clears self.scanning before this point.
            scan_status = "completed" if self.scanning else "cancelled"

        except Exception as e:
            diag.exception("scan failed: %s", scan.get("scan_type"))
            e.stxm_logged = True        # it goes on to end the scan's thread
            scan_status = "failed"
            scan_error = f"{type(e).__name__}: {e}"
            raise
        finally:
            # "started" here means something other than an Exception (e.g. SystemExit)
            # ended the scan.
            self.scan_outcome.finish(
                "failed" if scan_status == "started" else scan_status, scan_error)
            # Log scan end
            scan_duration = time.time() - scan_start_time
            # A scan that failed early has no file: the data object is still the previous
            # scan's, or missing if this was the first.
            data = getattr(self.dataHandler, 'data', None)
            file_path = None if data is previous_data else getattr(data, 'file_name', None)
            diag.info("scan %s after %.1f s: %s", scan_status, scan_duration,
                      file_path or "no file")

            self.operation_logger.log_scan_end(
                scan_id=scan_id,
                scan_type=scan.get("scan_type", "unknown"),
                parameters=scan_params,
                file_path=file_path,
                duration=scan_duration,
                status=scan_status,
                error_message=scan_error
            )

            #clean up and restart the monitor
            for daq in self.daq.keys():
                self.daq[daq].stop()
            self.scanQueue = None
            self.dataHandler.dataQueue = None
            self.startMonitor()
            self.scanning = False
            set_scan(None)

    def scan(self, scan):
        self.main_config["lastScan"][scan["scan_type"]] = deepcopy(scan)
        self.write_config()
        scan["nx_file_version"] = self.main_config["server"]["nx_file_version"]
        scan["source_type"] = self.main_config["source"]["type"]
        scan["source_name"] = self.main_config["source"]["name"]
        scan["source_probe"] = self.main_config["source"]["probe"]
        # trigger_mode is now a per-scan setting (scan.json), not a per-daq one.  Inject it
        # here so every scan path (GUI, scripter, agent) carries it on the scan dict.
        scan["trigger_mode"] = self.scanConfig.get(scan["scan_type"], {}).get("trigger_mode", "line")
        # daq_master selects the fly-scan pixel-clock direction (persistent instrument
        # config in scan.json, set once per rig): False (default) = stage emits the
        # clock, DAQ triggered "EXT" (e.g. MCL); True = DAQ masters the clock via its
        # gate output and drives the (slave) stage stream (e.g. SmarAct MCS2).
        scan["daq_master"] = self.scanConfig.get(scan["scan_type"], {}).get("daq_master", False)
        def run_scan():
            asyncio.run(self.scan_helper(scan))
        if not self.scanThread.is_alive():
            self.scan_outcome.begin(scan.get("scan_type"))
            # A daemon, or one that hangs would keep the server from exiting; shutdown()
            # gives it time to finish.
            self.scanThread = threading.Thread(target=run_scan, args=(), daemon=True)
            self.scanThread.start()

    def end_scan(self):
        if self.scanQueue is not None:
            self.scanQueue.put_nowait('end')
        self.scanning = False

    SCAN_END_S = 30.0               # how long shutdown() waits for a scan

    def shutdown(self):
        """The server is stopping: end the scan as the cancel command does, so that its file
        is complete, then stop the monitor and close the shutter.  Ctrl-C again while it
        waits for the scan makes it go on at once."""
        self.closing = True
        try:
            if self.scanThread.is_alive():
                diag.info("cancelling the scan; waiting up to %g s for it to end", self.SCAN_END_S)
                deadline = time.monotonic() + self.SCAN_END_S
                while self.scanThread.is_alive() and time.monotonic() < deadline:
                    # Again if it was taken by the monitor, for a scan that was just starting.
                    queue = self.scanQueue
                    if queue is not None and queue.empty():
                        queue.put_nowait('end')
                    self.scanning = False
                    self.scanThread.join(timeout=0.5)
                if self.scanThread.is_alive():
                    diag.warning("the scan did not end; its data file may be incomplete")
        except KeyboardInterrupt:
            diag.warning("not waiting for the scan any longer; its data file may be incomplete")
        finally:
            try:
                self.stopMonitor()
            except Exception as e:
                diag.error("stopping the monitor failed: %s: %s", type(e).__name__, e)
            finally:
                self.close_shutter()

    def close_shutter(self):
        for name, daq in self.daq.items():
            gate = getattr(daq, "gate", None)
            if not hasattr(gate, "close"):
                continue
            try:
                gate.close()
                diag.info("shutter closed (%s)", name)
            except Exception as e:
                diag.error("THE SHUTTER MAY BE OPEN: closing it failed (%s): %s: %s",
                           name, type(e).__name__, e)

    def config_daqs(self, dwell = 1, count = 1, samples = 1, trigger = 'EXT',daq_list = ['default']):
        for daq in daq_list:
            if isinstance(dwell, list):
                d = dwell
                s = samples
            else:
                d = dwell / self.daqConfig[daq].get("oversampling_factor",1)
                s = samples * self.daqConfig[daq].get("oversampling_factor",1)
            self.daq[daq].config(d, count = count, samples = s, trigger = trigger)

    async def read_daq(self, daq, dwell, shutter = True):
        try:
            self.daq["default"].start()
            self.daq["default"].config(dwell)
            self.daq["default"].autoGateOpen(shutter=0)
            data = await self.daq[daq].getPoint()
            self.daq["default"].autoGateClosed()
            self.daq["default"].stop()
        except Exception:
            data = None
            diag.exception("reading detector %s failed", daq)
        return data
    
    def move_to_focus(self):
        #move the SampleZ to A0
        self.moveMotor("SampleZ",pos = self.motors["Energy"]["motor"].config["A0"])
        self.motors["Energy"]["motor"].getZonePlateCalibration()
        #move the zone plate to the calibrated position
        self.moveMotor("ZonePlateZ",pos = self.motors["Energy"]["motor"].calibratedPosition)

    def _confirm_motor_positions(self):
        for motor in self.motors.keys():
            if self.motors[motor]["motor"].config.get("use_last_position", False):
                try:
                    print(f"[controller] Checking last position for {motor}...")
                    last_pos = self.getLastMotorPosition(motor)
                    if last_pos:
                        self.motors[motor]["motor"].setPosition(last_pos['actual_position'])
                        print(f"[controller] {motor}: {last_pos['actual_position']} at {last_pos['datetime']}")
                    else:
                        print(f"[controller] {motor}: No logged position found")
                except Exception:
                    diag.exception("restoring the last position of %s failed", motor)

    def getLastMotorPosition(self, motor_name):
        """
        Get the last logged position of a motor from the operation_logger.

        :param motor_name: Name of the motor
        :type motor_name: str
        :return: Dictionary containing the last position data, or None if not found
        :rtype: dict or None

        Returns a dictionary with keys:
        - 'timestamp': Unix timestamp of the position reading
        - 'datetime': ISO format datetime string
        - 'motor_name': Name of the motor
        - 'actual_position': The position value
        - 'motor_offset': Motor offset value (if available)
        - 'error_message': Error message if any
        """
        if not hasattr(self, 'operation_logger'):
            if self._logger:
                self._logger.log(f"Operation logger not available", level="warning")
            return None

        try:
            # Query the last position (limit=1)
            # Note: This creates a new database connection for the query,
            # which is safe even while the writer thread is running due to WAL mode
            results = self.operation_logger.query_motor_positions(
                motor_name=motor_name,
                limit=1
            )

            if results and len(results) > 0:
                return results[0]
            else:
                return None
        except Exception as e:
            if self._logger:
                self._logger.log(f"Error querying motor position for '{motor_name}': {e}", level="error")
            else:
                print(f"Error querying motor position for '{motor_name}': {e}")
            return None


    def cleanup(self):
        """
        Cleanup method for graceful shutdown.
        Stops operation logger and closes resources.
        Called automatically on program exit via atexit.
        """
        try:
            if hasattr(self, 'operation_logger'):
                self._log_motors = False
                self.operation_logger.stop()
                if self._logger:
                    self._logger.log("Operation logger stopped during cleanup", level="info")
        except Exception as e:
            if self._logger:
                self._logger.log(f"Error stopping operation logger: {e}", level="error")
            else:
                print(f"Error stopping operation logger: {e}")

        try:
            if hasattr(self, 'dataHandler'):
                self.dataHandler.cleanup()
        except Exception as e:
            if self._logger:
                self._logger.log(f"Error cleaning up dataHandler: {e}", level="error")
            else:
                print(f"Error cleaning up dataHandler: {e}")








