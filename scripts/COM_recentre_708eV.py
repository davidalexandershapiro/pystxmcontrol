# Written by the agent on 2026-12-11 10:51; review before running.
"""Image at the current SampleX/SampleY (5 um, 100x100, 708 eV), find the
absorption center of mass (Otsu threshold on the inverted image, unweighted
centroid of the mask), then rescan centred on it."""
import os

import h5py
import numpy as np

from pystxmcontrol.controller.scripter import scripter
from pystxmcontrol.utils.rotation import imaging

S = scripter()

ENERGY = 708.0      # eV
RANGE = 5.0         # um
POINTS = 100
DWELL = 1.0         # ms per pixel


def load_image(file_name, daq="default"):
    """Return the first 2-D frame of the detector counts from a .stxm (HDF5) file."""
    if not os.path.isfile(file_name):
        raise RuntimeError(f"Cannot open data file '{file_name}' from this machine")
    found = []

    def visit(name, obj):
        if isinstance(obj, h5py.Dataset) and name.endswith("data") and obj.ndim >= 2:
            found.append(name)

    with h5py.File(file_name, "r") as f:
        f.visititems(visit)
        if not found:
            raise RuntimeError(f"No image dataset found in {file_name}")
        preferred = [n for n in found if daq in n] or found
        counts = np.asarray(f[preferred[0]][()], dtype=float)
        print(f"Read counts from '{preferred[0]}', shape {counts.shape}")
    counts = np.squeeze(counts)
    if counts.ndim == 3:
        counts = imaging.first_frame(counts)
    return counts


def otsu_threshold(values, nbins=256):
    hist, edges = np.histogram(values, bins=nbins)
    centers = 0.5 * (edges[:-1] + edges[1:])
    w0 = np.cumsum(hist)
    w1 = w0[-1] - w0
    m0 = np.cumsum(hist * centers)
    mu0 = m0 / np.maximum(w0, 1)
    mu1 = (m0[-1] - m0) / np.maximum(w1, 1)
    between = w0 * w1 * (mu0 - mu1) ** 2
    return centers[np.argmax(between)]


def center_of_mass_um(image, x_center, y_center, x_range, y_range):
    """Unweighted centroid of the Otsu mask of the inverted (absorption) image, in um."""
    image = imaging.despike(image)
    inv = image.max() - image                  # absorbers become bright
    mask = inv > otsu_threshold(inv.ravel())
    if not mask.any():
        raise RuntimeError("Otsu mask is empty: no absorbing feature found")
    ny, nx = image.shape
    rows, cols = np.nonzero(mask)
    xs = x_center - x_range / 2.0 + cols.mean() * x_range / (nx - 1)
    ys = y_center - y_range / 2.0 + rows.mean() * y_range / (ny - 1)
    print(f"Mask covers {mask.mean() * 100:.1f}% of the field")
    return float(xs), float(ys)


# --- 1. Scan at the current location ------------------------------------
x0 = S.get_motor_position("SampleX")
y0 = S.get_motor_position("SampleY")
print(f"Current position: SampleX={x0:.3f}, SampleY={y0:.3f}")

S.update_scan(
    scan_type="Image", x_motor="SampleX", y_motor="SampleY",
    x_center=x0, x_range=RANGE, x_points=POINTS,
    y_center=y0, y_range=RANGE, y_points=POINTS,
    energy_start=ENERGY, energy_stop=ENERGY, energy_points=1,
    dwell=DWELL, daq_list=["default"],
    defocus=False, spiral=False, tiled=False, coarse_only=False,
    comment="COM recentre: first scan",
)
first_file = S.stxm_scan()
print("First scan:", first_file)

# --- 2. Center of mass ----------------------------------------------------
image = load_image(first_file)
xc, yc = center_of_mass_um(image, x0, y0, RANGE, RANGE)
print(f"Center of mass: x={xc:.3f} um, y={yc:.3f} um "
      f"(shift dx={xc - x0:+.3f}, dy={yc - y0:+.3f} um)")

# --- 3. Rescan centred on the center of mass ------------------------------
S.update_scan(x_center=xc, y_center=yc, comment="COM recentre: second scan")
second_file = S.stxm_scan()
print("Recentred scan:", second_file)
