"""Orbit anchors measured on the simulated tomography sample, against its known orbit."""

import numpy as np
import pytest

from pystxmcontrol.controller.orbit_anchor import (FOCUS_EDGE, FOCUS_FOUND, FOCUS_NONE,
                                                   AnchorConfig, AnchorError, AnchorSession,
                                                   best_focus, focus_positions,
                                                   focus_sharpness, measure_anchor)
from pystxmcontrol.controller.orbit_database import OrbitDatabase
from pystxmcontrol.controller.scan_conversion import build_scan_region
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
        self.data, self.scans = {}, []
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
        return path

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


def test_missing_sample_raises(sample):
    inst = SimInstrument(sample)
    y, x, z = _truth(sample, 0.0)
    with pytest.raises(AnchorError, match="sample not found"):
        measure_anchor(inst, AnchorConfig(energy=E, search_range=8.0), angle=0.0,
                       start={"coarse_y": y + 40.0, "sample_x": x, "zone_plate_z": z},
                       log_fn=quiet)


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
