pystxmcontrol can be driven from Python scripts. A script connects to the running
server, edits a working scan definition, moves motors and runs scans. That is enough
for tilt series, polarization pairs, energy loops or any acquisition the GUI doesn't
offer directly.

You can write and run scripts in two places:

* **the dashboard's Scripts tab**, an editor with a function library, live output and a
  Stop button (see *The Scripts tab* below);
* **any Python session or terminal**, using the same `scripter` client.

Scripts are ordinary Python files, so the same file runs in both places.

# A first script

```python
from pystxmcontrol.controller.scripter import scripter

S = scripter()   # connects to the server

S.update_scan(
    scan_type="Image", x_motor="SampleX", y_motor="SampleY",
    x_center=0.0, x_range=5.0, x_points=100,
    y_center=0.0, y_range=5.0, y_points=100,
    energy_start=700.0, energy_stop=700.0, energy_points=1,
    dwell=1.0,
    daq_list=["default"],
)

file_name = S.stxm_scan()   # blocks until the scan finishes
print(file_name)
```

Units throughout: positions and ranges in µm, energies in eV, dwell times in ms.

# Connecting

`scripter(host=None, port=None, timeout=30000)` opens a connection to the server's
command port.

* `host` defaults to the `PYSTXM_HOST` environment variable, otherwise `127.0.0.1`.
* `port` defaults to `PYSTXM_PORT`, otherwise `9999`.
* `timeout` is how many milliseconds to wait for each reply.

A script started from the Scripts tab has `PYSTXM_HOST`/`PYSTXM_PORT` set to the
server the dashboard is connected to, so a plain `scripter()` reaches it. From a
terminal on another machine, pass the address yourself:
`scripter(host="131.243.191.90", port=9999)`.

The server's configuration (motors, scan types, detectors) is fetched on first use. Call
`S.help()` to print the working scan definition and what is available.

# The working scan definition

The scripter keeps one scan definition, `S.scan`. It starts from the defaults and
every scan method uses it. `update_scan(**fields)` changes only the fields you pass, so
a script sets up the scan once and then varies one or two things in a loop:

```python
S.update_scan(dwell=2.0)                                   # everything else unchanged
S.update_scan(energy_start=710, energy_stop=710, energy_points=1)
```

An unknown field name or an invalid value raises `ValueError` and leaves the
definition unchanged. Called with no arguments, `update_scan()` returns the current
definition as text.

| Field | Meaning |
|---|---|
| `scan_type` | A scan type from the server config: `"Image"`, `"Focus"`, `"Line Spectrum"`, `"Ptychography Image"`, … (see `S.SCANS` or `S.help()`) |
| `x_motor`, `y_motor`, `z_motor` | Motors for the scan axes |
| `x_center`, `x_range`, `x_points` (and `y_…`, `z_…`) | The scan field |
| `energy_start`, `energy_stop`, `energy_points` | One evenly spaced energy region |
| `energy_list` | Explicit list of energies; overrides start/stop/points |
| `energy_regions` | List of `{"start", "stop", "n_energies", "dwell"}` dicts, each with its own dwell; overrides the other energy fields |
| `dwell` | Dwell time per point (ms) |
| `daq_list` | Detectors to record, e.g. `["default"]` |
| `proposal`, `experimenters`, `sample_description`, `comment` | Metadata written to the file |
| `spiral`, `autofocus`, `defocus`, `double_exposure`, `loop_scan`, `retract`, `tiled`, `coarse_only` | True/False flags |

# Scripter reference

## Motors and detectors

| Method | Does |
|---|---|
| `S.move_motor(axis, pos)` | Move a motor and wait for the reply. Raises `ValueError` for an unknown motor, `RuntimeError` if the move fails. |
| `S.get_motor_position(motor)` | The motor's current position. |
| `S.read_daq(daq, dwell, shutter=True)` | Count on detector `daq` for `dwell` ms and return the data. `shutter=False` keeps the shutter closed. |
| `S.start_monitor()` / `S.stop_monitor()` | Resume / pause the server's idle detector monitor. |

## Scans

Every scan method submits the scan, prints `Scan started: <type> -> <file>`, waits for
the scan to finish, prints `Scan finished: <file> (<n> s)`, and returns the data file
name.

