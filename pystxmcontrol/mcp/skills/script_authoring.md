---
name: script-authoring
description: Write a checked pystxmcontrol scripter script for the user to run from the dashboard's Scripts tab
---

# Writing a Script for the User

Use this when the user asks for a script, a macro, or an acquisition to run unattended or
repeatedly: a tilt series, an energy or polarization loop, an overnight run. For a single
scan to run now, configure and run the scan directly instead.

## Gather what the script needs
- [ ] Call get_scripting_guide(). It gives the rules, every scripter method, the
      update_scan fields, and this instrument's motors (with move limits), scan types and
      detectors.
- [ ] If the user's own snippets might fit, call get_scripting_guide(section="snippets") and
      reuse them: they encode how this beamline does things.
- [ ] For image analysis inside the script (drift tracking, rotation orbits), call
      get_scripting_guide(section="helpers").
- [ ] Ask the user for anything the request leaves open that changes the acquisition
      (angle range and step, energies, dwell, field of view). Use get_config(section="lastScan")
      for the current scan parameters as a starting point.

## Write and check
- [ ] Write the complete script, starting from
      `from pystxmcontrol.controller.scripter import scripter` and `S = scripter()`.
- [ ] Call check_script(code). Fix every error and check again until it reports ok.
- [ ] Never move OSA_Z, and keep every motor target inside its limits, including values
      computed in loops.

## Hand it over
- [ ] Save it as `agent/<short_name>.py` in the Scripts tab's folder if you can write there.
      In the Docker deployment your working directory is that folder, so write
      `./agent/<short_name>.py`. Start the file with a docstring saying what the script does
      and that the agent wrote it. Do not overwrite the user's scripts outside `agent/`.
- [ ] If you can't write there, give the complete script in a ```python block.
- [ ] Tell the user what it does, roughly how long it will take, and any check_script
      warnings. The dashboard lists the file under "Agent drafts" in the Scripts tab.
- [ ] Never run the script. The user reviews it and runs it from the Scripts tab.
