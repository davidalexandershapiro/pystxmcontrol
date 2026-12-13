"""Measure orbit anchors for a rotation (tomography) sample.

Written by the agent (Claude).  At each angle it finds the sample in a wide image,
centres it by moving CoarseY (FineY stays at 0, so SampleY = CoarseY) and the SampleX
scan centre, finds focus from focus scans along three parallel lines through the
sample (searching outward if the focus is not in the first range), moves ZonePlateZ to
best focus, re-centres, and records the anchor (approved) in the orbit database under
SAMPLE_LABEL.  Run it again with the same label to add more anchors.

Before running: put CoarseR at 0 (or the first angle) with the sample roughly in view
and near focus — the first anchor starts from the current CoarseY, SampleX and
ZonePlateZ; the second starts where the first ended.  From the third on, each one
starts from the orbit predicted by the anchors already taken.  With ANGLES = None the
script picks each next angle itself, stepping outward by STEP on the side where the
orbit is least certain.

Per anchor: a 30 µm search image, 2-3 centring images and one or two focus
measurements (each 3 focus scans of 41 Z steps x 150 points at 3x DWELL), more when
the focus has to be searched for.  At 1 ms dwell, about 2-5 minutes an anchor.  The
script prints a rough total from the scan settings at the start, then after each anchor
the time it took, the average so far, the time left and the expected finish.
"""

from pystxmcontrol.controller.scripter import scripter
from pystxmcontrol.controller.orbit_anchor import AnchorError, AnchorSession
from pystxmcontrol.utils.progress import Eta

# ---- settings ---------------------------------------------------------------
SAMPLE_LABEL = "my sample"     # orbit-database sample (created if new, else reused)
ENERGY = 708.0                 # eV; every anchor is measured here
DWELL = 1.0                    # ms
ANGLES = None #[0.0, 10.0, -10.0]    # CoarseR angles; None = choose them automatically
N_AUTO = 10                     # anchors to take when ANGLES is None
STEP = 10.0                    # degrees between automatic anchors
MAX_ANGLE = 80.0               # automatic anchors stay within ±MAX_ANGLE
GY = None                      # CoarseY geometry factor; None = from other samples
RETURN_TO = 0.0                # CoarseR at the end
SETTINGS = dict(
    search_range=30.0, search_points=120,   # the first image, to find the sample
    fine_range=12.0, fine_points=96,        # centring images
    focus_range=100.0, focus_steps=51,       # ZonePlateZ span and steps of a focus scan
    max_focus_search=200.0,                 # look for focus up to ± this from the start
)
# -----------------------------------------------------------------------------

S = scripter()
session = AnchorSession(S, SAMPLE_LABEL, energy=ENERGY, GY=GY, dwell=DWELL, **SETTINGS)
print(f"{len(session.anchors())} anchors already recorded for {SAMPLE_LABEL!r}")

n_anchors = len(ANGLES) if ANGLES is not None else N_AUTO
eta = Eta(n_anchors, per_step_s=session.cfg.estimate_s(), unit="anchor")
print(f"to measure: {eta.plan()}")

for i in range(n_anchors):
    if ANGLES is not None:
        angle = float(ANGLES[i])
    else:
        angle = session.suggest_next(step=STEP, limit=MAX_ANGLE)
        if angle is None:
            print(f"anchors already reach ±{MAX_ANGLE}°: done")
            break
    eta.start()
    try:
        session.measure(angle)
    except AnchorError as e:
        print(f"stopping: no anchor at {angle}°: {e}")
        break
    print(f"[time] {eta.done()}")

print()
print("Orbit from the anchors so far (predicted positions with their ±):")
print(session.table([-60.0, -40.0, -20.0, 0.0, 20.0, 40.0, 60.0]))

S.move_motor("CoarseR", float(RETURN_TO))
print(f"CoarseR back to {RETURN_TO}°")