| Method | Does |
|---|---|
| `S.stxm_scan()` | Run the working definition, any scan type in the server config. The geometry is built exactly as the GUI builds it. |
| `S.ptychography_scan()` | Run the working definition's field as a `"Ptychography Image"` scan on SampleX/SampleY. `S.scan` itself is not changed. |
| `S.multi_region_stxm_scan(regions, pixel_size=None)` | One scan over several fields. `regions` is a list of `(x_start, x_stop, y_start, y_stop)` tuples in µm. `pixel_size` defaults to `x_range / x_points`. |
| `S.multi_region_ptychography_scan(regions, pixel_size=None)` | The same, as a ptychography scan. |
| `S.cancel()` | Cancel the running scan. Returns False if nothing was running. |
| `S.toggle_pause()` | Pause the running scan, or resume it. The server doesn't report whether it is paused, so keep track yourself. |

## Server state

| Method | Does |
|---|---|
| `S.get_config()` | Fetch `[MOTORS, SCANS, POSITIONS, DAQS, CONFIG]` and also store each on the scripter (`S.MOTORS`, …). |
| `S.get_status()` | The server's raw status reply. |
| `S.is_scanning()` | True while a scan runs. |
| `S.help()` | Print the scan definition, motors with positions, scan types and detectors. |
| `S.send(message)` | Send a raw command dict, for anything the methods above don't cover. |

## When something goes wrong

A failure raises an exception instead of returning a flag. The script then stops at
the first problem and doesn't carry on, for example scanning at the wrong angle after a
move failed.

| Exception | Raised when |
|---|---|
| `ScanRejected` | The server refused the scan, normally because one is already running. |
| `ScanFailed` | The scan started but ended with an error on the server. |
| `ScanCancelled` | Another client (the GUI, the agent) cancelled the scan while it ran. |
| `ValueError` | Unknown motor, scan type or scan field, or an invalid value. |
| `RuntimeError` | A motor move failed. |
| `TimeoutError` / `ConnectionError` | No reply within `timeout`, or another socket failure. The connection is rebuilt, so the scripter is still usable afterwards. |

`ScanRejected`, `ScanFailed` and `ScanCancelled` are importable from
`pystxmcontrol.controller.scripter`. To keep a series going past one bad scan, catch
the exception yourself:

```python
from pystxmcontrol.controller.scripter import scripter, ScanFailed

for angle in angles:
    S.move_motor("CoarseR", float(angle))
    try:
        S.stxm_scan()
    except ScanFailed as e:
        print(f"Skipping {angle}: {e}")
```

Interrupting a script (Ctrl-C, or Stop in the Scripts tab) while it waits for a scan
cancels that scan on the server before the script exits.

# Examples

## Tomography tilt series

```python
import numpy as np
from pystxmcontrol.controller.scripter import scripter

S = scripter()
S.update_scan(scan_type="Image",
              x_center=0.0, x_range=5.0, x_points=100,
              y_center=0.0, y_range=5.0, y_points=100,
              energy_start=700.0, energy_stop=700.0, energy_points=1,
              dwell=1.0)

files = []
for angle in np.linspace(-60.0, 60.0, 13):
    print(f"Rotating to {angle:.1f} deg")
    S.move_motor("CoarseR", float(angle))
    files.append(S.stxm_scan())

S.move_motor("CoarseR", 0.0)
print("Done:", files)
```

## XMCD: both polarizations at two energies

```python
S.update_scan(energy_start=700.0, energy_stop=710.0, energy_points=2, dwell=2.0)
for polarization in (-1, 1):
    S.move_motor("POLARIZATION", polarization)
    print(S.stxm_scan())
```

## Energy regions with different dwells

```python
S.update_scan(energy_regions=[
    {"start": 690.0, "stop": 700.0, "n_energies": 5,  "dwell": 1.0},
    {"start": 700.5, "stop": 710.0, "n_energies": 20, "dwell": 3.0},
])
S.stxm_scan()
```

## Several fields in one scan

```python
S.update_scan(energy_start=700, energy_stop=700, energy_points=1, dwell=1.0)
S.multi_region_stxm_scan([(0.0, 5.0, 0.0, 5.0), (10.0, 15.0, 0.0, 5.0)],
                         pixel_size=0.05)
```

# The Scripts tab

The dashboard's **Scripts** tab (also available on its own as the `stxmscripts`
command) is an editor and runner for scripter scripts. It has three columns, and the
toolbar's **Scripts** and **Functions** buttons hide or show the two side drawers:

