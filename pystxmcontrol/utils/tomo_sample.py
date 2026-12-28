"""Simulated tomography sample: a 3-D object on a non-eucentric rotation stage.

Select it with ``"simulation": {"sample_type": "tomo"}`` in main.json; optional
``"simulation": {"tomo": {...}}`` overrides any of :data:`DEFAULTS`.

The object is an ellipsoid (5 x 3 x 2 µm by default) of a non-resonant matrix holding
iron particles (~200 nm) whose absorption follows the same material A/B spectra as the
``particles`` sample.  Its projection along the beam is computed exactly: the chord of
a ray through an ellipsoid is the root spacing of a quadratic, and a sphere's chord
does not depend on its orientation, so nothing is voxelised.

Around it sit four plain spheroids of the same matrix with no iron in them
(``neighbors``), 5-10 µm from it centre to centre, for testing that tracking follows one
object among several.  They ride on the same stage at different heights, so as the
sample turns they move past the object in the projection, in and out of the field, and
(near +65° CoarseR) one passes behind it.  Each has its own focus.  "The object" below, and
the truth, are always the one with the iron; ``"neighbors": []`` leaves it alone.

Geometry (the rigid body the orbit model in ``utils.rotation.orbit`` describes).  Lab
axes: X along the rotation axis, Z along the beam, Y completing the frame, origin on
the rotation axis.  The beam is the line ``Y = orbit_radius`` in the stage's frame
at FineY = 0.  The CoarseY stage rides on the rotation stage and moves the sample
along the stage's own Y; FineX/FineY (and CoarseX) translate the whole stack in the
lab.  At rotation ``phi`` the object's centre is

    C = Rot(axis, phi) @ (c_stage + k * CoarseY * e_y) + runout(phi) + drift(t)

so keeping it in the beam needs ``CoarseY ~ (R sec(phi) + w tan(phi) - ...) / k`` and
its height along the beam (the focus) goes as ``R tan(phi) + w sec(phi)``: the orbit
model's sec/tan form, with GY = 1/k.

Realistic errors on by default (all in :data:`DEFAULTS`), none of which the
orbit model knows about except through its fitted parameters:

* the physical angle is ``angle_scale * CoarseR + angle_offset_deg`` (the model
  assumes 0.89 and no offset);
* CoarseY moves the sample ``coarse_y_gain`` µm per motor µm (the fitted GY ~ 1/gain);
* the rotation axis is tilted from X (``axis_tilt_deg``), so SampleX wanders a little;
* the bearing has radial runout (``runout_um``), a once-per-turn error no fit absorbs;
* the sample drifts slowly (``drift_um_per_hour``) from the moment it is created;
* the zone-plate calibration is out of focus by ``focus_offset_um`` at every angle.

Focus is physical: the ZonePlateZ motor's position less its software offset is
compared with where the object actually is, so offset changes and later
recalibrations behave as on the instrument.  Positions come from the CoarseY and
FineY motors themselves, not from SampleY, so the result does not depend on which
driver SampleY uses.  The calibration in
force at first use (Energy's A0/A1 and ZonePlateZ's base offset) is taken as truth.

:meth:`TomoSample.truth_orbit` gives where the object really is at any angle, and
:meth:`TomoSample.truth_fit` that orbit fitted with the orbit model, for comparing
with what the tracker finds.  Both are printed when the sample is first created.
"""

import json
import logging
import threading
import time

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.spatial.transform import Rotation

from pystxmcontrol.utils import test_sample as _particles

log = logging.getLogger(__name__)

PHOTON_FLUX = 1e6           # photons/s, as for the other simulated samples
HC_EV_NM = 1239.84

