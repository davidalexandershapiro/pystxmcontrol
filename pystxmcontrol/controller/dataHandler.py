from pystxmcontrol.utils.writeNX import stxm
from pystxmcontrol.utils.test_sample import test_sample
from pystxmcontrol.utils import tomo_sample
from pystxmcontrol.controller.zmq_publisher import ZMQPublisher
from concurrent.futures import ThreadPoolExecutor, as_completed
import time, os, datetime, threading
import numpy as np
import scipy
import asyncio
from copy import deepcopy
import json, h5py

class dataHandler:

    def _ensure_queues(self):
        """Ensure queues exist in the current event loop"""
        if self.dataQueue is None:
            self.dataQueue = asyncio.Queue()
        if self.scanQueue is None:
            self.scanQueue = self.controller._ensure_scan_queue()
        return self.dataQueue, self.scanQueue

    def __init__(self, controller, lock = None, logger = None):
        self.controller = controller
        self.daq = self.controller.daq
        self.dataQueue = None ##will be created lazily
        self.scanQueue = None  # Will reference controller's queue when needed
        self.main_config = self.controller.main_config
        self.lineScanModes = ["rasterLine", "continuousLine","continuousSpiral"]
        self.currentScanID = None
        self.monitorDaq = True
        self.pause = False
        self._framenum = 0
        self._pending_points = []     # frames held by getPoint(defer=True) awaiting commit
        self.frames_lost = False      # set when a scan ends early due to repeated dropped CCD frames
        self.kept_point_indices = []  # exposure point indices actually recorded (drops removed)
        self._logger = logger
        self._lock = lock

        # Initialize ZMQ publisher (replaces direct socket management)
        self.zmq_publisher = ZMQPublisher(
            config=self.main_config["server"],
            daq_dict=self.controller.daq,
            logger=logger
        )

        # Configure CCD if present
        if "CCD" in self.controller.daq.keys():
            self.controller.daq["CCD"].config([10, 0], 0)

    def getScanName(self, dir = None, prefix = None, ptychography = False):
        """
        Just looks in the current days directory and finds the latest file
        number.  Returns today's directory and the next scan name.
        """
        baseDir = dir
        filePrefix = prefix
        now = datetime.datetime.now()
        yr = str(now.year)
        mo = str(now.month)

        if len(mo) == 1: mo = '0' + mo
        dy = str(now.day)
        if len(dy) == 1: dy = '0' + dy
        dayStr = yr[-2:] + mo + dy
        if not os.path.exists(os.path.join(baseDir, yr)):
            os.mkdir(os.path.join(baseDir, yr))
        if not os.path.exists(os.path.join(baseDir, yr, mo)):
            os.mkdir(os.path.join(baseDir, yr, mo))
        if not os.path.exists(os.path.join(baseDir, yr, mo, dayStr)):
            os.mkdir(os.path.join(baseDir, yr, mo, dayStr))
        scanDir = os.path.join(baseDir, yr, mo, dayStr)
        scanList = np.sort([x for x in os.listdir(scanDir) if '.stxm' in x])
        scanNumList = np.sort([int(os.path.splitext(x)[0].split('_')[1].split(dayStr)[1]) for x in scanList if 'ccdframes' not in x])

        if len(scanList) == 0:
            fileName = filePrefix + "_" + dayStr + "000.stxm"
        else:
            #lastScan = int(scanList[-1].split(filePrefix + '_')[1][6:9])
            #lastScan = int(os.path.splitext(scanList[-1])[0].split(filePrefix + "_")[1].split(dayStr)[1].split("_")[0])
            lastScan = scanNumList[-1]
            if (lastScan + 1) < 10:
                nextScan = "00" + str(lastScan + 1)
            elif (lastScan + 1) < 100:
                nextScan = "0" + str(lastScan + 1)
            else:
                nextScan = str(lastScan + 1)
            fileName = filePrefix + "_" + dayStr + nextScan + '.stxm'
        self.ptychoDir = os.path.join(scanDir,fileName.split('.')[0])
        self.currentScanID = os.path.join(scanDir, fileName)
        return self.currentScanID

    def fill2d(self,im):

        sigma = 5
        newim = np.copy(im)
        fim = scipy.signal.medfilt2d(im)  # default kernel size is 3.

        peakIndices = np.where(np.logical_and(im == 0,fim !=0))
        newim[peakIndices] = fim[peakIndices]
                   
        return(newim)


    def interpolate_points(self, scanInfo, daq):

        #For linear trajectories we only interpolate one line at a time and pass that to the STXM file and GUI
        #positions and data are measured along a well defined time coordinate since each point is sampled with the same dwell time.
        #users have requested a specific pixel size and dwell time.  If we sample the data at a fixed pixel size, the central pixels
        #will have the correct dwell time (where there is constant velocity) but the edge pixels will have non-constant dwell (where 
        #there is acceleration).
        #For spiral trajectories we interpolate the entire image area at once.

        #It will take a while to figure out the interpolation of the XRF spectra so the easiest thing to do here is run the interpolation
        #on the default DAQ is usual and also just the sum of the XRF spectra, so we at least get some image from the data
        #The full spectra will still be saved in the file under nx.counts["XRF"]

        if scanInfo["rawData"][daq]["meta"]["type"] == "point":
            raw_data = scanInfo["rawData"][daq]["data"]
        elif scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            raw_data = scanInfo["rawData"][daq]["data"].sum(0)

        try:
            if scanInfo["coarse_only"]:
                return raw_data
        except:
            pass

        if not scanInfo["rawData"][daq]["interpolate"]:
            return raw_data

        if scanInfo["mode"] == "continuousLine":
            xReq = scanInfo["xVal"]
            yReq = scanInfo["yVal"]
            xstart = xReq[0]
            xstop = xReq[-1]
            ystart = yReq[0]
            ystop = yReq[-1]
            #direction here is a unit vector in the direction of the scan.
            direction = np.array([xstop-xstart,ystop-ystart])
            direction = direction/np.linalg.norm(direction)
            #We need to convert the requested and measured positions to distances along this direction.

            distReq = np.array([(xReq[i]-xstart)*direction[0]+(yReq[i]-ystart)*direction[1] for i in range(len(xReq))])
            #TODO: FIX THIS
            xMeas = scanInfo["line_positions"][0]
            yMeas = scanInfo["line_positions"][1]
            
            distMeas = np.array([(xMeas[i]-xstart)*direction[0]+(yMeas[i]-ystart)*direction[1] for i in range(len(xMeas))])

            #This doesn't assume even spacing of positions which is probably overkill.
            #Generate bins for np.histogram function.
            distBins = (distReq[1:]+distReq[:-1])/2
            distBins = np.append(distBins,2*distReq[-1]-distBins[-1])
            distBins = np.insert(distBins,0,2*distReq[0]-distBins[0])
            
            try:
                cutoff = np.where(distMeas>distBins[-1])[0][0]
            except:
                cutoff = np.where(distMeas == max(distMeas))[0][0]
                
            
            distMeas = distMeas[:cutoff]
            
            data = raw_data[:cutoff]
            
            if len(data)>len(distMeas):
                data = data[:len(distMeas)]
                
            elif len(distMeas)>len(data):
                distMeas = distMeas[:len(data)]
            

            #nEvents is just the number of times we had an x value in each of the bins. May be useful to track.
            nEvents,edges = np.histogram(distMeas,bins = distBins)
            #This is the total counts in each bin.
            binCounts,edges = np.histogram(distMeas,bins = distBins, weights = data)
            #Final counts are the counts per bin divided by the events.
            #The oversampling factor is put in here so that the count rate is independent of the oversampling factor.
            #For zero events in a bin, we replace the inf values with zero (and ignore error messages).
            with np.errstate(divide='ignore',invalid='ignore'):
                counts = binCounts/nEvents*scanInfo["oversampling_factor"]
            counts[np.isinf(counts)] = 0
            counts[np.isnan(counts)] = 0
            
            #Interpolate if the pixel is zero. This is most common for very small pixel sizes.
            for i in range(len(counts)):
                if counts[i] == 0:
                    if i != 0 and i != len(counts)-1:
                        if counts[i+1] != 0 and counts[i-1] != 0:
                            counts[i] = (counts[i+1]+counts[i-1])/2
                    elif i == 0:
                        if counts[1] != 0:
                            counts[0] = counts[1]
                    else:
                        if counts[-2] != 0:
                            counts[-1] = counts[-2]

        elif scanInfo["mode"] == "continuousSpiral":
            #Could do a similar method as above where we sample the spiral on an xy grid. This would use np.2dhistogram instead.
            #This would only work if there is at least 1 point per pixel.


            #First the requested x and y values
            xReq = scanInfo['xVal']
            yReq = scanInfo['yVal']
            
            #We will also need the bin edges. We assume here an evenly spaced grid so if that changes, we need to update this.
            dx = (xReq[-1]-xReq[0])/(len(xReq)-1)
            dy = (yReq[-1]-yReq[0])/(len(yReq)-1)
            
            xBins = np.append(xReq-dx/2,xReq[-1]+dx/2)
            yBins = np.append(yReq-dy/2,yReq[-1]+dy/2)
            
            region = int(scanInfo['scanRegion'].split('Region')[-1])-1
            
            #Next, the measured x and y values. Only take the ones which have been measured so far.
            mi = scanInfo['position_index']#*scanInfo['line_positions'][0].size
            xMeasOld = self.data.xMeasured[region][scanInfo['energyIndex'],:mi]
            yMeasOld = self.data.yMeasured[region][scanInfo['energyIndex'],:mi]
            
            xMeas = np.append(xMeasOld,scanInfo['line_positions'][0])
            yMeas = np.append(yMeasOld,scanInfo['line_positions'][1])

            
            
            #Also, the raw data.
            di = (scanInfo['trajnum'])*raw_data.size
            dataOld = self.data.counts["default"][region][scanInfo['energyIndex'],:di]
            data = np.append(dataOld,raw_data)
            
            #Determine the actual motor dwell and daq dwell. Determined by testing.
            motDwellOffset = 0.0 #ms
            if scanInfo['multiTrigger']:
                #Shouldn't need this if we are triggering off the motor position.
                DAQDwellOffset = 0.0 #ms
            else:
                DAQDwellOffset = 0.002275 #ms
            DAQdelay = 0.
            Motdelay = 0.
            actMotDwell = scanInfo['motorDwell']+motDwellOffset
            actDAQDwell = scanInfo['DAQDwell']+DAQDwellOffset
            
            
            if scanInfo['multiTrigger']:
                xytraj = np.arange(len(scanInfo['line_positions'][0]))*actMotDwell+Motdelay
                DAQsamples = int(len(data)/len(xMeas))
                DAQtraj = np.array([np.arange(DAQsamples)*actDAQDwell+val+actDAQDwell*0.5 for val in xytraj]).flatten() 
            else:
                #Find the times that each point was collected. Could need some work maybe.
                xytraj = np.arange(len(scanInfo['line_positions'][0]))*actMotDwell+Motdelay
                DAQtraj = np.arange(len(raw_data))*actDAQDwell+DAQdelay
            
            endpoint = max(xytraj[-1],DAQtraj[-1])
            xy_tVals = np.array([xytraj+endpoint*i for i in range(scanInfo['trajnum']+1)]).flatten()
            DAQ_tVals = np.array([DAQtraj+endpoint*i for i in range(scanInfo['trajnum']+1)]).flatten()
            
            #xy_tVals = np.arange(len(xMeas))*scanInfo['motorDwell']
            #DAQ_tVals = np.arange(len(data))*scanInfo['DAQDwell']
            
            xInterp = np.interp(DAQ_tVals, xy_tVals, xMeas)
            yInterp = np.interp(DAQ_tVals, xy_tVals, yMeas)
            nEvents, ybins, xbins = np.histogram2d(yInterp, xInterp, bins = [yBins,xBins])
            binCounts, ybins, xbins = np.histogram2d(yInterp, xInterp, bins = [yBins,xBins], weights = data)
            
            with np.errstate(divide = 'ignore', invalid = 'ignore'):
                avCounts = binCounts/nEvents*scanInfo['DAQOversample']
            avCounts[np.isinf(avCounts)] = 0
            avCounts[np.isnan(avCounts)] = 0
            
            counts = avCounts
            
            #fill in empty pixels
            counts = self.fill2d(counts)

        return counts

    # --- Stack writer methods ---
    # Each writer handles the interp_counts indexing for one storage pattern and
    # returns the image slice that goes to the GUI.  The raw-data store (counts)
    # is handled once in addDataToStack after the writer returns.

    def _write_2d_line(self, scanInfo, daq):
        """Continuous line image (LinearImageScan): one y-row per call."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        y = scanInfo["lineIndex"]
        mi = scanInfo["index"]
        mj = mi + scanInfo["line_positions"][0].size
        self.data.interp_counts[daq][k][m, y, :] = scanInfo["data"][daq]
        self.data.xMeasured[k][m, mi:mj] = scanInfo["line_positions"][0]
        self.data.yMeasured[k][m, mi:mj] = scanInfo["line_positions"][1]
        return self.data.interp_counts[daq][k][m, :, :]

    def _write_focus_line(self, scanInfo, daq):
        """Continuous line focus (LinearFocusScan): always uses default daq, energy index 0."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        y = scanInfo["lineIndex"]
        i = scanInfo["index"]
        j = i + scanInfo["rawData"][daq]["data"].shape[-1]
        self.data.interp_counts["default"][k][0, y, :] = scanInfo["data"]["default"]
        self.data.xMeasured[k][0, i:j] = scanInfo["line_positions"][0]
        self.data.yMeasured[k][0, i:j] = scanInfo["line_positions"][1]
        return self.data.interp_counts[daq][k][m, :, :]

    def _write_line_spectrum(self, scanInfo, daq):
        """Continuous line spectrum (LinearSpectrumScan): data stored in row 0, image is energy stack."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        i = scanInfo["index"]
        j = i + scanInfo["rawData"][daq]["data"].shape[-1]
        if scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            self.data.interp_counts[daq][k][m, 0, :] = scanInfo["data"][daq].sum(0)
        else:
            self.data.interp_counts[daq][k][m, 0, :] = scanInfo["data"][daq]
        self.data.xMeasured[k][m, i:j] = scanInfo["line_positions"][0]
        self.data.yMeasured[k][m, i:j] = scanInfo["line_positions"][1]
        return self.data.interp_counts[daq][k][:, 0, :]

    def _write_spiral(self, scanInfo, daq):
        """Continuous spiral image (derived_spiral_image): full 2D image written each trajectory."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        mi = scanInfo["position_index"]
        mj = mi + scanInfo["line_positions"][0].size
        self.data.xMeasured[k][m, mi:mj] = scanInfo["line_positions"][0]
        self.data.yMeasured[k][m, mi:mj] = scanInfo["line_positions"][1]
        self.data.interp_counts[daq][k][m, :, :] = scanInfo["data"][daq]
        return self.data.interp_counts[daq][k][m, :, :]

    def _write_ptychography(self, scanInfo, daq):
        """Ptychography grid (derived_ptychography_image): one point per call."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        y = scanInfo["lineIndex"]
        c = scanInfo["columnIndex"]
        if scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            self.data.interp_counts[daq][k][m, y, c] = scanInfo["rawData"][daq]["data"].sum(0)
        else:
            self.data.interp_counts[daq][k][m, y, c] = scanInfo["rawData"][daq]["data"][0]
        return self.data.interp_counts[daq][k][m, :, :]

    def _write_single_motor(self, scanInfo, daq):
        """Single motor scan: one point per call stored in row 0 at the current x index."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        i = scanInfo["index"]
        if scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            self.data.interp_counts[daq][k][m, 0, i] = scanInfo["rawData"][daq]["data"].sum(0)
        else:
            self.data.interp_counts[daq][k][m, 0, i] = scanInfo["rawData"][daq]["data"][0]
        return self.data.interp_counts[daq][k][m, :, :]

    def _write_double_motor_point(self, scanInfo, daq):
        """Double motor point scan: one point per call stored at (row, col). Energy index fixed at 0."""
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        y = scanInfo["lineIndex"]
        c = scanInfo["columnIndex"]
        if scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            self.data.interp_counts[daq][k][0, y, c] = scanInfo["rawData"][daq]["data"].sum(0)
        else:
            self.data.interp_counts[daq][k][0, y, c] = scanInfo["rawData"][daq]["data"][0]
        m = scanInfo["energyIndex"]
        return self.data.interp_counts[daq][k][m, :, :]

    _STACK_WRITERS = {
        "2d_line":            "_write_2d_line",
        "focus_line":         "_write_focus_line",
        "line_spectrum":      "_write_line_spectrum",
        "spiral":             "_write_spiral",
        "ptychography":       "_write_ptychography",
        "single_motor":       "_write_single_motor",
        "double_motor_point": "_write_double_motor_point",
    }

    def addDataToStack(self, scanInfo, daq):
        """Route scanInfo to the correct writer via storage_pattern, then store raw counts."""
        writer = getattr(self, self._STACK_WRITERS[scanInfo["storage_pattern"]])
        image = writer(scanInfo, daq)

        # Store raw (uninterpolated) data — common to all patterns
        k = int(scanInfo["scanRegion"].split("Region")[-1]) - 1
        m = scanInfo["energyIndex"]
        i = scanInfo["index"]
        j = i + scanInfo["rawData"][daq]["data"].shape[-1]
        if scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            self.data.counts[daq][k][m, :, i:j] = scanInfo["rawData"][daq]["data"]
        else:
            self.data.counts[daq][k][m, i:j] = scanInfo["rawData"][daq]["data"]

        return image

    def tiled_scan(self, scan):
        xStart = scan["scan_regions"]["Region1"]["xStart"]
        xStop = scan["scan_regions"]["Region1"]["xStop"]
        yStart = scan["scan_regions"]["Region1"]["yStart"]
        yStop = scan["scan_regions"]["Region1"]["yStop"]
        xStep = scan["scan_regions"]["Region1"]["xStep"]
        yStep = scan["scan_regions"]["Region1"]["yStep"]
        nxblocks, xcoarse, x_fine_start, x_fine_stop = \
            self.controller.motors[scan["x_motor"]]["motor"].decompose_range(xStart,xStop)
        nyblocks, ycoarse, y_fine_start, y_fine_stop = \
            self.controller.motors[scan["y_motor"]]["motor"].decompose_range(yStart,yStop)
        nblocks = nxblocks * nyblocks

        xcoarse, ycoarse = np.meshgrid(xcoarse, ycoarse)
        x_fine_start, y_fine_start = np.meshgrid(x_fine_start, y_fine_start)
        x_fine_stop, y_fine_stop = np.meshgrid(x_fine_stop, y_fine_stop)
        for i in range(ycoarse.shape[0]):
            if i % 2 != 0:
                xcoarse[i] = xcoarse[i, ::-1]
                x_fine_start[i] = x_fine_start[i, ::-1]
                x_fine_stop[i] = x_fine_stop[i, ::-1]
        xcoarse = xcoarse.flatten()
        ycoarse = ycoarse.flatten()
        x_fine_start = x_fine_start.flatten()
        x_fine_stop = x_fine_stop.flatten()
        y_fine_start = y_fine_start.flatten()
        y_fine_stop = y_fine_stop.flatten()

        #convert from one large scan region to several small scan regions
        #extract some data (like step size) from existing scan region before overwriting
        xstep = scan["scan_regions"]["Region1"]["xStep"]
        ystep = scan["scan_regions"]["Region1"]["yStep"]
        scan["scan_regions"] = {}
        for i in range(nblocks):
            xstart = xcoarse[i] + x_fine_start[i] ##fine_start is always negative because the fine range is centered on 0
            xstop = xcoarse[i] + x_fine_stop[i]  ##fine_stop is always positive for the same reason
            ystart = ycoarse[i] + y_fine_start[i]
            ystop = ycoarse[i] + y_fine_stop[i]
            xrange = xstop - xstart
            xcenter = xstart + xrange / 2.
            xpoints = int(xrange / xstep)
            yrange = ystop - ystart
            ycenter = ystart + yrange / 2.
            ypoints = int(yrange / ystep)
            scan["scan_regions"]["Region" + str(i+1)] = {"xStart": xstart,
                                                      "xStop": xstop,
                                                      "xPoints": xpoints,
                                                      "xStep": xstep,
                                                      "xRange": xrange,
                                                      "xCenter": xcenter,
                                                      "yStart": ystart,
                                                      "yStop": ystop,
                                                      "yPoints": ypoints,
                                                      "yStep": ystep,
                                                      "yRange": yrange,
                                                      "yCenter": ycenter,
                                                      "zStart": 0,
                                                      "zStop": 0,
                                                      "zPoints": 1}
        return scan

    async def startScanProcess(self, scan):
        #allocate memory for data to be saved
        self._ensure_queues()
        if scan["tiled"]:
            scan = self.tiled_scan(scan)
        scan["file_name"] = self.currentScanID
        scan["start_time"] = datetime.datetime.now().isoformat()
        # No client puts A0 in the scan it submits, so stamp the live zone-plate
        # calibration here (changeMotorConfig keeps it current) for writeNX to record.
        energy = self.controller.motors.get("Energy")
        if energy is not None and "A0" in energy["motor"].config:
            scan["A0"] = float(energy["motor"].config["A0"])
        self._current_scan_type = scan.get("scan_type", "")
        # Push the just-submitted scan parameters so every subscribed client refreshes
        # its cached main_config["lastScan"] at scan START (not only at scan end, see
        # sendScanData).  This lets an externally launched scan (task agent / remote
        # script) reflect its real spatial + energy regions in an attached GUI while it
        # runs.  controller.scan() already deep-copied the submitted scan into the shared
        # main_config keyed by scan_type; that copy carries no un-serializable handles
        # (e.g. synch_event is added only afterwards), so it is safe to publish.
        last = (self.main_config.get("lastScan", {}) or {}).get(self._current_scan_type)
        if last is not None:
            # The record clients read back is the deepcopy controller.scan() made before
            # the file existed, so the path this scan is being saved to is written onto it
            # here.  Without it an agent that just ran a scan has no way to name the file
            # for get_scan_data, and would have to ask the operator where the data landed.
            last["file_name"] = self.currentScanID
            self.controller.write_config()
            self.zmq_publisher.publish_stxm_data({
                "type": "scan_config_update",
                "scan_type": self._current_scan_type,
                "scan": last,
            })
        intel = getattr(self, 'intelligence', None)
        if intel and intel.enabled:
            intel.on_scan_start(scan)
        self.data = stxm(scan)
        #for DAQs that define the energy range, like energy dispersives, get their energy list
        #into the data structure
        #Also ready this detector and set the filename for data.
        for daq in self.controller.daq.keys():
            if self.controller.daq[daq].meta["type"] == "spectrum":
                self.data.energies[daq] = self.controller.daq[daq].energies
                #These are currently specific to the xrf detector and will need to be implemented
                #in other daqs of this type. Probably a better way to do this.
                # self.controller.daq[daq].set_filename(self.currentScanID)
                # self.controller.daq[daq].ready()
        await self.sendScanData(scan["synch_event"])

    async def monitor(self, scanQueue):
        #the daqs are configured for the monitor by the monitorStart/Stop methods in the controller
        self._ensure_queues()
        scanInfo = {"type": "monitor"}
        scanInfo["mode"] = "monitor"
        scanInfo["energy"] = 500
        scanInfo['index'] = 0
        scanInfo["energyRegion"] = "EnergyRegion1"
        scanInfo["scanRegion"] = "Region1"
        scanInfo["scan_type"] = None
        scanInfo["dwell"] = self.controller.main_config["monitor"]["dwell"]
        scanInfo["daq_list"] = list(self.daq.keys())
        scanInfo["rawData"] = {}
        scanInfo["data"] = {}
        for daq in scanInfo["daq_list"]:
            scanInfo["rawData"][daq]={"meta":self.daq[daq].meta,"data": None}

        while True:
            scanInfo["elapsedTime"] = time.time()
            self.daq["default"].autoGateOpen(shutter=0)
            t0 = time.time()
            # require_data=False: keep the live monitor publishing even when the CCD
            # frame server stalls (a dropped CCD frame must not freeze the display).
            await self.getPoint(scanInfo, require_data=False)
            self.daq["default"].autoGateClosed()

            #self.controller.getMotorPositions(log = False) #this happens too frequently for logging
            self.controller.getMotorPositions(log=False, monitor_only=True)  # too frequent to log; respects "monitor" flag in motorConfig
            scanInfo = await self.dataQueue.get()
            scanInfo['motorPositions'] = self.controller.allMotorPositions
            scanInfo['gate_mode'] = self.controller.daq["default"].gate.mode
            scanInfo['zonePlateCalibration'] = self.controller.motors["Energy"]["motor"].getZonePlateCalibration()
            #this must be gotten from the current motor config so updates are applied
            scanInfo['zonePlateOffset'] = self.controller.motors["ZonePlateZ"]["motor"].config.get("offset")
            if "CCD" in scanInfo["daq_list"]:
                #just subtract background from the monitor data which goes to the GUI
                scanInfo["data"]["CCD"] = self.daq["CCD"].display_data
            if scanQueue.empty():
                await self.sendDataToSock(scanInfo)
            else:
                await scanQueue.get()
                return

    def processFrame(self, frame,threshold=1):
        #point = ((frame>threshold) * np.exp(frame)).sum()
        #return point
        return ((frame > threshold) * frame).sum()

    async def zmq_start_event(self, scan, metadata=None):
        """Send scan start event via ZMQ publisher, then wait for the CCD
        processor to arm. Must be awaited."""
        #load the ACME config
        # config_file = '/global/software/ptycholive/ACME_Data_Cleaning_And_Assembly/src/acme_data_cleaning/config.json'
        # acme_config = json.loads(open(config_file).read())
        # metadata['preprocessor_config'] = acme_config
        # Restart the CCD stream watchdog's grace period: the frame source
        # (cosmic_spark) is being armed now, so the stall clock starts here.
        ccd = self.daq.get("CCD") if isinstance(self.daq, dict) else None
        if ccd is not None and hasattr(ccd, "reset_watchdog"):
            ccd.reset_watchdog()
        self.zmq_publisher.send_scan_start_event(scan, metadata)
        # cosmic-spark discards anything that arrives while it arms, which
        # takes up to ~250 ms (its 50 ms worker poll + 200 ms recv_timeout_ms);
        # the first dark frame must not be triggered before then. Awaited, not
        # time.sleep, so the event loop (data handler, aborts) keeps running.
        await asyncio.sleep(1)

    def zmq_stop_event(self):
        """Send scan stop event via ZMQ publisher"""
        self.zmq_publisher.send_scan_stop_event()

    def zmq_send(self, info):
        """Send CCD frame data via ZMQ publisher"""
        self.zmq_publisher.publish_ccd_frame(info)

    # --- Data processors for sendScanData ---
    # Each processor populates scanInfo["data"] and scanInfo["image"] for its scan mode.

    def _process_ptycho(self, scanInfo):
        """Ptychography frame: store CCD frame, compute point intensity, update stack."""
        # self.ptychodata.addFrame(scanInfo["rawData"]["CCD"]["data"],
        #                          scanInfo["ccd_frame_num"], mode=scanInfo["ccd_mode"])
        if scanInfo["ccd_mode"] == "exp":
            # Use the per-point intensity snapshotted at acquisition time (getPoint),
            # not the live detector attribute, so the value stays aligned with this
            # point's (lineIndex, columnIndex) even when this processor runs late.
            if scanInfo["doubleExposure"]:
                if scanInfo["ccd_frame_num"] % 2 == 0:
                    self._ptycho_point_data = scanInfo["ccd_point"]
            else:
                self._ptycho_point_data = scanInfo["ccd_point"]
            scanInfo["data"]["default"] = self._ptycho_point_data
            scanInfo["rawData"]["default"]["data"][0] = self._ptycho_point_data #over write rawData since the diode measurement which is meaningless here
            scanInfo["data"]["CCD"] = self.daq["CCD"].display_data
        else:
            self.darkFrame = scanInfo["rawData"]["CCD"]["data"]
            scanInfo["data"]["default"] = 0.
            scanInfo["data"]["CCD"] = self.darkFrame
        scanInfo["image"]["default"] = self.addDataToStack(scanInfo, "default")

    def _process_point(self, scanInfo):
        """Point scan: pass raw data directly, no interpolation."""
        for daq in scanInfo["daq_list"]:
            scanInfo["data"][daq] = scanInfo["rawData"][daq]["data"]
            scanInfo["image"][daq] = self.addDataToStack(scanInfo, daq)

    def _process_continuous(self, scanInfo):
        """Continuous (line or spiral) scan: interpolate to image coordinates then store."""
        for daq in scanInfo["daq_list"]:
            scanInfo["data"][daq] = self.interpolate_points(scanInfo, daq)
            scanInfo["image"][daq] = self.addDataToStack(scanInfo, daq)

    _DATA_PROCESSORS = {
        "ptychographyGrid": "_process_ptycho",
        "ptychographySpiral": "_process_ptycho",
        "continuousLine": "_process_continuous",
        "continuousSpiral": "_process_continuous",
        "point":            "_process_point",
    }

    async def sendScanData(self, event):
        t0 = time.time()
        self._ptycho_point_data = 0.
        intel = getattr(self, 'intelligence', None)
        event.set()  # asyncio.Event from the controller to synchronize with the scan routine
        while True:
            scanInfo = await self.dataQueue.get()
            if scanInfo == "endOfScan":
                self.regionComplete = True
                # Push the authoritative last-scan parameters so every subscribed client
                # refreshes its cached main_config["lastScan"] WITHOUT a get_config()
                # round-trip (the server never otherwise pushes config changes, so a
                # client's snapshot goes stale the moment a scan runs after it connected).
                # controller.scan() wrote this entry — a deepcopy of the submitted scan —
                # into the shared main_config before the run, keyed by _current_scan_type.
                scan_type = getattr(self, '_current_scan_type', '') or ''
                last = (self.main_config.get("lastScan", {}) or {}).get(scan_type)
                if last is not None:
                    self.zmq_publisher.publish_stxm_data({
                        "type": "scan_config_update",
                        "scan_type": scan_type,
                        "scan": last,
                    })
                self.zmq_publisher.publish_stxm_data("scan_complete")
                if intel and intel.enabled:
                    intel.on_scan_complete(scan_id=getattr(self, 'currentScanID', None))
                return
            elif scanInfo == "endOfRegion":
                self.regionComplete = True
                self.data.saveRegion(region)
                if intel and intel.enabled:
                    image = self.data.interp_counts.get("default", [None])[region]
                    if image is not None and len(image) > 0:
                        intel.on_region_complete(
                            image=image[last_energy_index] if image.ndim == 3 else image,
                            scan_type=getattr(self, '_current_scan_type', ''),
                            region=f"Region{region + 1}",
                            energy_index=last_energy_index,
                        )
                        # Two-energy elemental-map analysis was removed from the intelligence
                        # module: the task agent now owns that computation (count_element_particles)
                        # so the map/image is produced where it is also saved to the logbook.
            else:
                self.regionComplete = False
                region = int(scanInfo["scanRegion"].split("Region")[1]) - 1
                last_energy_index = scanInfo.get("energyIndex", 0)
                scanInfo["elapsedTime"] = time.time() - t0
                scanInfo["data"] = {}
                scanInfo["image"] = {}
                processor_name = self._DATA_PROCESSORS.get(scanInfo["mode"], "_process_continuous")
                # Run the processor in a thread executor so that blocking file I/O
                # (h5py writes to NFS mounts) does not stall the event loop and delay
                # asyncio.sleep callbacks in the scan loop, causing timing errors.
                await asyncio.get_running_loop().run_in_executor(
                    None, getattr(self, processor_name), scanInfo
                )
                if intel and intel.enabled:
                    intel.on_scan_data(scanInfo)
                await self.sendDataToSock(scanInfo)

    async def sendDataToSock(self, scan_info):
        scan_info["scanID"] = self.currentScanID
        scan_info.setdefault("gate_mode", self.controller.daq["default"].gate.mode)
        self.zmq_publisher.publish_stxm_data(scan_info)

    async def getPoint(self, scanInfo, defer=False, require_data=True):
        daq_tasks = []
        for daq in scanInfo["daq_list"]:
            if self.controller.daqConfig[daq]["record"]:
                daq_tasks.append(self.daq[daq].getPoint())

        await asyncio.gather(*daq_tasks)

        # A None payload means a detector (typically the CCD frame server) dropped a
        # frame.  During a scan (require_data=True) we record/queue nothing and return
        # False so the scan routine can skip the point and keep the dataset arrays and
        # frame numbering contiguous.  The live monitor (require_data=False) must keep
        # publishing the other detectors even when the CCD frame server stalls, so it
        # does not bail here.  (The old behaviour of putting 'endOfScan' here is gone —
        # the scan routine now decides when repeated drops should end the scan.)
        if require_data:
            for daq in scanInfo["daq_list"]:
                if self.controller.daqConfig[daq]["record"] and self.daq[daq].data is None:
                    return False

        for daq in scanInfo["daq_list"]:
            scanInfo["rawData"][daq]["data"] = self.daq[daq].data

        # Snapshot the CCD diagnostic intensity now, while display_data still holds
        # this point's frame.  _process_ptycho runs later in a thread executor and the
        # detector's display_data attribute is overwritten by the next acquisition, so
        # reading it there would misalign the intensity with the scan geometry.
        # (display_data can be None in the monitor if the CCD never delivered a frame.)
        if "CCD" in scanInfo["daq_list"] and self.daq["CCD"].display_data is not None:
            scanInfo["ccd_point"] = self.processFrame(self.daq["CCD"].display_data)

        # Send a copy or it gets overwritten before being sent.  When defer is set
        # (e.g. a double-exposure pair) the snapshot is held in _pending_points so the
        # caller can commit both frames together or discard them atomically if the
        # partner frame is lost.
        snapshot = deepcopy(scanInfo)
        if defer:
            self._pending_points.append(snapshot)
        else:
            await self.dataQueue.put(snapshot)
        if "CCD" in scanInfo["daq_list"]:
            if self._framenum == 0:
                self.darkFrame = scanInfo["rawData"]["CCD"]["data"]
        self._framenum += 1
        return True

    async def commit_points(self):
        """Flush points held by getPoint(defer=True) onto the data queue, in order."""
        for snapshot in self._pending_points:
            await self.dataQueue.put(snapshot)
        self._pending_points = []

    def discard_points(self):
        """Drop points held by getPoint(defer=True) without queueing them.

        Used when one frame of a multi-frame point (double exposure) is lost so the
        partner frame is not left orphaned in the dataset.
        """
        self._pending_points = []

    async def read_daq(self,daq):
        data = await self.daq[daq].getPoint()
        return data

    async def getLine(self, scanInfo):
        daq_tasks = []
        for daq in scanInfo["daq_list"]:
            if self.controller.daqConfig[daq]["record"]:
                daq_tasks.append(self.daq[daq].getLine())
        t0 = time.time()
        await asyncio.gather(*daq_tasks)
        t1 = time.time()
        for daq in scanInfo["daq_list"]:
            if scanInfo["direction"] == "backward":
                    scanInfo["rawData"][daq]["data"] = self.daq[daq].data[::-1]
            else:
                scanInfo["rawData"][daq]["data"] = self.daq[daq].data

        if self.controller.daqConfig["default"]["simulation"]:
            row_index = scanInfo["lineIndex"]
            column_index = scanInfo["index"]
            y_center = scanInfo["yCenter"]
            x_center = scanInfo["xCenter"]
            y_size = scanInfo["yPoints"]
            x_size = scanInfo["xPoints"]
            pixel_size = scanInfo["xStep"]
            dwell = scanInfo["dwell"]
            if self.controller.daq["default"].gate.mode != "close":
                shutter = 1
            else:
                shutter = 0
            sim_config = self.controller.main_config.get("simulation", {})
            sample_type = sim_config.get("sample_type", "star")
            energy = scanInfo.get("energy", 700.0)
            if sample_type == "tomo":
                # A 3-D object on the rotation stage, imaged at the line's actual
                # positions and the motors' current angle, CoarseY and focus.
                scanInfo["rawData"]["default"]["data"] = shutter * tomo_sample.simulate_line(
                    scanInfo, self.controller, sim_config.get("tomo"))
            else:
                scanInfo["rawData"]["default"]["data"] = shutter * test_sample(
                    row_index, column_index, y_size, x_size,
                    pixel_size, dwell, y_center, x_center,
                    sample_type=sample_type, energy=energy)

        # If this scan measured the achieved positions (e.g. the USB-1808X ADC reading
        # the nPoint monitors alongside the counts), override line_positions from that
        # aux_data.  The flag is computed once at scan setup, so the common case is a
        # single dict lookup here.  Must run after buffer reduction, before the deepcopy
        # that carries line_positions to the stack/gridding stage.
        if scanInfo.get("position_readback"):
            self._apply_position_readback(scanInfo)

        await self.dataQueue.put(deepcopy(scanInfo))
        #print(f"[Get Line] Acquisition time: {t1-t0}")
        return True

    def _apply_position_readback(self, scanInfo):
        """Overwrite scanInfo["line_positions"] with ADC-measured positions from the DAQ
        whose meta declares ``position_readback``.  Only called when the scan set
        ``scanInfo["position_readback"]`` (see getLine), and skipped in simulation (sim
        aux_data is noise, and the commanded spiral is already the right answer there).

        The DAQ's ``aux_data`` is a list of 1-D arrays [xmon, ymon] (volts), same length
        and order as the counts.  Converts to microns via configured calibration.
        """
        for daq in scanInfo.get("daq_list", []):
            meta = self.controller.daqConfig.get(daq, {})
            if not meta.get("position_readback", False) or meta.get("simulation"):
                continue
            aux = getattr(self.daq[daq], "aux_data", None)
            if aux is None or len(aux) < 2:
                continue
            # The driver returns RAW VOLTS; the volts->micron cal is a property of the
            # monitored stage (e.g. the nPoint), not the DAQ, and MUST be configured as
            # monitor_um_per_volt on this DAQ's config.  Missing it silently defaults to
            # 1.0 (volts treated as microns) -> readback positions land outside the
            # requested grid -> the reconstructed image collapses toward a single pixel.
            # Warn once per DAQ so the trap is visible instead of a mystery blank image.
            if "monitor_um_per_volt" not in meta:
                warned = getattr(self, "_readback_cal_warned", None)
                if warned is None:
                    warned = self._readback_cal_warned = set()
                if daq not in warned:
                    warned.add(daq)
                    print("[dataHandler] WARNING: DAQ '%s' has position_readback=true but "
                          "no 'monitor_um_per_volt' in its config; defaulting to 1.0 "
                          "(volts treated as microns). Achieved positions will be "
                          "mis-scaled and the reconstructed image may collapse to ~one "
                          "pixel. Set monitor_um_per_volt (and monitor_offset_x/y)." % daq)
            cal = meta.get("monitor_um_per_volt", 1.0)
            cal_x, cal_y = cal if isinstance(cal, (list, tuple)) else (cal, cal)
            x = np.asarray(aux[0], dtype=float) * cal_x + meta.get("monitor_offset_x", 0.0)
            y = np.asarray(aux[1], dtype=float) * cal_y + meta.get("monitor_offset_y", 0.0)

            # The ADC returns one position per DAQ window (count*samples), but with DAQ
            # oversampling that is more than the motor-point count, while the position
            # storage (xMeasured) and index (position_index) are sized at the MOTOR rate.
            # So decimate the readback to the length of the commanded line_positions it is
            # replacing (the motor-point count): averaging each motor point's DAQ
            # sub-samples gives its achieved position, and interpolate_points then
            # reconstructs the DAQ-rate positions exactly as it does for a motor-rate
            # (e.g. MCL) array.  Sizing the store at the DAQ rate -- to keep the finer
            # per-count positions instead of averaging them away -- is the alternative.
            target = len(scanInfo["line_positions"][0])
            if target > 0 and x.size != target:
                if x.size % target == 0:
                    x = x.reshape(target, x.size // target).mean(axis=1)
                    y = y.reshape(target, y.size // target).mean(axis=1)
                else:
                    grid = np.linspace(0, x.size - 1, target)
                    x = np.interp(grid, np.arange(x.size), x)
                    y = np.interp(grid, np.arange(y.size), y)

            if scanInfo.get("direction") == "backward":
                x, y = x[::-1], y[::-1]
            scanInfo["line_positions"] = [x, y]
            return
        
    def updateDwells(self, scanInfo):
        self.data.DAQdwell = scanInfo['DAQDwell']
        self.data.motdwell = scanInfo['motorDwell']

    def beam_quality(self, daq: str = "default", lines: int = 5) -> dict | None:
        """Intensity, noise RMS and SNR over the most recently filled scan lines.

        Computed here, on the server, because this is where the data already is. The
        beamline-tuning search needs these numbers while the scan runs, and an
        out-of-process agent has no assembled image to measure — shipping live frames
        to it just so it could compute a mean and a standard deviation would be a great
        deal of machinery for three numbers.

        Returns None when there is no scan data yet. Never blocks: the caller polls
        n_filled_rows to decide when enough fresh lines have arrived, so a slow scan
        cannot tie up the command socket.
        """
        data = getattr(self, "data", None)
        counts = getattr(data, "interp_counts", None) if data is not None else None
        if not counts:
            return None
        images = counts.get(daq) or counts.get("default")
        if images is None or len(images) == 0:
            return None

        arr = np.asarray(images[-1], dtype=float)      # the region being acquired
        if arr.ndim == 3:
            # (energy, y, x): measure the energy slice with the most data in it, which
            # is the one currently filling.
            filled = [int(np.count_nonzero(np.any(a != 0.0, axis=1))) for a in arr]
            arr = arr[int(np.argmax(filled))] if filled else None
        if arr is None or arr.ndim != 2:
            return None

        rows = np.where(np.any(arr != 0.0, axis=1))[0]
        if len(rows) == 0:
            return None
        window = arr[rows[-max(1, int(lines)):], :]
        intensity = float(np.mean(window))
        noise_rms = float(np.std(window))
        return {
            "intensity": round(intensity, 4),
            "noise_rms": round(noise_rms, 4),
            "snr": round(intensity / noise_rms, 4) if noise_rms > 1e-12 else 0.0,
            "n_filled_rows": int(len(rows)),
            "lines_measured": int(min(max(1, int(lines)), len(rows))),
        }

    def record_event(self, event_type: str, **kwargs) -> None:
        """Record a semantic event to the intelligence event recorder if enabled."""
        intel = getattr(self, 'intelligence', None)
        if intel and intel.enabled:
            intel.recorder.record('events', event_type, **kwargs)

    def cleanup(self):
        """
        Cleanup method to properly close ZMQ sockets.
        Called automatically on program exit via atexit.
        """
        # Delegate cleanup to ZMQ publisher
        if hasattr(self, 'zmq_publisher'):
            self.zmq_publisher.cleanup()
