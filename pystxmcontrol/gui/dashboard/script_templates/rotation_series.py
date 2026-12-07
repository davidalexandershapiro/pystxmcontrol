"""Image the sample at a series of rotation angles (a tomography tilt series)."""
import numpy as np

from pystxmcontrol.controller.scripter import scripter

S = scripter()

S.update_scan(
    scan_type="Image",
    x_center=0.0, x_range=5.0, x_points=100,
    y_center=0.0, y_range=5.0, y_points=100,
    energy_start=700.0, energy_stop=700.0, energy_points=1,
    dwell=1.0,
)

files = []
for angle in np.linspace(-60.0, 60.0, 13):
    print(f"Rotating to {angle:.1f} deg")
    S.move_motor("CoarseR", float(angle))
    files.append(S.stxm_scan())

S.move_motor("CoarseR", 0.0)
print("Done:", files)
