"""Define one STXM image and run it."""
from pystxmcontrol.controller.scripter import scripter

S = scripter()   # connects to the server the dashboard uses

S.update_scan(
    scan_type="Image", x_motor="SampleX", y_motor="SampleY",
    x_center=0.0, x_range=5.0, x_points=100,
    y_center=0.0, y_range=5.0, y_points=100,
    energy_start=700.0, energy_stop=700.0, energy_points=1,
    dwell=1.0,
    daq_list=["default"],
)

file_name = S.stxm_scan()
print(file_name)