DEFAULTS = {
    "seed": 7,
    # Object
    "ellipsoid_um": [5.0, 3.0, 2.0],            # full axes
    "ellipsoid_euler_deg": [35.0, 25.0, 10.0],   # zyx: tilts the long axis off X
    "matrix_od_per_um": 0.15,                    # non-resonant matrix
    "n_particles": 20,
    "particle_diameter_um": 0.2,
    "particle_size_spread": 0.2,                 # fractional (uniform ±)
    # Iron-free spheroids around it: offset of the centre from the object's in the stage
    # frame (X along the rotation axis, Z along the beam at 0°), full axes, orientation.
    "neighbors": [
        {"offset_um": [6.5, 1.5, 0.5], "ellipsoid_um": [3.6, 2.8, 2.4],
         "euler_deg": [-20.0, 10.0, 0.0]},
        {"offset_um": [-4.5, 5.0, 2.0], "ellipsoid_um": [4.4, 3.0, 2.4],
         "euler_deg": [60.0, 0.0, 15.0]},
        {"offset_um": [1.5, -6.5, -3.0], "ellipsoid_um": [4.0, 3.2, 2.6],
         "euler_deg": [10.0, -20.0, 0.0]},
        {"offset_um": [2.0, 8.5, -2.0], "ellipsoid_um": [3.0, 2.6, 2.2],
         "euler_deg": [0.0, 0.0, 30.0]},
    ],
    # Where the object appears at CoarseR = 0, CoarseY = 0: (SampleX, SampleY) in µm,
    # and its height above the stage plane along the beam (the orbit's DY/DZ terms).
    "position_um": [0.0, 0.0],
    "height_um": 3.0,
    # Orbit
    "orbit_radius_um": 200.0,
    # Realistic errors (set to 1 / 0 for an ideal stage)
    "angle_scale": 0.885,
    "angle_offset_deg": 0.15,
    "coarse_y_gain": 1.04,
    "axis_tilt_deg": [0.15, 0.10],               # towards Y, towards Z
    "runout_um": 0.8,
    "runout_phase_deg": 40.0,
    "drift_um_per_hour": [0.2, 0.4, 0.3],        # X, Y, Z
    "focus_offset_um": 2.0,
    # Imaging
    "resolution_um": 0.03,                       # Gaussian sigma in focus
    "zone_plate_dr_nm": 45.0,
    "grid_step_um": 0.02,
    # Motor names
    "motors": {"rotation": "CoarseR", "coarse_y": "CoarseY", "fine_y": "FineY",
               "zone_plate": "ZonePlateZ", "energy": "Energy"},
}

_MATERIALS = ("A", "B")


class _Spheroid:
    """One ellipsoid: semi-axes, body -> stage rotation, centre offset, iron particles."""

    def __init__(self, axes_um, euler_deg, offset_um=(0.0, 0.0, 0.0), particles=()):
        self.semi = np.asarray(axes_um, float) / 2.0
        self.body = Rotation.from_euler("zyx", euler_deg, degrees=True).as_matrix()
        self.offset = np.asarray(offset_um, float)
        self.particles = particles


