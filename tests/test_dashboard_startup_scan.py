"""What the acquisition dashboard shows and fills in at startup, from the last scan.

* The scan parameters are seeded from ``main_config['lastScan']``, but Single
  energy mode keeps its own dwell, which the seeding did not reach: a single-energy
  start ran at the default dwell rather than the last scan's.
* The startup image painted the last file as a sample image whatever it was.  A
  Line Spectrum came out as a one-row strip at its first energy, and a Single
  Motor scan as a one-pixel strip.  Startup now resumes those scan types and
  shows them the way the live scan did.
* The Browser showed a Single Motor scan as a one-row image; it is a curve.

The window fixture (``dashboard``) lives in ``conftest.py``.
"""

import h5py
import numpy as np
import pytest

pytest.importorskip("PySide6", reason="GUI tests need PySide6")

import pystxmcontrol.gui.dashboard.mainwindow as mwd  # noqa: E402

N_E, N_X = 41, 50

LINE_SPECTRUM = {
    'scan_type': 'Line Spectrum', 'x_motor': 'SampleX', 'y_motor': 'SampleY',
    'scan_regions': {'Region1': {
        'xCenter': -0.306, 'yCenter': -0.898, 'xRange': 2.0, 'yRange': 0.0,
        'xPoints': N_X, 'yPoints': 1, 'xStep': 0.04, 'yStep': 0.0,
        'xStart': -1.286, 'xStop': 0.674, 'yStart': -0.898, 'yStop': -0.898}},
    'energy_regions': {'EnergyRegion1': {
        'start': 700.0, 'stop': 720.0, 'step': 0.5, 'dwell': 1.5, 'n_energies': N_E}},
}

SINGLE_MOTOR = {
    'scan_type': 'Single Motor', 'x_motor': 'DISPERSIVE_SLIT',
    'y_motor': 'DISPERSIVE_SLIT',
    'scan_regions': {'Region1': {
        'xCenter': 60.0, 'yCenter': 0.0, 'xRange': 120.0, 'yRange': 0.0,
        'xPoints': 120, 'yPoints': 1, 'xStep': 1.0, 'yStep': 0.0,
        'xStart': 0.5, 'xStop': 119.5, 'yStart': 0.0, 'yStop': 0.0}},
    'energy_regions': {'EnergyRegion1': {
        'start': 600.0, 'stop': 600.0, 'step': 0.0, 'dwell': 10.0, 'n_energies': 1}},
}

IMAGE = {
    'scan_type': 'Image', 'x_motor': 'SampleX', 'y_motor': 'SampleY',
    'scan_regions': {'Region1': {
        'xCenter': 0.0, 'yCenter': 0.0, 'xRange': 5.0, 'yRange': 5.0,
        'xPoints': 96, 'yPoints': 96}},
    'energy_regions': {'EnergyRegion1': {
        'start': 600.0, 'stop': 600.0, 'step': 0.0, 'dwell': 0.2, 'n_energies': 1}},
}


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


@pytest.fixture
def line_file(tmp_path):
    data = np.full((N_E, 1, N_X), 100.0)
    data[:, 0, 20:30] = 40.0
    return write_scan(tmp_path / "ls.stxm", "Line Spectrum", data,
                      np.linspace(-1.286, 0.674, N_X), np.linspace(700, 720, N_E))


@pytest.fixture
def motor_file(tmp_path):
    data = np.arange(120, dtype=float).reshape(1, 1, 120)
    return write_scan(tmp_path / "sm.stxm", "Single Motor", data,
                      np.arange(0.5, 120.0), np.array([600.0]), motor="DISPERSIVE_SLIT")


def start_up(win, monkeypatch, path, last_scans):
    """Run the startup paint against *path*, with *last_scans* as the server's lastScan."""
    win.controller.client.main_config = {"lastScan": last_scans}
    win._prefill_from_last_scan()
    monkeypatch.setattr(mwd, "find_last_scan_file", lambda: path)
    win._paint_startup_image()


# ── dwell ────────────────────────────────────────────────────────────────────

def test_single_energy_dwell_comes_from_the_last_scan(dashboard):
    dashboard.controller.client.main_config = {"lastScan": {"Image": IMAGE}}
    dashboard._prefill_from_last_scan()
    assert dashboard.scan_def.single_dwell == pytest.approx(0.2)
    assert dashboard._single_dwell_field.text() == "0.2"
    assert dashboard._energy_fields['dwell'].text() == "0.2"


# ── Line Spectrum ────────────────────────────────────────────────────────────

