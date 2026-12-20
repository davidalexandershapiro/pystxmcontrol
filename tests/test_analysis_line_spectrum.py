"""The Analysis tab's Line Spectrum view, reached from the browser and used with the mouse.

Two ways it was broken:

* "Send to Analysis" loaded a line scan as a stack (n_energies frames one pixel tall),
  so the Line Spectrum tab never got the data and its checkboxes stayed disabled.
* Every stack load turns "Draw ROI" on, which installs the freehand-ROI event filter on
  the image viewport.  It stayed installed on the Line Spectrum tab and swallowed every
  drag, drawing rubber-band lines instead of moving the spectrum's region selector.
"""

import h5py
import numpy as np
import pytest
import tifffile

pytest.importorskip("PySide6", reason="GUI tests need PySide6")
pytest.importorskip("pyqtgraph", reason="the analysis viewer needs pyqtgraph")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

N_E, N_X = 12, 30


@pytest.fixture(scope="module")
def line_file(tmp_path_factory):
    """A minimal NXstxm v3 Line Spectrum file, laid out as the server writes one."""
    path = tmp_path_factory.mktemp("ls") / "line.stxm"
    data = np.full((N_E, 1, N_X), 1000.0)
    data[:, 0, 10:20] = 400.0
    with h5py.File(path, "w") as f:
        f["entry0/definition"] = np.bytes_("NXstxm")
        f["entry0/version"] = 3.0
        f.require_group("entry0/instrument/default").attrs["type"] = np.bytes_("photon")
        f["entry0/default/data"] = data
        f["entry0/default/energy"] = np.linspace(700, 711, N_E)
        f["entry0/default/stxm_scan_type"] = np.array([b"Line Spectrum"])
    return str(path)


