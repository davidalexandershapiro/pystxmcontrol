"""Simulated tomography sample: projection, stage geometry, focus and the scan glue."""

import numpy as np
import pytest

from pystxmcontrol.utils import tomo_sample
from pystxmcontrol.utils.rotation import imaging, orbit
from pystxmcontrol.utils.tomo_sample import TomoSample, ellipsoid_chord

IDEAL = {"angle_scale": orbit.DEFAULT_SCALE, "angle_offset_deg": 0.0, "coarse_y_gain": 1.0,
         "axis_tilt_deg": [0.0, 0.0], "runout_um": 0.0, "drift_um_per_hour": [0, 0, 0],
         "focus_offset_um": 0.0, "neighbors": []}
A0, A1, BASE = 1986.0, 13.28, -19501.4
FE_PEAK = 708.0


def _zp_physical(energy, zp_rel):
    """ZonePlateZ less its offset, for ZonePlateZ - calibration = *zp_rel*."""
    return A0 - A1 * energy - BASE + zp_rel


def _image(s, angle, coarse_y, sample_x0, fine_y0, zp_rel, energy=FE_PEAK,
           half=4.0, n=161):
    """OD image on a SampleX x FineY grid; rows are FineY."""
    g = np.linspace(-half, half, n)
    X, Y = np.meshgrid(g + sample_x0, g + fine_y0)
    od = s.optical_depth(*s.beam(X, Y), angle, coarse_y, _zp_physical(energy, zp_rel), energy)
    return od, g[1] - g[0]


@pytest.fixture
def sample():
    s = TomoSample()
    s.set_focus_reference(A0, A1, BASE)
    return s


class TestObject:

    def test_ellipsoid_chord_matches_ray_marching(self):
        M = TomoSample()._rot(0.7) @ TomoSample()._body
        semi = np.array([2.5, 1.5, 1.0])
        rng = np.random.default_rng(0)
        gx, gy = rng.uniform(-2.5, 2.5, 40), rng.uniform(-2.5, 2.5, 40)
        z = np.linspace(-3, 3, 60001)
        for x, y in zip(gx, gy):
            body = M.T @ np.vstack([np.full_like(z, x), np.full_like(z, y), z])
            inside = np.sum((body / semi[:, None]) ** 2, axis=0) <= 1.0
            marched = inside.sum() * (z[1] - z[0])
            assert ellipsoid_chord(M, semi, np.array(x), np.array(y)) == \
                pytest.approx(marched, abs=2e-3)

    def test_particles_inside_and_apart(self, sample):
        parts = sample.particles
        assert len(parts) == 20
        semi = np.array([2.5, 1.5, 1.0])
        for i, (p, r, mat) in enumerate(parts):
            assert 0.08 <= r <= 0.12 and mat in ("A", "B")
            assert np.sum((p / (semi - r)) ** 2) < 1.0
            for q, rq, _ in parts[i + 1:]:
                assert np.linalg.norm(p - q) > r + rq

    def test_particles_show_at_the_iron_edge(self, sample):
        cy, sx, z = sample.truth_orbit([0.0])
        p, r, _ = sample.particles[0]
        ox, oy, _ = (sample._rot(sample.phi(0.0)) @ sample._body) @ p
        C = sample.center(0.0, cy[0])
        args = (*sample.beam(-(C[0] + ox), sample.radius - (C[1] + oy)), 0.0, cy[0])
        on = sample.optical_depth(*args, _zp_physical(FE_PEAK, z[0]), FE_PEAK)
        off = sample.optical_depth(*args, _zp_physical(690.0, z[0]), 690.0)
        assert on > off + 0.1


