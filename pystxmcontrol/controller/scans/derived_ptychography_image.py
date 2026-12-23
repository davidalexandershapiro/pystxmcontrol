from pystxmcontrol.controller.scans.scan_utils import *
from pystxmcontrol.utils.writeNX import stxm
import numpy as np
import time, datetime
import asyncio, os

# Define this parameter if you're setting the sample angle to something
SAMPLE_ANGLE = 0

# If this many CCD frames are dropped back-to-back the frame server is assumed to
# have stalled and the scan terminates cleanly (saving whatever was acquired).
MAX_CONSECUTIVE_DROPPED_FRAMES = 5

# Default for main.json ptychography.ccd_dwell_pad_ms: time added to each dwell so
# the CCD exposure always outlasts the shutter opening, with margin for jitter.
DEFAULT_CCD_DWELL_PAD_MS = 10.0


def ccd_dwell_pad_ms(controller):
    """The CCD dwell padding in ms, from main.json ptychography.ccd_dwell_pad_ms."""
    ptycho = controller.main_config.get("ptychography", {})
    return float(ptycho.get("ccd_dwell_pad_ms", DEFAULT_CCD_DWELL_PAD_MS))

# All dated notes were modifications made by Dayne and Damian

async def insertSTXMDetector(controller):
    controller.moveMotor("Detector Y", 0)
    await asyncio.sleep(5)

async def retractSTXMDetector(controller):
    controller.moveMotor("Detector Y", -6000)
    await asyncio.sleep(5)

