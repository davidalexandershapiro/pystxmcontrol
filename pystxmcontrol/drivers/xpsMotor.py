from pystxmcontrol.controller.motor import motor, SoftwareLimitError
import time

class xpsMotor(motor):
    def __init__(self, controller = None, config = None):
        self.controller = controller
        self.simulation = False
        self.config = config
        self.axis = None
        self.position = 500.
        self.moving = False
        self.config = {"units":1, "offset":0, "minValue":-40,"maxValue":40}
        self._controller_position = 0. #used for simulation mode
        self._stop_requested = False
        self._last_approach = None  # direction of the last motion, for backlash

    def getStatus(self, **kwargs):
        return self.moving

    def checkLimits(self, pos):
        if self.config["minValue"] <= pos <= self.config["maxValue"]:
            return True
        self.moving = False
        # NaN/inf fails both comparisons above and neither branch below, so
        # default the reported limit first to avoid an UnboundLocalError that
        # would mask the real out-of-range (or invalid) position.
        limit_type = "upper"
        limit = self.config["maxValue"]
        if pos < self.config["minValue"]:
            limit_type = "lower"
            limit = self.config["minValue"]
        raise SoftwareLimitError(self.axis, pos, limit, limit_type=limit_type)

    def getAxisParams(self):
        dummy,self.velocity, self.acceleration, self.minimumJerkTime, self.maximumJerkTime = \
            self.controller.getParameters(self.controller.controlSocket, self.axis)

    def setAxisParams(self, velocity):
        if not self.simulation:
            self.controller.setParameters(self.controller.controlSocket, self.axis, velocity * 1000, \
                                        self.acceleration, self.minimumJerkTime, self.maximumJerkTime)

    def moveBy(self, step):
        pos = self.getPos()
        if self.checkLimits(pos + step):
            self._stop_requested = False
            if not(self.simulation):
                self.err, retStr = self.controller.moveBy(self.controller.controlSocket, self.axis,
                                                          step / self.config["units"])
                self.recordApproach(pos, pos + step, ok=(self.err == 0))
            else:
                self.position = self.position + step
                self.recordApproach(pos, pos + step)
        else:
            print("Software limits exceeded for axis %s. Requested position: %.2f" %(self.axis,pos))

    def moveTo(self, pos):
        #print("Moving XPS motor to: %.2f" %pos, flush=True)
        if self.checkLimits(pos):
            self._stop_requested = False
            start = self.getPos()
            overshoot = self.backlashOvershoot(start, pos)
            if overshoot is not None:
                if not self._moveToOnce(overshoot, start) or self._stop_requested:
                    return
                start = overshoot
            self._moveToOnce(pos, start)

    def _moveToOnce(self, pos, start):
        """
        Move straight from start to pos (user units), with no backlash correction,
        and remember the direction of the motion.

        Returns:
            bool: True if the move completed without error
        """
        ok = True
        if not(self.simulation):
            counts = (pos - self.config["offset"]) / self.config["units"]
            self.moving = True
            self.err, retStr = self.controller.moveTo(self.controller.controlSocket, self.axis, counts,
                                                      timeout=self.config.get("timeout",1))
            self.moving = False
            ok = self.err == 0
        else:
            self.controller.moving = True
            self._controller_position = (pos - self.config["offset"]) / self.config["units"]
            self.position = self.getPos()
            self.controller.moving = False
        self.recordApproach(start, pos, ok=ok)
        return ok

    def getPos(self):
        if not(self.simulation):
            self.err,self.position = self.controller.getPosition(self.controller.monitorSocket, self.group)
            self.position = self.position * self.config["units"] + self.config["offset"]
            return self.position
        else:
            return self._controller_position * self.config["units"] + self.config["offset"]
            
    def stop(self):
        # Keep a backlash-corrected moveTo from starting its final leg, and
        # forget the last direction so the next moveTo overshoots.
        self._stop_requested = True
        self._last_approach = None
        self.err, self.returnedStr = self.controller.abortMove(self.controller.monitorSocket, self.group)
        return

    def connect(self, axis = None):
        self.axis = axis
        self.group = self.axis.split('.')[0]
        self.simulation = self.config.get("simulation", True)
        self._last_approach = None
        if not(self.simulation):
            self.position = self.getPos()
            self.getAxisParams()