class TestNeighbors:

    def test_five_to_ten_microns_away_apart_and_without_iron(self, sample):
        target, *others = sample._spheroids
        assert len(others) == 4 and target.particles
        for i, s in enumerate(others):
            assert 5.0 <= np.linalg.norm(s.offset) <= 10.0
            assert not s.particles
            for other in [target, *others[:i]]:         # bounding spheres do not touch
                assert np.linalg.norm(s.offset - other.offset) > s.semi.max() + other.semi.max()

    def test_they_ride_on_the_stage_and_leave_the_object_alone(self, sample):
        alone = TomoSample({"neighbors": []})
        alone.set_focus_reference(A0, A1, BASE)
        angle = -30.0
        cy, sx, z = sample.truth_orbit([angle])
        assert (cy, sx, z) == alone.truth_orbit([angle])
        extra = _image(sample, angle, cy[0], sx[0], 0.0, z[0], half=12.0, n=241)[0] \
            - _image(alone, angle, cy[0], sx[0], 0.0, z[0], half=12.0, n=241)[0]
        g = np.linspace(-12.0, 12.0, 241)
        rot = sample._rot(sample.phi(angle))
        for s in sample._spheroids[1:]:
            x, y, _ = rot @ s.offset                     # lab; the image is mirrored
            row, col = np.argmin(np.abs(g + y)), np.argmin(np.abs(g + x))
            assert extra[row, col] > 0.2

    def test_blur_far_from_focus_does_not_depend_on_the_grid(self, sample):
        fine, coarse = (TomoSample({"neighbors": []}) for _ in range(2))
        a, g0, step = coarse._od_map(0, 0.3, FE_PEAK, 0.6)
        assert step > 0.03
        # The same integral as in focus: blurring only spreads it.
        b, _, fine_step = fine._od_map(0, 0.3, FE_PEAK, 0.03)
        assert a.sum() * step ** 2 == pytest.approx(b.sum() * fine_step ** 2, rel=0.01)


class TestOrbit:

    def test_ideal_stage_is_the_orbit_model(self):
        s = TomoSample({**IDEAL, "height_um": 3.0})
        GY, p, ry, rz = s.truth_fit()
        assert GY == pytest.approx(1.0, abs=1e-6)
        assert p.P == pytest.approx(200.0, abs=1e-4)
        assert (p.AY, p.DY, p.DZ) == pytest.approx((-200.0, 3.0, -3.0), abs=1e-4)
        assert ry < 1e-6 and rz < 1e-6

    def test_errors_move_the_fit_but_not_far(self, sample):
        GY, p, ry, rz = sample.truth_fit()
        assert GY == pytest.approx(1 / 1.04, abs=0.02)
        assert p.P == pytest.approx(200.0, abs=5.0)
        assert 0.0 < max(ry, rz) < 1.0          # runout and tilt are outside the model

    @pytest.mark.parametrize("angle", [-55.0, -20.0, 0.0, 35.0, 60.0])
    def test_object_centred_at_the_true_orbit(self, sample, angle):
        s = TomoSample({**sample.cfg, "n_particles": 0, "neighbors": []})
        cy, sx, z = s.truth_orbit([angle])
        od, step = _image(s, angle, cy[0], sx[0], 0.0, z[0])
        rows, cols = np.indices(od.shape)
        c = (od.shape[0] - 1) / 2
        assert (od * rows).sum() / od.sum() == pytest.approx(c, abs=0.1 / step)
        assert (od * cols).sum() / od.sum() == pytest.approx(c, abs=0.1 / step)

    def test_sharpest_at_the_true_focus(self, sample):
        angle = 40.0
        cy, sx, z = sample.truth_orbit([angle])

        def sharpness(dz):
            od, _ = _image(sample, angle, cy[0], sx[0], 0.0, z[0] + dz)
            return np.sum(np.gradient(od)[0] ** 2 + np.gradient(od)[1] ** 2)
        offsets = np.arange(-10.0, 10.1, 2.0)
        assert offsets[np.argmax([sharpness(d) for d in offsets])] == 0.0
        assert sharpness(0.0) > 2 * sharpness(10.0)

    def test_cross_correlation_sees_a_coarse_y_error(self, sample):
        sample = TomoSample({"neighbors": []})
        sample.set_focus_reference(A0, A1, BASE)
        angle, err = 30.0, 1.5
        cy, sx, z = sample.truth_orbit([angle])
        ref, step = _image(sample, angle, cy[0], sx[0], 0.0, z[0])
        mov, _ = _image(sample, angle, cy[0] + err, sx[0], 0.0, z[0])
        sy, sx_, conf = imaging.cc_shift(ref, mov, step, step)
        # CoarseY moves the object k*cos(phi) along the beam's Y; FineY has to follow.
        expected = 1.04 * err * np.cos(sample.phi(angle))
        assert conf > 0.9
        assert abs(sy) == pytest.approx(expected, abs=2 * step)
        assert abs(sx_) < 2 * step

    def test_drift(self):
        s = TomoSample({**IDEAL, "drift_um_per_hour": [1.0, 2.0, 0.0]})
        c0 = s.center(0.0, 0.0, s._t0)
        c1 = s.center(0.0, 0.0, s._t0 + 1800.0)
        assert c1 - c0 == pytest.approx([0.5, 1.0, 0.0])


