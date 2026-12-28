"""What the dashboard is about to scan, and how that becomes a scan model.

``ScanDefinition`` holds the editable scan geometry — the spatial regions, the
energy regions, the focus/line model — and turns it into the region dictionaries
the server expects.  It is deliberately Qt-free: the window reads its widgets,
pushes the values in here, and asks for the compiled result.  That split is what
makes the geometry testable on its own, and it keeps the region lists in one
named place instead of spread across a dozen window methods that each mutated
them.

Region dictionaries come in two shapes, and the difference matters:

*model* regions are what the user edits — ``{xCenter, yCenter, xRange, yRange,
xPoints, yPoints}``.  *scan* regions are what the server runs, adding the
start/stop/step the driver moves along.  Everything named ``*_scan_region``
converts the first into the second.

Ranges follow the full-field convention: a region of ``N`` points spans
``N * step``, and the first point sits half a step inside the edge.  The scan
therefore measures the region it says it does, and the same inset applies along
an angled line as along an axis.
"""

from dataclasses import dataclass, field as dc_field

import numpy as np


def energy_n(start, stop, step):
    """Number of energy points across ``start``..``stop`` at ``step`` eV."""
    if step and abs(step) > 0:
        return int(round(abs(stop - start) / abs(step))) + 1
    return 1


def resolve_daq_list(daq_config, scan_config):
    """DAQ channels the scan should record: those the scan config asks for,
    kept only when the detector exists and is marked ``record``."""
    requested = scan_config.get('daq_list', '')
    if isinstance(requested, str):
        requested = [t for t in requested.split(',') if t]
    if not requested:
        requested = list(daq_config or {})
    daq = [k for k in requested
           if k in (daq_config or {}) and daq_config[k].get('record', True)]
    return daq or ['default']


def region_scan_dict(r):
    """Expand a model region into a full Image scan region.

    Same shape and arithmetic as ``MainController._extract_scan_region_data``'s
    Image branch, so a dashboard scan and a classic-window scan of the same
    region ask the server for the same thing.
    """
    xc, yc = r['xCenter'], r['yCenter']
    xr, yr = r['xRange'], r['yRange']
    xp = max(1, int(r['xPoints']))
    yp = max(1, int(r['yPoints']))
    xs = xr / xp if xp > 0 else 0.1
    ys = yr / yp if yp > 0 else 0.1
    return {
        'xCenter': xc, 'yCenter': yc, 'xRange': xr, 'yRange': yr,
        'xPoints': xp, 'yPoints': yp, 'xStep': xs, 'yStep': ys,
        'xStart': xc - xr / 2.0 + xs / 2.0, 'xStop': xc + xr / 2.0 - xs / 2.0,
        'yStart': yc - yr / 2.0 + ys / 2.0, 'yStop': yc + yr / 2.0 - ys / 2.0,
        'zCenter': 0, 'zRange': 0, 'zPoints': 1, 'zStep': 0,
        'zStart': 0, 'zStop': 0,
    }


def dwells_from_last_scan(last):
    """A :meth:`ScanDefinition.dwells` snapshot from a ``lastScan`` entry (the
    server's record of the last scan of one type), or None if it has no energy
    regions.  The Single dwell is the first region's."""
    regions = (last or {}).get('energy_regions') or {}
    try:
        dwells = [float(r['dwell']) for r in regions.values() if 'dwell' in r]
    except (AttributeError, TypeError, ValueError):
        return None
    if not dwells:
        return None
    return {'single': dwells[0], 'regions': dwells}


def line_endpoints(xc, yc, length, angle_deg, n):
    """Endpoints of an ``n``-point scan line of ``length`` at ``angle_deg``,
    centred on ``(xc, yc)``.

    The endpoints are inset by half a point spacing, the same convention
    ``region_scan_dict`` applies per axis — so a line and an image row of equal
    length and point count sample the same physical extent.  Returns
    ``(x0, x1, y0, y1, ux, uy)``; the unit vector comes back because callers use
    it for the projected y extent.
    """
    n = max(1, int(n))
    ar = np.radians(angle_deg)
    ux, uy = np.cos(ar), np.sin(ar)
    s0 = -(length / 2.0) + (length / (2.0 * n))
    s1 = (length / 2.0) - (length / (2.0 * n))
    return xc + s0 * ux, xc + s1 * ux, yc + s0 * uy, yc + s1 * uy, ux, uy


