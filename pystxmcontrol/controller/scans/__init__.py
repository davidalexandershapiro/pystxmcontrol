import inspect

from pystxmcontrol.controller.scans.base_scan import BaseScan
from pystxmcontrol.controller.scans.linear_image import linear_image, LinearImageScan
from pystxmcontrol.controller.scans.linear_focus import linear_focus, LinearFocusScan
from pystxmcontrol.controller.scans.linear_spectrum import linear_spectrum, LinearSpectrumScan
from pystxmcontrol.controller.scans.derived_spiral_image import derived_spiral_image
from pystxmcontrol.controller.scans.derived_ptychography_image import derived_ptychography_image
from pystxmcontrol.controller.scans.single_motor_scan import single_motor_scan, SingleMotorScan
from pystxmcontrol.controller.scans.double_motor_scan import double_motor_scan, DoubleMotorScan
from pystxmcontrol.controller.scans.osa_focus_scan import osa_focus_scan, OsaFocusScan
from pystxmcontrol.controller.scans.XRF_double_motor_scan import XRF_double_motor_scan
from pystxmcontrol.controller.scans.inclined_ptychography_image import inclined_ptychography_image
from pystxmcontrol.controller.scans.spiral_ptychography_image import (
    spiral_ptychography_image, SpiralPtychographyScan,
)


__all__ = ['BaseScan', 'LinearImageScan', 'linear_image', 'LinearFocusScan', 'linear_focus', 'LinearSpectrumScan', 'linear_spectrum',
           'derived_spiral_image','derived_ptychography_image',
           'SingleMotorScan', 'single_motor_scan', 'DoubleMotorScan', 'double_motor_scan',
           'osa_focus_scan', 'OsaFocusScan', "XRF_double_motor_scan","inclined_ptychography_image",
           'spiral_ptychography_image', 'SpiralPtychographyScan']


def scan_driver(name):
    """The scan function called *name* (``"driver"`` in scan.json).  Raises ``ValueError``.

    Only the functions in ``__all__`` count: the name comes from the client."""
    drivers = {n: globals()[n] for n in __all__ if inspect.iscoroutinefunction(globals()[n])}
    if not isinstance(name, str) or name not in drivers:
        raise ValueError(f"unknown scan driver {name!r}; available: {', '.join(sorted(drivers))}")
    return drivers[name]