class TomoSample:
    """The simulated object and the stage it sits on.  Distances in µm, angles in degrees."""

    def __init__(self, config: dict | None = None):
        cfg = {**DEFAULTS, **(config or {})}
        cfg["motors"] = {**DEFAULTS["motors"], **(config or {}).get("motors", {})}
        self.cfg = cfg
        self._semi = np.asarray(cfg["ellipsoid_um"], float) / 2.0
        ty, tz = np.deg2rad(np.asarray(cfg["axis_tilt_deg"], float))
        axis = np.array([1.0, np.tan(ty), np.tan(tz)])
        self._axis = axis / np.linalg.norm(axis)
        px, py = cfg["position_um"]
        # Object centre in the stage frame at CoarseY = 0, relative to the rotation axis.
        # The beam probes the stage at (-SampleX, R - FineY), so an object at stage
        # (-px, R - py) shows up at (SampleX, SampleY) = (px, py).
        self.radius = float(cfg["orbit_radius_um"])
        self._c_stage = np.array([-px, self.radius - py, cfg["height_um"]], float)
        self._particles = self._place_particles()
        # The object first, then its neighbours.
        self._spheroids = [_Spheroid(cfg["ellipsoid_um"], cfg["ellipsoid_euler_deg"],
                                     particles=self._particles)]
        self._spheroids += [_Spheroid(n["ellipsoid_um"], n.get("euler_deg", (0.0, 0.0, 0.0)),
                                      n["offset_um"]) for n in cfg["neighbors"]]
        self._body = self._spheroids[0].body             # body -> stage frame
        self._t0 = time.time()
        self._focus_ref = None          # (A0, A1, ZonePlateZ base offset)
        self._cache = {}

    # -- object --------------------------------------------------------

    def _place_particles(self):
        """Non-overlapping spheres wholly inside the ellipsoid: (body xyz, radius, material)."""
        cfg = self.cfg
        rng = np.random.default_rng(cfg["seed"])
        r0, spread = cfg["particle_diameter_um"] / 2.0, cfg["particle_size_spread"]
        out = []
        for i in range(int(cfg["n_particles"])):
            r = r0 * (1.0 + spread * rng.uniform(-1.0, 1.0))
            inner = self._semi - r - 0.05
            if np.any(inner <= 0):
                raise ValueError("particles do not fit inside the ellipsoid")
            for _ in range(10000):
                p = rng.uniform(-inner, inner)
                if np.sum((p / inner) ** 2) > 1.0:
                    continue
                if all(np.linalg.norm(p - q) > r + rq + 0.05 for q, rq, _ in out):
                    out.append((p, r, _MATERIALS[i % 2]))
                    break
            else:
                raise ValueError("could not place the particles without overlap")
        return out

    @property
    def particles(self):
        return list(self._particles)

    # -- geometry ------------------------------------------------------

    def phi(self, angle):
        """Physical rotation (radians) at encoder angle *angle* (degrees)."""
        return np.deg2rad(self.cfg["angle_scale"] * angle + self.cfg["angle_offset_deg"])

    def _rot(self, phi):
        return Rotation.from_rotvec(self._axis * phi).as_matrix()

    def _runout(self, phi):
        r, ps = self.cfg["runout_um"], np.deg2rad(self.cfg["runout_phase_deg"])
        return r * np.array([0.0, np.cos(phi + ps) - np.cos(ps), np.sin(phi + ps) - np.sin(ps)])

    def _drift(self, t):
        if t is None:
            return np.zeros(3)
        hours = (t - self._t0) / 3600.0
        return np.asarray(self.cfg["drift_um_per_hour"], float) * hours

    def center(self, angle, coarse_y, t=None):
        """Lab position of the object's centre.  *t* is a time.time() value; None: no drift."""
        phi = self.phi(angle)
        stage = self._c_stage + np.array([0.0, self.cfg["coarse_y_gain"] * coarse_y, 0.0])
        return self._rot(phi) @ stage + self._runout(phi) + self._drift(t)

    def _z_ref(self):
        """The object's height at CoarseR = 0, CoarseY = 0: where the calibration focuses."""
        return self.center(0.0, 0.0)[2]

    # -- focus ---------------------------------------------------------

    def set_focus_reference(self, A0, A1, base_offset):
        """Take the zone-plate calibration A0 - A1*E (ZonePlateZ units) at *base_offset* as truth."""
        self._focus_ref = (float(A0), float(A1), float(base_offset))

    def focus_physical(self, center, energy):
        """ZonePlateZ position less its offset that focuses on an object centred at *center*."""
        if self._focus_ref is None:
            return None
        A0, A1, base = self._focus_ref
        return (A0 - A1 * energy - base + self.cfg["focus_offset_um"]
                - (center[2] - self._z_ref()))

    def blur_sigma(self, defocus, energy):
        """Gaussian sigma (µm) of the probe at *defocus* µm."""
        na = (HC_EV_NM / energy) / (2.0 * self.cfg["zone_plate_dr_nm"])
        return float(np.hypot(self.cfg["resolution_um"], 0.5 * na * defocus))

    # -- projection ----------------------------------------------------

    def _beta(self, material, energy):
        if material == "A":
            return float(np.interp(energy, _particles._E_A, _particles._BETA_A))
        return float(np.interp(energy, _particles._E_B, _particles._BETA_B))

    def _half_width(self, spheroid, sigma):
        """Half the side of the square its blurred projection fits in."""
        return float(spheroid.semi.max()) + 4.0 * sigma + 0.1

    def _od_map(self, index, phi, energy, sigma):
        """Blurred optical depth of spheroid *index* on a grid centred on it:
        (od, first coord, step)."""
        spheroid = self._spheroids[index]
        key = (index, round(float(phi), 7), round(float(energy), 2), round(float(sigma), 4))
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        half = self._half_width(spheroid, sigma)
        # A strongly blurred image needs no fine grid; 1/15 of the blur keeps it accurate.
        step = max(float(self.cfg["grid_step_um"]), 2.0 * half / 1000.0, sigma / 15.0)
        n = int(np.ceil(2.0 * half / step)) + 1
        g = (np.arange(n) - (n - 1) / 2.0) * step
        gx, gy = np.meshgrid(g, g)                       # rows: Y, columns: X

        M = self._rot(phi) @ spheroid.body               # body -> lab
        od = self.cfg["matrix_od_per_um"] * ellipsoid_chord(M, spheroid.semi, gx, gy)
        mu = self.cfg["matrix_od_per_um"]
        for p, r, mat in spheroid.particles:
            ox, oy, _ = M @ p
            chord = 2.0 * np.sqrt(np.maximum(r * r - (gx - ox) ** 2 - (gy - oy) ** 2, 0.0))
            # the particle displaces matrix
            od += (self._beta(mat, energy) * _particles._OD_SCALE - mu) * chord
        if sigma > 0:
            od = gaussian_filter(od, sigma / step, mode="constant")
        if len(self._cache) > 32 * len(self._spheroids):
            self._cache.clear()
        self._cache[key] = (od, g[0], step)
        return self._cache[key]

    def optical_depth(self, beam_x, beam_y, angle, coarse_y, zp_physical, energy, t=None):
        """Optical depth along beam rays at lab (*beam_x*, *beam_y*).

        *zp_physical* is ZonePlateZ less its software offset; None images in focus.
        """
        C0 = self.center(angle, coarse_y, t)
        phi = self.phi(angle)
        rot = self._rot(phi)
        beam_x, beam_y = np.broadcast_arrays(np.asarray(beam_x, float),
                                             np.asarray(beam_y, float))
        total = np.zeros(beam_x.shape)
        for i, spheroid in enumerate(self._spheroids):
            C = C0 + rot @ spheroid.offset
            focus = self.focus_physical(C, energy)
            defocus = 0.0 if (zp_physical is None or focus is None) else zp_physical - focus
            sigma = self.blur_sigma(defocus, energy)
            dx, dy = beam_x - C[0], beam_y - C[1]
            half = self._half_width(spheroid, sigma)
            if not np.any((np.abs(dx) < half) & (np.abs(dy) < half)):
                continue                                 # nowhere near these rays
            od, g0, step = self._od_map(i, phi, energy, sigma)
            total += map_coordinates(od, [np.atleast_1d(dy - g0) / step,
                                          np.atleast_1d(dx - g0) / step],
                                     order=1, cval=0.0).reshape(beam_x.shape)
        return total

    def beam(self, sample_x, fine_y):
        """Lab ray position for the stage at SampleX *sample_x* and FineY *fine_y*."""
        return -np.asarray(sample_x, float), self.radius - np.asarray(fine_y, float)

    # -- truth ---------------------------------------------------------

    def truth_orbit(self, angles, t=None):
        """Where the object is centred and in focus: ``(coarse_y, sample_x, zone_plate_z)``.

        CoarseY with FineY = 0; ZonePlateZ relative to the zone-plate calibration (the
        orbit database's frame).  The calibration needs no reference for this frame.
        """
        angles = np.atleast_1d(np.asarray(angles, float))
        cy, sx, zp = [], [], []
        for a in angles:
            c0 = self.center(a, 0.0, t)
            dc = self.center(a, 1.0, t) - c0               # per CoarseY µm
            c = (self.radius - c0[1]) / dc[1]
            C = c0 + c * dc
            cy.append(c)
            sx.append(-C[0])
            zp.append(self.cfg["focus_offset_um"] - (C[2] - self._z_ref()))
        return np.array(cy), np.array(sx), np.array(zp)

    def truth_fit(self, angles=None):
        """The true orbit fitted with the orbit model: ``(GY, OrbitParams, rms_y, rms_z)``."""
        from pystxmcontrol.utils.rotation import orbit
        if angles is None:
            angles = np.arange(-60.0, 60.1, 5.0)
        y, x, z = self.truth_orbit(angles)
        GY, params = orbit.fit_global({"sim": {"angle": angles, "coarse_y": y,
                                               "sample_x": x, "zone_plate_z": z}})
        p = params["sim"]
        py, _, pz = orbit.predict(p, angles, GY)
        return GY, p, float(np.sqrt(np.mean((y - py) ** 2))), \
            float(np.sqrt(np.mean((z - pz) ** 2)))

    def summary(self) -> str:
        GY, p, ry, rz = self.truth_fit()
        y, x, z = self.truth_orbit([-60.0, 0.0, 60.0])
        c = self.cfg
        return "\n".join([
            f"[tomo sample] ellipsoid {c['ellipsoid_um']} µm, {len(self._particles)} Fe "
            f"particles ~{c['particle_diameter_um'] * 1000:.0f} nm, orbit radius "
            f"{self.radius:.0f} µm, {len(self._spheroids) - 1} iron-free spheroids around it",
            f"[tomo sample] errors: angle = {c['angle_scale']}*CoarseR + "
            f"{c['angle_offset_deg']}°, CoarseY gain {c['coarse_y_gain']}, axis tilt "
            f"{c['axis_tilt_deg']}°, runout {c['runout_um']} µm, drift "
            f"{c['drift_um_per_hour']} µm/h, focus offset {c['focus_offset_um']} µm",
            f"[tomo sample] true orbit at -60/0/+60°: CoarseY {np.round(y, 2).tolist()}, "
            f"SampleX {np.round(x, 2).tolist()}, ZonePlateZ-cal {np.round(z, 2).tolist()}",
            f"[tomo sample] orbit-model fit (scale 0.89): GY {GY:.4f}, "
            + ", ".join(f"{k} {v:.2f}" for k, v in p.as_dict().items())
            + f"; rms misfit Y {ry:.2f} µm, Z {rz:.2f} µm",
        ])


