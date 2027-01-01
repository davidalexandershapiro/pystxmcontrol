# Task Agent

The task agent is a goal-directed instrument controller powered by an
OpenAI-compatible LLM.  Unlike the [Intelligence Module](intelligence.md), which
passively monitors a running scan and reacts to anomalies, the task agent actively
plans and executes multi-step workflows in response to high-level user goals entered
in natural language.

Enable it by setting `task_agent.enabled = true` in `/etc/stxm/main.json`.

---

## Contrast with the Intelligence Module

| | Intelligence Module | Task Agent |
|---|---|---|
| **Role** | Passive monitor | Active controller |
| **Trigger** | Anomaly or operator question | Explicit user goal |
| **LLM calls** | One call per anomaly/question | Iterative tool-use loop |
| **State** | Stateless per call | Persistent conversation history |
| **GUI input** | Single-line query box | Same widget, multi-turn chat |
| **Typical use** | "Why did signal drop?" | "Find a particle and image it at the Fe edge" |

---

## Architecture

```
IntelligenceWidget (GUI)
    │  user types goal / "Stop" / "New Topic"
    │
    ▼
MainController
    │  run_task(goal)
    │
    ▼
TaskAgentThread  (QThread)
    │  runs agent.run() off the Qt main thread
    │  emits: task_agent_status, task_agent_done, task_agent_running
    │
    ▼
TaskAgent.run()
    │
    ├─ append user message to _messages
    │
    └─ loop (max_iterations):
           │
           ├─ LLM call  (OpenAI-compatible API)
           │       model sees: system prompt + full conversation history + tool schemas
           │
           ├─ finish_reason == "tool_calls"?
           │       │
           │       └─ ToolSet.dispatch(name, args)
           │               │
           │               ├─ get_safety_instructions / get_config
           │               ├─ get_motor_position / move_motor
           │               ├─ update_scan / start_scan
           │               ├─ get_scan_status / get_last_scan_stats
           │               ├─ find_particles / start_multiregion_scan
           │               └─ read_daq
           │
           └─ finish_reason == "stop"  →  return final text
```

The loop runs entirely in `TaskAgentThread` so it never blocks the Qt event loop.
Status lines and the final response are delivered back to the GUI via Qt signals.

---

## Components

### TaskAgent (`controller/task_agent/agent.py`)

Owns the conversation history and the LLM client.  One instance persists for the
lifetime of the application; its `_messages` list accumulates across `run()` calls
so multi-turn goals work naturally.

Key methods:

| Method | Purpose |
|--------|---------|
| `run(goal, publish_fn)` | Blocking tool-use loop.  Call in a worker thread. |
| `cancel()` | Sets a threading event; loop exits between LLM calls. |
| `answer_question(question, why)` | Explains the software without being able to act.  Blocking; safe beside a running `run()`.  See "Questions about the software". |
| `reset_history()` | Clears the history; next `run()` starts a fresh session. |

**Silent tools** — `get_safety_instructions` and `get_config` are called at session
start but suppressed from the GUI trace to reduce noise.  All other tool calls and
their truncated results are streamed to the GUI as status lines.

### ToolSet (`agent_tools/`)

All instrument-control logic lives here.  Each public method is one tool the LLM can
call.  `ToolSet` holds shared session state: the current scan definition, cached motor
and scan-type config, and particle regions from the last `find_particles()` call.

At construction, `_seed_from_client()` eagerly populates the scan definition from
`client.main_config["lastScan"]` so `update_scan` works correctly even if the LLM
skips `get_config()` because the results are already in its conversation history.

### TaskAgentThread (`gui/controllers/main_controller.py`)

A `QThread` subclass that calls `agent.run()` and bridges its output back to Qt:

```python
class TaskAgentThread(QThread):
    message       = Signal(str)   # streaming trace line
    finished_text = Signal(str)   # final LLM response

    def run(self):
        result = self._agent.run(self._goal,
                                 publish_fn=lambda msg: self.message.emit(msg))
        self.finished_text.emit(result)
```

### GUI integration

The task agent shares `IntelligenceWidget` with the Intelligence Module.  Behaviour
changes based on whether a task is running:

| State | Send button | Input |
|-------|------------|-------|
| Idle | Blue "Send" | Active — type a goal |
| Running | Red "Stop" | Dashboard: active, Enter asks a question beside the task.  Classic window: disabled |
| No proposal selected, User mode (dashboard) | "Ask" | Active for questions only |

**New Topic** button calls `reset_history()` and clears the display, starting a
fresh session without restarting the application.

Tool calls appear as monospace trace lines in the chat.  The final LLM response
is rendered in a green box.

---

