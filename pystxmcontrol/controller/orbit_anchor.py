"""Measure orbit anchors: find, centre and focus the sample at one rotation angle.

An anchor is the motor position that puts the sample in the beam and in focus at one
CoarseR angle: ``(CoarseR, CoarseY, SampleX, ZonePlateZ)`` with the fine Y piezo at 0,
the convention the orbit model and the tilt-series tracker share.  A few anchors near
0° fit a sample's orbit (``utils.rotation.orbit``); more, stepping outward on both
sides, pin it down for a tilt series.

:func:`measure_anchor` does one angle:

1. Put Energy on the anchor energy (once; moving it resets ZonePlateZ) and turn CoarseR.
2. Start from the orbit prediction when the sample already has anchors, else from the
   current CoarseY, SampleX and ZonePlateZ.
3. Take a wide search image (a tall, narrow one suits an orbit, which moves in Y); if
   the sample is not in it, take more above and below, up to ``max_search_images``.
   Find the sample's mask and move CoarseY onto it.  CoarseY
   rides on the rotation stage, so a CoarseY move shifts the sample in the image by
   about ``cos(phi)`` times as much; the centring iterates with fine images, refining
   that gain from each move, until the sample is within ``center_tol``.
4. Focus: focus scans along three parallel lines through the sample's centre, their
   sharpness-against-ZonePlateZ curves summed and fitted with a Lorentzian.  A curve
   with no peak moves the search outward, one rising to an edge recentres there, one
   with the peak off-centre is repeated around it; ZonePlateZ goes to the peak.
5. Re-centre at focus and record the anchor (approved) in the orbit database.

:class:`AnchorSession` wraps that for a script: it finds or creates the database
sample, predicts the start of each new anchor from the ones already taken, and
suggests where the next anchor is worth taking.  Everything reaches the instrument
through ``tilt_series.ClientInstrument``, so the same code serves a script, the CLI
and (later) an agent tool.
"""

import logging
from dataclasses import asdict, dataclass, field

import numpy as np
from scipy.ndimage import gaussian_filter1d, label

from pystxmcontrol.controller.orbit_database import relative_z
from pystxmcontrol.controller.scan_conversion import build_scan_region
from pystxmcontrol.controller.tilt_series import (ENERGY_MATCH_EV, ClientInstrument,
                                                  TrackingError, plan_series)
from pystxmcontrol.utils.rotation import imaging, orbit

log = logging.getLogger(__name__)


#: GY outside this range, from the other samples' orbits, is not trusted.
GY_PLAUSIBLE = (0.6, 1.4)


class AnchorError(TrackingError):
    """An anchor could not be measured (sample not found, focus not found, ...)."""


class SampleNotFound(AnchorError):
    """The sample is not in the image (or, from a search, in any of the images)."""


def image_shape(rng, points):
    """``((x_range, y_range), (x_points, y_points))`` from single numbers or (x, y) pairs."""
    def pair(v, what):
        if np.ndim(v) == 0:
            return (v, v)
        if len(v) != 2:
            raise ValueError(f"{what} must be one number or an (x, y) pair, not {v!r}")
        return tuple(v)

    rx, ry = (float(v) for v in pair(rng, "range"))
    if not (rx > 0 and ry > 0):
        raise ValueError(f"image ranges must be positive, not {rng!r}")
    if np.ndim(points) == 0:
        pixel = max(rx, ry) / int(points)
        nx, ny = max(1, round(rx / pixel)), max(1, round(ry / pixel))
    else:
        nx, ny = (int(v) for v in pair(points, "points"))
    if nx < 1 or ny < 1:
        raise ValueError(f"image points must be positive, not {points!r}")
    return (rx, ry), (nx, ny)


