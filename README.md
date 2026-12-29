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

# Dependencies 
Ubuntu requires this package to be installed in some cases for PySide6 to function properly.
```
sudo apt install  libxcb-cursor0
```

### Automatically installed by pip

- Numpy
- Scipy
- Scikit-Image
- python-usbtmc
- pylibftdi
- pyvisa-py
- pyepics
- pyserial
- pyzmq
- matplotlib
- pyside6 = 6.8.2
- pyqtgraph
- pyqtdarktheme
- python-dotenv
- PIPython

# Environment setup and installation using miniconda3 and pip
- On both Windows, Mac or LInux install [miniconda3](https://docs.conda.io/en/latest/miniconda.html) and activate the base environment
- Create a conda environment with Python version <=3.12
```
conda create -n [my_env_name] python=3.12
conda activate [my_env_name]
```
- Clone pystxmcontrol and install
```
git clone https://[username]@bitbucket.org/dashapiro/pystxmcontrol.git
cd pystxmcontrol
pip install .
```

# Running pystxmcontrol
**On the server computer**, create its configuration once, using the account that runs the server:
```
sudo install -d -o $USER /etc/stxm
stxmserver --init-config
```
`/etc/stxm` belongs to the instrument: installing or upgrading never touches it, and `--init-config` only creates files that are missing. Set `PYSTXM_CFG_DIR` to keep it somewhere else. (On Windows it is `%PROGRAMDATA%\stxm`.)
- edit `main.json`
  - `server/stxm_address`: `127.0.0.1` for local use only, or this computer's IP address to allow dashboards on other computers
  - `server/data_dir`: an existing folder for the data
- edit `motor.json` as needed for your motor system. This is described further in the documentation.
- run `stxmserver`

**The dashboard** (`stxmcontrol`) needs no configuration files, only the server's address. It gets everything else from the server.
- On the server computer it connects by itself.
- On another computer it asks for the address at the first start and remembers it. To change it, click "stxmserver" in the header.
- `stxmcontrol --server HOST[:PORT]` uses another server for one run. `stxmbrowser` and `stxmscripts` accept it too.
- The task agent runs in the dashboard, with its settings from the server. Its API key is not in those settings: set the environment variable named by `task_agent/provider/api_key_env` on the computer running the dashboard.

The staff password is held by the server, so it is the same on every dashboard.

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
Up to 1.1 the configuration was inside the Python environment, and **pip deletes it** when upgrading. Copy it first, from the updated clone, with the server's Python environment active:
```
sudo install -d -o $USER /etc/stxm
python pystxmcontrol/config_paths.py init
sudo install -d -o $USER /var/log/stxm
pip install .
```
`pip install .` refuses to continue if this was forgotten. Tools that build in a separate environment, such as uv, do not get that check.

On a computer that only runs the dashboard the old files are not needed: use `PYSTXM_DISCARD_CONFIG=1 pip install .` there.

To go back to 1.1, install it, then copy the files from `/etc/stxm` to `[path_to_conda_env]/pystxmcontrol_cfg`.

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