def test_a_last_line_spectrum_is_resumed(dashboard, monkeypatch, line_file):
    start_up(dashboard, monkeypatch, line_file,
             {"Image": IMAGE, "Line Spectrum": LINE_SPECTRUM})
    assert dashboard.scan_type.currentText() == "Line Spectrum"
    # Fields from lastScan: the line, and its energy regions.
    assert dashboard._line_fields['length'].text() == "2.000"
    assert dashboard._line_fields['points'].text() == str(N_X)
    assert dashboard._line_fields['angle'].text() == "0.0"
    assert dashboard._energy_fields['start'].text() == "700"
    assert dashboard._energy_fields['stop'].text() == "720"
    assert dashboard._scan_regions[0]['xCenter'] == pytest.approx(-0.306)
    # Shown as the live scan shows it: a (position × energy) streak.
    ia = dashboard.image_area
    assert ia._focus_display and not ia._plot_mode
    shown = ia._region_images["Region1"].image
    assert sorted(shown.shape) == sorted((N_X, N_E))


def test_switching_to_image_restores_the_image_regions(dashboard, monkeypatch,
                                                      line_file):
    start_up(dashboard, monkeypatch, line_file,
             {"Image": IMAGE, "Line Spectrum": LINE_SPECTRUM})
    dashboard.scan_type.setCurrentText("Image")
    assert not dashboard.image_area._focus_display
    r = dashboard._scan_regions[0]
    assert (r['xCenter'], r['xRange'], r['xPoints']) == (0.0, 5.0, 96)


# ── Single Motor ─────────────────────────────────────────────────────────────

def test_a_last_single_motor_scan_is_resumed_as_a_curve(dashboard, monkeypatch,
                                                       motor_file):
    start_up(dashboard, monkeypatch, motor_file,
             {"Image": IMAGE, "Single Motor": SINGLE_MOTOR})
    assert dashboard.scan_type.currentText() == "Single Motor"
    ax = dashboard._motor_axis_widgets[0]
    assert ax["combo"].currentText() == "DISPERSIVE_SLIT"
    assert (ax["center"].text(), ax["range"].text(), ax["npts"].text()) == \
        ("60.000", "120", "120")
    assert dashboard.scan_def.single_dwell == pytest.approx(10.0)
    ia = dashboard.image_area
    assert ia._plot_mode
    x, y = ia.plot_curve.getData()
    assert list(x) == list(np.arange(0.5, 120.0))
    assert list(y) == list(np.arange(120.0))
    assert ia.plot_item.getAxis("bottom").labelText.startswith("DISPERSIVE_SLIT")


def test_an_image_scan_still_paints_as_an_image(dashboard, monkeypatch, tmp_path):
    data = np.ones((1, 8, 10))
    path = write_scan(tmp_path / "im.stxm", "Image", data, np.linspace(0, 1, 10),
                      np.array([700.0]))
    with h5py.File(path, "a") as f:
        del f["entry0/default/sample_y"]
        f["entry0/default/sample_y"] = np.linspace(0, 1, 8)
    start_up(dashboard, monkeypatch, path, {"Image": IMAGE})
    assert dashboard.scan_type.currentText() == "Image"
    assert not dashboard.image_area._plot_mode
    assert not dashboard.image_area._focus_display


# ── Browser ──────────────────────────────────────────────────────────────────

class _NXStub:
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


@pytest.fixture
def browser(qapp, tmp_path, monkeypatch):
    from pystxmcontrol.gui.dashboard.browser_app import BrowserApp
    import pystxmcontrol.utils.writeNX as writeNX
    monkeypatch.setattr(writeNX, "stxm", _NXStub)
    app = BrowserApp(start_dir=str(tmp_path))
    yield app
    app.close()
    app.deleteLater()


def test_the_browser_plots_a_single_motor_scan(browser, motor_file):
    browser._show_detail(motor_file)
    viewer = browser.viewer
    assert viewer.curve_mode
    x, y = viewer.curve.getData()
    assert list(x) == list(np.arange(0.5, 120.0))
    assert list(y) == list(np.arange(120.0))
    assert viewer.plot.getAxis("bottom").labelText == "DISPERSIVE_SLIT"


def test_the_browser_plots_an_energy_motor_scan_against_energy(browser, tmp_path):
    energies = np.linspace(700, 710, 6)
    path = write_scan(tmp_path / "em.stxm", "Single Motor",
                      np.arange(6.0).reshape(6, 1, 1), np.array([0.0]), energies,
                      motor="Energy")
    browser._show_detail(path)
    x, _y = browser.viewer.curve.getData()
    assert list(x) == list(energies)


def test_the_browser_goes_back_to_images_after_a_curve(browser, motor_file, line_file):
    browser._show_detail(motor_file)
    browser._show_detail(line_file)
    assert not browser.viewer.curve_mode
    assert browser.viewer.iv.getImageItem().image is not None