def ellipsoid_chord(M, semi, gx, gy):
    """Chord length along Z through an ellipsoid at the origin, at lab (*gx*, *gy*).

    *M* maps the ellipsoid's body axes to the lab; *semi* are its semi-axes.  A ray
    ``(gx, gy, 0) + t z`` is inside where ``|A (q + t z)|^2 <= 1`` with
    ``A = diag(1/semi) M^T``; the chord is the spacing of the roots.
    """
    A = M.T / np.asarray(semi, float)[:, None]
    d = A[:, 2]
    e = A[:, 0, None, None] * gx + A[:, 1, None, None] * gy
    dd = float(d @ d)
    de = np.tensordot(d, e, axes=1)
    disc = de * de - dd * ((e * e).sum(0) - 1.0)
    return np.where(disc > 0, 2.0 * np.sqrt(np.maximum(disc, 0.0)) / dd, 0.0)


# ----------------------------------------------------------------------
# server glue
# ----------------------------------------------------------------------

_lock = threading.Lock()
_sample = None
_sample_key = None


def get_sample(config: dict | None = None) -> TomoSample:
    """The shared sample for *config*, rebuilt (and its truth printed) when it changes."""
    global _sample, _sample_key
    key = json.dumps(config or {}, sort_keys=True)
    with _lock:
        if _sample is None or key != _sample_key:
            _sample, _sample_key = TomoSample(config), key
            try:
                print(_sample.summary())
            except Exception as e:                       # the summary is only a report
                log.warning("tomo sample summary failed: %s", e)
        return _sample