* **Scripts drawer** (left): your scripts folder, plus the read-only examples.
* **Editor** over **Output** (centre).
* **Functions drawer** (right): code you can insert at the cursor.

## User and Staff mode

In User mode you can open and read scripts, and stop a running script. Editing,
running, and making or changing snippets need **Staff mode**, the same switch that
unlocks staff controls elsewhere in the dashboard.

## Where scripts live

Click **Choose folder…** in the Scripts drawer. The choice applies to you on this
computer only, and is remembered. **Use server's** goes back to the instrument's default,
which is `scripts_dir` in the `gui` section of the server's `main.json`:

```json
"gui": {
    "scripts_dir": "~/stxm_scripts"
}
```

`~` and environment variables are expanded, on the computer running the dashboard. The folder is created on the first save
into it. The **Folder** section of the drawer shows the folder as a tree: sub-folders
first, then its `.py` files. Click a sub-folder's arrow (or double-click it) to open it,
and double-click a script to open it in the editor. Open sub-folders stay open and update
as files are added. The `snippets/` and `agent/` folders aren't shown in the tree, since
they appear in the Functions drawer and under **Agent drafts**. **Save As…** and
**Open…** start in the folder selected in the drawer, or beside the script you are
editing. With no folder set, the drawer says so and you can still use
**Save As…** to save anywhere.

The **Examples** section holds scripts shipped with pystxmcontrol (an image scan, a
rotation series and an XMCD pair). Opening one gives an untitled copy, so the original
is never changed.

## Scripts written by the agent

Ask the dashboard's agent for a script (for example "write me a script for a tilt series
from -60° to 60° in 5° steps at 708 eV") and it writes one for you. It checks the script
against the instrument's configuration first: method names, scan fields, motor names
and motor limits. It then saves the script to `<scripts_dir>/agent/`, where it appears
in the Scripts drawer under **Agent drafts** and opens in the editor. If you have unsaved
changes or a script is running, the draft is listed but not opened.

The agent never runs scripts. Read the draft, change it if needed, and run it yourself.
To keep a draft with your own scripts, use **Save As…**. Without a scripts
folder, the agent gives you the script in its reply instead.

Claude Code, or any other client of the pystxmcontrol MCP server, follows the same
steps with the same guide and checker (`get_scripting_guide`, `check_script`). It writes
the file itself into `agent/` in the scripts folder; the Docker deployment starts it in
the mounted scripts folder, so that is `./agent/`. Where it can't reach the folder, it
gives you the script in its reply.

## Editing

The editor header has **New**, **Open…**, **Save** and **Save As…**. A new script
starts with the import-and-connect lines. The editor highlights Python syntax, shows
line numbers and handles indentation: Tab and Shift+Tab indent or dedent the selected
lines, Enter keeps the indent (and adds one after a `:`), and Backspace removes a whole
indent step.

| Shortcut | Action |
|---|---|
| Ctrl+S | Save |
| Ctrl+R | Save and run |
| Ctrl+/ | Comment or uncomment the selected lines |
| Ctrl+F | Find in the script, starting with the selected text if there is any |
| Enter or F3 | Next match (Enter while typing in the find bar) |
| Shift+Enter or Shift+F3 | Previous match |
| Esc | Close the find bar |

The find bar highlights every match and wraps around at the ends of the script. It
ignores case unless **Match case** is ticked. It also works in User mode.

## Running

**▶ Run** saves the script, checks its syntax and starts it. A syntax error is
reported in the output pane with its line number, the cursor jumps to it, and the
script isn't run.

A script runs in its own Python process, in the script's folder, pointed at the
dashboard's server. A crashing or hung script therefore can't take the GUI down, and
its output (prints and tracebacks) streams into the **Output** pane as it happens. The
toolbar shows the run state and the elapsed time. While a script runs, the dashboard
locks Begin/Preview scan and the agent so nothing competes with it, and the tab button
reads **Scripts ●**.

* **■ Stop** interrupts the script, as Ctrl-C would. The scripter cancels the scan it
  is waiting on and the script exits. The state then reads **Stopped**.
* If the script doesn't exit, the button becomes **✕ Abort**. Abort kills the process
  and cancels the scan on the server itself, since a killed script can't.

