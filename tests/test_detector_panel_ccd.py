"""Live-detector CCD page: the view and contrast re-fit when the frame's size
or source (idle preview vs scan frame) changes, and otherwise keep the user's
contrast setting."""

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")

from PySide6.QtWidgets import QApplication  # noqa: E402

from pystxmcontrol.gui.dashboard.detector_panel import DetectorPanel  # noqa: E402


class _Model:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)


class _Controller:
    def __init__(self):
        self.scanning = False
        self.model = _Model()

    def get_image_model(self):
        return self.model


@pytest.fixture
def panel():
    QApplication.instance() or QApplication([])
    ctl = _Controller()
    p = DetectorPanel({"CCD": {"type": "image", "name": "CCD", "index": 0}}, ctl)
    return p, ctl, p._det_pages["CCD"]


def _shows_whole(page, shape):
    """The view contains the whole frame and isn't much larger than it
    (aspect locking pads one axis)."""
    (x0, x1), (y0, y1) = page["vb"].viewRange()
    ny, nx = shape  # row-major image: rows are y, columns are x
    contains = x0 <= 0.5 and x1 >= nx - 0.5 and y0 <= 0.5 and y1 >= ny - 0.5
    return contains and max(x1 - x0, y1 - y0) < 3 * max(nx, ny)


def test_view_and_levels_follow_size_and_source(panel):
    p, ctl, page = panel
    # Idle: a flat raw preview (~1000 ADU), as a just-started server sends.
    ctl.model.d["latest_monitor_frames"] = {"CCD": 1000.0 + 20 * np.random.random((1040, 1152))}
    p.refresh_ccd()
    assert _shows_whole(page, (1040, 1152))
    assert page["img"].getLevels()[1] < 7.0

    # Scan: smaller resampled frames with real diffraction.
    ctl.scanning = True
    frame = np.zeros((256, 256))
    frame[100:150, 100:150] = 5000.0
    ctl.model.d["all_detector_images"] = {"CCD": frame}
    p.refresh_ccd()
    assert _shows_whole(page, (256, 256))
    (x0, x1), _ = page["vb"].viewRange()
    assert x1 - x0 < 1040  # re-fitted to the smaller frame
    lo, hi = page["img"].getLevels()
    assert hi > 8.0  # log1p(5000) ~ 8.5, not stuck at the raw frame's range


def test_user_contrast_survives_same_shaped_frames(panel):
    p, ctl, page = panel
    ctl.scanning = True
    ctl.model.d["all_detector_images"] = {"CCD": np.random.random((256, 256)) * 100}
    p.refresh_ccd()
    page["img"].setLevels((1.0, 2.0))  # the user drags the histogram
    ctl.model.d["all_detector_images"] = {"CCD": np.random.random((256, 256)) * 1000}
    p.refresh_ccd()
    assert tuple(page["img"].getLevels()) == (1.0, 2.0)