@dataclass
class AnchorConfig:
    """How an anchor is measured.  Distances in µm, dwell in ms."""

    energy: float                            # eV; every scan of the anchor runs here
    dwell: float = 1.0

    # Ranges and points: one number for a square image, or an (x, y) pair.  One number of
    # points with a rectangular range is the longer side's; the other gets the same pixel.
    search_range: float | tuple = 30.0       # first image, to find the sample
    search_points: int | tuple = 120
    max_search_range: float = 80.0           # tallest search image (uncertain prediction)
    max_search_images: int = 7               # search images, stepping out in Y, per anchor
    fine_range: float | tuple = 12.0         # centring images
    fine_points: int | tuple = 96
    threshold: float = 0.3                   # mask: fraction of the OD maximum...
    noise_sigma: float = 6.0                 # ...and at least this many background sigmas
    open_kernel: int = 3
    close_kernel: int = 3
    center_tol: float = 0.2                  # stop centring below this shift
    max_center_iter: int = 6
    rough_center_tol: float = 1.5            # enough before focusing, if blur stops it there

    # Focus: each focus measurement sums the sharpness of parallel focus lines through
    # the sample's centre, so it does not hang on the few particles one line crosses.
    focus_line: float = 6.0                  # length of each focus line
    focus_points: int = 150                  # points along it (40 nm: finer than the blur)
    focus_lines: tuple = (-0.4, 0.0, 0.4)    # their Y offsets from the centre
    focus_range: float = 40.0                # ZonePlateZ span of each focus scan
    focus_steps: int = 41
    focus_dwell: float | None = None         # default: 3 x dwell
    max_focus_search: float = 120.0          # search for focus up to ± this from the start
    max_focus_measurements: int = 8

    rotation_motor: str = "CoarseR"
    x_motor: str = "SampleX"
    y_motor: str = "CoarseY"
    z_motor: str = "ZonePlateZ"
    energy_motor: str = "Energy"

    # Extra ScanModel fields for every scan (proposal, sample_description, daq_list...).
    scan_fields: dict = field(default_factory=dict)

    def __post_init__(self):
        for name in ("search", "fine"):
            image_shape(getattr(self, f"{name}_range"), getattr(self, f"{name}_points"))
        if self.max_search_images < 1:
            raise ValueError("max_search_images must be at least 1")

    def image_scan(self, x, y, rng, points) -> dict:
        (rx, ry), (nx, ny) = image_shape(rng, points)
        return {**self._common(self.dwell), "scan_type": "Image",
                "x_center": float(x), "x_range": rx, "x_points": nx,
                "y_center": float(y), "y_range": ry, "y_points": ny}

    def search_shape(self, y_range: float | None = None):
        """``((x, y) range, (x, y) points)`` of the search image; *y_range* makes it
        taller at the same pixel size (never shorter than configured)."""
        (rx, ry), (nx, ny) = image_shape(self.search_range, self.search_points)
        tall = max(ry, float(y_range or 0.0))
        return (rx, tall), (nx, max(ny, round(ny * tall / ry)))

    def focus_scan(self, x, y, z, z_range, z_steps) -> dict:
        line = self.focus_line
        return {**self._common(self.focus_dwell or 3 * self.dwell), "scan_type": "Focus",
                "z_motor": self.z_motor,
                "x_center": float(x), "x_range": float(line),
                "x_points": int(self.focus_points),
                "y_center": float(y), "y_range": 0.0, "y_points": int(z_steps),
                "z_center": float(z), "z_range": float(z_range), "z_points": int(z_steps)}

    def estimate_s(self, focus_measurements: int = 1, images: int = 4) -> float:
        """Rough time for one anchor: the search image, the centring images and
        *focus_measurements* focus measurements (one when the start is near focus; each
        search step outward adds one)."""
        from pystxmcontrol.utils.progress import scan_time_s
        search = scan_time_s(self.image_scan(0, 0, self.search_range, self.search_points))
        fine = scan_time_s(self.image_scan(0, 0, self.fine_range, self.fine_points))
        focus = scan_time_s(self.focus_scan(0, 0, 0, self.focus_range, self.focus_steps))
        return (search + (images - 1) * fine
                + focus_measurements * len(self.focus_lines) * focus)

    def _common(self, dwell) -> dict:
        return {"daq_list": ["default"], **self.scan_fields,
                "spiral": False, "autofocus": False, "dwell": float(dwell),
                "energy_start": float(self.energy), "energy_stop": float(self.energy),
                "energy_points": 1}


@dataclass
class AnchorResult:
    """One measured anchor and how it was found."""

    angle: float
    coarse_y: float
    sample_x: float
    zone_plate_z: float
    energy: float
    zp_calibration: float | None
    zp_offset: float | None
    start: dict                              # where the search started
    predicted: bool                          # start came from the orbit fit
    centre_shifts: list                      # (dy, dx) of each centring image, µm
    y_gain: float                            # learned image shift per CoarseY µm
    focus: list                              # per pass {"z", "sharpness", "best", "status"}
    files: list = field(default_factory=list)
    point_id: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        dy, dx = self.centre_shifts[-1] if self.centre_shifts else (0.0, 0.0)
        return (f"anchor at CoarseR {self.angle:.2f}°: CoarseY {self.coarse_y:.2f}, "
                f"SampleX {self.sample_x:.2f}, ZonePlateZ {self.zone_plate_z:.2f} "
                f"(last centring shift {dy:+.2f}/{dx:+.2f} µm, CoarseY gain "
                f"{self.y_gain:.2f}, {len(self.files)} scans)"
                + (f", recorded as point {self.point_id}" if self.point_id else ""))