@pytest.fixture(scope="module")
def stack_file(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("stack")
    frames = np.full((4, 12, 16), 100.0, dtype="float32")
    path = tmp / "s.tif"
    tifffile.imwrite(str(path), frames, photometric="minisblack")
    (tmp / "s.txt").write_text("\n".join(str(700.0 + i) for i in range(4)))
    return str(path)


@pytest.fixture
def analysis(qapp):
    from pystxmcontrol.gui.dashboard.analysis_app import AnalysisApp
    widget = AnalysisApp()
    widget.resize(1400, 900)
    widget.show()
    qapp.processEvents()
    yield widget
    widget.close()
    widget.deleteLater()


def _drag(widget, qapp, start, end):
    """Press, move and release the left button on the image viewport (scene coords)."""
    gv = widget.ui.a2_imageView.ui.graphicsView
    vp = gv.viewport()
    p0, p1 = gv.mapFromScene(start), gv.mapFromScene(end)
    for etype, pos, buttons in (
            (QtCore.QEvent.Type.MouseButtonPress, p0, QtCore.Qt.LeftButton),
            (QtCore.QEvent.Type.MouseMove, (p0 + p1) / 2, QtCore.Qt.LeftButton),
            (QtCore.QEvent.Type.MouseMove, p1, QtCore.Qt.LeftButton),
            (QtCore.QEvent.Type.MouseButtonRelease, p1, QtCore.Qt.NoButton)):
        ev = QtGui.QMouseEvent(etype, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                               QtCore.Qt.LeftButton, buttons, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(vp, ev)
        qapp.processEvents()


class TestSendToAnalysis:

    def test_a_line_scan_opens_in_the_line_spectrum_tab(self, analysis, line_file):
        analysis.load_file(line_file)
        assert analysis.ui.a2_workflowTabs.currentWidget() is analysis.ui.a2_tab_metadata
        assert analysis._ls_data.shape == (N_X, N_E)
        assert analysis._ls_i0_cb.isEnabled() and analysis._ls_save_btn.isEnabled()
        assert analysis._ls_roi is not None
        # Not loaded as a stack: the stack viewer is untouched.
        assert not analysis.ui.a2_stack_viewer.haveStack

    def test_other_files_still_load_as_stacks(self, analysis, stack_file):
        analysis.load_file(stack_file)
        assert analysis.ui.a2_stack_viewer.haveStack
        assert analysis._ls_data is None


class TestRegionSelector:

    def test_dragging_moves_the_region_after_a_stack_turned_draw_roi_on(
            self, analysis, qapp, stack_file, line_file):
        analysis.load_file(stack_file)          # turns "Draw ROI" on
        assert analysis.ui.a2_drawRoiCheckbox.isChecked()
        analysis.load_file(line_file)
        roi = analysis._ls_roi
        lo, hi = roi.getRegion()
        n_rois = len(analysis._a2_rois)

        img = analysis.ui.a2_imageView.getImageItem()
        mid = (lo + hi) / 2.0
        start = img.mapToScene(QtCore.QPointF(N_E / 2.0, mid))
        end = img.mapToScene(QtCore.QPointF(N_E / 2.0, mid + 4.0))
        _drag(analysis, qapp, start, end)

        new_lo, new_hi = roi.getRegion()
        assert new_lo > lo + 1.0 and new_hi > hi + 1.0
        assert len(analysis._a2_rois) == n_rois       # no freehand ROI was drawn
        assert analysis._a2_rubber_band is None

    def test_leaving_the_tab_puts_the_stack_image_back(self, analysis, stack_file, line_file):
        analysis.load_file(stack_file)
        analysis.load_file(line_file)
        assert analysis.ui.a2_imageView.image.shape == (N_E, N_X)
        analysis.ui.a2_workflowTabs.setCurrentWidget(analysis.ui.a2_tab_filtering)
        assert analysis.ui.a2_imageView.image.shape == (4, 16, 12)


class _Logbook:
    """Records what Add to Log sends, in place of the shared LogbookModel."""

    folder = "/logbook"

    def __init__(self):
        self.entries = []

    def add(self, image, meta, comment, detail_text, author=""):
        self.entries.append(dict(image=image, meta=meta, comment=comment,
                                 detail=detail_text, author=author))


class TestAddToLog:

    @pytest.fixture
    def logged(self, analysis, line_file, monkeypatch):
        """Click Add to Log on the Line Spectrum tab, accepting the dialog."""
        failures = []
        monkeypatch.setattr(QtWidgets.QDialog, "exec",
                            lambda self: QtWidgets.QDialog.Accepted)
        monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
        monkeypatch.setattr(QtWidgets.QMessageBox, "warning",
                            lambda *a, **k: failures.append(a))
        monkeypatch.setattr(QtWidgets.QMessageBox, "critical",
                            lambda *a, **k: failures.append(a))
        analysis.logbook_model = _Logbook()
        analysis.load_file(line_file)
        analysis.ui.a2_addToLogButton.click()
        assert not failures, failures
        return analysis.logbook_model.entries

    def test_logs_the_image_and_plot_side_by_side(self, logged, analysis, tmp_path):
        assert len(logged) == 1
        entry = logged[0]
        assert entry["meta"] == {"filename": "line.stxm", "scan_type": "Line Spectrum"}
        assert "Energies: 12" in entry["detail"] and "Line points: 30" in entry["detail"]
        img = entry["image"]
        # Two panels left to right at one height: well over twice as wide as tall.
        assert img.height() == 600 and img.width() > 2 * img.height()
        img.save(str(tmp_path / "ls_log.png"))
        print("composite:", tmp_path / "ls_log.png")

    def test_without_a_line_scan_it_says_so(self, analysis, monkeypatch):
        warned = []
        monkeypatch.setattr(QtWidgets.QMessageBox, "warning",
                            lambda *a, **k: warned.append(a))
        analysis.logbook_model = _Logbook()
        analysis.ui.a2_workflowTabs.setCurrentWidget(analysis.ui.a2_tab_metadata)
        analysis.ui.a2_addToLogButton.click()
        assert warned and "Line Spectrum" in warned[0][2]
        assert analysis.logbook_model.entries == []