async def point_loop(scan, scanInfo, positionList, dataHandler, controller, queue,
                     shutter=True, scanRegion="Region1", grid_indices=None,
                     scan_start_time=None, completed_points_offset=0, total_points=None):

    xPos, yPos, zPos = positionList
    _t0 = scan_start_time if scan_start_time is not None else time.time()
    _n_total = total_points if total_points is not None else len(yPos)
    if shutter == True:
        n_repeats = scanInfo["n_repeats"]
    else:
        n_repeats = 1
    if scan["doubleExposure"]:
        dwell1 = round(scanInfo["dwell"] * 10.)
        dwell2 = round(scanInfo["dwell"])
    else:
        dwell1 = round(scanInfo["dwell"])
        dwell2 = 0
    pad = ccd_dwell_pad_ms(controller)
    controller.daq["default"].setGateDwell(dwell1, 0)
    if shutter:
        controller.daq["default"].gate.mode = "auto"
    else:
        controller.daq["default"].gate.mode = "close"

    frame_num = 0
    scanInfo["ccd_frame_num"] = frame_num
    # Per-region drop bookkeeping (read back by the scan routine after the loop).
    dataHandler.frames_lost = False
    dataHandler.kept_point_indices = []
    consecutive_drops = 0
    kept_indices = []

    for i in range(len(yPos)):
        if i % 50 == 0:  ##used to be every line, now looping through points so just do this periodically
            controller.getMotorPositions()
            dataHandler.data.motorPositions[0] = controller.allMotorPositions
        scanInfo["motorPositions"] = controller.allMotorPositions
        controller.moveMotor(scan["y_motor"], yPos[i], fine_only = True)
        controller.moveMotor(scan["x_motor"], xPos[i], fine_only = True)
        await asyncio.sleep(0.005) #not sure why this is needed

        xpts = scan["scan_regions"][scanRegion]["xPoints"]
        ypts = scan["scan_regions"][scanRegion]["yPoints"]

        scanInfo["index"] = i
        if grid_indices is not None:
            scanInfo["lineIndex"]   = grid_indices[i][0]
            scanInfo["columnIndex"] = grid_indices[i][1]
        else:
            scanInfo["lineIndex"]   = i // xpts
            scanInfo["columnIndex"] = i % xpts

        # Per-point time-remaining estimate
        completed = completed_points_offset + i
        if completed > 0:
            elapsed = time.time() - _t0
            remaining = _n_total - completed
            if remaining >= 0:
                scanInfo["time_remaining"] = elapsed / completed * remaining

        ##need to also be able to request measured positions
        scanInfo["xVal"], scanInfo["yVal"] = xPos[i], yPos[i] * np.ones(len(xPos))
        scanInfo['xPos'] = xPos[i]
        scanInfo['yPos'] = yPos[i]
        scanInfo['isDoubleExposure'] = scan['doubleExposure']
        if not await async_check_pause(controller, queue):
            await dataHandler.dataQueue.put('endOfScan')
            return False
        if not queue.empty():
            await queue.get()
            await dataHandler.dataQueue.put('endOfScan')
            #self._logger.log("Terminating grid scan")
            return False

        # Acquire this scan point.  For double exposure the two frames are held with
        # getPoint(defer=True) and only committed together, so a lost partner frame
        # never leaves an orphaned frame in the dataset.  frame_num only advances when
        # the whole point is kept, keeping the stored frame numbering contiguous.
        if scan["doubleExposure"]:
            scanInfo["ccd_frame_num"] = frame_num
            scanInfo['dwell'] = dwell2
            controller.daq["default"].setGateDwell(dwell2, 0)
            controller.daq["default"].autoGateOpen()
            await asyncio.sleep((dwell2 + pad) / 1000.)
            point_ok = await dataHandler.getPoint(scanInfo.copy(), defer=True)
            if point_ok:
                scanInfo["ccd_frame_num"] = frame_num + 1
                scanInfo['dwell'] = dwell1
                controller.daq["default"].setGateDwell(dwell1, 0)
                controller.daq["default"].autoGateOpen()
                await asyncio.sleep((dwell1 + pad) / 1000.)  ##shutter open dwell time
                point_ok = await dataHandler.getPoint(scanInfo.copy(), defer=True)
            if point_ok:
                await dataHandler.commit_points()
                frame_num += 2
            else:
                dataHandler.discard_points()
        else:
            scanInfo["ccd_frame_num"] = frame_num
            controller.daq["default"].setGateDwell(dwell1, 0)
            controller.daq["default"].autoGateOpen() #this opens the shutter and sends the trigger
            await asyncio.sleep((dwell1 + pad) / 1000.)  ##shutter open dwell time
            point_ok = await dataHandler.getPoint(scanInfo.copy(), defer=True)
            if point_ok:
                await dataHandler.commit_points()
                frame_num += 1
            else:
                dataHandler.discard_points()

        if point_ok:
            consecutive_drops = 0
            kept_indices.append(i)
        else:
            consecutive_drops += 1
            msg = "Dropped CCD frame at point %d (consecutive drops: %d)." % (i, consecutive_drops)
            print(msg)
            if dataHandler._logger is not None:
                dataHandler._logger.log(msg, level="warning")
            if consecutive_drops >= MAX_CONSECUTIVE_DROPPED_FRAMES:
                term = ("%d consecutive dropped CCD frames; terminating scan and "
                        "saving acquired data." % MAX_CONSECUTIVE_DROPPED_FRAMES)
                print(term)
                if dataHandler._logger is not None:
                    dataHandler._logger.log(term, level="error")
                dataHandler.frames_lost = True
                dataHandler.kept_point_indices = kept_indices
                # Return True so the scan routine runs its normal region-save path;
                # it inspects dataHandler.frames_lost to stop afterwards.
                return True

    dataHandler.kept_point_indices = kept_indices
    return True