## Tool reference

### Session setup (silent)

| Tool | Description |
|------|-------------|
| `get_safety_instructions()` | Returns motor safety rules and recommended workflows.  Called once at the start of every session. |
| `get_config()` | Fetches motor list, positions, and scan type configurations from the server.  Populates ToolSet caches. |

### Motors

| Tool | Key arguments | Description |
|------|--------------|-------------|
| `get_motor_position(axis)` | `axis` — motor name | Returns current position in µm (or degrees). |
| `move_motor(axis, pos)` | `axis`, `pos` | Moves the named motor to the target position.  Server enforces software limits. |

### Scan definition

| Tool | Key arguments | Description |
|------|--------------|-------------|
| `update_scan(**kwargs)` | See table below | Updates the pending scan definition.  Call with no arguments to inspect the current config. |
| `start_scan()` | — | Submits the current scan definition and starts acquisition. |
| `get_scan_status()` | — | Returns `"scanning"` or `"idle"`.  When idle and an image is available, hints to call `get_last_scan_stats()`. |
| `read_daq(daq, dwell, shutter)` | `dwell` ms | Takes a single-point intensity reading without a full scan.  Useful for checking beam before committing. |

**`update_scan` parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `scan_type` | string | Scan type name.  Common aliases are resolved automatically (see [Scan type aliases](#scan-type-aliases)). |
| `x_center`, `y_center` | number | Scan centre in µm |
| `x_range`, `y_range` | number | Scan extent in µm |
| `x_points`, `y_points` | integer | Pixel count |
| `dwell` | number | ms per pixel |
| `energy_start`, `energy_stop` | number | eV |
| `energy_points` | integer | |
| `energy_list` | array | Explicit energy list in eV (overrides start/stop/points) |
| `autofocus` | boolean | |
| `sample_description`, `comment` | string | |
| `proposal`, `experimenters` | string | |

### Image analysis

| Tool | Key arguments | Description |
|------|--------------|-------------|
| `get_last_scan_stats(daq)` | `daq` channel | Mean, std, contrast, darkest-pixel position, and dark-region centroid in µm.  The centroid is a good re-centre target for a zoom scan. |
| `find_particles(max_particles, daq)` | optional cap | Otsu thresholding + connected-component analysis on the last image to locate absorbing particles.  Returns per-particle scan regions in µm and stores them for `start_multiregion_scan()`. |
| `list_buffered_scans()` | — | Lists the last several completed scans held in memory (index, scan id, n_energies, energy range).  The agent is **not** limited to the most recent scan. |
| `count_element_particles(pre_energy, edge_energy, daq, region, scan_id, scan_index, max_particles)` | two energies in eV | Builds the two-energy elemental map (the Analysis-tab Map / OD difference) from a buffered multi-energy scan and counts `total_particles` vs `element_particles` (+ `fraction_with_element`).  Works directly on the in-memory scan — no intelligence module required.  Stores the element regions for `start_multiregion_scan()`.  Use for "how many particles contain iron?". |
| `calculate_element_map(pre_energy, edge_energy, daq, region, scan_id, scan_index, save_map, file)` | two energies in eV | Computes only the two-energy elemental (OD-difference) map from a buffered or saved two-energy scan — the same map `count_element_particles` builds — and reports map statistics and the element-bright pixel fraction.  No particle detection, no stored regions.  Renders the map with µm axes to the logbook (`save_map=True`) and caches it for `add_to_logbook(attach="computed")`.  Use for "make an iron map of the last scan". |
| `start_multiregion_scan()` | — | Submits one Image scan whose `scan_regions` are the particle regions found by `find_particles()`, `count_element_particles()`, or `load_intelligence_particles()` (whichever ran last).  Inherits energy and dwell from the current scan definition. |

### Diagnostics

| Tool | Description |
|------|-------------|
| `get_toolset_debug()` | Dumps ToolSet internal state (cached scan types, current scan parameters).  Use when scan parameters look wrong. |

### Help

| Tool | Key parameters | Description |
|------|---------------|-------------|
| `read_user_guide(topic)` | `topic` | Returns the sections of the user guide that fit the topic, or its list of headings when the topic is empty.  Reads nothing from the instrument. |

---

## Questions about the software

Users can ask the agent how to use the dashboard ("how do I focus?") as well as give it
tasks.  It looks the answer up in the user guide and explains; it does not do it.

**The guide** is every Markdown file in `pystxmcontrol/user_guide/`.  Each heading is one
entry, and `read_user_guide` returns the best few for a topic.  To change what the agent
knows, edit those files.  `tests/test_software_help.py` fails if the guide names a control in
bold that is no longer in the dashboard's source.

**Notes for one microscope** (who to ask, which scan types are in use, local rules) go in the
server's `main.json`, one sentence or short paragraph each, and need no code change:

```json
"task_agent": {
    "help_notes": ["Ask the scientist on shift first; the number is on the hutch door."]
}
```

**A question does not operate the instrument.**  The prompt says so, and the code makes sure
of it (`TaskAgent._dispatch`).  When `is_question()` takes the message for a question, or once
the agent has read the guide in that turn, every tool marked `mutates_hardware` except
`read_daq` (it moves nothing, and the server refuses it during a scan) waits for the
operator's **Approve & proceed**.  Where nobody can approve, the tool is refused.  A message
that gives a task ("move SampleX to 5", "could you take an image?") works as before.

| Situation | What a question gets |
|-----------|----------------------|
| Agent idle, proposal selected | The agent explains, and can read live values |
| A task is running, or no proposal is selected | `answer_question()`: a separate conversation in which the model has `read_user_guide` and no other tool |
| The model can't be reached | The best-fitting section of the guide, word for word |
| `task_agent.enabled` is false, or the agent failed to start | The same, unless the Intelligence Module's own agent is on, which then gets the message as before |

The Claude Code backend (`sdk_agent.py`) has `read_user_guide` too.  It does not have
`answer_question()` or the Approve rule above: while it works, or without a proposal,
questions are answered with the section of the guide.

---

## Scan type aliases

Users routinely refer to multi-energy image scans as "stacks".  The agent resolves
these aliases automatically when `update_scan(scan_type=...)` is called:

| User phrase | Resolved scan type |
|-------------|-------------------|
| `"Image Stack"` | `"Image"` |
| `"STXM Stack"` | `"Image"` |
| `"Ptychography Stack"` | `"Ptychography Image"` |
| `"Ptycho Stack"` | `"Ptychography Image"` |

Add new aliases to `_SCAN_TYPE_ALIASES` in `agent_tools/common.py`.

---

## Typical workflows

### Find and image a particle

```
User:  "Run a 50×50 µm overview scan at 710 eV, find any particles, 
        then run a high-resolution stack at the Fe L-edge on each one."

Agent: update_scan(x_range=50, y_range=50, energy_start=710, energy_stop=710,
                   energy_points=1, dwell=1)
       start_scan()
       get_scan_status()          # polls until idle
       find_particles()           # locates N regions
       update_scan(energy_start=700, energy_stop=730, energy_points=31, dwell=2)
       start_multiregion_scan()   # images all N particles as one scan
```

### Zoom in on the darkest feature

```
User:  "Scan the current area then zoom in on the darkest spot."

Agent: start_scan()
       get_scan_status()
       get_last_scan_stats()      # returns dark_region_centroid_um
       update_scan(x_center=<cx>, y_center=<cy>, x_range=5, y_range=5)
       start_scan()
```

### Move to a new sample position

```
User:  "Move SampleX to 10 µm and SampleY to -5 µm."

Agent: move_motor(axis="SampleX", pos=10)
       move_motor(axis="SampleY", pos=-5)
```

---

## Configuration

All settings live under `task_agent` in `/etc/stxm/main.json`:

```json
"task_agent": {
    "enabled": false,
    "model": "claude-opus-4-7",
    "max_iterations": 20,
    "scan_buffer_depth": 8,
    "provider": {
        "base_url": null,
        "api_key_env": "OPENAI_API_KEY"
    }
}
```

| Parameter | Default | Description |
|-----------|---------|-------------|
| `enabled` | `false` | Set `true` to activate the task agent |
| `model` | `"claude-opus-4-7"` | Model identifier passed to the API |
| `max_iterations` | `20` | Maximum tool-call rounds before the agent gives up |
| `scan_buffer_depth` | `8` | Number of completed scans (full multi-energy stacks) retained in memory for `list_buffered_scans()` / `count_element_particles()` |
| `provider.api_key_env` | `"OPENAI_API_KEY"` | Environment variable holding the API key |
| `provider.base_url` | `null` | Override endpoint for local or alternative providers |

The task agent uses the OpenAI Python client with `base_url` override, so any
OpenAI-compatible server (Anthropic via the OpenAI adapter, Ollama, LM Studio, etc.)
works without code changes.

---

## Simulation

The test sample generator (`utils/test_sample.py`) supports a `"particles"` sample
type for end-to-end agent testing without beam.  Set `simulation.sample_type` in
`/etc/stxm/main.json`:

```json
"simulation": {
    "sample_type": "particles"
}
```

The particle world is a 500×500 µm field containing ~50 000 particles (0.5 µm
diameter, ~2.2 µm mean spacing) at deterministic positions seeded from a fixed RNG.
Half are material A and half material B, each with energy-dependent absorption read
from reference spectra in `utils/data/material_A.csv` and `material_B.csv`
(columns: energy eV, β, δ).  Panning and zooming always reveal the same particles at
the same absolute positions, so the agent's `move_motor` + `start_scan` workflow
produces spatially consistent results.

### Tomography sample

`"sample_type": "tomo"` (`utils/tomo_sample.py`) simulates one 3-D object on the
non-eucentric rotation stage, for developing the orbit tracking: a 5 × 3 × 2 µm
ellipsoid holding twenty ~200 nm iron particles (the same A/B spectra), projected
exactly along the beam.  CoarseR turns the object, and its position follows the
rigid-body geometry behind the orbit model.  The orbit radius is 200 µm, CoarseY rides
on the rotation stage, and focus depends on where the object really is.  Defocus
blurs the image according to the zone plate's NA.

Four plain spheroids without iron sit 5–10 µm from it (`neighbors`), at different heights
on the same stage, for testing that tracking follows one object among several.  As the
sample turns they move past it, in and out of the field, and near +70° one lies over it.
The true orbit is always that of the object with the iron.  `"neighbors": []` leaves it
alone in the field.

Realistic errors are on by default: the true angle is `0.885 × CoarseR + 0.15°`,
CoarseY moves the sample 1.04 µm per µm (fitted GY ≈ 0.96), the axis is tilted,
the bearing has 0.8 µm runout, and the sample drifts slowly.  The calibrated focus is
also 2 µm off.  Any of these can be overridden:

```json
"simulation": {
    "sample_type": "tomo",
    "tomo": {"runout_um": 0, "drift_um_per_hour": [0, 0, 0], "orbit_radius_um": 150}
}
```

The full list is `DEFAULTS` in `utils/tomo_sample.py`.  When the server first images
the sample it prints the true orbit at −60/0/+60° and the orbit model's fit to it
(GY, AY, AZ, AX, P, DY, DZ and the misfit the model cannot absorb).  Compare these
with what the tracker and the orbit database find.  The truth is also available from
`TomoSample.truth_orbit(angles)` and `truth_fit()`.  The zone-plate calibration in
force at the first scan counts as correct, apart from the focus offset.  Later
focus recalibrations therefore converge on the true focus, as on the instrument.

Only STXM images and focus scans see the object.  Ptychography frames come from the
camera simulator's replayed data, and point-by-point scans read the counter simulator.

---

## Adding a new tool

1. Add a method to the domain mixin it belongs to under `agent_tools/` — `scan.py`,
   `motors.py`, `analysis.py`, `tuning.py`, `osa.py`, `focus.py`, `logbook.py`,
   `beamline.py`, `rendering.py` or `core.py`.  The method must accept only plain
   Python types and return a `str`.  `ToolSet` composes every mixin, so `self` is
   the whole toolset and a new tool may call any other.

2. Decorate it with `@tool(...)` from `controller/tool_registry.py`.  There is no schema
   to write: parameter names, JSON types and the required list are derived from the
   signature, and the prose comes from the docstring.  Declare only what cannot be
   inferred:

   * `requires=("frames",)` — capabilities the tool needs (`frames`, `logbook`,
     `approval`).  A surface that cannot satisfy them does not advertise the tool at
     all, rather than offering it and failing at call time.
   * `mutates_hardware=True` — it commands the instrument (moves a motor, starts or
     cancels a scan, opens the shutter).  Read-only surfaces never advertise these.
   * `feature="..."` — advertise only when a named config feature is enabled.
   * `hidden_params=(...)` — arguments the function accepts but must not advertise,
     e.g. a deprecated one kept working for backward compatibility.
   * `schema=` / `params=` — escape hatches for a `**kwargs` tool or a parameter
     description that cannot live in the docstring.  Prefer a real signature and an
     `Args:` block.

3. Write the docstring for the MODEL, not just for a developer.  Its summary becomes
   the tool description and its `Args:` entries the parameter descriptions, on every
   surface.  Include units (µm, ms, eV) and any rule about when to use the tool or
   when to ask the operator first — that text is the only thing the model has to go on
   when choosing between tools.

4. If the tool should not appear in the GUI trace (e.g. it is setup/plumbing), add its
   name to `_SILENT_TOOLS` in `agent.py`.

`ToolSet.dispatch` resolves tool names to methods via `getattr`, and `TOOL_SPECS =
specs_for(ToolSet)` collects every decorated method in definition order, so there is no
registration list to update.  An undecorated tool method is invisible to every surface.
