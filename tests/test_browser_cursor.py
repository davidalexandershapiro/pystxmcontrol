"""Click-selected cursor in the Browser's viewer.

Like the Acquisition image: a left click on an image places a crosshair and the
footer reads out the point (µm) and the pixel value beneath it; a left click on a
single-motor curve marks the nearest measured point and reads out its position
and value.  The readout used to follow the mouse, and indexed the image as
``[col, row]`` even under the dashboard's row-major axis order.
"""

import numpy as np
import pyqtgraph as pg
import pytest

pytest.importorskip("PySide6", reason="GUI tests need PySide6")

from PySide6.QtCore import QPointF, Qt  # noqa: E402

from tests.stxm_files import NXStub, write_scan  # noqa: E402


class _Click:
    """What the viewer's click handlers read from a scene mouse-click event."""

    def __init__(self, scene_pos, button=Qt.LeftButton):
        self._pos, self._button = scene_pos, button

    def scenePos(self):
        return self._pos

    def button(self):
        return self._button


@pytest.fixture(params=["row-major", "col-major"])
def browser(request, qapp, tmp_path, monkeypatch):
    """The Browser under both pyqtgraph axis orders: the dashboard runs row-major,
    the standalone browser col-major."""
    import pystxmcontrol.utils.writeNX as writeNX
    from pystxmcontrol.gui.dashboard.browser_app import BrowserApp
    monkeypatch.setattr(writeNX, "stxm", NXStub)
    prev = pg.getConfigOption("imageAxisOrder")
    pg.setConfigOption("imageAxisOrder", request.param)
    app = BrowserApp(start_dir=str(tmp_path))
    app.resize(1400, 900)
    app.show()
    qapp.processEvents()
    yield app
    app.close()
    app.deleteLater()
    pg.setConfigOption("imageAxisOrder", prev)


def click_view(viewer, qapp, view, x, y):
    qapp.processEvents()
    return _Click(view.mapViewToScene(QPointF(x, y)))


def readout(app):
    return {k: lbl.text() for k, lbl in app._xyi.items()}


class TestImageCursor:

    def test_a_click_places_the_crosshair_and_reads_the_pixel(self, browser, qapp):
        rows, cols = np.mgrid[0:4, 0:6]
        browser.viewer.show_frame(10.0 * rows + cols, pos=(0.0, 0.0), scale=(1.0, 1.0))
        view = browser.viewer.iv.getView()
        view.autoRange()
        browser.viewer._on_image_clicked(click_view(browser.viewer, qapp, view, 2.5, 1.5))
        assert browser.viewer.crosshair_v.isVisible()
        assert browser.viewer.crosshair_v.value() == pytest.approx(2.5)
        assert browser.viewer.crosshair_h.value() == pytest.approx(1.5)
        # row 1, column 2 — not [2, 1], which the old hover lookup read.
        assert readout(browser) == {"X": "2.50", "Y": "1.50", "I": "12"}

    def test_a_click_off_the_data_has_no_value(self, browser, qapp):
        browser.viewer.show_frame(np.ones((4, 6)), pos=(0.0, 0.0), scale=(1.0, 1.0))
        view = browser.viewer.iv.getView()
        view.setRange(xRange=(-5, 11), yRange=(-5, 9), padding=0)
        browser.viewer._on_image_clicked(click_view(browser.viewer, qapp, view, -2.0, -2.0))
        assert browser.viewer.crosshair_v.isVisible()
        assert readout(browser)["I"] == "—"

    def test_only_the_left_button_selects(self, browser, qapp):
        browser.viewer.show_frame(np.ones((4, 6)))
        view = browser.viewer.iv.getView()
        pos = view.mapViewToScene(QPointF(1.0, 1.0))
        browser.viewer._on_image_clicked(_Click(pos, Qt.RightButton))
        assert not browser.viewer.crosshair_v.isVisible()

    def test_opening_another_file_clears_the_cursor(self, browser, qapp, tmp_path):
        browser.viewer.show_frame(np.ones((4, 6)))
        view = browser.viewer.iv.getView()
        browser.viewer._on_image_clicked(click_view(browser.viewer, qapp, view, 1.0, 1.0))
        path = write_scan(tmp_path / "sm.stxm", "Single Motor",
                          np.arange(5.0).reshape(1, 1, 5), np.arange(5.0),
                          np.array([700.0]))
        browser._show_detail(path)
        assert not browser.viewer.crosshair_v.isVisible()
        assert readout(browser) == {"X": "—", "Y": "—", "I": "—"}


class TestCurveCursor:

    @pytest.fixture
    def motor_scan(self, browser, tmp_path):
        y = np.array([5.0, 7.0, 9.0, 4.0, 2.0])
        path = write_scan(tmp_path / "sm.stxm", "Single Motor", y.reshape(1, 1, 5),
                          np.array([10.0, 20.0, 30.0, 40.0, 50.0]), np.array([700.0]),
                          motor="DISPERSIVE_SLIT")
        browser._show_detail(path)
        return browser

    def test_a_click_marks_the_nearest_point(self, motor_scan, qapp):
        viewer = motor_scan.viewer
        vb = viewer.plot.getPlotItem().getViewBox()
        vb.setRange(xRange=(0, 60), yRange=(0, 10), padding=0)
        # Near x=30 but well off the curve in y: the point, not the click, is read.
        viewer._on_plot_clicked(click_view(viewer, qapp, vb, 28.0, 1.0))
        assert viewer.curve_marker.isVisible()
        xs, ys = viewer.curve_marker.getData()
        assert (list(xs), list(ys)) == ([30.0], [9.0])
        assert readout(motor_scan) == {"X": "30", "Y": "—", "I": "9"}

    def test_image_clicks_do_nothing_while_a_curve_is_shown(self, motor_scan, qapp):
        viewer = motor_scan.viewer
        view = viewer.iv.getView()
        viewer._on_image_clicked(_Click(view.mapViewToScene(QPointF(0.0, 0.0))))
        assert not viewer.crosshair_v.isVisible()
        assert readout(motor_scan)["X"] == "—"