When the script ends, the run is logged in the dashboard's activity log as
**Finished**, **Stopped**, **Aborted** or **Failed** (with the exit code). Closing the
dashboard while a script runs asks before aborting it, and unsaved changes are offered
for saving.

## The Functions drawer

The drawer lists code you can insert at the cursor. Select an entry to see its
signature, description and the exact code it inserts. Double-click it, or press
**Insert**, to insert it. If the cursor sits in the middle of a line, the code goes on
a new line below at the same indentation, and multi-line code is indented to match.
The filter box at the top narrows the list, and **↻** reloads the motor positions and
the scan definition.

The groups, top to bottom:

| Group | Contents |
|---|---|
| **My snippets** | Your own snippets (see below). |
| **Snippets** | Ready-made building blocks: connect, a full scan definition, run the scan, energy loop, rotation series, polarization pair, repeat, read a detector, wait. |
| **Scripter** | Every public `scripter` method, with its docstring. |
| **Rotation imaging** | Functions from `pystxmcontrol.utils.rotation.imaging`: OD and amplitude images, despiking, spiral cropping, cross-correlation shifts, masking and centring. |
| **Rotation orbit** | Functions from `pystxmcontrol.utils.rotation.orbit` for the non-eucentric rotation model (`basis`, `predict`, `fit_global`, `auto_small_terms`, `fit_from_anchors`), plus the methods of the `OrbitFit` that `fit_from_anchors` returns (`fit.predict`, `fit.predict_sigma`, `fit.summary`). |
| **Motors** | One move per motor, with the motor's current position filled in. |

Some entries are rebuilt when you insert them, so they reflect the current state:

* **New STXM scan definition** inserts an `S.update_scan(...)` call that spells out
  every field, filled from the Acquisition tab's current scan when the dashboard has
  one, otherwise from the defaults.
* **Motors** entries insert the motor's position at the moment you insert them.

The rotation entries insert a call with the required arguments named by parameter,
e.g. `dy, dx, confidence = imaging.cc_shift(ref, mov)`. Each group's first entry,
**import**, inserts the import line those calls need.

## Your own snippets

Your snippets are `.py` files in `<scripts_dir>/snippets` and appear under
**My snippets**:

* the file name is the title (`_` shows as a space);
* a leading docstring, or a leading block of `#` comment lines, is the description;
* the rest of the file is the code that is inserted. It doesn't need to be valid on
  its own (a loop body is fine).

```python
"""Move to the sample, refocus, and take a quick overview image."""
S.move_motor("CoarseX", 1250.0)
S.move_motor("CoarseY", -340.0)
S.update_scan(scan_type="Image", x_range=50.0, x_points=100,
              y_range=50.0, y_points=100, dwell=0.5)
S.stxm_scan()
```

To make one from the editor, select some lines and press **New snippet…**, then give it
a title and an optional description. **Edit** opens the selected snippet's file in the
editor and **Delete** removes it. Files added, changed or removed in the folder by other
means are picked up automatically.

# For developers: changing the built-in entries

The drawer's contents are defined in `pystxmcontrol/gui/dashboard/script_library.py`,
which has no Qt dependency and is unit-tested in `tests/test_script_library.py`.
`ScriptApp._build_entries` in `script_app.py` assembles the groups in order.

* **Snippets**: edit the list in `convenience_snippets()`. Each entry is
  `e(key, title, doc, code)`.
* **Scripter**: generated from the `scripter` class. A method whose generated call
  isn't useful gets example code in `_METHOD_SNIPPETS`.
* **A module's functions**: `module_functions(module, alias, group, results)` makes an
  import entry plus one entry per public function defined in the module. Functions it
  imports from elsewhere are skipped. `results` names what each call assigns to (the
  default is `result`).
* **A class's methods**: `method_entries(cls, instance, group, results)` does the same
  for methods called on a variable named `instance`.

New public functions in `utils/rotation/imaging.py` or `orbit.py` appear in the drawer
without any change here. To name what a new function's call assigns to, add it to
`_IMAGING_RESULTS` or `_ORBIT_RESULTS`. To add another module, write a small wrapper
like `rotation_imaging_functions()` and add a line for it in `_build_entries`.

Scripts are launched as
`python -u -m pystxmcontrol.controller.script_runner script.py`, which also works from
a terminal. It restores normal Ctrl-C handling, trims its own frames from tracebacks,
and exits with 0 (finished), 1 (raised an exception) or 130 (interrupted).
