"""Image the same field at both circular polarizations at two energies (XMCD)."""
from pystxmcontrol.controller.scripter import scripter

S = scripter()

S.update_scan(
    scan_type="Image",
    x_center=0.0, x_range=5.0, x_points=100,
    y_center=0.0, y_range=5.0, y_points=100,
    energy_start=700.0, energy_stop=710.0, energy_points=2,
    dwell=2.0,
)

for polarization in (-1, 1):
    print(f"Polarization {polarization}")
    S.move_motor("POLARIZATION", polarization)
    print(S.stxm_scan())
