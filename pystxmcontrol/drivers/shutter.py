# -*- coding: utf-8 -*-
from pystxmcontrol.controller.gate import gate
import serial
import time

class shutter(gate):
    """The gate Arduino: opens the shutter and triggers the CCD.

    ``address`` is normally a serial device.  A ``tcp://host:port`` address sends the
    same status strings over a ZMQ PUSH socket instead, to a software camera such as
    cosmic_spark's ``cosmic-spark-camera-sim``.  That socket is used even when the
    owning DAQ runs in simulation, since its purpose is to drive a simulated detector.
    """

    def __init__(self, address):
        self._port = address
        self.status = False
        self.mode = "auto"
        self.dwell1 = 0
        self.dwell2 = 0
        self.shutterMASK = 1
        self.softGATE = 0
        self._sock = None

    def connect(self, simulation = False):
        self.simulation = simulation
        if str(self._port).startswith("tcp://"):
            import zmq
            self._sock = zmq.Context.instance().socket(zmq.PUSH)
            # Only queue to a connected camera: with none listening, a trigger is
            # reported as lost now rather than delivered late when one appears.
            self._sock.setsockopt(zmq.IMMEDIATE, 1)
            self._sock.setsockopt(zmq.LINGER, 0)
            self._sock.connect(self._port)
            print("Gate triggers go to software camera at %s" % self._port)
        elif not(self.simulation):
            self.ser = serial.Serial(self._port, 115200)
            time.sleep(0.1)
            print(self.ser.readline().decode())

    def _send(self, statusStr):
        import zmq
        try:
            self._sock.send_string(statusStr, zmq.NOBLOCK)
        except zmq.Again:
            if statusStr.endswith(',1'):  # a trigger, not just a dwell update
                print("Gate trigger not sent: no software camera listening at %s" % self._port)

    def setStatus(self,softGATE = None, shutterMASK = None):
        if softGATE == None:
            softGATE = str(self.softGATE)
        else:
            softGATE = str(softGATE)
        if self.mode == "auto":
            if shutterMASK == None:
                shutterMASK = '0'
            else:
                shutterMASK = str(shutterMASK)
        elif self.mode == "close":
            shutterMASK = '0'
        elif self.mode == "open":
            shutterMASK = '1'
            #softGATE = '1'
        if self.dwell1 < 1:
            dwell1Str = '000'
        elif self.dwell1 < 10:
            dwell1Str = '00'+str(self.dwell1)
        elif self.dwell1 < 100:
            dwell1Str = '0'+str(self.dwell1)
        elif self.dwell1 < 1000:
            dwell1Str = str(self.dwell1)
        else:
            dwell1Str = '999'
        if self.dwell2 < 1:
            dwell2Str = '000'
        elif self.dwell2 < 10:
            dwell2Str = '00'+str(self.dwell2)
        elif self.dwell2 < 100:
            dwell2Str = '0'+str(self.dwell2)
        elif self.dwell2 < 1000:
            dwell2Str = str(self.dwell2)
        else:
            dwell2Str = '999'
        statusStr = dwell1Str + ',' + dwell2Str + ',' + shutterMASK + ',' + softGATE
        if self._sock is not None:
            self._send(statusStr)
        elif not(self.simulation):
            self.ser.write(statusStr.encode())


    def close(self):
        """Close the shutter for good, also when it was set to stay open: the server is
        stopping, and the Arduino keeps doing what it was last told."""
        # It takes a command only when exactly one is waiting, and none during an exposure,
        # so this one must not catch up with the one before.
        time.sleep(0.05 + min(self.dwell1 + self.dwell2, 2000) / 1000.)
        self.mode = "close"
        self.dwell1 = self.dwell2 = 0
        self.setStatus(softGATE = 0)
        if self._sock is None and not self.simulation:
            self.ser.flush()                # or it could be lost when the server exits
        time.sleep(0.05)

    def getStatus(self):
        if not(self.simulation):
            return True #self.ser.readline().decode()
        else:
            return self.status
    #
    # def setDwell(self, dwell):
    #     if not(self.simulation):
    #         self.ser.write(str(dwell).encode())
