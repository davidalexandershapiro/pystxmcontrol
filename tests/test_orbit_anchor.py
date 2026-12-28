"""Orbit anchors measured on the simulated tomography sample, against its known orbit."""

import numpy as np
import pytest

from pystxmcontrol.controller.orbit_anchor import (FOCUS_EDGE, FOCUS_FOUND, FOCUS_NONE,
                                                   AnchorConfig, AnchorError, AnchorSession,
                                                   SampleNotFound,
                                                   best_focus, focus_positions,
                                                   focus_sharpness, image_shape,
                                                   find_sample, measure_anchor, parked_scan_centre)
from pystxmcontrol.controller.orbit_database import OrbitDatabase
from pystxmcontrol.controller.scan_conversion import build_scan_region
from pystxmcontrol.controller.tilt_series import ClientInstrument
from pystxmcontrol.utils.rotation import orbit
from pystxmcontrol.utils.tomo_sample import TomoSample

A0, A1, BASE = 1986.38, 13.28, -19501.4
E = 708.0


class SimInstrument:
    """``ClientInstrument``'s interface over a :class:`TomoSample`.

    SampleY scans are CoarseY + FineY (derivedPiezo): an image centred at y with CoarseY
    at c sweeps FineY over y - c.  Moving Energy puts ZonePlateZ on its calibration, as
    the server does.
    """

    def __init__(self, sample, flux=900.0, seed=0):
        """*flux*: counts a point per ms of dwell (the simulated server gives ~900)."""
        self.sample, self.flux = sample, flux
        self.rng = np.random.default_rng(seed)
        self.pos = {"CoarseR": 0.0, "CoarseY": 0.0, "SampleX": 0.0,
                    "ZonePlateZ": self.zp_calibration(700.0), "Energy": 700.0}
        self.data, self.steps, self.scans, self.last = {}, {}, [], []
        sample.set_focus_reference(A0, A1, BASE)

    def move(self, motor, pos):
        self.pos[motor] = float(pos)
        if motor == "Energy":
            self.pos["ZonePlateZ"] = self.zp_calibration(pos)

    def position(self, motor):
        return self.pos[motor]

    def energy(self):
        return self.pos["Energy"]

    def zp_calibration(self, energy=None):
        return A0 - A1 * (self.pos["Energy"] if energy is None else energy)

    def zp_offset(self, z_motor="ZonePlateZ"):
        return BASE

    def cancel(self):
        pass

    def last_scans(self):
        return self.last

    def _counts(self, x, fine_y, zp, dwell):
        od = self.sample.optical_depth(*self.sample.beam(x, fine_y), self.pos["CoarseR"],
                                       self.pos["CoarseY"], zp - BASE, self.pos["Energy"])
        return self.rng.poisson(np.exp(-od) * self.flux * dwell).astype(float)

    def run_scan(self, scan, should_stop=lambda: False):
        r = build_scan_region(scan["x_center"], scan["x_range"], scan["x_points"],
                              scan["y_center"], scan["y_range"], scan["y_points"],
                              scan.get("z_center", 0.0), scan.get("z_range", 0.0),
                              scan.get("z_points", 1))
        x = np.linspace(r["xStart"], r["xStop"], r["xPoints"])
        c = self.pos["CoarseY"]
        if scan["scan_type"] == "Focus":
            z = np.linspace(r["zStart"], r["zStop"], r["zPoints"])
            counts = np.array([self._counts(x, np.full_like(x, scan["y_center"] - c), zi,
                                            scan["dwell"]) for zi in z])
        else:
            y = np.linspace(r["yStart"], r["yStop"], r["yPoints"])
            X, Y = np.meshgrid(x, y)
            counts = self._counts(X, Y - c, self.pos["ZonePlateZ"], scan["dwell"])
        path = f"sim_{len(self.data):03d}.stxm"
        self.data[path] = counts[None]
        self.scans.append(scan)
        self.steps[path] = (scan["x_range"] / scan["x_points"],
                            scan["y_range"] / scan["y_points"])
        return path

    def saved_image(self, path, detector="default"):
        return (self.data[path], *self.steps[path])

    def counts(self, path, detector="default"):
        return self.data[path]