@dataclass
class ScanDefinition:
    """The dashboard's editable scan geometry.

    ``active_region`` is an index into ``scan_regions``, or the string
    ``'spectrum'`` when the spatial fields are editing the display-only spectrum
    ROI.  That ROI selects which pixels the Profile spectrum averages; it is
    never scanned, so it is never emitted.

    Energy is either the ``energy_regions`` list or, with ``single_energy`` set,
    one point at ``live_energy`` (the Energy motor's current position, kept up to
    date by the window) at ``single_dwell``.  The region list is left alone in
    single mode, so switching back restores it.  Everything that reads the energy
    axis goes through :meth:`effective_energy_regions`.
    """

    scan_regions: list = dc_field(default_factory=list)
    active_region: object = 0                 # int index, or 'spectrum'
    spectrum_region: dict | None = None
    energy_regions: list = dc_field(default_factory=list)
    active_energy_region: int = 0
    focus_region: dict | None = None
    single_energy: bool = False
    single_dwell: float = 2.0
    live_energy: float | None = None

    # ── spatial regions ─────────────────────────────────────────────────
    def active_region_dict(self):
        """The region the spatial fields currently edit, or None."""
        if self.active_region == 'spectrum':
            return self.spectrum_region
        if isinstance(self.active_region, int) and \
                0 <= self.active_region < len(self.scan_regions):
            return self.scan_regions[self.active_region]
        return None

    def update_active_region(self, values):
        """Push edited field values into the active region, if there is one."""
        reg = self.active_region_dict()
        if reg is not None:
            reg.update(values)
        return reg

    def region(self, index=0):
        return self.scan_regions[index] if self.scan_regions else {}

    def line_center(self):
        """The focus/spectrum line is centred on Region 1."""
        r1 = self.region(0)
        return float(r1.get('xCenter', 0.0)), float(r1.get('yCenter', 0.0))

    def validate_image_grid(self, preview=False):
        """Raise if any region to be scanned is degenerate.

        An image needs more than one point on each axis; a stray ``Points=1``
        otherwise compiles a one-pixel scan whose zero-width range gives the
        motor a NaN target.
        """
        to_check = self.scan_regions[:1] if preview else self.scan_regions
        for i, r in enumerate(to_check):
            xp, yp = int(r.get('xPoints', 1)), int(r.get('yPoints', 1))
            if xp < 2 or yp < 2:
                raise ValueError(
                    f"Region {i + 1} spatial grid is {xp}×{yp} — an image scan "
                    f"needs X and Y Points greater than 1.")

    def emit_image_regions(self, sm, preview=False):
        """Add every spatial region to ``sm`` and return the first as a scan
        region.  A preview emits only the first."""
        first = region_scan_dict(self.region(0))
        if preview:
            sm.add_scan_region('Region1', first)
        else:
            for i, r in enumerate(self.scan_regions):
                sm.add_scan_region(f'Region{i + 1}', region_scan_dict(r))
        return first

    # ── energy regions ──────────────────────────────────────────────────
    def single_energy_region(self):
        """The one-point region single mode scans: the live energy, or, before
        any Energy position has arrived, the first region's start."""
        e = self.live_energy
        if e is None:
            e = self.energy_regions[0]['start'] if self.energy_regions else 700.0
        e = float(e)
        return {'start': e, 'stop': e, 'step': 0.0,
                'dwell': float(self.single_dwell), 'n': 1}

    def effective_energy_regions(self):
        """The energy axis a scan would use: one point in single mode, otherwise
        the region list."""
        if self.single_energy:
            return [self.single_energy_region()]
        return list(self.energy_regions or [])

    def energy_span(self):
        """``(lo, hi, n)`` extent of the planned energy axis — the horizontal
        axis of the line-spectrum streak display."""
        regs = self.effective_energy_regions()
        if not regs:
            return 700.0, 730.0, 1
        lo = min(r['start'] for r in regs)
        hi = max(r['stop'] for r in regs)
        n = sum(int(r['n']) for r in regs) or 1
        return lo, hi, n

    def first_energy(self):
        """The first energy region, or a usable default when none is defined."""
        regs = self.effective_energy_regions()
        return regs[0] if regs else \
            {'start': 700.0, 'stop': 700.0, 'step': 0.0, 'dwell': 2.0, 'n': 1}

    def emit_energy_regions(self, sm):
        """Add the full multi-region energy axis to ``sm``."""
        total_n = 0
        for i, r in enumerate(self.effective_energy_regions()):
            total_n += r['n']
            sm.add_energy_region(f'EnergyRegion{i + 1}', {
                'start': r['start'], 'stop': r['stop'], 'step': r['step'],
                'dwell': r['dwell'], 'n_energies': r['n']})
        sm.set('single_energy', total_n <= 1)
        sm.set('energy_list', None)

    def emit_single_energy(self, sm):
        """Collapse the energy axis to one point: the first region's start, at
        that region's dwell (in single mode, the live energy at the single
        dwell).  Used by previews and by focus scans."""
        e0 = self.first_energy()
        sm.add_energy_region('EnergyRegion1', {
            'start': e0['start'], 'stop': e0['start'], 'step': 0.0,
            'dwell': e0['dwell'], 'n_energies': 1})
        sm.set('single_energy', True)
        sm.set('energy_list', None)
        return e0

    # ── dwell per scan type ─────────────────────────────────────────────
    # Dwell depends on the kind of scan (an image is usually under 1 ms, a
    # ptychography or motor scan 10 ms or more), so the window keeps one of
    # these snapshots per scan type and puts it back when that type is chosen.
    def dwells(self):
        """Snapshot of every dwell the user can set: the Single dwell and each
        energy region's."""
        return {'single': float(self.single_dwell),
                'regions': [float(r['dwell']) for r in self.energy_regions or []]}

    def apply_dwells(self, saved):
        """Put a :meth:`dwells` snapshot back.  Energy regions take their own
        saved dwell by position; regions beyond the saved list take its last."""
        if not saved:
            return
        if saved.get('single') is not None:
            self.single_dwell = float(saved['single'])
        regs = saved.get('regions') or []
        if regs:
            for i, r in enumerate(self.energy_regions or []):
                r['dwell'] = float(regs[min(i, len(regs) - 1)])

    # ── focus / line geometry ───────────────────────────────────────────
    def ensure_focus_region(self, z_center=0.0):
        """Create the focus model on first use: the line spans Region 1's width,
        and the Z sweep is centred on the zone plate's current position."""
        if self.focus_region is None:
            r1 = self.region(0)
            self.focus_region = {
                'length': float(r1.get('xRange', 10.0)) or 10.0,
                'angle': 0.0, 'points': 50,
                'zCenter': z_center, 'zRange': 100.0, 'zPoints': 50}
        return self.focus_region

    def _line_scan_region(self, y_points):
        """Shared body of the focus and line-spectrum scan regions.

        Both are one angled line; they differ only in what the slow axis is.  A
        line spectrum sweeps energy, so it has a single row; a focus scan sweeps
        the zone plate, so it repeats the line once per Z step.  ``xRange``
        carries the true along-line length, which is what makes the display's
        horizontal axis read as distance along the line, while the start/stop
        pairs carry the real angled endpoints the driver moves between.
        """
        fr = self.ensure_focus_region()
        xc, yc = self.line_center()
        L = fr['length']
        n = max(1, int(fr['points']))
        x0, x1, y0, y1, _ux, uy = line_endpoints(xc, yc, L, fr['angle'], n)
        return {
            'xCenter': xc, 'yCenter': yc,
            'xRange': L, 'yRange': abs(L * uy),
            'xPoints': n, 'yPoints': y_points,
            'xStep': L / n,
            'yStep': abs(L * uy) / y_points if y_points else 0.0,
            'xStart': x0, 'xStop': x1, 'yStart': y0, 'yStop': y1,
            'zCenter': 0, 'zRange': 0, 'zPoints': 1, 'zStep': 0,
            'zStart': 0, 'zStop': 0,
        }

    def focus_scan_region(self):
        """The focus scan region: an angled line crossed with a ZonePlateZ sweep."""
        fr = self.ensure_focus_region()
        n = max(1, int(fr['points']))
        region = self._line_scan_region(y_points=n)
        region.update(z_sweep(fr['zCenter'], fr['zRange'], fr['zPoints']))
        return region

    def line_spectrum_scan_region(self):
        """The line-spectrum scan region: one angled line, energy as the outer
        loop, so a single slow-axis row."""
        return self._line_scan_region(y_points=1)


