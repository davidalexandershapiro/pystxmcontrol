"""Minimal .stxm files for GUI tests, and a stand-in for writeNX's reader.

The files carry only the ``entry0/default`` group and photon-detector marker the
dashboard's readers use, not the server's full NXstxm layout — which is why the
Browser, whose metadata comes from writeNX's reader, needs :class:`NXStub`.
"""

import h5py
import numpy as np


def write_scan(path, scan_type, data, sample_x, energies, motor="SampleX"):
    """A minimal .stxm file with the layout the server writes."""
    with h5py.File(path, "w") as f:
        d = f.create_group("entry0/default")
        d["data"] = data
        d["sample_x"] = sample_x
        d["sample_y"] = np.zeros(1)
        d["energy"] = energies
        d["count_time"] = np.array([1.0])
        d["stxm_scan_type"] = np.array([scan_type.encode()])
        d["motor_name_x"] = np.bytes_(motor)
        f.require_group("entry0/instrument/default").attrs["type"] = np.bytes_("photon")
        f["entry0/default"].attrs["signal"] = "data"
        f["entry0/default_det"] = h5py.SoftLink("/entry0/default")
    return str(path)


class NXStub:
    """Stands in for writeNX's reader, which needs the server's full NXstxm layout.

    The browser takes only metadata from it; the detector data under test is read
    straight from the HDF5 file."""

    def __init__(self, stxm_file):
        with h5py.File(stxm_file, "r") as f:
            d = f["entry0/default"]
            self.meta = {"scan_type": d["stxm_scan_type"][0].decode(),
                         "start_time": "", "proposal": "", "sample_description": ""}
            self.data = {"entry0": {"energy": d["energy"][()],
                                    "count_time": d["count_time"][()]}}
        self.nRegions = 1
