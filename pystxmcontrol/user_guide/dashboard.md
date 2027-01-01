<!-- The task agent answers questions from the files in this folder: see "Questions about the
software" in docs/task_agent.md. This one is the text of the dashboard guide for pystxmcontrol
1.2.0, without its pictures. Each "##" heading is one entry the agent can look up. Keep the
names of buttons and fields exactly as they are on screen, in **bold**. -->

# Using the pystxmcontrol dashboard

A guide for people who come to measure, not to set up the instrument. Each section covers one job and stands on its own, so you can jump straight to the one you need.

## The screen at a glance

You do most of your work in the **Acquisition** tab.

1. **Tabs:** Acquisition (run scans), Browser (find data), Analysis (spectra and maps), Agent (assistant and logbook) and Scripts (automation).
2. **Shutter and server:** the light next to `stxmserver` is green when the dashboard is connected to the instrument.
3. **Theme and mode:** the last button shows the mode you are in, `User mode` or `Staff mode`.
4. **Scan definition:** what to scan, where, how finely and at which energies. **Begin scan** is at the bottom.
5. **Acquisition controls:** repeated scans, saved energy settings, and the sample name and comment stored with your data.
6. **Image:** the scan as it comes in. The red box marks the area of the next scan.
7. **Cursor readout:** position and signal where you last clicked, and the buttons that use that position.
8. **Profile:** a line through the image, or a spectrum from a stack.
9. **Scan progress:** how far the scan is and how long it should take.
10. **Live detector:** the signal reaching the detector now.
11. **Motors:** where everything is, and controls to move it.
12. **Proposal:** the experiment your data belongs to. In User mode, you can't scan until you pick one.

## Start the dashboard

1. On the beamline computer, open a terminal and type `stxmcontrol`, then press Enter. Your beamline may have an icon that does the same.
2. If a window asks for the server address, enter the one the beamline staff give you. The dashboard remembers it, so you should only be asked once on each computer.
3. Check that the light next to `stxmserver` at the top right is green.

The dashboard is only the window you work in. A separate program, the **server**, controls the instrument and runs the scans. So closing the dashboard does not stop a scan that is running.

## Check that you are ready to scan

Before the first scan of a session, look at these five things:

- **Server light:** green.
- **Shutter:** set to `Auto`, so that it opens and closes with the scan.
- **Live detector:** the trace is moving and the number looks sensible for your beamline.
- **Photon energy:** the number at the top of the window is the energy you expect.
- **Proposal:** yours is selected at the bottom left.

Don't rely on **Beam current** at the top of the window. In version 1.2.0 it is a fixed number, not a live reading. Check the facility's own status display.

## Pick your proposal

In User mode, **Begin scan** and **Preview** stay grey until you choose a proposal.

1. At the bottom left of the Acquisition tab, open the **Proposal** list.
2. Pick your experiment. The list of experimenters is filled in for you.
3. Check that **Begin scan** is no longer grey.

If the list holds only `Select a proposal…`, the dashboard could not get the list of experiments. Ask the beamline staff. They can fix the connection or switch the dashboard to Staff mode.

## User mode and Staff mode

The dashboard starts in **User mode**, which hides or locks the controls that could upset the instrument's setup.

| | User mode | Staff mode |
|---|---|---|
| Run scans | Yes, after picking a proposal | Yes |
| Move the everyday motors | Yes | Yes |
| View and analyze data, keep a logbook | Yes | Yes |
| See every motor | No, some are hidden | Yes |
| Change the focus calibration slope, A1 | No | Yes |
| Edit and run scripts | No, view only | Yes |
| Edit saved beamline settings | No, view only | Yes |

To switch, click the mode button at the top right. Staff mode needs a password, which the beamline staff hold.

## Take your first image

This gives you an overview of the sample. Start large and coarse, then zoom in.

1. In the **Acquisition** tab, pick your proposal at the bottom left. In User mode, **Begin scan** stays grey until you do. Then set **Scan type** to `Image` in **Scan definition**.
2. On the **Spatial** tab, set the center and the size of the area for X and Y. All distances are in micrometers (µm).
3. Set **N pts**, the number of points in each direction. 50 to 100 is a good start.
4. Open the **Energy** tab, choose **Single**, and set **Dwell ms**, the time spent on each point. 1 ms is a good start.
5. In **Acquisition controls**, type your **Sample** name and a **Comment**. Both are saved in the data file.
6. Read **Est. time** above the button. If it is longer than you want, use fewer points or a shorter dwell.
7. Press **Begin scan**.