def _motor(controller, name):
    try:
        return controller.motors[name]["motor"]
    except (KeyError, AttributeError, TypeError):
        return None


def _read(controller, name, default=None):
    m = _motor(controller, name)
    if m is None:
        return default
    try:
        return float(m.getPos())
    except Exception:
        return default


def _coarse_offset(offset, positions):
    """The scan's coarse offset along one axis, picking the block for a tiled scan."""
    arr = np.atleast_1d(np.asarray(offset, float))
    if arr.size == 1:
        return float(arr[0])
    return float(arr[np.argmin(np.abs(arr - np.median(positions)))])


def _resample(scanInfo, x, y, n):
    """Positions at each of the *n* DAQ samples, timed as dataHandler.interpolate_points does."""
    npos = len(x)
    if npos == n or npos == 0:
        return x, y
    md, dd = scanInfo.get("motorDwell"), scanInfo.get("DAQDwell")
    if scanInfo.get("mode") == "continuousSpiral" and md and dd:
        t_xy = np.arange(npos) * md
        if scanInfo.get("multiTrigger"):
            k = n // npos
            if k >= 1 and k * npos == n:
                t = (t_xy[:, None] + (np.arange(k) * dd + 0.5 * dd)[None, :]).ravel()
                return np.interp(t, t_xy, x), np.interp(t, t_xy, y)
        else:
            t = np.arange(n) * (dd + 0.002275)
            return np.interp(t, t_xy, x), np.interp(t, t_xy, y)
    s = np.linspace(0.0, 1.0, n)
    s0 = np.linspace(0.0, 1.0, npos)
    return np.interp(s, s0, x), np.interp(s, s0, y)


