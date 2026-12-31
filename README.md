# pystxmcontrol

pystxmcontrol includes a GUI (with underlying client), server which executes various functions controlling hardware devices and several device drivers common to scanning microscopes at the Advanced Light Source. Devices which do not have currently supported drivers can be accessed via EPICS by implementing a pseudo driver providing the correct MOTOR interface.

# Main features
- Rich graphical interface for scan definition and data visualization
- Separation of graphical interface and control layer.  Scans can proceed without the GUI or by script
- ZMQ interface to imaging detectors or analysis pipelines for live visualization
- Hardware controlled piezo trajectories for fast scanning
- Low scan overhead
- Microsecond shutter timing and synchronization using an Arduino Due microcontroller
- Full integration of ptychography scanning
- Logging of motor positions, moves and scans

# Currently supported devices
- [Mad City Labs](https://www.madcitylabs.com/nanodrive.html) Nano-Drive controller
- [nPoint](https://npoint.com/) LC.400 piezo controller
- [Newport XPS](https://www.newport.com/c/xps-universal-multi-axis-motion-controller) motor controller
- Keysight 53230A frequency counter
- Keysight A33500B arbitrary waveform generator
- Keysight U2356A multi-channel ADC
- [Measurement Computing USB-1808X](https://www.mccdaq.com/usb-data-acquisition/USB-1808-Series.aspx) multifunction DAQ (counter or ADC input)
- SmarAct MCS/MCS2 controlled stages
- Xeryon controlled stages
- Arduino Due
- Micronix MMC controller
- PI E-712 controller
- Quantum Detectors Xpress 3
- Aerotech XR3
- [Galil](https://www.galil.com/) motion controllers (speed scaling and homing not yet checked on hardware)

# Dependencies 
Ubuntu requires this package to be installed in some cases for PySide6 to function properly.
```
sudo apt install  libxcb-cursor0
```

The Python packages are listed in `pyproject.toml`. `uv.lock` records the exact version of each one that this release was tested with, so every instrument gets the same set.

# Installation
Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:
```
git clone https://[username]@bitbucket.org/dashapiro/pystxmcontrol.git
cd pystxmcontrol
uv sync --locked --inexact --python 3.12
```
This creates a Python environment in the folder `.venv`, with pystxmcontrol running from the clone. `--python 3.12` chooses its Python version: 3.12 to 3.14 work, and uv downloads it if needed. On Ubuntu 20.04, use 3.12 or 3.13: PySide6 for Python 3.14 needs a newer system.

### Dashboard only
A computer that only runs the dashboard (or `stxmbrowser`, `stxmanalysis`, `stxmscripts`) does not need the hardware packages or the vendor packages below. Leave them out with
```
uv sync --locked --inexact --python 3.12 --no-group hardware
```
and give `--no-group hardware` again when updating. With pip it is `pip install .`, see below. `stxmserver` will not start on such a computer; to add the hardware packages later, run the normal `uv sync` command above.

### Starting the programs from a new terminal
The commands (`stxmserver`, `stxmcontrol`, ...) are in `.venv/bin`. Either activate the environment in each terminal, as with `conda activate` but by its path:
```
source [path_to_pystxmcontrol]/.venv/bin/activate          # Windows: .venv\Scripts\activate
```
or, on Linux, link the commands once, so that they work in every terminal without activating anything:
```
mkdir -p ~/.local/bin
ln -s [full_path_to_pystxmcontrol]/.venv/bin/stxm* ~/.local/bin/
```
The links need the full path, and `~/.local/bin` must be on your `PATH` (on Ubuntu it is, from the next login after it is created). If an older conda environment with pystxmcontrol is active, its commands may be found first: `which stxmserver` shows which one will run.

### Packages that are not in the lock
Install these once, into the same environment:
- `stxmkit-core`, which reads scan files, from a clone of its (private) repository: `uv pip install --python .venv [path_to_stxmkit-core]`
- SmarAct, Aerotech, Galil and Measurement Computing devices require the manufacturer's own SDK, including its Python package (`smaract`, `automation1`, `gclib` 2.x, `uldaq`). Get these from the manufacturer and follow their instructions; pystxmcontrol does not provide or support their installation.

Two options matter here:
- `--inexact` keeps those packages. **Without it `uv sync` removes them**, and their devices stop working at the next server start.
- `--python .venv` in `uv pip install` says which environment to install into (in `uv sync` above, the same option chose a Python version). Without it, `uv pip` installs into the active conda environment if there is one.

### Updating
```
git pull
uv sync --locked --inexact
```
then restart the server. To go back, `git checkout` the earlier version and run the same `uv sync`.

### Changing the locked versions
Installing never changes `uv.lock`. To do that deliberately, run `uv lock` after editing the dependencies in `pyproject.toml`, `uv lock --upgrade-package NAME` for one package, or `uv lock --upgrade` for all. Then run the tests and commit `uv.lock`.

### Installing with pip
pip still works, for example in a conda environment, but installs whatever versions are newest that day:
```
pip install '.[hardware]'          # the server, with or without the dashboard
pip install .                      # the dashboard only
```

# Running pystxmcontrol
**On the server computer**, create its configuration once, using the account that runs the server:
```
sudo install -d -o $USER /etc/stxm
stxmserver --init-config
```
`/etc/stxm` belongs to the instrument: installing or upgrading never touches it, and `--init-config` only creates files that are missing. Set `PYSTXM_CFG_DIR` to keep it somewhere else. (On Windows it is `%PROGRAMDATA%\stxm`.)
- edit `main.json`
  - `server/stxm_address`: `127.0.0.1` for local use only, or this computer's IP address to allow dashboards on other computers (`0.0.0.0` listens on all of its addresses). **Use a firewall to restrict which computers can reach the server's ports** (`command_port` 9999 and `stxm_data_port` 9998): the server does not check who connects, and anyone who can reach the command port can operate the instrument
  - `server/data_dir`: an existing folder for the data
- edit `motor.json` as needed for your motor system. This is described further in the documentation.
- run `stxmserver`

**The dashboard** (`stxmcontrol`) needs no configuration files, only the server's address. It gets everything else from the server.
- On the server computer it connects by itself.
- On another computer it asks for the address at the first start and remembers it. To change it, click "stxmserver" in the header.
- `stxmcontrol --server HOST[:PORT]` uses another server for one run. `stxmbrowser` and `stxmscripts` accept it too.
- The task agent runs in the dashboard, with its settings from the server. Its API key is not in those settings: set the environment variable named by `task_agent/provider/api_key_env` on the computer running the dashboard.

The staff password is held by the server, so it is the same on every dashboard.

# Stopping the server
Press Ctrl-C once. A running scan is cancelled and its file completed, which can take up to 30 seconds, and then the shutter is closed, also if it was set to stay open. Pressing Ctrl-C again skips waiting for the scan. `kill` and closing the terminal do the same, but `kill -9` ends the server at once and can leave the shutter open. `errors.log` says so if closing the shutter failed.

# Running as a service
As a service, `stxmserver` starts with the computer and doesn't need a terminal. First make sure that it runs normally from a terminal. Then copy the service file, and set the account, the path to `stxmserver`, and anything the vendors' libraries need:
```
sudo cp packaging/stxmserver.service /etc/systemd/system/
sudo nano /etc/systemd/system/stxmserver.service
sudo systemctl daemon-reload
sudo systemctl enable --now stxmserver
```
- `sudo systemctl stop stxmserver` and `restart` end a scan and close the shutter as Ctrl-C does. `systemctl status stxmserver` shows whether it runs; the log files are the same as always.
- **Some stages home when the server starts**, which now also happens when the computer is switched on. For the same reason the service is not started again by itself after a crash.
- Don't start another `stxmserver` in a terminal while the service runs.

# Log files
Create the folder on the server computer once, using the account that runs the server:
```
sudo install -d -o $USER /var/log/stxm
```
| File | Contents |
|---|---|
| `errors.log` | warnings and errors only: **look here first** |
| `server.log` | everything, including what the drivers print |
| `crash.log` | written if a vendor library crashes the whole server |

Each line gives the time, the module and, during a scan, the scan's name. New files start at midnight and 30 days are kept, as `server.log.2026-12-29`. To watch problems as they happen, use `tail -F /var/log/stxm/errors.log`. To see everything about one scan, use `grep NS_261229003 /var/log/stxm/server.log*`.

- A server started with `--simulation 1` writes `simulation.log` and `simulation-errors.log` instead.
- Without the folder the server still runs, and says at startup where it is logging. `PYSTXM_LOG_DIR` selects another folder; give each server its own if two run on one computer.
- `PYSTXM_LOG_LEVEL=DEBUG` adds detail.

Moves, scans and commands are also recorded in the operations database in the data folder.

# Upgrading a server from 1.1 or earlier
Up to 1.1 the configuration was inside the Python environment. Copy it out first, from the updated clone, **with the server's old Python environment active**:
```
sudo install -d -o $USER /etc/stxm
python pystxmcontrol/config_paths.py init
sudo install -d -o $USER /var/log/stxm
```
Then install 1.2 as described under Installation, including the packages that are not in the lock. It goes in a new environment, so the old one stays as it was.

If you upgrade the old environment instead, **that deletes the configuration in it**. `pip install .` refuses to continue if it was not copied first. uv does not get that check. On a computer that only runs the dashboard the old files are not needed: use `PYSTXM_DISCARD_CONFIG=1 pip install .` there.

If `git pull` complains about local changes in `pystxmcontrol.egg-info`, run `git checkout -- pystxmcontrol.egg-info` and pull again. Those files are generated, and are no longer in the repository.

To go back to 1.1, `git checkout v1.1.1` and use the old environment. If you upgraded that environment, install 1.1 in it again and copy the files from `/etc/stxm` to `[path_to_conda_env]/pystxmcontrol_cfg`.

# Which version is running
```
python -m pystxmcontrol.version
```
prints the version on disk and the version the running server reports. They differ when the code has been updated but the server has not been restarted. The dashboard shows its own version and the server's at the bottom right, in red if they differ, and each data file records the version in `entry0/program_name`.

| Version | Meaning |
|---|---|
| `v1.1.0` | exactly that release |
| `v1.1.0-3-gabc1234` | 3 commits after it |
| `...-dirty` | with uncommitted local edits |

In a git clone, run `git fetch --tags` if only a commit is shown.

# Contact us

For questions, bug reports, feature requests, or if you want to collaborate with us, contact dashapiro@lbl.gov

# Copyright Notice

Python STXM Control (pystxmcontrol) Copyright (c) 2025, The Regents of the
University of California, through Lawrence Berkeley National Laboratory (subject to receipt of any required approvals from the U.S. Dept. of Energy). All rights reserved.

If you have questions about your rights to use or distribute this software,
please contact Berkeley Lab's Intellectual Property Office at
IPO@lbl.gov.

NOTICE.  This Software was developed under funding from the U.S. Department
of Energy and the U.S. Government consequently retains certain rights.  As
such, the U.S. Government has been granted for itself and others acting on
its behalf a paid-up, nonexclusive, irrevocable, worldwide license in the
Software to reproduce, distribute copies to the public, prepare derivative 
works, and perform publicly and display publicly, and to permit others to do so.