# ----------------------------------------------------------------------
# image analysis
# ----------------------------------------------------------------------

def mask_shift(od, xstep, ystep, cfg: AnchorConfig):
    """``(dy, dx)`` µm of the sample mask's bounding-box centre from the image centre.

    The mask threshold is ``cfg.threshold`` of the OD maximum.  The image counts as
    empty (:class:`SampleNotFound`) unless the maximum stands
    ``cfg.noise_sigma`` sigmas above the pixels below that threshold: an image of noise
    alone has a maximum only ~4 sigma up, while a sample stands far above its background.
    """
    od = np.asarray(od, float)
    peak = float(np.max(od))
    threshold = cfg.threshold * peak
    background = od[od < threshold]
    if threshold <= 0 or background.size < 10 or \
            peak < background.mean() + cfg.noise_sigma * background.std():
        raise SampleNotFound("sample not found: nothing in the image stands above the "
                             "background noise")
    mask = imaging.center_mask(od, threshold, cfg.open_kernel, cfg.close_kernel)
    # Specks of noise all over a faint image would give a box around the whole image,
    # which looks centred.  Pieces of a broken-up sample are comparable in size and stay.
    pieces, n = label(mask)
    if n > 1:
        area = np.bincount(pieces.ravel())
        area[0] = 0
        mask = (area >= 0.2 * area.max())[pieces]
    try:
        return imaging.bounding_box_shift(mask, xstep, ystep)
    except ValueError as e:
        raise SampleNotFound(f"sample not found: {e}") from e


def focus_positions(z_center, z_range, z_steps) -> np.ndarray:
    """The ZonePlateZ of each row of a focus scan, as the server builds them."""
    r = build_scan_region(0.0, 0.0, 1, 0.0, 0.0, 1, z_center, z_range, z_steps)
    return np.linspace(r["zStart"], r["zStop"], int(z_steps))


def focus_sharpness(counts) -> np.ndarray:
    """Sharpness of each row (ZonePlateZ step) of a focus scan.

    Each row is normalised by its mean, lightly smoothed and scored by the sum of its
    squared gradient: edges are steepest in focus, and the normalisation keeps a change
    of flux from looking like a change of focus.
    """
    a = np.asarray(counts, float)
    while a.ndim > 2:
        a = a[0]
    mean = a.mean(axis=1, keepdims=True)
    mean[mean == 0] = 1.0
    rows = gaussian_filter1d(a / mean, 1.0, axis=1)
    return np.sum(np.diff(rows, axis=1) ** 2, axis=1)


FOCUS_FOUND, FOCUS_EDGE, FOCUS_NONE = "found", "edge", "none"


def best_focus(z, sharpness, min_snr: float = 5.0):
    """``(z_best, status)`` from one focus scan's sharpness curve.

    Sharpness against ZonePlateZ is a cusp with long tails (blur grows linearly with
    defocus), so a Lorentzian on a constant background is fitted to the whole curve:
    using every row, rather than the few around the maximum, keeps photon noise from
    moving the answer by a depth of focus.  *status* is

    * ``"found"``: the peak is inside the scanned range; *z_best* is its centre;
    * ``"edge"``: the curve rises toward one end (the peak, or its tail, lies past it);
      *z_best* is that end, so the next scan can be centred there;
    * ``"none"``: nothing stands *min_snr* times the fit residual above the background
      (no structure under the line, or focus very far away); *z_best* is the middle.
    """
    from scipy.optimize import curve_fit

    z, s = np.asarray(z, float), np.asarray(sharpness, float)
    n = len(s)
    lo, hi = float(z.min()), float(z.max())
    zmid, span = (lo + hi) / 2.0, (hi - lo) or 1.0
    step = span / max(1, n - 1)
    if n < 7 or not np.all(np.isfinite(s)) or np.ptp(s) == 0:
        return zmid, FOCUS_NONE
    u = (s - s.min()) / np.ptp(s)
    smooth = gaussian_filter1d(u, 1.5, mode="nearest")
    i = int(np.argmax(smooth))

    def model(zz, amp, z0, w, c):
        return amp / (1.0 + ((zz - z0) / w) ** 2) + c

    try:
        p, _ = curve_fit(model, z, u,
                         p0=[smooth[i] - np.median(smooth), z[i], span / 10,
                             float(np.median(smooth))],
                         bounds=([0, lo - 2 * span, step, -1.0],
                                 [np.inf, hi + 2 * span, 2 * span, 2.0]),
                         maxfev=5000)
    except (RuntimeError, ValueError):
        return zmid, FOCUS_NONE
    z0 = float(p[1])
    fitted = model(z, *p)
    noise = float(np.std(u - fitted)) or 1e-12
    if np.ptp(fitted) < min_snr * noise:          # no peak or trend above the noise
        return zmid, FOCUS_NONE
    if z0 <= lo + step:
        return lo, FOCUS_EDGE
    if z0 >= hi - step:
        return hi, FOCUS_EDGE
    return z0, FOCUS_FOUND


