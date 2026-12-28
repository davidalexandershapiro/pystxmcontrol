"""Test image scans with the rotatingPiezo driver (RotX / RotY over the MCL piezos).

For each angle in ANGLES this script

  1. sets the "angle" of RotX and RotY on the server (both must match),
  2. (CHECK_MOVES) moves RotX/RotY to the corners of the scan field and checks that
     FineX/FineY land where the rotation says they should -- no beam needed,
  3. runs an Image scan with x_motor=RotX, y_motor=RotY.

The rotation is about the piezo centre (FineX = FineY = 0), not the scan centre.  So
that every angle images the same patch of sample, the field centre is held fixed in the
STAGE frame (STAGE_CENTER, default: where the piezos are when the script starts) and
converted to the rotated scan frame for each angle.  Flyscan lines that are horizontal
at 0 deg run along (cos a, sin a) on the stage; the image at angle a is the 0 deg image
rotated by -a about the field centre (counter-clockwise scan frame => the sample appears
turned clockwise when the image is shown with x right, y up).

An angle whose padded field would leave the piezo range is skipped.  The original angle
is put back at the end (also on error or Ctrl-C) when RESTORE_ANGLE is True.  Note that
changeMotorConfig writes motor.json, so the angle persists across server restarts.

Needs RotX/RotY in motor.json (driver "rotatingPiezo", axes FineX/FineY, scan_axis
"x"/"y").
"""

import math

from pystxmcontrol.controller.scripter import scripter
from pystxmcontrol.drivers.rotatingPiezo import scan_to_stage, stage_to_scan

# ---- settings ---------------------------------------------------------------
X_MOTOR, Y_MOTOR = "RotX", "RotY"      # rotatingPiezo scan axes
STAGE_X, STAGE_Y = "FineX", "FineY"    # the physical piezos they drive
ANGLES = [0.0, 15.0, 30.0, 45.0, 90.0] # degrees
STAGE_CENTER = None                    # (x, y) µm on FineX/FineY; None = current position
FIELD = (10.0, 10.0)                   # x_range, y_range in µm (scan frame)
POINTS = (100, 100)                    # x_points, y_points
DWELL = 1.0                            # ms
ENERGY = None                          # eV; None = stay at the current energy
CHECK_MOVES = True                     # corner-move check before each scan
MOVE_TOLERANCE = 0.05                  # µm, allowed FineX/FineY error in the move check
PAD_MARGIN = 5.0                       # µm of line padding allowed for in the range check
SCAN = True                            # False = only run the move checks
RESTORE_ANGLE = True
# -----------------------------------------------------------------------------


def set_angle(S, angle):
    for m in (X_MOTOR, Y_MOTOR):
        reply = S.send({"command": "changeMotorConfig",
                        "data": {"motor": m, "config": "angle", "value": float(angle)}})
        if not reply.get("status"):
            raise RuntimeError(f"Setting {m} angle to {angle} failed: {reply.get('data')}")


def get_angle(S, motor):
    reply = S.send({"command": "getMotorConfig", "data": motor})
    return float(reply["data"].get("angle", 0.0))


def field_corners(center_uv, pad=0.0):
    (u, v), (w, h) = center_uv, FIELD
    hw, hh = w / 2 + pad, h / 2 + pad
    return [(u - hw, v - hh), (u + hw, v - hh), (u + hw, v + hh), (u - hw, v + hh)]


def fits(S, center_uv, angle):
    """True if the field plus PAD_MARGIN stays inside the FineX/FineY limits."""
    mx, my = S.MOTORS[STAGE_X], S.MOTORS[STAGE_Y]
    for u, v in field_corners(center_uv, PAD_MARGIN):
        x, y = scan_to_stage(u, v, angle)
        if not (mx["minValue"] <= x <= mx["maxValue"] and my["minValue"] <= y <= my["maxValue"]):
            print(f"  corner (u,v)=({u:.2f},{v:.2f}) -> stage ({x:.2f},{y:.2f}) is outside "
                  f"{STAGE_X} [{mx['minValue']},{mx['maxValue']}] / "
                  f"{STAGE_Y} [{my['minValue']},{my['maxValue']}]")
            return False
    return True


def check_moves(S, center_uv, angle):
    """Move to each field corner in the scan frame and compare FineX/FineY with the model."""
    worst = 0.0
    print(f"  {'u':>8} {'v':>8} | {'FineX':>8} {'want':>8} | {'FineY':>8} {'want':>8} | "
          f"{'RotX':>8} {'RotY':>8}")
    for u, v in field_corners(center_uv) + [center_uv]:
        S.move_motor(X_MOTOR, u)
        S.move_motor(Y_MOTOR, v)
        x, y = S.get_motor_position(STAGE_X), S.get_motor_position(STAGE_Y)
        ru, rv = S.get_motor_position(X_MOTOR), S.get_motor_position(Y_MOTOR)
        wx, wy = scan_to_stage(u, v, angle)
        worst = max(worst, math.hypot(x - wx, y - wy))
        print(f"  {u:8.3f} {v:8.3f} | {x:8.3f} {wx:8.3f} | {y:8.3f} {wy:8.3f} | "
              f"{ru:8.3f} {rv:8.3f}")
    status = "OK" if worst <= MOVE_TOLERANCE else "FAILED"
    print(f"  move check {status}: worst stage error {worst * 1000:.1f} nm")
    return worst <= MOVE_TOLERANCE


S = scripter()
S.get_config()
for m in (X_MOTOR, Y_MOTOR):
    if m not in S.MOTORS:
        raise SystemExit(f"{m} is not configured on the server: add it to motor.json")

original_angle = get_angle(S, X_MOTOR)
if STAGE_CENTER is None:
    STAGE_CENTER = (S.get_motor_position(STAGE_X), S.get_motor_position(STAGE_Y))
energy = ENERGY if ENERGY is not None else S.get_motor_position("Energy")
print(f"stage centre ({STAGE_CENTER[0]:.3f}, {STAGE_CENTER[1]:.3f}) µm, energy {energy:.2f} eV, "
      f"current angle {original_angle} deg")

results = []
try:
    for angle in ANGLES:
        center_uv = stage_to_scan(STAGE_CENTER[0], STAGE_CENTER[1], angle)
        print(f"\n=== angle {angle} deg: scan centre (u,v) = ({center_uv[0]:.3f}, {center_uv[1]:.3f})")
        if not fits(S, center_uv, angle):
            print("  skipped: field does not fit in the piezo range at this angle")
            results.append((angle, "skipped (range)"))
            continue
        set_angle(S, angle)
        if CHECK_MOVES and not check_moves(S, center_uv, angle):
            results.append((angle, "skipped (move check failed)"))
            continue
        if not SCAN:
            results.append((angle, "move check only"))
            continue
        S.update_scan(scan_type="Image", x_motor=X_MOTOR, y_motor=Y_MOTOR,
                      x_center=center_uv[0], x_range=FIELD[0], x_points=POINTS[0],
                      y_center=center_uv[1], y_range=FIELD[1], y_points=POINTS[1],
                      energy_start=energy, energy_stop=energy, energy_points=1,
                      dwell=DWELL, tiled=False,
                      comment=f"rotatingPiezo test, angle {angle} deg")
        results.append((angle, S.stxm_scan()))
finally:
    if RESTORE_ANGLE:
        set_angle(S, original_angle)
        print(f"\nangle restored to {original_angle} deg")

print("\nangle   result")
for angle, result in results:
    print(f"{angle:6.1f}  {result}")