The image fills in line by line. When it is finished, the file is already saved.

### How the numbers fit together

**Step** is the distance between points, and it equals Range divided by N pts. An 8 µm range with 80 points gives a 0.1 µm step. If you type a new Step, the dashboard adjusts the number of points for you.

Details smaller than the step won't show up. Halving the step in both directions makes the scan take about four times as long.

### Preview first

**Preview** runs a quick check with your first region at one energy. It is a real scan: it exposes the sample and saves a file marked as a preview. Preview is not available for focus, line spectrum and motor scans.

## What the scan options mean

These checkboxes sit under the scan area on the Spatial tab.

- **autofocus:** moves the zone plate to the calibrated focus for your energy before the scan. Leave it on. It does not look for the sharpest focus; for that, see [Focus the microscope](#focus-the-microscope).
- **show ROI:** shows or hides the red box on the image. ROI means region of interest.
- **tiled:** splits an area that is too large for the fine stage into tiles and scans them one by one.
- **defocus** and **double exposure:** used only for ptychography. Leave them off for ordinary images.

Some of these may be missing on your instrument.

The **Zone Plate** tab next to Energy holds the focus calibration. A number typed there is saved for everyone, so leave it alone and use [Focus the microscope](#focus-the-microscope) instead.

## Zoom in on a feature

The red box on the image is the area of your next scan. You can move it with the mouse instead of typing numbers.

1. Take an overview image.
2. Drag the red box over the feature. Drag its corner to change its size.
3. Check **Step** on the Spatial tab. A smaller box with the same number of points gives finer detail.
4. Press **Begin scan**.

Lost the box? Press **ROI to view** to bring it to the part of the image you are looking at. **Zoom to ROI** does the opposite: it moves the view to the box.

## Scan several regions

You can scan several places in one go. They are saved together in one file.

1. On the Spatial tab, press **+ Region**. A second box, `R2`, appears.
2. Drag it where you want it, or type its numbers.
3. Repeat for more regions. **− Region** removes one.
4. Check **Est. time**, then press **Begin scan**.

All regions use the same energies. The regions are scanned one after another and appear in their own places on the image.

## Read values from an image

- **Read one point:** click the image. A yellow cross appears, and the line under the image shows the position (X, Y) and the signal (I).
- **See a line through the point:** in the **Profile** panel choose **Line-outs**, then **X** or **Y**.
- **Change brightness and contrast:** drag the two handles on the bar to the right of the image.
- **Change the colors:** choose `gray`, `viridis` or `inferno` above the image. This changes only how it looks, not the data.
- **Save a picture:** press **Save** above the image. This saves a PNG for a talk or a logbook. Your data is already saved separately.

Y increases downward in the image. Dark areas are where the sample absorbs more X-rays.

### Move the sample to the cursor

After a scan, click a feature and press **Move to cursor** to bring the beam to that point. This works on the image you just scanned, not on one loaded from a file.

## Change the energy

1. In the **Motors** panel, choose the **Beamline** group.
2. In the **Energy** row, type the new energy in eV.
3. Press **Move**. The number turns orange while the energy is changing.
4. Wait until it has stopped and shows the value you want. Then start your scan.

Don't press Begin scan while the energy is still moving. In a test, a scan started too early ran at 709 eV instead of 710 eV.

A single-energy scan always uses the energy the beamline is at now. The **Energy** tab shows it but doesn't change it.

## Collect an energy stack

A stack is the same image taken at many energies. It gives you a spectrum for every point.

1. Set up the area on the **Spatial** tab. Keep it small, because it is scanned once for each energy.
2. Open the **Energy** tab and choose **Regions**.
3. Fill in **Start**, **Stop** and **Step** in eV. The number of energies is worked out for you.
4. Set the **Dwell** for that row.
5. To use finer steps across an absorption edge, press **+ Energy region** and give each part its own step. A common pattern is coarse before the edge, fine across it and coarse after it.
6. Check **Est. time**, then press **Begin scan**.

The zone plate follows the energy during the stack, so the image stays close to focus.

When the stack ends, the energy stays at the last value. Move it back before you take your next single image.

### Save your energy settings for next time

- Press **Save Preset** to keep the energy regions in a small file, and **Load Preset** to use them again.
- Drag a preset file onto **Favorites** in Acquisition controls for one-click use. Right-click a favorite to remove it.

### See a spectrum while you measure

1. In the **Profile** panel, choose **Spectrum**. A light blue box marked `Spec` appears on the image.
2. Drag the box over a feature.
3. The panel shows the average signal in the box at each energy. It grows as each energy finishes.

This box is only for looking. It doesn't change what is scanned. The signal dips where the sample absorbs. To get a proper absorption spectrum, see [Get spectra from a stack](#get-spectra-from-a-stack).

## Focus the microscope

Do this when small features look blurred, and after changing the sample. A focus scan repeats one line across a feature while moving the zone plate, so you can see where the feature is sharpest.

### Set up the focus scan

1. Take an image that shows a small feature or a sharp edge.
2. Set **Scan type** to `Focus`. A red line appears on the image.
3. Drag the line across the feature. You can also type its **Length**, **Angle** and **Points** under **Line** in Acquisition controls. Lost the line? Press **Draw line on image**.
4. Under **Focus Z** in Acquisition controls, press **Set center to current**. Then choose a **Range** for the zone plate. If you have no value from the staff, start with a wide range and repeat with a narrower one.
5. Press **Begin scan**.

### Read the result and apply it

Across is the position along your line. Down is the position of the zone plate. Details are narrow and sharp at the best focus, and spread out above and below it. In this picture, the two thin dark lines are sharpest near the middle, where the yellow cursor is.

1. Click at the height where the details are sharpest. Only the height of your click matters.
2. Press **Focus to cursor**. This moves the zone plate there, saves the new focus calibration and takes you back to Image.
3. Take a new image to check.

Always finish with **Focus to cursor**. After the scan, the zone plate is left at the end of its range, not at the best focus. The **move to best focus** box only acts before the scan starts.

If the correction is larger than 100 µm, the dashboard asks you to confirm. Cancel and ask the beamline staff unless you expected a change that big.

## Collect a line spectrum

A line spectrum measures one line on the sample at many energies. It is much faster than a stack, and a good choice when a single line crosses everything you care about.

1. Take an image of the area.
2. Set **Scan type** to `Line Spectrum`. A red line appears on the image.
3. Drag the line across the features you want. Include some empty area, which you will need as a reference.
4. Open the **Energy** tab and fill in the energy regions, as for a stack.
5. Press **Begin scan**.

In the result, one direction is the position along the line and the other is the energy. During this scan the percentage can reach 100% too early, so go by the count of energies in Scan progress.

## Watch or cancel a scan

**Scan progress** shows the region and energy being measured, the lines done, and the elapsed and estimated time.

- **Cancel:** while a scan runs, **Begin scan** becomes a red **Cancel scan** button. Press it to stop. What has been measured so far is kept.
- **Pause:** there is no pause button. If you cancel, you have to start the scan again.
- **Close the dashboard:** this does not stop the scan. Open the dashboard again and it reconnects.

A scan started by a script or by the assistant shows up here too, and you can cancel it in the same way.

The percentage may stop at 99% on a scan that has finished. `Scan completed` at the bottom left tells you that it is done.

## Move a motor

Motors are sorted into groups, such as **Beamline**, **Microscope** and **Main**. The large number is where the motor is now. It turns orange while the motor is moving.

- **Go to a position:** in **Move mode**, type the position in the box and press **Move** in the same row.
- **Nudge by a small amount:** click **Move mode** so that it reads **Jog mode**. Type a step size, then press **−** or **+**.

Before you press Move:

- **Check the box.** It doesn't follow the motor, so it can still hold an old number.
- **Know how to stop.** **Stop all** does not work in version 1.2.0. Find out from the staff how to stop a motor on your instrument before you move anything large.
- **Leave `OSA_Z` alone.** Moving it can damage the microscope. Leave any other motor you don't recognize to the staff too.

The dashboard refuses a move that is outside a motor's limits.

### See where a motor has been

Press **Motor panel** to plot a motor's position live, or to load its history for a day. This is useful when you suspect that something drifted or was moved.

## Repeat a scan while changing one motor

A loop repeats your scan at several positions of one motor, for example a series of sample angles.

1. Set up and test the scan once.
2. In **Acquisition controls**, under **Loop sequence**, choose the **Motor**.
3. Set **Center**, **Range** and **Points**. Both ends of the range are included.
4. Tick **Execute Loop Scan**.
5. Press **Begin scan**.
6. Untick **Execute Loop Scan** afterwards, or your next scan will loop too.

Preview never loops. Check with the staff that the motor is safe to move over the whole range.

## Other scan types

The **Scan type** list may also hold these. They are mostly used by staff to align the microscope.

- **Single Motor:** moves one motor and plots the signal.
- **Double Motor:** makes an image by moving any two motors.
- **OSA Image** and **OSA Focus:** align the order sorting aperture, a small pinhole between the zone plate and the sample.
- **Ptychography:** records a diffraction pattern at every point for higher resolution. It needs a camera and special processing, so plan it with the staff.

Your list depends on how your instrument is set up.

## Where your data is saved

Every scan is saved automatically as one `.stxm` file, in a folder for the day. You don't need to press Save.

File names are made of a prefix, the date and a counter. For example, in `TEST_270101006.stxm`, `TEST` is the prefix, `270101` is 1 January 2027, and `006` is the scan's number for that day, counting from `000`.

The file holds the images at every energy, your sample name and comment, and the motor positions. Ask the staff how to copy your data home.

## Find and view earlier scans

1. Open the **Browser** tab.
2. Pick the date and press **Load**. A small picture of each scan appears.
3. To shorten the list, type a scan type in **Filter**, such as `focus`.
4. Click a picture to view it. Its details are listed on the right.
5. For a stack, drag the slider under the image to step through the energies.

Press **Refresh** to see scans made since you loaded the day. Use **Browse…** to open data kept in another folder.

### Repeat an earlier scan

Select the scan and press **Send to Acquisition**. Its area, energies and dwell are copied into Scan definition. Check them, then press **Begin scan**. Nothing starts by itself.

### See where your scans were on the sample

1. Click the overview image to show it.
2. Right-click the other scans you want to place on it.
3. Press **Map Selected**. Each scan is outlined on the overview. **Clear Map** removes the outlines.

## Get spectra from a stack

The raw signal depends on the beam as well as the sample. Optical density (OD) removes the beam's part by comparing each point with an empty area, called I0.

1. In the **Browser**, select your stack and press **Send to Analysis**. Or press **Open Stack** in the **Analysis** tab.
2. Under **ROI type**, choose `I0`.
3. Tick **Draw ROI** and drag a loop around an empty part of the image, with no sample in it.
4. Tick **Optical Density**. The image flips: what absorbs is now bright. The ROI type changes to `Spectrum`.
5. Drag a loop around each feature you want. Each one gets its own color and its own curve in **OD vs Energy**.

Use the scale under the image to step through the energies. **Delete ROI** removes a region, and **Reset** returns to the original stack. Your data file isn't changed.

### Auto Process

**Auto Process** cleans up noise, lines up the images and converts to optical density in one press. Check the result every time. On a noisy test stack it lined up the images wrongly and cut off part of the picture. If that happens, press **Reset** and follow the steps above.

## Make a chemical map

A map shows where each kind of material is, based on its spectrum.

1. Follow [Get spectra from a stack](#get-spectra-from-a-stack) and draw two or three `Spectrum` regions, one on each material.
2. Press **Map**. Each material gets a color.

With a stack of only two energies, **Map** shows the difference between them instead. This is a quick way to find one element: take one energy just below its absorption edge and one on the peak.

The map is only as good as the regions you drew. Choose areas you are confident are one material, and not too thick.

## Save your analysis

- **Save PNG:** a picture for a talk or a logbook.
- **Save Data:** the processed images and spectra, for other programs.
- **Add to Log:** sends what you choose to your logbook.

The **Filtering**, **Registration**, **PCA** and **NNMF** tabs hold more advanced tools. Filtering and Registration each have their own **Undo**. Use **Registration** when features shift from one energy to the next. Use **Line Spectrum** for data from a line spectrum scan.

## Keep a logbook

The logbook is on the right of the **Agent** tab. It works even when the assistant is switched off.

1. Press **New** to start a logbook, or **Open** to continue one.
2. Type a note in the box at the bottom and press **Add**. Use **Compose…** for a longer one. You can edit or delete an entry later, and drop pictures in.
3. From the **Browser**, type a comment on a scan and press **Add to log**.
4. From **Analysis**, press **Add to Log**.
5. Press **Export** to make a PDF to take home.

Open your logbook before you add scans to it. With none open, the scan goes into a separate logbook in that day's data folder.

## Ask the assistant

The left side of the **Agent** tab is an assistant that you can write to in plain language. Ask it how to do something, such as "How do I focus?", or give it a task, such as "Take a 10 micron image at the current position". Staff have to switch it on. When it is off, or can't be reached, a question gets the part of this guide that fits best.

- **Questions:** it explains and doesn't do it. If it wants to move or scan something in reply to a question, it has to show you a card with **Approve & proceed** and **Decline** first.
- **Tasks:** in User mode, pick a proposal first. Until you do, the button reads **Ask** and you can only ask questions. Read what it plans to do before you approve it.
- **While it works:** the button reads **Stop**. You can still type a question and press Enter, and the task carries on.
- **Stop:** this ends the assistant's task, but a scan it has already started keeps running. To stop that too, press **Cancel scan** in the **Acquisition** tab.
- **New topic:** starts a fresh conversation.

It works on the real instrument, so check its plan as you would your own.

## Look at scripts

Scripts run a series of scans without anyone at the keyboard. In User mode you can read them but not change or run them.

If you need the same sequence many times, ask the beamline staff to set up a script with you. While a script runs, **Begin scan** is locked.

## Troubleshooting

| What you see | Likely reason | What to do |
|---|---|---|
| **Begin scan** is grey | No proposal is selected in User mode | Pick one at the bottom left of the Acquisition tab |
| The proposal list is empty | The dashboard can't get the list of experiments | Ask the staff |
| **Begin scan** is grey with a proposal selected | A script is running | Wait for it to finish, or look at the Scripts tab |
| The server light is red | The server stopped or the network is down | Wait a minute. It reconnects by itself when the server is back. If it stays red, tell the staff |
| The server light has been red since you started the dashboard | It did not find the server. The numbers and images on screen are examples, and a scan you start is not real | Click `stxmserver` and check the address with the staff |
| `Scan error` appears in a window | Something in the scan settings isn't allowed | Read the message, correct that setting and press Begin scan again |
| The image is blurred | Out of focus, or the step is too large for the detail | Run a focus scan. Then try a smaller step |
| The image is flat or only noise | Shutter closed, no beam, or an empty area | Check that Shutter is `Auto`, look at the Live detector and the facility's status, then scan a larger area |
| The image is all black or all white | The brightness handles are off | Drag the handles on the bar to the right of the image |
| The energy in the file is wrong | The scan started while the energy was still moving | Wait for the number to stop, then scan again |
| The next image is at an odd energy | The last stack left the energy at its final value | Move **Energy** back before you scan |
| **Velocity** is red | The stage would have to move too fast | Use a longer dwell or a smaller step |
| A motor refuses to move | The position is outside its limits. A message shows briefly at the bottom left | Check the number and its sign |
| A motor went to an old position | The box still held an earlier number | Type the value again before each Move |
| One scan turned into many | **Execute Loop Scan** is still ticked | Cancel the scan and untick it |
| The Browser says `Not found` | No scans are saved for that date | Check the date, or use **Browse…** |
| The Analysis image stays blank | The stack was sent before the tab had been opened | Keep the Analysis tab open and load the stack again |
| A scan you added to the log isn't in your logbook | No logbook was open, so it went to the one in that day's data folder | Open your logbook in the Agent tab first, then add it again |
| The version at the bottom right is red | The dashboard and the server are different versions | You can keep looking at data, but tell the staff |
| Text keeps appearing in the terminal window | Mostly routine messages | Ignore it unless something has also stopped working. Then show it to the staff |

### When you ask for help

Tell the staff what you were doing, the file name of the scan, and any message at the bottom left of the window. A picture of the whole screen helps most.

## Things on screen to ignore in version 1.2.0

- **Beam current:** a fixed number, not a live reading.
- **Missed triggers:** always shows 0.
- **OD** under the image: always shows a dash. Use the Analysis tab for optical density.
- **Stop all** in the Motors panel: not working yet.
- **Before your first scan:** the image title and progress can show example values.

## Words you will meet

- **Absorption edge:** the energy where an element starts to absorb X-rays much more strongly.
- **Dwell:** the time spent measuring each point, in milliseconds (ms).
- **eV:** electronvolt, the unit of photon energy.
- **I0:** the signal where there is no sample. Said "I zero".
- **Line-out:** a plot of the signal along one line of an image.
- **Optical density (OD):** how strongly the sample absorbs, with the beam's own brightness taken out.
- **OSA:** order sorting aperture, a small pinhole that keeps stray light off the sample.
- **Ptychography:** a method that rebuilds a sharper image from diffraction patterns.
- **ROI:** region of interest, an area you mark on an image.
- **Server:** the program that controls the instrument. The dashboard talks to it.
- **Stack:** the same image taken at many energies.
- **STXM:** scanning transmission X-ray microscope. It moves the sample through a tiny X-ray spot and measures what gets through.
- **Zone plate:** the lens that focuses the X-rays. Moving it along the beam changes the focus.
