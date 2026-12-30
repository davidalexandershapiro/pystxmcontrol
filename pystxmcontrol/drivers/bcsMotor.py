from pystxmcontrol.controller.motor import motor, MotorError
import logging
import math
import time

log = logging.getLogger(__name__)

class bcsMotor(motor):
    def __init__(self, controller = None, config = None):
        self.controller = controller
        self.config = config
        self.axis = None
        self.position = 600.0
        self.offset = 0.
        self.units = 1.
        self.moving = False
        self.simulation = True
        self.config = {"minValue":-5000,"maxValue":5000,"offset":0,"units":1.,"timeout": 1.}

    def connect(self, axis = 'x'):
        self.axis = axis
        self.simulation = self.config.get("simulation", True)
        if not(self.simulation):
            self.lock = self.controller.lock
            ##The controller connects with controller.initialize()
            ##maybe put something to check connection???

    def checkLimits(self, pos):
        return self.config["minValue"] <= pos <= self.config["maxValue"]

    def getBCSCommandList(self):
        # BCS command delimiter is '\r\n', required to terminate a command
        message = 'listcommands' + '\r\n'
        self.controller.monitorSocket.sendall(message.encode())
        self.bcs_commands = self.controller.monitorSocket.recv(4096).decode().split('\r\n')
        retval=False
        if self.bcs_commands.__len__()>0:
            retval=True

        return retval

    def getBCSStatus(self):
        with self.lock:
            message = 'getmotorstat %s \r\n' %self.axis
            self.controller.monitorSocket.sendall(message.encode())
            msg = self.controller.monitorSocket.recv(4096).decode()
        return msg

    def moveTo(self, pos, timeout = None):
        if self.checkLimits(pos):
            if timeout is None:
                timeout = self.config.get("timeout",5)
            pos = (pos - self.config["offset"]) / self.config["units"]
            if (self.axis is not None) and not(self.simulation):
                with self.lock:
                    print(f"[bcsMotor] {self.axis} timeout = {timeout}")
                    t0 = time.time()
                    message = ('moveto %s %f\r\n') % (self.axis, pos)
                    self.moving = True
                    self.controller.controlSocket.sendall(message.encode())
                    ##need a loop here to check move status???
                    response = self.controller.controlSocket.recv(4096).decode()
                retval = False
                if response.strip() == 'OK!0':
                    retval = True
                    try:
                        self.position = self.getPos()
                    except MotorError as e:         # it is moving: wait for it all the same
                        log.warning("%s", e)
                else:
                    log.warning("%s: BCS did not accept the move to %s: %r", self.axis, pos, response)
                status = self.getBCSStatus()
                while status.split('.')[0] != "Move finished":
                    time.sleep(0.1)
                    status = self.getBCSStatus()
                    if (time.time()-t0) > timeout and status.split('.')[0] != "Move finished":
                        self.moving = False
                        log.warning("%s: move to %s not finished after %s s; going on without it "
                                    "(BCS says %r)", self.axis, pos, timeout, status)
                        return
                self.moving = False
                return retval
            elif self.simulation:
                self.position = pos
                self.moving = True
                time.sleep(1)
                self.moving = False
            else:
                return -1
        else:
            print("Software limits exceeded for axis %s. Requested position: %.2f" %(self.axis,pos))

    def _readNumber(self, sock, message):
        """Ask BCS for a number, which it answers as e.g. "12.5!0".

        Raises MotorError if the answer is not one, never a made-up value: 0 is a
        position a motor can be at.  A garbled answer is asked for once more."""
        for _ in range(2):
            with self.lock:
                sock.sendall(message.encode())
                response = sock.recv(4096)
            if not response:
                raise MotorError(f"BCS closed the connection while reading {self.axis}")
            response = response.decode(errors="replace").strip()
            try:
                value = float(response.replace('!0', ''))
            except ValueError:
                continue
            if math.isfinite(value):
                return value
        raise MotorError(f"could not read {self.axis}: BCS answered {response!r}")

    def getPos(self):

        if (self.axis is not None) and not(self.simulation):
            iPos = self._readNumber(self.controller.monitorSocket, 'getpos %s\r\n' % self.axis)
            iPos = iPos * self.config["units"] + self.config["offset"]
            return iPos
        elif self.simulation:
            return self.position
        else:
            return -1

    def getVar(self, varType):
        if (self.axis is not None) and not(self.simulation):
            if varType == "Double":
                message = ('getdoublevar %s\r\n') % (self.axis)
            elif varType == "Int":
                message = ('getintvar %s\r\n') % (self.axis)
            return self._readNumber(self.controller.controlSocket, message)
        elif self.simulation:
            return self.position
        else:
            return -1

    def setVar(self, value, varType):
        print("Setting variable %s to value: %.2f" %(self.axis,value))
        if (self.axis is not None) and not(self.simulation):
            with self.lock:
                if varType == "Double":
                    message = ('SetDoubleVar(%s,%f)\r\n') % (self.axis, value)
                elif varType == "Int":
                    message = ('SetIntVar(%s,%f)\r\n') % (self.axis, value)
                self.controller.controlSocket.sendall(message.encode())
                ##need a loop here to check move status???
                response = self.controller.controlSocket.recv(4096).decode()
            retval = False
            if response.strip() == 'OK!0':
                retval = True
                try:
                    self.position = self.getVar(varType)
                except MotorError as e:             # it was set: only the check failed
                    log.warning("%s", e)
            else:
                log.warning("%s: BCS did not accept the value %s: %r", self.axis, value, response)
            return retval
        elif self.simulation:
            self.position = value
        else:
            return -1

    def getStatus(self, **kwargs):
        return self.moving

    def moveBy(self, step, **kwargs):
        pass

    def stop(self):
        return
