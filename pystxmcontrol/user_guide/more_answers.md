<!-- Questions that people ask the task agent and that the dashboard guide doesn't go into. -->

# More answers

## An emergency, an alarm or something moving that shouldn't

Get beamline staff now, and follow the emergency instructions posted at the beamline. **Stop all** in the **Motors** panel does not work in version 1.2.0, so the software can't stop a motor that is already moving. Don't silence an alarm or touch valves yourself.

## Loading or changing a sample

This is done by hand at the microscope, not in this software. Beamline staff load the sample, or train you to do it. Always ask them first.

## No signal, and what the Shutter settings do

The **Shutter** control is at the top of the window.

- **Auto:** the normal setting. The shutter opens only for a scan, so little signal between scans is normal.
- **Open** and **Closed:** hold it that way. A red light beside it means Closed.

If there is no signal during a scan:

1. Check that **Shutter** is not set to **Closed**.
2. Check the facility's own status display for beam. Don't use **Beam current** in the dashboard: it is a fixed number.
3. The beam may be on a grid bar or the frame of the sample holder. Scan a large, coarse image to look for a bright area.

If that doesn't explain it, ask the staff. The beamline has other shutters and valves that this software does not control.

## What Set cursor to 0 does

**Set cursor to 0** makes the point you clicked the new 0, 0. No motor moves, but saved positions and software limits then refer to the new zero, so it affects the next person too. Ask the staff before you use it, or if you pressed it by mistake. If a cursor button is grey, hold the mouse over it: the tooltip says why.

## Moving a motor while a scan runs

Don't. An image scan works by moving the sample, so a move in the middle spoils it, and this guide can't say what your instrument allows. Wait until the scan is finished, or cancel it first. If you think you need it, ask the staff.

## When you press Begin scan

A real scan starts at once, with what is set in **Scan definition**: motors move, the sample is exposed to X-rays and the file is saved by itself. So check the scan type, the area, the energy and **Est. time** first. The button becomes **Cancel scan**, which stops the scan. If it is grey, pick a proposal, or check the **Scripts** tab for a running script.

## The message Scan range error

The area is larger than the fine stage can cover. The message gives the allowed travel. Make **Range** smaller, move the center, or tick **tiled** if your instrument has it. For a larger area, ask the staff.

## Energy regions that meet

Both ends of an energy region are measured, so 700 to 730 eV in steps of 0.25 is 121 energies. If one region starts exactly where the one before it stops, that energy is measured twice. Start it one step later. Every energy repeats the whole image, so time and dose to the sample grow with the number of energies.

## Cancel scan does nothing, or the dashboard seems stuck

Ask the staff before you close or restart anything. Note what you were doing and any message at the bottom left of the window.