def simulate_line(scanInfo: dict, controller, config: dict | None = None) -> np.ndarray:
    """Detector counts for one line (or spiral trajectory) of a scan, in DAQ-sample order."""
    sample = get_sample(config)
    names = sample.cfg["motors"]

    raw = scanInfo.get("rawData", {}).get("default", {}).get("data")
    n = int(np.size(raw)) if raw is not None else int(scanInfo["xPoints"])

    lp = scanInfo.get("line_positions")
    if scanInfo.get("coarse_only") or lp is None:
        # Coarse stages only: FineY at 0, the line along X at this row's coarse position.
        x = np.asarray(scanInfo["xVal"], float)
        x = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(x)), x)
        fine_y = np.zeros(n)
    else:
        x, y = np.asarray(lp[0], float).ravel(), np.asarray(lp[1], float).ravel()
        if np.ptp(y) == 0 and scanInfo.get("mode") == "continuousLine":
            # A raster line along X: the trajectory carries no Y (the simulated piezo
            # repeats the first row's), so take the row from FineY, which is there.
            fine_y = np.full_like(x, _read(controller, names["fine_y"], 0.0))
        else:
            off = scanInfo.get("offset", (0.0, 0.0))
            fine_y = y - _coarse_offset(off[1], y)
        x, fine_y = _resample(scanInfo, x, fine_y, n)

    angle = _read(controller, names["rotation"], 0.0)
    coarse_y = _read(controller, names["coarse_y"], 0.0)
    zp = _motor(controller, names["zone_plate"])
    zp_physical = None
    if zp is not None:
        if sample._focus_ref is None:
            energy_motor = _motor(controller, names["energy"])
            try:
                cal = energy_motor.config
                sample.set_focus_reference(cal["A0"], cal["A1"],
                                           zp.config.get("base offset", zp.config.get("offset", 0.0)))
            except Exception as e:
                log.warning("tomo sample: no zone-plate calibration, imaging in focus (%s)", e)
        try:
            zp_physical = float(zp.getPos()) - float(zp.config.get("offset", 0.0))
        except Exception:
            zp_physical = None

    energy = float(scanInfo.get("energy", 700.0))
    bx, by = sample.beam(x, fine_y)
    od = sample.optical_depth(bx, by, angle, coarse_y, zp_physical, energy, t=time.time())

    dwell = scanInfo.get("DAQDwell") if scanInfo.get("mode") == "continuousSpiral" else None
    dwell = float(dwell or scanInfo.get("dwell", 1.0))
    mean = np.exp(-od) * PHOTON_FLUX * dwell / 1000.0
    return np.random.poisson(np.maximum(mean, 0.0)).astype(float)