def flat_scan(scan_def, scan_type, scan_config=None, daq_list=None, **fields):
    """The dashboard's scan as a flat ``ScanModel``-style dict, for a script.

    The scripter's working definition is single-region, so the geometry is Region 1
    of ``scan_def``.  One energy region becomes ``energy_start``/``stop``/``points``
    and ``dwell``; several become ``energy_regions``, each keeping its own dwell.
    The x/y motors come from the scan type's config.  *fields* (proposal, sample
    description, flags…) are added as given; empty strings are dropped so the
    scripter's own defaults stand.
    """
    sc = scan_config or {}
    r = scan_def.region(0)
    out = {
        "scan_type": scan_type,
        "x_motor": sc.get("x_motor", "SampleX"),
        "y_motor": sc.get("y_motor", "SampleY"),
        "x_center": float(r.get("xCenter", 0.0)),
        "x_range": float(r.get("xRange", 0.0)),
        "x_points": max(1, int(r.get("xPoints", 1))),
        "y_center": float(r.get("yCenter", 0.0)),
        "y_range": float(r.get("yRange", 0.0)),
        "y_points": max(1, int(r.get("yPoints", 1))),
    }
    regs = scan_def.effective_energy_regions()
    if len(regs) > 1:
        out["energy_regions"] = [
            {"start": float(e["start"]), "stop": float(e["stop"]),
             "n_energies": max(1, int(e["n"])), "dwell": float(e["dwell"])}
            for e in regs]
        out["dwell"] = float(regs[0]["dwell"])
    elif regs:
        e = regs[0]
        out.update(energy_start=float(e["start"]), energy_stop=float(e["stop"]),
                   energy_points=max(1, int(e["n"])), dwell=float(e["dwell"]))
    if daq_list:
        out["daq_list"] = list(daq_list)
    out.update({k: v for k, v in fields.items() if v is not None and v != ""})
    return out


