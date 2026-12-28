"""Double-motor image proportions, and the Move to cursor / Set cursor to 0 buttons."""

import json

import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from tests.conftest import CONFIG_DIR


@pytest.fixture
def dash(dashboard, monkeypatch):
    """The dashboard with a controller that records moves and offset changes."""
    c = dashboard.controller
    c.moves, c.offsets = [], []

    def start_scan(preview=False):
        c.scanning = True
        c.scan_state_changed.emit(True)
        return True

    def change(motor, key, value):
        c.offsets.append((motor, key, value))
        c.motor_model.get("motor_info")[motor][key] = value

    monkeypatch.setattr(c, "start_scan", start_scan)
    monkeypatch.setattr(c, "move_motor", lambda m, p: c.moves.append((m, p)) or True)
    monkeypatch.setattr(c, "handle_motor_config_change", change)
    # Off for Double Motor in the shipped config; on here to test what it does.
    c.client.scanConfig["Double Motor"]["set_cursor_to_zero"] = True
    dashboard.resize(1500, 950)
    return dashboard


def run_scan(win, scan_type, motors=None, x=(10.0, 40.0, 20), y=(-5.0, 10.0, 5),
             finish=True):
    """Start *scan_type* from the window, deliver one frame, and finish it."""
    win.scan_type.setCurrentText(scan_type)
    if motors:
        for ax, motor, (c, r, n) in zip(win._motor_axis_widgets, motors, (x, y)):
            ax["combo"].setCurrentText(motor)
            ax["center"].setText(str(c))
            ax["range"].setText(str(r))
            ax["npts"].setText(str(n))
    win._toggle_scan()
    assert win.controller.scanning, win.controller.errors
    im = win.controller.image_model
    im._data.update(x_center=x[0], x_range=x[1], y_center=y[0], y_range=y[1],
                    scan_region_index="Region1")
    win._on_image(np.random.default_rng(0).random((y[2], x[2])))
    if finish:
        win.controller.scanning = False
        win.controller.scan_state_changed.emit(False)


def click(win, x, y):
    win.image_area.set_crosshair(x, y)
    win._on_cursor({"x": x, "y": y})


def buttons(win):
    b = win._cursor_action_btns
    return b["Move to cursor"], b["Set cursor to 0"]


def answer(monkeypatch, reply, asked=None):
    def question(parent, title, text, *a, **k):
        if asked is not None:
            asked.append(text)
        return reply
    monkeypatch.setattr(QMessageBox, "question", question)


# ── proportions ─────────────────────────────────────────────────────────────

def _pixel_ratio(win):
    """Screen px per unit in x over y: 1 when the data keeps its proportions."""
    win.image_area.vb.updateMatrix()
    px, py = win.image_area.vb.viewPixelSize()
    return py / px


def test_double_motor_image_keeps_the_datas_proportions(dash):
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))         # 40 x 10 µm
    dash.show()
    dash.repaint()
    assert dash.image_area.vb.state["aspectLocked"] == 1.0
    assert _pixel_ratio(dash) == pytest.approx(1.0, rel=0.02)
    (x0, x1), (y0, y1) = dash.image_area.vb.viewRange()        # and all of it is in view
    assert x0 <= -10 and x1 >= 30 and y0 <= -10 and y1 >= 0


def test_unlike_axes_stay_free(dash):
    run_scan(dash, "Double Motor", ("OSA_X", "CoarseR"))       # µm against degrees
    assert dash.image_area.vb.state["aspectLocked"] is False
    dash.scan_type.setCurrentText("Image")
    assert dash.image_area.vb.state["aspectLocked"] == 1.0


# ── when the buttons are enabled ────────────────────────────────────────────

def test_buttons_need_a_finished_scan_and_a_click(dash):
    move, zero = buttons(dash)
    assert not move.isEnabled() and not zero.isEnabled()
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"), finish=False)
    click(dash, 12.0, -4.0)
    assert not move.isEnabled() and "finish" in move.toolTip()
    dash._on_move_to_cursor()
    assert dash.controller.moves == []
    dash.controller.scanning = False
    dash.controller.scan_state_changed.emit(False)
    assert move.isEnabled() and zero.isEnabled()