async def derived_ptychography_image(scan, dataHandler, controller, queue):
    """
    Ptychography image scan
    :param scan:
    :return:
    """

    await scan["synch_event"].wait()
    scan["randomize"] = True
    energies = dataHandler.data.energies["default"]
    xPos, yPos, zPos = dataHandler.data.xPos, dataHandler.data.yPos, dataHandler.data.zPos
    scanInfo = {"mode": "ptychographyGrid"}
    scanInfo["storage_pattern"] = "ptychography"
    scanInfo["type"] = scan["scan_type"]
    scanInfo["scan"] = scan
    energyIndex = 0
    nScanRegions = len(xPos)
    scanID = dataHandler.ptychoDir
    scanInfo["energyIndex"] = energyIndex
    scanInfo["dwell"] = dataHandler.data.dwells[energyIndex]
    scanInfo["doubleExposure"] = scan["doubleExposure"]
    scanInfo["n_repeats"] = scan["n_repeats"]
    scanInfo["oversampling_factor"] = 1
    scanInfo['totalSplit'] = None
    scanInfo['retract'] = scan['retract']
    scanInfo['daq_list'] = scan['daq_list']
    scanInfo["rawData"] = {}
    for daq in scanInfo["daq_list"]:
        scanInfo["rawData"][daq]={"meta":controller.daq[daq].meta,"data": None}
        if scanInfo["rawData"][daq]["meta"]["type"] == "spectrum":
            scanInfo["rawData"][daq]["meta"]["n_energies"] = len(scanInfo["rawData"][daq]["meta"]["x"])
        else:
            scanInfo["rawData"][daq]["meta"]["n_energies"] = len(energies)
        if controller.daq[daq].meta["oversampling_factor"] > 1:
            scanInfo["rawData"][daq]["interpolate"] = True
        else:
            scanInfo["rawData"][daq]["interpolate"] = False

    print("starting ptychography scan: ", scanID)
    if scanInfo['retract']:
        await retractSTXMDetector(controller)
    print('Done retracting STXM diode')

    if scan["doubleExposure"]:
        dwell1 = scanInfo["dwell"] * 10.
        dwell2 = scanInfo["dwell"]
    else:
        dwell1 = scanInfo["dwell"]
        dwell2 = 0

    #numMotorPoints should be the total number of motor position measurements expected
    #numDAQPoints should be equal to xPoints * oversampling
    numLineMotorPoints = len(xPos) #this configures the DAQ for one line
    numLineDAQPoints = numLineMotorPoints
    scanInfo['numMotorPoints'] = numLineMotorPoints * len(yPos) #total number of motor points configures the full data structrure
    scanInfo['numDAQPoints'] = scanInfo['numMotorPoints']
    pad = ccd_dwell_pad_ms(controller)
    controller.config_daqs(dwell = [dwell1 + pad, dwell2 + pad], count = 1, samples = 1, trigger = "BUS", daq_list=scanInfo["daq_list"])

    # Defocus once, before currentZonePlateZ is read, so the defocus is folded
    # into refocus_offset and survives the per-energy absolute ZonePlateZ moves.
    if scan["defocus"]:
        step = energies[0] / 700. * controller.main_config["ptychography"]["defocus"]
        print("Defocusing zone plate by %.4f microns" % step)
        controller.motors["ZonePlateZ"]["motor"].moveBy(step=step)

    currentZonePlateZ = controller.motors['ZonePlateZ']['motor'].getPos()

    for energy in energies:
        ##scanInfo is what gets passed with each data transmission
        scanInfo["energy"] = energy
        scanInfo['energyIndex'] = energyIndex
        for j in range(nScanRegions):
            scanInfo["xPoints"]=len(xPos[j])
            scanInfo["yPoints"]=len(yPos[j])
            if energy == energies[0]:
                #this needs to have info per daq, but it doesn't currently
                dataHandler.data.updateArrays(j, scanInfo)
            scanRegion = "Region" + str(j + 1)
            scan["file_name"] = dataHandler.currentScanID.replace('.stxm', '_ccdframes_' + str(energyIndex) + '_' + str(
                j) + '.stxm')
            # dataHandler.ptychodata = stxm(scan)
            # dataHandler.ptychodata.start_time = str(datetime.datetime.now())
            controller.getMotorPositions()
            dataHandler.data.motorPositions[j] = controller.allMotorPositions  # all regions in one file
            # dataHandler.ptychodata.motorPositions[
            #     0] = controller.allMotorPositions  # regions in separate files
            scanInfo["motorPositions"] = controller.allMotorPositions

            # Move energy motor (deadband for single-energy) and record actual energy.
            set_scan_energy(controller, scan, scanInfo, energy, energies)
            # Multi-energy refocus tracking (single-energy tracks via the move itself).
            if len(energies) > 1:
                if not scanInfo['scan']['autofocus']:
                    if energy == energies[0]:
                        scanInfo['refocus_offset'] = currentZonePlateZ - controller.motors['ZonePlateZ'][
                            'motor'].calibratedPosition
                        print('calculated offset: {}'.format(scanInfo['refocus_offset']))

                    controller.moveMotor('ZonePlateZ',
                                              controller.motors['ZonePlateZ']['motor'].calibratedPosition +
                                              scanInfo['refocus_offset'])

            scan_metadata = {"header": dataHandler.currentScanID}
            scan_metadata["repetition"] = 1
            scan_metadata["defocus"] = scan["defocus"]
            scan_metadata["defocus_um"] = step if scan["defocus"] else 0.0
            scan_metadata["isDoubleExp"] = int(scan["doubleExposure"])
            scan_metadata["pos_x"] = scan["scan_regions"][scanRegion]["xCenter"]
            scan_metadata["pos_y"] = scan["scan_regions"][scanRegion]["yCenter"]
            scan_metadata["step_size_x"] = scan["scan_regions"][scanRegion]["xStep"]
            scan_metadata["step_size_y"] = scan["scan_regions"][scanRegion]["yStep"]
            scan_metadata["num_pixels_x"] = scan["scan_regions"][scanRegion]["xPoints"]
            scan_metadata["num_pixels_y"] = scan["scan_regions"][scanRegion]["yPoints"]
            scan_metadata["background_pixels_x"] = 5
            scan_metadata["background_pixels_y"] = 5
            scan_metadata["dwell1"] = dwell1
            scan_metadata["dwell2"] = dwell2
            scan_metadata["energy"] = energy
            scan_metadata["energyIndex"] = energyIndex  # ABE - I added this and the following line
            scan_metadata["scanRegion"] = j
            scan_metadata["dark_num_x"] = 5
            scan_metadata["dark_num_y"] = 5
            scan_metadata["exp_num_x"] = scan_metadata["num_pixels_x"]
            scan_metadata["exp_num_y"] = scan_metadata["num_pixels_y"]
            scan_metadata["exp_step_x"] = scan_metadata["step_size_x"]
            scan_metadata["exp_step_y"] = scan_metadata["step_size_y"]
            scan_metadata["double_exposure"] = bool(scan_metadata["isDoubleExp"])
            scan_metadata["exp_num_total"] = scan_metadata["exp_num_x"] * scan_metadata["exp_num_y"] * (
                        2 - int(not (scan_metadata["double_exposure"])))
            scan_metadata["geometry"] = controller.main_config["geometry"]
            xp, yp = np.meshgrid(xPos[j], yPos[j])
            xp, yp = xp.flatten(), yp.flatten()
            xStart,xStop = xp.min(),xp.max()
            yStart,yStop = yp.min(),yp.min()

            #first need to move the coarse motor to the correct position
            #this is annoying because it doesn't use the controllers moveMotor command.
            #this is done because we have to ensure it is the coarse motor that moves
            #but, first check for the correct coarseXY coordinates, it may not be needed if requested scan is within fine range
            #this function only moves the coarse motors if needed
            controller.motors[scan["x_motor"]]["motor"].move_coarse_to_fine_range(xStart,xStop)
            controller.motors[scan["y_motor"]]["motor"].move_coarse_to_fine_range(yStart,yStop)

            #we are just gonna move the fine motors during the scan so get the coarse positions and subtract
            #from here below all moveTo commands require "fine_only = True"
            xcoarse = controller.motors[scan["x_motor"]]["motor"].coarsePos
            ycoarse = controller.motors[scan["y_motor"]]["motor"].coarsePos
            xp -= xcoarse
            yp -= ycoarse

            if scan["randomize"]:
                xp = xp + (np.random.rand(len(xp)) - 0.5) * scan_metadata["step_size_x"] / 2.
                yp = yp + (np.random.rand(len(yp)) - 0.5) * scan_metadata["step_size_y"] / 2.
            scan_metadata["translations"] = [pos for pos in zip(yp, xp)]

            scan_metadata["n_repeats"] = scan["n_repeats"]
            #remove the asyncio.event so it can be serialized in the output file
            scan_copy = {k: v for k, v in scan.items() if k != "synch_event"}
            scan_metadata["scan"] = scan_copy

            ##add ptychography metadata to main scanInfo for sending to Abe's processes
            # scanInfo["ptychoMeta"] = scan_metadata # ABE - I remove this, and only send it with the start event
            # I also moved the start event to here, so that we can have the full scan metadata dictionary to send
            await dataHandler.zmq_start_event(scan, metadata=scan_metadata)

            scanInfo["scanRegion"] = scanRegion
            xp_dark = np.linspace(xp.min(), xp.max(), 5)
            yp_dark = np.linspace(yp.min(), yp.max(), 5)

            scanInfo["ccd_mode"] = "dark"
            print("acquiring background")
            if await point_loop(scan, scanInfo.copy(), (xp_dark, yp_dark, zPos[j]), dataHandler, controller, queue, shutter=False,scanRegion=scanRegion):
                await dataHandler.dataQueue.put('endOfRegion')
            else:
                dataHandler.zmq_send({'event': 'abort', 'data': None})
                if scanInfo['retract']:
                    await insertSTXMDetector(controller)
                if scan["defocus"]:
                    controller.motors["ZonePlateZ"]["motor"].moveBy(step=-step)
                return
            if dataHandler.frames_lost:
                # Frame server stalled during background acquisition — no useful
                # exposure data to save, so abort before the exposure loop.
                print("Lost CCD frames during background acquisition; terminating scan.")
                dataHandler.zmq_send({'event': 'abort', 'data': None})
                await dataHandler.dataQueue.put('endOfScan')
                if scanInfo['retract']:
                    await insertSTXMDetector(controller)
                if scan["defocus"]:
                    controller.motors["ZonePlateZ"]["motor"].moveBy(step=-step)
                return
            scanInfo["ccd_mode"] = "exp"
            print("acquiring data")

            if await point_loop(scan, scanInfo.copy(), (xp, yp, zPos[j]), dataHandler, controller, queue, shutter=True,scanRegion=scanRegion):
                #there is a race condition happening because apparently this is not thread safe
                #I need to wait after sending the 'endOfRegion' flag to ensure data makes it through
                await dataHandler.dataQueue.put('endOfRegion')
                while not dataHandler.dataQueue.empty():
                    await asyncio.sleep(0.1)
            else:
                print("Aborting scan...")
                dataHandler.zmq_send({'event': 'abort', 'data': None})
                if scanInfo['retract']:
                    await insertSTXMDetector(controller)
                if scan["defocus"]:
                    controller.motors["ZonePlateZ"]["motor"].moveBy(step=-step)
                return
            while not dataHandler.regionComplete:
                print("Waiting...")
                await asyncio.sleep(1)
                # need to wait here until all the data has gone through the pipe
                pass
            print("Scan region complete, saving data...")
            if 'illumination' in scan_metadata:
                del scan_metadata['illumination']
            # Drop the positions whose CCD frames were lost so that the number of
            # stored frames matches the number of translations (#frames == #points).
            kept = dataHandler.kept_point_indices
            if len(kept) < len(scan_metadata["translations"]):
                n_dropped = len(scan_metadata["translations"]) - len(kept)
                scan_metadata["translations"] = [scan_metadata["translations"][k] for k in kept]
                scan_metadata["exp_num_total"] = len(scan_metadata["translations"]) * (
                    2 - int(not scan_metadata["double_exposure"]))
                print("Removed %d dropped point(s); %d points saved." % (n_dropped, len(kept)))
            # dataHandler.ptychodata.addDict(scan_metadata, "metadata")  # stuff needed by the preprocessor
            # dataHandler.ptychodata.saveRegion(0)
            # dataHandler.ptychodata.close()
            dataHandler.data.end_time = str(datetime.datetime.now())
            dataHandler.zmq_stop_event()
            print("Done!")
            if dataHandler.frames_lost:
                # Frame server stalled mid-scan; the partial region has been saved
                # above, so stop here instead of continuing to further energies/regions.
                print("Scan terminated early due to lost CCD frames; acquired data saved.")
                await dataHandler.dataQueue.put('endOfScan')
                if scanInfo['retract']:
                    await insertSTXMDetector(controller)
                if scan["defocus"]:
                    controller.motors["ZonePlateZ"]["motor"].moveBy(step=-step)
                return
        energyIndex += 1
    await dataHandler.dataQueue.put('endOfScan')
    if scanInfo['retract']:
        await insertSTXMDetector(controller)
    if scan["defocus"]:
        controller.motors["ZonePlateZ"]["motor"].moveBy(step=-step)
    print("Finished Grid Scan")