class _Motor:
    def __init__(self, pos, config=None):
        self.pos, self.config = pos, config or {}

    def getPos(self):
        return self.pos


class _Controller:
    def __init__(self, motors):
        self.motors = {k: {"motor": m} for k, m in motors.items()}


class TestScanGlue:

    def _controller(self, s, angle, zp_rel=0.0, energy=FE_PEAK, coarse_y=None):
        cy, sx, z = s.truth_orbit([angle])
        zp_offset = BASE + 7.0          # an offset moved since the calibration
        zp = _zp_physical(energy, z[0] + zp_rel) + zp_offset
        return _Controller({
            "CoarseR": _Motor(angle),
            "CoarseY": _Motor(cy[0] if coarse_y is None else coarse_y),
            "ZonePlateZ": _Motor(zp, {"offset": zp_offset, "base offset": BASE}),
            "Energy": _Motor(energy, {"A0": A0, "A1": A1}),
        }), sx[0], cy[0]

    def test_raster_line_through_the_object(self, monkeypatch):
        monkeypatch.setattr(tomo_sample, "_sample", None)
        cfg = {**IDEAL, "n_particles": 0}
        s = tomo_sample.get_sample(cfg)
        ctrl, x0, cy = self._controller(s, 25.0)
        x = np.linspace(x0 - 6, x0 + 6, 121)
        info = {"mode": "continuousLine", "line_positions": [x, np.full_like(x, cy)],
                "offset": (0.0, cy), "rawData": {"default": {"data": np.zeros(121)}},
                "energy": FE_PEAK, "dwell": 10.0}
        counts = tomo_sample.simulate_line(info, ctrl, cfg)
        assert counts.shape == (121,)
        assert counts[60] < 0.85 * counts[0]
        assert counts[0] == pytest.approx(1e4, rel=0.05)

    def test_spiral_samples_match_daq_length(self, monkeypatch):
        monkeypatch.setattr(tomo_sample, "_sample", None)
        s = tomo_sample.get_sample({})
        ctrl, x0, cy = self._controller(s, -30.0)
        t = np.linspace(0, 1, 500)
        r = 5 * t
        x, y = x0 + r * np.cos(40 * t), cy + r * np.sin(40 * t)
        info = {"mode": "continuousSpiral", "multiTrigger": True, "motorDwell": 0.2,
                "DAQDwell": 0.1, "line_positions": [x, y], "offset": (x0, cy),
                "rawData": {"default": {"data": np.zeros(1000)}}, "energy": FE_PEAK,
                "dwell": 0.2}
        counts = tomo_sample.simulate_line(info, ctrl, {})
        assert counts.shape == (1000,)
        assert counts[:20].mean() < counts[-20:].mean()     # starts on the object

    def test_tiled_offset_picks_the_block(self):
        assert tomo_sample._coarse_offset([0.0, 50.0, 100.0], np.array([48.0, 52.0])) == 50.0
        assert tomo_sample._coarse_offset(3.0, np.array([1.0])) == 3.0