def z_sweep(z_center, z_range, z_points):
    """The ZonePlateZ keys of a scan region, from a centre/range/points triple.

    Shared by both focus families — they differ in what the fast axis is, never
    in how the zone plate is stepped — and uses the same full-field convention as
    ``region_scan_dict``: step = range/points, endpoints inset half a step.
    """
    zp = max(1, int(z_points))
    zs = z_range / zp if zp > 0 else 0.0
    return {
        'zCenter': z_center, 'zRange': z_range, 'zPoints': zp, 'zStep': zs,
        'zStart': z_center - z_range / 2.0 + zs / 2.0,
        'zStop': z_center + z_range / 2.0 - zs / 2.0,
    }


def osa_focus_scan_region(x_axis, y_center, z_axis):
    """Scan region for an OSA focus scan: a line along the X motor at a fixed Y
    position, repeated at every ZonePlateZ step.

    ``x_axis`` and ``z_axis`` are ``(center, range, points)`` triples; the OSA_Y
    motor takes only a position.  It is parked rather than scanned — the driver
    holds it at ``yPos[0]`` for the whole scan — so the region carries one Y
    point and no Y range, the same shape the task agent's
    ``configure_focus_scan`` writes.
    """
    xc, xr, xp = x_axis
    region = region_scan_dict({'xCenter': xc, 'yCenter': y_center,
                               'xRange': xr, 'yRange': 0.0,
                               'xPoints': xp, 'yPoints': 1})
    region.update(z_sweep(*z_axis))
    return region


def motor_scan_region(x_axis, y_axis=None):
    """Scan region for a motor scan, from ``(center, range, points)`` per axis.

    A single-motor scan passes no ``y_axis``: it gets one row, and the caller
    mirrors ``y_motor`` onto ``x_motor`` so the scan model still validates.
    """
    xc, xr, xp = x_axis
    yc, yr, yp = y_axis if y_axis is not None else (0.0, 0.0, 1)
    return region_scan_dict({
        'xCenter': xc, 'yCenter': yc, 'xRange': xr, 'yRange': yr,
        'xPoints': xp, 'yPoints': yp})
