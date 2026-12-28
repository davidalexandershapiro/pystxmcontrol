"""Tilt series along the orbit measured by the anchor script.

Written by the agent (Claude).  Fits the orbit to the anchors that
measure_orbit_anchors.py recorded under SAMPLE_LABEL, prints the plan (predicted
CoarseY, SampleX and ZonePlateZ at every angle, with their ±), then at each angle:

1. moves CoarseR, CoarseY and ZonePlateZ to the predicted orbit position;
2. takes a coarse STXM image there and correlates the whole field with the previous
   angle's, to find which object is the sample and where it went (the first angle uses
   the images recorded with the nearest anchor);
3. takes a fine image and centres on that object alone;
4. takes the data scan (DATA_SCAN) at the centre;
5. records the centred position in the orbit database as a tracked point.

Focus is not measured during the series: ZonePlateZ comes from the orbit fit, so the
anchors should cover the angle range (or come close).  The run stops at the first
angle where the sample is not found (correlation below cc_tol) and says which index to
resume from: set START_INDEX to it and run again.  Stop in the Scripts tab cancels the
scan in progress and stops cleanly.

Each angle takes a coarse and a fine image (about 10 s and 6 s at 1 ms), sometimes a
recentring image, plus the data scan (about 50 s for the one below): roughly 1.5 minutes
an angle, so about 40 minutes for -60° to 60° in 5° steps.  The script prints a rough
total from the scan settings before starting, then after each angle the average time
per angle so far, the time left and the expected finish.
"""

import threading

from pystxmcontrol.controller.scripter import scripter
from pystxmcontrol.controller.orbit_anchor import AnchorSession
from pystxmcontrol.controller.tilt_series import TiltSeriesConfig, TiltSeriesTracker
from pystxmcontrol.utils.progress import Eta

# ---- settings ---------------------------------------------------------------
SAMPLE_LABEL = "my sample"     # the orbit-database sample the anchors were recorded under
ENERGY = 708.0                 # eV; the whole series runs here
DWELL = 1.0                    # ms, tracking images
ANGLES = [{"start": -60.0, "stop": 60.0, "step": 5.0}]   # or a list of angles
START_INDEX = 0                # resume from this index of the angle list
GY = None                      # CoarseY geometry factor; None = from other samples
DATA_SCAN = {                  # the data taken at each angle, centred on the sample
    "scan_type": "Image", "x_range": 8.0, "y_range": 8.0,
    "x_points": 160, "y_points": 160, "dwell": 2.0,
}                              # None = tracking images only
TRACKING = dict(
    coarse_range=20.0, coarse_points=100,   # image to find the sample at each angle
    fine_range=12.0, fine_points=80,        # image to centre on it
    threshold=0.3,                          # sample mask: fraction of the image maximum
    cc_tol=0.6,                             # minimum match with the previous angle
)
APPROVE = True                 # approve the tracked positions into the orbit history
RETURN_TO = 0.0                # CoarseR at the end
LOG_PATH = None                # a .jsonl file for one line per angle, or None
# -----------------------------------------------------------------------------

S = scripter()
session = AnchorSession(S, SAMPLE_LABEL, energy=ENERGY, GY=GY, create=False)
anchors = session.anchors()
plan = session.plan(ANGLES)
if plan is None:
    raise SystemExit(f"{SAMPLE_LABEL!r} has {len(anchors)} anchor(s); measure at least two "
                     "(better five spanning 40° or more) with measure_orbit_anchors.py")
fit = plan.fit
span = (min(a["angle"] for a in anchors), max(a["angle"] for a in anchors))
print(f"sample {session.sample_id} ({SAMPLE_LABEL!r}): {fit.n_anchors} anchors from "
      f"{span[0]:g}° to {span[1]:g}°, GY {fit.GY:.3f}, small terms "
      f"{'fitted' if fit.use_small_terms else 'held at zero'}")
print(f"anchor rms: CoarseY {fit.rms_y:.2f} µm, ZonePlateZ {fit.rms_z:.2f} µm")
print(plan.table())
if START_INDEX:
    print(f"resuming at index {START_INDEX} ({plan.targets[START_INDEX].angle}°)")

image = {"scan_type": "Image", "spiral": False, "dwell": DWELL, "autofocus": False,
         "energy_start": ENERGY, "energy_stop": ENERGY}
data = None
if DATA_SCAN is not None:
    data = {"spiral": False, "autofocus": False, "energy_start": ENERGY,
            "energy_stop": ENERGY, **DATA_SCAN}
config = TiltSeriesConfig(stxm_scan=image, ptycho_scan=data, **TRACKING)
eta = Eta(len(plan.targets) - START_INDEX, per_step_s=config.estimate_angle_s(),
          unit="angle")
print(f"to track: {eta.plan()}")


def on_event(kind, d):
    if kind == "angle_start":
        eta.start()
        print(f"\n[{d['index']}] {d['angle']:g}°: CoarseY {d['coarse_y']:.2f}, "
              f"SampleX {d['sample_x']:.2f}, ZonePlateZ {d['zone_plate_z']:.2f}", flush=True)
    elif kind == "scan":
        print(f"  {d['image']} scan at x {d['x_center']:.2f}, y {d['y_center']:.2f}",
              flush=True)
    elif kind == "warning":
        print(f"  warning: {d.get('message', d)}", flush=True)
    elif kind == "angle_done":
        print(f"  [time] {eta.done()}", flush=True)


tracker = TiltSeriesTracker(session.inst, config, plan.targets, db=session.db,
                            sample_id=session.sample_id, log_path=LOG_PATH,
                            on_event=on_event, reference=session.reference)
outcome = {}


def run():
    try:
        outcome["r"] = tracker.run(START_INDEX)
    except BaseException as e:          # reported below, not lost in the thread
        outcome["error"] = e


worker = threading.Thread(target=run, daemon=True)
worker.start()
try:
    while worker.is_alive():
        worker.join(0.5)
except KeyboardInterrupt:
    print("\nstopping: cancelling the scan in progress...", flush=True)
    tracker.stop(abort_scan=True)
    worker.join()

if "error" in outcome:
    raise outcome["error"]
result = outcome["r"]
print(f"\n{result.status}: {result.message}")
if result.status != "complete":
    print(f"to resume, set START_INDEX = {result.next_index}")

done = [r for r in result.results if r.center_y is not None]
if done:
    print("\nWhere the sample was found, relative to the orbit fit (µm):")
    print(f"{'CoarseR':>8} {'CoarseY':>9} {'dY':>6} {'SampleX':>8} {'dX':>6} {'cc':>5}")
    for r in done:
        t = plan.targets[r.index]
        cc = r.cc_confidence if r.cc_confidence is not None else float("nan")
        print(f"{r.angle:>8.1f} {r.center_y:>9.2f} {r.center_y - t.coarse_y:>+6.2f} "
              f"{r.center_x:>8.2f} {r.center_x - t.sample_x:>+6.2f} {cc:>5.2f}")

tracked = [r.point_id for r in result.results if r.point_id is not None]
if tracked:
    if APPROVE:
        n = session.db.approve_points(sample_id=session.sample_id, point_ids=tracked)
        print(f"approved {n} tracked positions into the orbit history")
    else:
        print(f"{len(tracked)} tracked positions left pending in the orbit database")

S.move_motor("CoarseR", float(RETURN_TO))
print(f"CoarseR back to {RETURN_TO}°")