def test_flags_in_the_scan_config_decide(dash):
    cfg = dash.controller.client.scanConfig["Double Motor"]
    cfg.pop("move_to_cursor")
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))
    click(dash, 12.0, -4.0)
    move, zero = buttons(dash)
    assert not move.isEnabled() and "scan.json" in move.toolTip()
    assert zero.isEnabled()


def test_only_osa_image_can_be_zeroed_in_the_shipped_config():
    config = json.loads((CONFIG_DIR / "scan.json").read_text())
    assert [k for k, v in config.items() if v.get("set_cursor_to_zero")] == ["OSA Image"]


def test_osa_image_can_be_zeroed(dash):
    run_scan(dash, "OSA Image", ("OSA_X", "OSA_Y"))
    click(dash, 12.0, -4.0)
    assert all(b.isEnabled() for b in buttons(dash))


def test_a_derived_motor_cannot_be_zeroed(dash):
    run_scan(dash, "Double Motor", ("SampleX", "OSA_Y"))
    click(dash, 12.0, -4.0)
    move, zero = buttons(dash)
    assert move.isEnabled()
    assert not zero.isEnabled() and "SampleX" in zero.toolTip()


# ── what they do ────────────────────────────────────────────────────────────

def test_move_uses_the_scanned_motors_not_the_dropdowns(dash):
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))
    dash._motor_axis_widgets[0]["combo"].setCurrentText("CoarseX")
    click(dash, 12.3456, -4.0)
    buttons(dash)[0].click()
    assert dash.controller.moves == [("OSA_X", 12.346), ("OSA_Y", -4.0)]


def test_move_out_of_range_moves_neither(dash):
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))
    click(dash, 0.0, 99999.0)
    buttons(dash)[0].click()
    assert dash.controller.moves == []
    assert "out of range for OSA_Y" in dash.controller.errors[-1]


def test_zero_asks_first_and_can_be_declined(dash, monkeypatch):
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))
    click(dash, 12.0, -4.0)
    asked = []
    answer(monkeypatch, QMessageBox.StandardButton.No, asked)
    buttons(dash)[1].click()
    assert len(asked) == 1 and "OSA_X: 12 becomes 0" in asked[0]
    assert dash.controller.offsets == []


def test_zero_changes_the_offsets_and_relabels_the_image(dash, monkeypatch):
    info = dash.controller.motor_model.get("motor_info")
    info["OSA_X"]["offset"], info["OSA_Y"]["offset"] = 100.0, -75.42
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))
    click(dash, 12.0, -4.0)
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    buttons(dash)[1].click()
    # position = raw * units + offset, so the offset drops by the clicked position.
    assert dash.controller.offsets == [("OSA_X", "offset", 88.0),
                                       ("OSA_Y", "offset", -71.42)]
    assert dash.controller.moves == []
    # The 40 x 10 image centred on (10, -5) is now centred on (-2, -1).
    assert dash.image_area.image_extent() == pytest.approx((-22.0, -6.0, 18.0, 4.0))
    assert [float(ax["center"].text()) for ax in dash._motor_axis_widgets] == [-2.0, -1.0]
    assert not buttons(dash)[1].isEnabled()          # needs a new click


def test_returning_to_the_image_goes_back_to_its_motors(dash):
    run_scan(dash, "Image", x=(0.0, 10.0, 10), y=(0.0, 10.0, 10))
    run_scan(dash, "Double Motor", ("OSA_X", "OSA_Y"))
    dash.scan_type.setCurrentText("Image")
    assert dash.cursor_position() is None
    click(dash, 1.0, 2.0)
    move, zero = buttons(dash)
    assert not zero.isEnabled()
    move.click()
    assert dash.controller.moves == [("SampleX", 1.0), ("SampleY", 2.0)]