class KeywordOnlyDB:
    """An OrbitDatabase reached the way OrbitDatabaseClient reaches it: keywords only."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        method = getattr(self._db, name)

        def call(**kwargs):
            return method(**kwargs)
        return call


def _truth(sample, angle):
    y, x, z = sample.truth_orbit([angle])
    return float(y[0]), float(x[0]), float(z[0]) + A0 - A1 * E


@pytest.fixture
def sample():
    """The object by itself."""
    return TomoSample({"drift_um_per_hour": [0.0, 0.0, 0.0], "neighbors": []})


@pytest.fixture
def crowd():
    """The object among its iron-free neighbours."""
    return TomoSample({"drift_um_per_hour": [0.0, 0.0, 0.0]})


def quiet(*_):
    pass


# ----------------------------------------------------------------------
# focus analysis
# ----------------------------------------------------------------------

def test_focus_positions_match_the_server_geometry():
    z = focus_positions(-100.0, 40.0, 41)
    assert len(z) == 41 and z[20] == pytest.approx(-100.0)
    assert z[1] - z[0] == pytest.approx(40.0 / 41)


def test_best_focus_finds_a_noisy_peak_between_steps():
    rng = np.random.default_rng(1)
    z = np.linspace(-20, 20, 41)
    s = 1.0 + 0.5 * np.exp(-0.5 * ((z - 3.3) / 4.0) ** 2) + 0.03 * rng.standard_normal(41)
    best, status = best_focus(z, s)
    assert status == FOCUS_FOUND and best == pytest.approx(3.3, abs=0.5)


def test_best_focus_reports_an_edge_and_a_flat_curve():
    rng = np.random.default_rng(2)
    z = np.linspace(-20, 20, 41)
    rising = 1.0 + 0.5 * np.exp(-0.5 * ((z - 26.0) / 5.0) ** 2) + 0.01 * rng.standard_normal(41)
    assert best_focus(z, rising) == (20.0, FOCUS_EDGE)
    best, status = best_focus(z, 1.0 + 0.03 * rng.standard_normal(41))
    assert status == FOCUS_NONE and best == pytest.approx(0.0)


def test_sharpness_ignores_overall_flux():
    row = np.r_[np.ones(20), 0.5 * np.ones(20)]
    a = np.vstack([row, 3 * row])
    s = focus_sharpness(a)
    assert s[0] == pytest.approx(s[1])


# ----------------------------------------------------------------------
# one anchor
# ----------------------------------------------------------------------

@pytest.mark.parametrize("angle", [0.0, 50.0])
def test_anchor_finds_the_true_orbit(sample, angle):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, angle)
    start = {"coarse_y": y + 3.0, "sample_x": x - 2.0, "zone_plate_z": z + 12.0}
    res = measure_anchor(inst, AnchorConfig(energy=E), angle=angle, start=start,
                         log_fn=quiet)
    assert res.coarse_y == pytest.approx(y, abs=0.3)
    assert res.sample_x == pytest.approx(x, abs=0.3)
    assert res.zone_plate_z == pytest.approx(z, abs=1.0)
    # CoarseY moves the sample k*cos(phi) per µm in the image.
    expected_gain = sample.cfg["coarse_y_gain"] * np.cos(sample.phi(angle))
    assert res.y_gain == pytest.approx(expected_gain, abs=0.1)
    assert all(s["autofocus"] is False and s["energy_start"] == E for s in inst.scans)


def test_anchor_sets_energy_before_moving_the_zone_plate(sample):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 0.0)
    measure_anchor(inst, AnchorConfig(energy=E), angle=0.0,
                   start={"coarse_y": y, "sample_x": x, "zone_plate_z": z}, log_fn=quiet)
    assert inst.energy() == E
    assert inst.position("ZonePlateZ") == pytest.approx(z, abs=1.0)


@pytest.mark.parametrize("z_error", [30.0, -55.0])
def test_focus_outside_the_first_range_is_searched_for(sample, z_error):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 20.0)
    res = measure_anchor(inst, AnchorConfig(energy=E), angle=20.0,
                         start={"coarse_y": y, "sample_x": x, "zone_plate_z": z + z_error},
                         log_fn=quiet)
    assert res.zone_plate_z == pytest.approx(z, abs=1.0)


@pytest.mark.parametrize("seed", [0, 7])
def test_a_blurred_start_is_centred_roughly_then_exactly(sample, seed):
    # 64 µm out of focus, noise keeps the first centring from settling within 0.2 µm.
    inst = SimInstrument(sample, seed=seed)
    y, x, z = _truth(sample, 20.0)
    cfg = AnchorConfig(energy=E, search_range=(12.0, 20.0), focus_range=100.0, focus_steps=51)
    res = measure_anchor(inst, cfg, angle=20.0, log_fn=quiet,
                         start={"coarse_y": 0.0, "sample_x": 0.0, "zone_plate_z": z + 64.0})
    assert res.coarse_y == pytest.approx(y, abs=0.3)
    assert res.zone_plate_z == pytest.approx(z, abs=1.0)


def test_missing_sample_raises(sample):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 0.0)
    with pytest.raises(SampleNotFound, match="not found in 3 search image"):
        measure_anchor(inst, AnchorConfig(energy=E, search_range=8.0, max_search_images=3),
                       angle=0.0,
                       start={"coarse_y": y + 40.0, "sample_x": x, "zone_plate_z": z},
                       log_fn=quiet)
    assert len(inst.scans) == 3                          # the limit holds...
    assert inst.position("CoarseY") == pytest.approx(y + 40.0)      # ...and CoarseY is back


# ----------------------------------------------------------------------
# image shapes and the search
# ----------------------------------------------------------------------

def test_noise_specks_do_not_move_the_centre():
    od = 0.01 * np.random.default_rng(0).standard_normal((80, 80))
    od[60:76, 40:60] += 1.0                              # the sample, near the top edge
    od[2:5, 2:5] += 1.0                                  # a speck
    at = find_sample(od, xstep=0.25, ystep=0.5, cfg=AnchorConfig(energy=E))
    assert at.dy == pytest.approx((67.5 - 39.5) * 0.5)
    assert at.dx == pytest.approx((49.5 - 39.5) * 0.25)


def test_image_shape_takes_numbers_and_pairs():
    assert image_shape(30.0, 120) == ((30.0, 30.0), (120, 120))
    assert image_shape((10.0, 40.0), (50, 100)) == ((10.0, 40.0), (50, 100))
    assert image_shape((10.0, 40.0), 160) == ((10.0, 40.0), (40, 160))   # square pixels
    with pytest.raises(ValueError):
        AnchorConfig(energy=E, search_range=(10.0, 20.0, 30.0))
    with pytest.raises(ValueError):
        AnchorConfig(energy=E, fine_range=(0.0, 12.0))


def test_an_uncertain_prediction_only_makes_the_search_image_taller():
    cfg = AnchorConfig(energy=E, search_range=(10.0, 40.0), search_points=(40, 160))
    assert cfg.search_shape(60.0) == ((10.0, 60.0), (40, 240))
    assert cfg.search_shape(20.0) == ((10.0, 40.0), (40, 160))


@pytest.mark.parametrize("y_error", [55.0, -80.0])
def test_a_sample_outside_the_field_is_searched_for(sample, y_error):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 60.0)
    cfg = AnchorConfig(energy=E, search_range=(12.0, 30.0), search_points=(48, 120))
    res = measure_anchor(inst, cfg, angle=60.0, log_fn=quiet,
                         start={"coarse_y": y + y_error, "sample_x": x + 1.5,
                                "zone_plate_z": z})
    assert res.coarse_y == pytest.approx(y, abs=0.3)
    assert res.sample_x == pytest.approx(x, abs=0.3)
    first = inst.scans[0]
    assert (first["x_range"], first["y_range"]) == (12.0, 30.0)
    assert (first["x_points"], first["y_points"]) == (48, 120)


def test_centring_from_a_tall_image_allows_for_the_tilt(sample):
    # At 70° a CoarseY µm moves the image under half a µm: taking it as 1 would leave a
    # sample 17 µm up outside the 12 µm centring image.
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 70.0)
    gain = sample.cfg["coarse_y_gain"] * np.cos(sample.phi(70.0))
    res = measure_anchor(inst, AnchorConfig(energy=E, search_range=(12.0, 40.0)),
                         angle=70.0, log_fn=quiet,
                         start={"coarse_y": y - 17.0 / gain, "sample_x": x,
                                "zone_plate_z": z})
    assert res.coarse_y == pytest.approx(y, abs=0.3)
    assert sum(s["y_range"] == 40.0 for s in inst.scans) == 1


# ----------------------------------------------------------------------
# a session
# ----------------------------------------------------------------------

def test_session_records_anchors_predicts_and_suggests(sample, tmp_path):
    inst = SimInstrument(sample)
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    y0, x0, z0 = _truth(sample, 0.0)
    inst.move("Energy", E)
    inst.move("CoarseY", y0 + 2.0)
    inst.move("SampleX", x0 + 1.0)
    inst.move("ZonePlateZ", z0 - 5.0)
    s = AnchorSession(None, "sim", energy=E, GY=0.96, log_fn=quiet,
                      instrument=inst, db=KeywordOnlyDB(db))

    s.measure(0.0)
    s.measure(10.0)                          # one anchor: starts from where 0° ended
    assert s.suggest_next(step=10.0) == -10.0
    third = s.measure(-10.0)                 # two anchors: starts from the prediction
    assert third.predicted
    assert abs(third.start["coarse_y"] - _truth(sample, -10.0)[0]) < 2.0

    points = db.get_points(s.sample_id)
    assert len(points) == 3 and all(p["approved"] and p["z_measured"] for p in points)
    assert {round(p["angle"]) for p in points} == {-10, 0, 10}

    # The fit from three anchors predicts 30° within a few µm of the truth.
    y30, _, z30 = _truth(sample, 30.0)
    t = s.plan([30.0]).targets[0]
    assert t.coarse_y == pytest.approx(y30, abs=3.0)
    assert t.zone_plate_z == pytest.approx(z30, abs=3.0)
    assert s.suggest_next(step=10.0) in (-20.0, 20.0)


def test_session_reuses_a_sample_by_label(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    sid = db.create_sample("sim")
    s = AnchorSession(None, "sim", energy=E, log_fn=quiet,
                      instrument=SimInstrument(sample), db=KeywordOnlyDB(db))
    assert s.sample_id == sid


def test_session_without_create_refuses_an_unknown_label(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    with pytest.raises(ValueError, match="no orbit-database sample"):
        AnchorSession(None, "missing", energy=E, log_fn=quiet, create=False,
                      instrument=SimInstrument(sample), db=KeywordOnlyDB(db))
    assert db.list_samples() == []


# ----------------------------------------------------------------------
# keeping the sample in view to high tilt
# ----------------------------------------------------------------------

def _seed_anchors(db, sid, sample, angles, y_scale=1.0):
    """Anchors on the true orbit (CoarseY stretched by *y_scale*, for a wrong GY)."""
    for a in angles:
        y, x, z = _truth(sample, a)
        db.add_point(sid, a, y * y_scale, x, z, energy=E, zp_calibration=A0 - A1 * E)


def _session(sample, db, **kwargs):
    inst = SimInstrument(sample)
    inst.move("Energy", E)
    return AnchorSession(None, "sim", energy=E, log_fn=quiet, instrument=inst,
                         db=KeywordOnlyDB(db), **kwargs)


def test_a_wrong_history_GY_is_corrected_by_the_samples_own_anchors(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    _seed_anchors(db, db.create_sample("other"), sample, range(-40, 41, 10), y_scale=1.2)
    s = _session(sample, db)
    assert s.GY() > 1.1                                  # no anchors yet: the history's
    _seed_anchors(db, s.sample_id, sample, range(-40, 41, 10))
    assert s.GY() == pytest.approx(sample.truth_fit()[0], abs=0.03)
    for angle in (-60.0, 60.0):
        assert s.predict(angle)["coarse_y"] == pytest.approx(_truth(sample, angle)[0], abs=2.0)
    s._GY = 1.1                                          # one given explicitly is kept
    assert s.GY() == 1.1


def test_history_without_enough_tilt_does_not_set_GY(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    _seed_anchors(db, db.create_sample("short"), sample, (-10, 0, 10), y_scale=1.3)
    assert _session(sample, db).GY() == orbit.DEFAULT_GY


def test_measure_from_a_given_start(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    s = _session(sample, db)
    _seed_anchors(db, s.sample_id, sample, (-10, 0, 10))
    y, _, _ = _truth(sample, 30.0)
    res = s.measure(30.0, start={"coarse_y": y + 1.0})
    assert res.start["coarse_y"] == y + 1.0
    assert res.start["sample_x"] == pytest.approx(s.predict(30.0)["sample_x"], abs=0.5)
    with pytest.raises(ValueError, match="unknown start"):
        s.measure(30.0, start={"CoarseY": 1.0})


def test_reach_takes_an_anchor_partway_when_the_sample_is_not_found(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    s = _session(sample, db, search_range=(12.0, 20.0), max_search_images=1,
                 focus_range=100.0, focus_steps=51, max_focus_search=200.0)
    y, x, z = _truth(sample, 0.0)
    for motor, pos in (("CoarseY", y), ("SampleX", x), ("ZonePlateZ", z)):
        s.inst.move(motor, pos)
    _seed_anchors(db, s.sample_id, sample, (0,))
    # One anchor at 0° puts 40° 45 µm away; partway anchors lead there.
    with pytest.raises(SampleNotFound):
        s.reach(40.0, max_extra=0)
    found = s.reach(40.0, max_extra=2)
    assert len(found) > 1 and found[-1].angle == 40.0
    assert found[-1].coarse_y == pytest.approx(_truth(sample, 40.0)[0], abs=0.3)


# ----------------------------------------------------------------------
# where the first anchor starts
# ----------------------------------------------------------------------

def _after_scan(inst, xc, yc, xr, nx):
    """Leave *inst* as a scan does: SampleX 0.4 µm before the start of the last line."""
    region = build_scan_region(xc, xr, nx, yc, 40.0, 160)
    inst.last = [{"x_motor": "SampleX", "y_motor": "SampleY",
                  "scan_regions": {"Region1": region}}]
    inst.move("SampleX", region["xStart"] - 0.4)


def test_the_first_anchor_starts_at_the_last_scans_centre_not_where_it_parked(sample):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 0.0)
    inst.move("Energy", E)
    inst.move("ZonePlateZ", z)
    _after_scan(inst, 0.0, 0.5, 10.0, 40)
    assert inst.position("SampleX") == pytest.approx(-5.275)
    cfg = AnchorConfig(energy=E, search_range=(10.0, 40.0), search_points=(40, 160))
    measure_anchor(inst, cfg, angle=0.0, log_fn=quiet)
    assert (inst.scans[0]["x_center"], inst.scans[0]["y_center"]) == (0.0, 0.5)


def test_motors_moved_since_the_last_scan_are_used(sample):
    inst = SimInstrument(sample)
    _after_scan(inst, 20.0, 0.0, 10.0, 40)
    assert parked_scan_centre(inst, AnchorConfig(energy=E)) == (20.0, 0.0)
    inst.move("SampleX", 0.0)
    assert parked_scan_centre(inst, AnchorConfig(energy=E)) is None


def test_automatic_angles_alternate_sides(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    s = _session(sample, db)
    taken = []
    while (angle := s.suggest_next(step=10.0, limit=80.0)) is not None:
        taken.append(angle)
        _seed_anchors(db, s.sample_id, sample, (angle + 0.004 * (-1) ** len(taken),))
        reach = [max(0.0, max(taken)), max(0.0, -min(taken))]
        assert abs(reach[0] - reach[1]) < 10.1       # never more than a step apart
    assert min(taken) < -69.0 and max(taken) > 69.0


def test_automatic_angles_catch_up_a_side_left_behind(sample, tmp_path):
    db = OrbitDatabase(db_path=str(tmp_path / "orbits.db"))
    s = _session(sample, db)
    _seed_anchors(db, s.sample_id, sample, (-40, -30, -20, -10, 0, 10))
    assert s.suggest_next(step=10.0) == 20.0


# ----------------------------------------------------------------------
# one object among several
# ----------------------------------------------------------------------

def _off(sample, res):
    """How far an anchor is from the truth in the image, (y, x) µm."""
    y, x, _ = _truth(sample, res.angle)
    gain = sample.cfg["coarse_y_gain"] * np.cos(sample.phi(res.angle))
    return abs(res.coarse_y - y) * gain, abs(res.sample_x - x)


#: As in scripts/measure_orbit_anchors.py.
SCRIPT_SETTINGS = dict(search_range=(15.0, 40.0), search_points=(60, 160), focus_range=100.0,
                       focus_steps=51, max_focus_search=200.0)


def _crowd_session(crowd, tmp_path, **kwargs):
    s = _session(crowd, OrbitDatabase(db_path=str(tmp_path / "orbits.db")),
                 **{**SCRIPT_SETTINGS, **kwargs})
    y, x, z = _truth(crowd, 0.0)
    for motor, pos in (("CoarseY", y + 1.0), ("SampleX", x + 1.0), ("ZonePlateZ", z)):
        s.inst.move(motor, pos)
    return s


def _start(sample, angle, dy=0.0, dx=0.0):
    """A start with the sample *dy*, *dx* µm off centre in the image, in focus."""
    y, x, z = _truth(sample, angle)
    gain = sample.cfg["coarse_y_gain"] * np.cos(sample.phi(angle))
    return {"coarse_y": y + dy / gain, "sample_x": x + dx, "zone_plate_z": z}


def test_the_first_anchor_takes_the_object_nearest_the_centre(crowd, tmp_path):
    s = _crowd_session(crowd, tmp_path)
    assert max(_off(crowd, s.measure(0.0))) < 0.15


@pytest.mark.parametrize("sign", [1, -1])
def test_one_object_is_followed_among_others_to_high_tilt(crowd, tmp_path, sign):
    s = _crowd_session(crowd, tmp_path)
    s.measure(0.0)
    for angle in range(10, 71, 10):
        # Near +70° a neighbour lies over the object: less exact, but the same object.
        limit = 0.5 if sign * angle == 70 else 0.2
        res = s.measure(sign * angle, start=_start(crowd, sign * angle, 1.5, -1.0))
        assert max(_off(crowd, res)) < limit, sign * angle


@pytest.mark.parametrize("dy, dx", [(5.0, 4.0), (-7.0, 1.0), (15.0, 0.0), (26.0, 0.0),
                                    (-26.0, 0.0)])
def test_a_neighbour_nearer_the_centre_is_not_taken(crowd, tmp_path, dy, dx):
    # Up to the sample being out of the first image, with only neighbours in it.
    s = _crowd_session(crowd, tmp_path)
    s.measure(0.0)
    assert max(_off(crowd, s.measure(10.0, start=_start(crowd, 10.0, dy, dx)))) < 0.2


def test_a_new_session_recognises_the_sample_from_the_recorded_scan(crowd, tmp_path):
    s = _crowd_session(crowd, tmp_path)
    s.measure(0.0)
    again = AnchorSession(None, "sim", energy=E, log_fn=quiet, instrument=s.inst, db=s.db,
                          **SCRIPT_SETTINGS)
    res = again.measure(10.0, start=_start(crowd, 10.0, 5.0, 4.0))
    assert max(_off(crowd, res)) < 0.2


def test_an_anchor_whose_scan_cannot_be_read_is_no_reference(crowd, tmp_path):
    s = _crowd_session(crowd, tmp_path)
    _seed_anchors(s.db._db, s.sample_id, crowd, (0,))
    assert s.reference(10.0) is None
    assert max(_off(crowd, s.measure(10.0, start=_start(crowd, 10.0, 1.0, 1.0)))) < 0.2


def test_the_result_dict_leaves_the_images_out(crowd, tmp_path):
    res = _crowd_session(crowd, tmp_path).measure(0.0)
    assert res.reference.template is not None and "reference" not in res.as_dict()


def test_saved_images_come_with_their_pixel_sizes():
    class Client:
        motorInfo = {"x": {}}

        def send_message(self, message):
            assert message["command"] == "get_scan_data"
            return {"status": True, "data": {
                "images": {"default": np.ones((1, 3, 5))},
                "x_positions": [0.0, 0.5, 1.0, 1.5, 2.0], "y_positions": [4.0, 5.0, 6.0]}}

    counts, xstep, ystep = ClientInstrument(Client()).saved_image("a.stxm")
    assert counts.shape == (1, 3, 5) and (xstep, ystep) == (0.5, 1.0)


def test_a_centring_image_showing_one_object_does_not_pick_another(crowd):
    # 7 µm across: only the sample itself fits, and alone it fits its neighbours too.
    from pystxmcontrol.controller.orbit_anchor import CENTRING_ERROR_UM, Reference
    from pystxmcontrol.utils.rotation import imaging
    from pystxmcontrol.utils.rotation.template import Scene

    inst, cfg = SimInstrument(crowd), AnchorConfig(energy=E)
    inst.move("Energy", E)
    for angle in (-40.0, 0.0, 30.0):
        y, x, z = _truth(crowd, angle)
        for motor, pos in (("CoarseR", angle), ("CoarseY", y), ("ZonePlateZ", z)):
            inst.move(motor, pos)

        def od(rng, points):
            path = inst.run_scan(cfg.image_scan(x, y, rng, points))
            return imaging.od_image(inst.counts(path))
        reference = Reference(None, Scene(od(20.0, 100), 0.2, 0.2, 0.0, 0.0))
        at = find_sample(od(7.0, 56), 0.125, 0.125, cfg, reference, CENTRING_ERROR_UM)
        assert max(abs(at.dy), abs(at.dx)) < 0.2, angle