# ----------------------------------------------------------------------
# measurement
# ----------------------------------------------------------------------

class _Scans:
    """Run scans through the instrument, cancelling the one in progress on Ctrl-C."""

    def __init__(self, inst: ClientInstrument, log_fn):
        self.inst, self.log, self.files = inst, log_fn, []

    def run(self, scan: dict, what: str):
        try:
            path = self.inst.run_scan(scan)
        except KeyboardInterrupt:
            self.inst.cancel()
            raise
        self.files.append(path)
        self.log(f"  {what}: {path}")
        return path, self.inst.counts(path)


#: A scan leaves its X motor at most this far (µm) before the start of its last line.
PARKED_UM = 1.0


def parked_scan_centre(inst: ClientInstrument, cfg: AnchorConfig):
    """``(x, y)`` centre of the last scan if the X motor still sits where that scan left
    it, else None.

    A scan does not go back to its centre: it leaves SampleX at the left end of its last
    line, just before the image's edge.  Starting there would put the next image half a
    field to the left, and each restart another half.
    """
    x = inst.position(cfg.x_motor)
    for scan in inst.last_scans():
        if scan.get("x_motor") != cfg.x_motor or scan.get("y_motor") != "SampleY":
            continue
        for region in (scan.get("scan_regions") or {}).values():
            if float(region["xRange"]) > 0 and \
                    0.0 <= float(region["xStart"]) - x <= PARKED_UM:
                return float(region["xCenter"]), float(region["yCenter"])
    return None


def measure_anchor(inst: ClientInstrument, cfg: AnchorConfig, angle: float | None = None,
                   start: dict | None = None, db=None, sample_id: int | None = None,
                   notes: str | None = None, log_fn=print, predicted: bool | None = None,
                   search_range: float | None = None) -> AnchorResult:
    """Find, centre and focus the sample at *angle* (None: where CoarseR is now).

    *start* is ``{coarse_y, sample_x, zone_plate_z}`` to search from; missing keys are
    read from the motors, or are the centre of the last scan if the motors have not been
    moved since it (:func:`parked_scan_centre`).  *predicted* says it is an orbit prediction (default: True
    when *start* is given), for the log.  *search_range* is the height (Y, µm) of the
    search images when the start is uncertain and they should be taller than configured
    (same pixel size).  SampleX is left on the anchor.  With *db* and *sample_id*, the
    anchor is recorded there.  Raises :class:`AnchorError` when the sample or its
    focus cannot be found.
    """
    scans = _Scans(inst, log_fn)
    if abs(inst.energy() - cfg.energy) > ENERGY_MATCH_EV:
        log_fn(f"Energy -> {cfg.energy} eV (ZonePlateZ goes to its calibration)")
        inst.move(cfg.energy_motor, cfg.energy)
    if angle is not None:
        inst.move(cfg.rotation_motor, angle)

    if predicted is None:
        predicted = bool(start)
    start = dict(start or {})
    if "coarse_y" not in start or "sample_x" not in start:
        centre_xy = parked_scan_centre(inst, cfg)
        if centre_xy is not None:
            log_fn(f"SampleX is where the last scan left it; starting from that scan's "
                   f"centre, ({centre_xy[0]:.2f}, {centre_xy[1]:.2f})")
            start.setdefault("sample_x", centre_xy[0])
            start.setdefault("coarse_y", centre_xy[1])
    start.setdefault("coarse_y", inst.position(cfg.y_motor))
    start.setdefault("sample_x", inst.position(cfg.x_motor))
    start.setdefault("zone_plate_z", inst.position(cfg.z_motor))
    inst.move(cfg.y_motor, start["coarse_y"])
    inst.move(cfg.z_motor, start["zone_plate_z"])
    log_fn(f"anchor at CoarseR {inst.position(cfg.rotation_motor):.2f}°, starting from "
           f"CoarseY {start['coarse_y']:.2f}, SampleX {start['sample_x']:.2f}, "
           f"ZonePlateZ {start['zone_plate_z']:.2f}"
           + (" (orbit prediction)" if predicted else ""))

    # Image shift per CoarseY µm: cos(phi) until a move measures it.  A measured one is
    # kept within 40% of that, so one noisy image cannot send CoarseY far off.
    cos_phi = float(1.0 / orbit.basis(inst.position(cfg.rotation_motor))[0])
    state = {"y": float(start["coarse_y"]), "x": float(start["sample_x"]), "gain": cos_phi}
    shifts = []
    search_shape = cfg.search_shape(search_range)
    fine_shape = image_shape(cfg.fine_range, cfg.fine_points)

    def image(shape, what):
        (rx, ry), (nx, ny) = shape
        _, counts = scans.run(cfg.image_scan(state["x"], state["y"], (rx, ry), (nx, ny)),
                              what)
        dy, dx = mask_shift(imaging.od_image(counts), rx / nx, ry / ny, cfg)
        shifts.append((dy, dx))
        return dy, dx

    def search(what):
        """Search images at the current position, then alternately above and below it,
        until one shows the sample.  CoarseY moves with each, so FineY stays centred.
        Raises SampleNotFound, with CoarseY back where it started, after
        cfg.max_search_images."""
        y0 = state["y"]
        # Neighbouring images overlap by a fifth; a CoarseY µm covers only `gain` µm.
        step = 0.8 * search_shape[0][1] / state["gain"]
        for i in range(cfg.max_search_images):
            offset = (i + 1) // 2 * (1 if i % 2 else -1) * step
            if i:
                state["y"] = y0 + offset
                log_fn(f"  sample not in view; looking at CoarseY {state['y']:.2f} "
                       f"({offset:+.1f} µm)")
                inst.move(cfg.y_motor, state["y"])
            try:
                return image(search_shape, what if i == 0 else f"{what} {i + 1}")
            except SampleNotFound:
                continue
        state["y"] = y0
        inst.move(cfg.y_motor, y0)
        reach = cfg.max_search_images // 2 * step + search_shape[0][1] / 2 / state["gain"]
        raise SampleNotFound(
            f"sample not found in {cfg.max_search_images} search image(s) "
            f"{search_shape[0][0]:g} µm wide, out to CoarseY {y0:.1f} ± {reach:.0f} µm")

    def centre(first, what, accept):
        """Centre by moving CoarseY (FineY stays 0) and the SampleX scan centre, from
        the shift *first* a search image gave, or a fine image when it is None.  Aims
        for cfg.center_tol; after cfg.max_center_iter steps, *accept* µm will do."""
        dy, dx = first if first is not None else image(fine_shape, what)
        for i in range(cfg.max_center_iter):
            if max(abs(dy), abs(dx)) <= cfg.center_tol and i > 0:
                return
            move = dy / state["gain"]
            state["y"] += move
            state["x"] += dx
            inst.move(cfg.y_motor, state["y"])
            try:
                new_dy, dx = image(fine_shape, f"centring image {i + 1}")
            except SampleNotFound:
                # The move did not bring it into the small image: look wider from here.
                dy, dx = search(f"search image after centring move {i + 1}")
                continue
            if abs(move) > 0.3:
                # How far the sample moved in the image per µm of CoarseY.
                state["gain"] = float(np.clip((dy - new_dy) / move,
                                              0.6 * cos_phi, 1.4 * cos_phi))
            dy = new_dy
        if max(abs(dy), abs(dx)) > accept:
            raise AnchorError(f"could not centre the sample within {accept} µm in "
                              f"{cfg.max_center_iter} steps (last shift {dy:+.2f}, "
                              f"{dx:+.2f} µm)")

    def focus(z_center, what):
        """One focus measurement: a focus scan along each of cfg.focus_lines, their
        sharpness curves (each normalised to its mean) summed and fitted."""
        z = focus_positions(z_center, cfg.focus_range, cfg.focus_steps)
        total = np.zeros(len(z))
        for k, dy in enumerate(cfg.focus_lines):
            _, counts = scans.run(cfg.focus_scan(state["x"], state["y"] + dy, z_center,
                                                 cfg.focus_range, cfg.focus_steps),
                                  f"{what}, line {k + 1}/{len(cfg.focus_lines)}")
            s = focus_sharpness(counts)
            total += s / (s.mean() or 1.0)
        best, status = best_focus(z, total)
        return {"z": z.tolist(), "sharpness": total.tolist(), "best": best,
                "status": status}

    # Out of focus the image is blurred and noisy; it is centred again once focused.
    centre(search("search image"), "centring image",
           accept=max(cfg.center_tol, cfg.rough_center_tol))

    # Focus.  A measurement with a peak near its centre ends the search; one with the
    # peak off-centre is repeated centred on it (once), so the fit sees both sides.
    # One with the curve rising to an edge recentres on that edge.  One with no peak
    # moves to the next window out (alternating sides of the start, up to
    # ±max_focus_search), unless an earlier one pointed somewhere.
    z_start = float(start["zone_plate_z"])
    windows = [z_start + k * cfg.focus_range * sign
               for k in range(1, int(cfg.max_focus_search // cfg.focus_range) + 1)
               for sign in (1, -1)]
    passes, z_center, recentred, z_best = [], z_start, False, None
    while z_best is None:
        if len(passes) >= cfg.max_focus_measurements:
            raise AnchorError(f"focus not found in {len(passes)} focus measurements "
                              f"around ZonePlateZ {z_start:.1f}")
        p = focus(z_center, f"focus {len(passes) + 1}")
        passes.append(p)
        if p["status"] == FOCUS_FOUND:
            if recentred or abs(p["best"] - z_center) <= cfg.focus_range / 4:
                z_best = p["best"]
            else:
                recentred, z_center = True, p["best"]
        elif p["status"] == FOCUS_EDGE:
            log_fn(f"  focus lies past {p['best']:.1f}; scanning around it")
            z_center = p["best"]
        elif any(q["status"] != FOCUS_NONE for q in passes):
            z_center = next(q["best"] for q in reversed(passes)
                            if q["status"] != FOCUS_NONE)
        elif windows:
            z_center = windows.pop(0)
            log_fn(f"  no focus in this range; trying around {z_center:.1f}")
        else:
            raise AnchorError(f"focus not found within ±{cfg.max_focus_search:g} µm of "
                              f"ZonePlateZ {z_start:.1f}")
    inst.move(cfg.z_motor, z_best)
    log_fn(f"  focus at ZonePlateZ {z_best:.2f}")

    centre(None, "centring image", accept=cfg.center_tol)
    inst.move(cfg.x_motor, state["x"])

    zp_cal = inst.zp_calibration(cfg.energy)
    zp_off = inst.zp_offset(cfg.z_motor)
    result = AnchorResult(
        angle=inst.position(cfg.rotation_motor), coarse_y=inst.position(cfg.y_motor),
        sample_x=state["x"], zone_plate_z=inst.position(cfg.z_motor), energy=cfg.energy,
        zp_calibration=zp_cal, zp_offset=zp_off, start=start, predicted=predicted,
        centre_shifts=[list(s) for s in shifts], y_gain=state["gain"],
        focus=passes, files=list(scans.files))
    if db is not None and sample_id is not None:
        # Keywords throughout: OrbitDatabaseClient takes no positional arguments.
        result.point_id = db.add_point(
            sample_id=sample_id, angle=result.angle, coarse_y=result.coarse_y,
            sample_x=result.sample_x, zone_plate_z=result.zone_plate_z, kind="anchor",
            energy=cfg.energy, zp_calibration=zp_cal, zp_offset=zp_off, z_measured=True, scan_file=scans.files[-1], notes=notes)
    log_fn(result.summary())
    return result


# ----------------------------------------------------------------------
# a session of anchors for one sample
# ----------------------------------------------------------------------

class AnchorSession:
    """Anchors for one sample, from a script.

    ``AnchorSession(S, sample="my sample", energy=708)`` with a ``scripter`` *S* finds
    the orbit-database sample with that label (the most recent one) or creates it;
    ``sample=<int>`` uses that id.  :meth:`measure` takes one anchor, starting from the
    orbit predicted by the anchors so far once there are two.  With ``create=False`` a
    label that is not in the database is an error (for planning from anchors that
    should already exist, such as a tilt series).
    """

    def __init__(self, scripter_or_client, sample, energy: float, GY: float | None = None,
                 log_fn=print, instrument=None, db=None, create: bool = True, **config):
        """*instrument* and *db* replace the ones built from the client (for tests, or
        an ``OrbitDatabase`` opened directly)."""
        from pystxmcontrol.controller.instrument_client import ScripterClient
        from pystxmcontrol.controller.orbit_database import OrbitDatabaseClient

        client = scripter_or_client
        if client is not None and not hasattr(client, "send_message"):
            client = ScripterClient(client)
            client.get_config()
        self.inst = instrument or ClientInstrument(client)
        self.db = db or OrbitDatabaseClient(client)
        self.cfg = AnchorConfig(energy=energy, **config)
        self.log = log_fn
        self.sample_id = self._sample(sample, create)
        self._GY = GY
        self.results: list[AnchorResult] = []

    def _sample(self, sample, create: bool = True) -> int:
        if isinstance(sample, int):
            if not self.db.get_sample(sample_id=sample):
                raise ValueError(f"no orbit-database sample {sample}")
            return sample
        matches = [s for s in self.db.list_samples() if s["label"] == sample]
        if matches:
            sid = max(int(s["id"]) for s in matches)
            self.log(f"orbit-database sample {sid} ({sample!r}), adding to its anchors")
            return sid
        if not create:
            raise ValueError(f"no orbit-database sample labelled {sample!r}")
        sid = int(self.db.create_sample(label=str(sample)))
        self.log(f"orbit-database sample {sid} ({sample!r}) created")
        return sid

    # -- orbit ----------------------------------------------------------

    def anchors(self) -> list[dict]:
        """This sample's approved anchors from the database."""
        return self.db.get_points(sample_id=self.sample_id, approved_only=True, kinds=["anchor"])

    def GY(self) -> float:
        """The GY to fit this sample with: the one given to the session, else the
        other samples' GY refined by this sample's own anchors."""
        return self._GY_and_sigma(self.anchors())[0]

    def _GY_and_sigma(self, anchors) -> tuple[float, float]:
        """GY and its 1-sigma uncertainty (0 when it was given to the session)."""
        if self._GY is not None:
            return float(self._GY), 0.0
        return orbit.refine_GY([a["angle"] for a in anchors],
                               [a["coarse_y"] for a in anchors],
                               [relative_z(a) for a in anchors], self._history_GY())

    def _history_GY(self) -> float:
        """GY from the other samples' orbits, else the default.  Only orbits that span
        enough tilt count: a few anchors near zero say almost nothing about GY."""
        history = {k: v for k, v in self.db.orbit_samples(exclude=[self.sample_id]).items()
                   if orbit.auto_small_terms(v["angle"])}
        if history:
            try:
                gy = float(orbit.fit_global(history)[0])
            except Exception as e:
                self.log(f"global fit for GY failed ({e}); using {orbit.DEFAULT_GY}")
            else:
                if GY_PLAUSIBLE[0] <= gy <= GY_PLAUSIBLE[1]:
                    return gy
                self.log(f"GY {gy:.2f} from the other samples' orbits is implausible "
                         f"(bad anchors in the history?); using {orbit.DEFAULT_GY}")
        return orbit.DEFAULT_GY

    def plan(self, angles):
        """The orbit fitted to the anchors so far, predicted at *angles* (a SeriesPlan);
        None with fewer than two anchors."""
        anchors = self.anchors()
        if len(anchors) < 2:
            return None
        GY, sigma = self._GY_and_sigma(anchors)

        def fitted(gy):
            return plan_series(anchors, angles, {}, energy=self.cfg.energy,
                               zp_calibration=self.inst.zp_calibration, GY=gy)

        plan = fitted(GY)
        if sigma:
            # The fit takes GY as exact; add what its uncertainty does to the prediction.
            lo, hi = fitted(GY - sigma), fitted(GY + sigma)
            for name, key in (("sigma_y", "coarse_y"), ("sigma_z", "zone_plate_z")):
                setattr(plan, name, [
                    float(np.hypot(s, (getattr(h, key) - getattr(l, key)) / 2.0))
                    for s, l, h in zip(getattr(plan, name), lo.targets, hi.targets)])
        return plan

    def predict(self, angle: float) -> dict | None:
        """``{coarse_y, sample_x, zone_plate_z, sigma_y, sigma_z}`` at *angle* from the
        anchors so far; None with fewer than two."""
        plan = self.plan([angle])
        if plan is None:
            return None
        t = plan.targets[0]
        return {"coarse_y": t.coarse_y, "sample_x": t.sample_x,
                "zone_plate_z": t.zone_plate_z, "sigma_y": float(plan.sigma_y[0]),
                "sigma_z": float(plan.sigma_z[0])}

    def suggest_next(self, step: float = 10.0, limit: float = 80.0) -> float | None:
        """The next anchor angle: one *step* beyond the anchors taken so far, on the side
        that has reached less far from 0°, so the two sides stay balanced.  When they are
        level, the side where the prediction is less certain (CoarseY and ZonePlateZ
        together; needs 3+ anchors), else the negative one.  None once both sides have
        reached ±*limit*.

        Uncertainty alone cannot choose the side: it is larger further out, so the side
        that is already ahead would always win and the other never be measured."""
        angles = sorted(a["angle"] for a in self.anchors())
        if not angles:
            return 0.0
        candidates = [a for a in (angles[0] - step, angles[-1] + step) if abs(a) <= limit]
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        below, above = candidates
        # Recorded angles are read back from the motor, so "level" needs some slack.
        if abs(abs(below) - abs(above)) > step / 4:
            return min(candidates, key=abs)
        plan = self.plan(candidates)
        if plan is not None:
            sigma = np.hypot(plan.sigma_y, plan.sigma_z)
            if np.all(np.isfinite(sigma)):
                return float(candidates[int(np.argmax(sigma))])
        return below

    # -- measuring ------------------------------------------------------

    def measure(self, angle: float | None = None, use_prediction: bool = True,
                notes: str | None = None, start: dict | None = None) -> AnchorResult:
        """Measure and record one anchor at *angle*.

        *start* is your own estimate of where the sample is, any of ``coarse_y``,
        ``sample_x`` and ``zone_plate_z``; it replaces those of the prediction.

        With two or more anchors (and *use_prediction*) the search starts from the
        orbit prediction, its search images made taller to cover the prediction's CoarseY
        uncertainty; with one, from that anchor; with none, from the motors.
        """
        given = dict(start or {})
        unknown = set(given) - {"coarse_y", "sample_x", "zone_plate_z"}
        if unknown:
            raise ValueError(f"unknown start position(s): {', '.join(sorted(unknown))}")
        start, search_range, predicted = None, None, False
        if use_prediction and angle is not None:
            pred = self.predict(angle)
            if pred is not None:
                predicted = True
                sigma_y = pred.pop("sigma_y")
                sigma_z = pred.pop("sigma_z")
                start = pred
                self.log(f"  predicted CoarseY {pred['coarse_y']:.2f} ± {sigma_y:.2f}, "
                         f"ZonePlateZ {pred['zone_plate_z']:.2f} ± {sigma_z:.2f} µm")
                if np.isfinite(sigma_y):
                    search_range = min(6 * sigma_y + 10.0, self.cfg.max_search_range)
            else:
                anchors = self.anchors()
                if anchors:
                    near = min(anchors, key=lambda a: abs(a["angle"] - angle))
                    start = {k: float(near[k]) for k in
                             ("coarse_y", "sample_x", "zone_plate_z")}
                    if near.get("zp_calibration") is not None:
                        # Stored relative to the calibration; back to a motor position.
                        start["zone_plate_z"] = (float(near["zone_plate_z"])
                                                 - float(near["zp_calibration"])
                                                 + float(self.inst.zp_calibration(
                                                     self.cfg.energy)))
        if given:
            start = {**(start or {}), **given}
            predicted = predicted and len(given) < 3
        result = measure_anchor(self.inst, self.cfg, angle=angle, start=start, db=self.db,
                                sample_id=self.sample_id, notes=notes, log_fn=self.log,
                                predicted=predicted, search_range=search_range)
        if predicted:
            self.log(f"  prediction was off by CoarseY {result.coarse_y - start['coarse_y']:+.2f}, "
                     f"SampleX {result.sample_x - start['sample_x']:+.2f}, ZonePlateZ "
                     f"{result.zone_plate_z - start['zone_plate_z']:+.2f} µm")
        self.results.append(result)
        return result

    def reach(self, angle: float, max_extra: int = 2, notes: str | None = None,
              start: dict | None = None) -> list[AnchorResult]:
        """:meth:`measure` at *angle*; if the sample is not found there, get a better
        estimate first: measure an anchor halfway back toward the nearest one, which
        refits the orbit closer to *angle*, and try again.  At most *max_extra* halfway
        anchors.  *start* is as for :meth:`measure`, for the first try at *angle*.
        Returns the anchors measured, *angle* last; raises AnchorError when it
        still cannot be found (the halfway anchors stay in the database).
        """
        done, target, extra = [], float(angle), 0
        while True:
            try:
                done.append(self.measure(target, notes=notes, start=start))
            except SampleNotFound as e:
                start = None
                angles = [a["angle"] for a in self.anchors()]
                near = min(angles, key=lambda a: abs(a - target)) if angles else target
                if extra >= max_extra or abs(target - near) < 2.0:
                    raise
                extra += 1
                target = (target + near) / 2.0
                self.log(f"  {e}")
                self.log(f"  taking an anchor at {target:.2f}° first, to improve the "
                         f"estimate at {angle:g}° ({extra}/{max_extra})")
                continue
            if target == float(angle):
                return done
            target = float(angle)

    def table(self, angles) -> str:
        """The current fit's predicted orbit with its ± at *angles*, for a look."""
        plan = self.plan(angles)
        if plan is None:
            return "fewer than two anchors: no orbit yet"
        return plan.table()
