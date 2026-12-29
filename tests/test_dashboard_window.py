"""Window-level behaviour of the acquisition dashboard.

The unit tests elsewhere cover the logic modules directly; these cover the thin
layer where the window *calls* them, which is where a refactor slip shows up.
The staff-mode tests exist because that path is only reachable by clicking a
button and answering a dialog, so nothing else exercises it — a stray
``@staticmethod`` left on ``_check_staff_password`` by an earlier refactor
shipped undetected until someone pressed the button.

The window fixture lives in ``conftest.py``.
"""

import ast
import inspect
from pathlib import Path

import numpy as np
import pytest

from PySide6.QtWidgets import (
    QInputDialog, QLineEdit, QMainWindow, QMessageBox,
)

from pystxmcontrol.controller import staff_auth as auth
from pystxmcontrol.gui.dashboard.mainwindow import MainWindowDashboard


# ── method binding ──────────────────────────────────────────────────────────

def test_no_staticmethod_takes_self():
    """A ``@staticmethod`` whose first parameter is ``self`` is always a bug —
    usually a decorator orphaned by a cut that started one line too low.  It
    only fails when the method is called, which for dialog-driven code can be
    long after the change."""
    offenders = []
    for name, member in vars(MainWindowDashboard).items():
        if not isinstance(member, staticmethod):
            continue
        params = list(inspect.signature(member.__func__).parameters)
        if params and params[0] == "self":
            offenders.append(name)
    assert offenders == []


def _assigned_self_attrs(node):
    """Every ``self.X`` the class ever assigns — including through tuple
    unpacking, for-loop targets and ``with ... as``, all of which real code
    here uses."""
    found = set()

    def target(t):
        if isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                target(e)
        elif isinstance(t, ast.Starred):
            target(t.value)
        elif (isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
                and t.value.id == "self"):
            found.add(t.attr)

    for n in ast.walk(node):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                target(t)
        elif isinstance(n, (ast.AugAssign, ast.AnnAssign)):
            target(n.target)
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            target(n.target)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            target(n.optional_vars)
    return found


def test_no_call_to_a_method_the_window_no_longer_has():
    """Every ``self.X`` resolves to something the class defines, assigns, or
    inherits.

    Moving a method into a panel and missing one call site leaves an
    AttributeError that only fires on the path that calls it — during a scan,
    in the case that prompted this test.  Neither pyflakes nor an import check
    sees it.
    """
    source = Path(inspect.getfile(MainWindowDashboard)).read_text()
    cls = next(n for n in ast.parse(source).body
               if isinstance(n, ast.ClassDef)
               and n.name == "MainWindowDashboard")

    defined = {n.name for n in cls.body
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for n in cls.body:
        if isinstance(n, ast.Assign):
            defined |= {t.id for t in n.targets if isinstance(t, ast.Name)}
    defined |= _assigned_self_attrs(cls)
    defined |= set(dir(QMainWindow))          # inherited Qt API

    missing = sorted({
        n.attr for n in ast.walk(cls)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
        and n.value.id == "self" and n.attr not in defined
    })
    assert missing == []


def test_every_method_can_be_bound():
    """Each plain function attribute takes something as its first parameter.
    A zero-argument method on a class can never be called on an instance."""
    zero_arg = [
        name for name, member in vars(MainWindowDashboard).items()
        if inspect.isfunction(member)
        and not list(inspect.signature(member).parameters)
    ]
    assert zero_arg == []


# ── staff mode ──────────────────────────────────────────────────────────────

class FakeStaffServer:
    """The server's side of staff_auth, answering in-process instead of over a socket."""

    def __init__(self, path):
        path.write_text("{}")
        self.mainConfigFile = str(path)
        self.main_config = {}

    def ask(self, address, message, timeout_ms=None):
        try:
            return {"status": True, "data": auth.handle(self, message)}
        except auth.AuthError as e:
            return {"status": False, "error": str(e)}


@pytest.fixture
def no_password(monkeypatch, tmp_path):
    server = FakeStaffServer(tmp_path / "main.json")
    monkeypatch.setattr(auth.connection, "ask", server.ask)
    return server


@pytest.fixture
def stored_password(no_password):
    auth.change(None, "letmein")
    return no_password


def answer_password(monkeypatch, text, ok=True):
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: (text, ok)))


def test_entering_staff_mode_requires_the_password(dashboard, stored_password,
                                                   monkeypatch):
    assert dashboard._expert is False
    answer_password(monkeypatch, "letmein")
    dashboard._toggle_expert()
    assert dashboard._expert is True


def test_a_wrong_password_does_not_enter_staff_mode(dashboard, stored_password,
                                                    monkeypatch):
    answer_password(monkeypatch, "nope")
    dashboard._toggle_expert()
    assert dashboard._expert is False


def test_cancelling_the_prompt_does_not_enter_staff_mode(dashboard,
                                                         stored_password,
                                                         monkeypatch):
    answer_password(monkeypatch, "letmein", ok=False)
    dashboard._toggle_expert()
    assert dashboard._expert is False


def test_leaving_staff_mode_needs_no_password(dashboard, stored_password,
                                              monkeypatch):
    answer_password(monkeypatch, "letmein")
    dashboard._toggle_expert()
    assert dashboard._expert is True
    # Dropping back must not prompt at all: make any prompt an error.
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(
        lambda *a, **k: pytest.fail("leaving staff mode must not prompt")))
    dashboard._toggle_expert()
    assert dashboard._expert is False


def test_declining_to_set_a_first_password_stays_in_user_mode(
        dashboard, no_password, monkeypatch):
    """With no password configured the window offers to set one; saying no must
    not grant access."""
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: QMessageBox.No))
    dashboard._toggle_expert()
    assert dashboard._expert is False


def test_staff_mode_needs_a_server(dashboard, monkeypatch):
    """The server holds the password, so without one nothing can grant access."""
    said = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(a[2])))
    controller, dashboard.controller = dashboard.controller, None
    dashboard._toggle_expert()
    dashboard.controller = controller
    assert dashboard._expert is False and "server" in said[0]


def test_an_older_server_is_reported_not_trusted(dashboard, monkeypatch):
    said = []
    monkeypatch.setattr(auth.connection, "ask", lambda *a, **k: {"status": False})
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: said.append(a[2])))
    dashboard._toggle_expert()
    assert dashboard._expert is False and "older" in said[0]


def test_staff_mode_reveals_the_hidden_motors(dashboard, stored_password,
                                              monkeypatch):
    """The visible effect of staff mode: the rail lists `display: false` motors
    that User mode hides."""
    group = dashboard._motor_groups()[0]
    user_rows = len(dashboard._motor_rows(group))
    answer_password(monkeypatch, "letmein")
    dashboard._toggle_expert()
    assert len(dashboard._motor_rows(group)) >= user_rows


def test_setting_a_password_stores_it_on_the_server(dashboard, no_password, monkeypatch):
    answer_password(monkeypatch, "newpass")
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    dashboard.set_staff_password()
    assert auth.verify(None, "newpass")


# ── choosing the server ─────────────────────────────────────────────────────

@pytest.fixture
def choosing(dashboard, monkeypatch, tmp_path):
    """The window in placeholder mode, with the user's settings in a temp folder."""
    from pystxmcontrol import connection
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv(connection.HOST_ENV, "")       # restored after use_server sets it
    monkeypatch.setenv(connection.PORT_ENV, "")
    live = []
    monkeypatch.setattr(dashboard, "_go_live", lambda: live.append(True))
    controller, dashboard.controller = dashboard.controller, None
    yield dashboard, connection, live
    dashboard.controller = controller


def test_choosing_a_server_connects_and_is_remembered(choosing, monkeypatch):
    win, connection, live = choosing
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: ("stxm-control:5555", True)))
    monkeypatch.setattr(connection, "ask", lambda *a, **k: {"status": True})
    win.choose_server()
    assert live == [True]
    assert win.endpoint_label.text() == "stxm-control:5555"
    monkeypatch.setenv(connection.HOST_ENV, "")        # as in the next start
    assert connection.server_address() == connection.ServerAddress("stxm-control", 5555, "saved")


def test_a_silent_address_is_only_kept_if_confirmed(choosing, monkeypatch):
    win, connection, live = choosing
    replies = iter([("nowhere", True), ("", False)])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: next(replies)))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))

    def silent(*a, **k):
        raise TimeoutError
    monkeypatch.setattr(connection, "ask", silent)
    win.choose_server()
    assert not live and connection._saved_address() is None


def test_the_password_dialog_masks_input(dashboard, stored_password, monkeypatch):
    """A staff password typed in the clear on a shared beamline screen defeats
    the point of having one."""
    seen = {}

    def capture(*args, **kwargs):
        seen["echo"] = args[3] if len(args) > 3 else kwargs.get("echo")
        return ("letmein", True)

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(capture))
    dashboard._toggle_expert()
    assert seen["echo"] == QLineEdit.Password


# ── the live curve of a single-motor scan ───────────────────────────────────
#
# The server stores a single-motor scan at ``interp_counts[ch][region][m, 0, i]``
# and publishes only the current energy's ``[m, :, :]`` slice.  A spatial scan
# fills ``i`` across one slice, so the published frame is the whole curve.  An
# Energy scan holds ``i`` at 0 and advances ``m``, so every frame carries a
# single filled element — the curve only exists down the energy axis of the
# stack, which is why it must be read from there.

class FakeLive:
    def __init__(self, n_energies, x_points):
        self.interp_counts = {"default": [np.zeros((n_energies, 1, x_points))]}


def setup_motor_scan(win, motor, center, rng, npts):
    win.scan_type.setCurrentText("Single Motor")
    ax = win._motor_axis_widgets[0]
    ax["combo"].setCurrentText(motor)
    ax["center"].setText(str(center))
    ax["range"].setText(str(rng))
    ax["npts"].setText(str(npts))
    win._on_motor_edit()


def run_energy_scan(win, energies):
    """Feed frames exactly as _write_single_motor publishes them."""
    live = FakeLive(len(energies), len(energies))
    win.controller._live_stxm = live
    im = win.controller.get_image_model()
    im.set("energy_list", list(energies))
    im.set("channel_key", "default")
    im.set("scan_region_index", "Region1")
    cube = live.interp_counts["default"][0]
    for m, _e in enumerate(energies):
        cube[m, 0, 0] = (m + 1) * 10.0
        im.set("energy_index", m)
        win._on_image(cube[m, :, :])
        yield win.image_area.plot_curve.getData()


def test_energy_motor_curve_grows_with_each_energy(dashboard):
    """The reported bug: the plot froze after the first point while the energy
    readout kept advancing."""
    energies = [700.0, 705.0, 710.0, 715.0, 720.0]
    setup_motor_scan(dashboard, "Energy", 710.0, 20.0, len(energies))
    lengths = [len(x) for x, _y in run_energy_scan(dashboard, energies)]
    assert lengths == [1, 2, 3, 4, 5]


def test_energy_motor_curve_is_plotted_against_energy(dashboard):
    energies = [700.0, 705.0, 710.0]
    setup_motor_scan(dashboard, "Energy", 705.0, 10.0, len(energies))
    x = y = None
    for x, y in run_energy_scan(dashboard, energies):
        pass
    assert list(x) == energies
    assert list(y) == [10.0, 20.0, 30.0]
    assert dashboard.image_area.plot_item.getAxis("bottom").labelText == "Energy (eV)"


def test_unmeasured_energies_are_not_drawn_as_zeros(dashboard):
    """Drawing the whole stack would trail a flat line at zero ahead of the
    scan and wreck the autoscale."""
    energies = [700.0, 705.0, 710.0, 715.0]
    setup_motor_scan(dashboard, "Energy", 707.5, 15.0, len(energies))
    for i, (x, y) in enumerate(run_energy_scan(dashboard, energies)):
        assert len(x) == i + 1
        assert 0.0 not in list(y)


def test_a_spatial_single_motor_curve_still_comes_from_the_frame(dashboard):
    """The other branch is unchanged: one slice filled across, plotted against
    the motor's position."""
    setup_motor_scan(dashboard, "ZonePlateZ", 0.0, 2.0, 5)
    im = dashboard.controller.get_image_model()
    im.set("x_center", 0.0)
    im.set("x_range", 2.0)
    frame = np.zeros((1, 5))
    frame[0, :3] = [1.0, 2.0, 3.0]
    dashboard._on_image(frame)
    x, y = dashboard.image_area.plot_curve.getData()
    assert len(x) == 5
    assert list(x) == pytest.approx([-1.0, -0.5, 0.0, 0.5, 1.0])
    assert dashboard.image_area.plot_item.getAxis("bottom").labelText.startswith("ZonePlateZ")


def test_the_energy_curve_survives_a_missing_live_stack(dashboard):
    """Before the first frame arrives there is no stack; the placer must fall
    back rather than raise inside _on_image, which swallows exceptions."""
    setup_motor_scan(dashboard, "Energy", 710.0, 20.0, 5)
    dashboard.controller._live_stxm = None
    dashboard._on_image(np.zeros((1, 5)))      # must not raise


# ── zone plate tab ──────────────────────────────────────────────────────────

def zone_plate_changes(dashboard, monkeypatch):
    sent = []
    monkeypatch.setattr(dashboard.controller, "handle_motor_config_change",
                        lambda *a: sent.append(a))
    return sent


def test_zone_plate_tab_shows_the_energy_motor_config(dashboard):
    energy = dashboard._motor_info["Energy"]
    assert dashboard._zp_current["A0"].text() == f"{float(energy['A0']):.4f}"
    assert dashboard._a1_field.text() == f"{float(energy['A1']):.4f}"
    assert dashboard._zp_derived["dr"].text() == f"{energy['dr'] * 1000:.1f} nm"


def test_max_a0_follows_the_energy(dashboard):
    dashboard._motor_info["Energy"]["diameter"] = 240.0
    dashboard._on_motor_position("Energy", 700.0)
    dr = dashboard._motor_info["Energy"]["dr"]
    expected = 240.0 * dr * 700.0 / 1.239842 / 3.0
    assert dashboard._zp_derived["max_a0"].text() == f"{expected:.1f} µm"


def test_editing_a0_sends_it_to_the_server(dashboard, monkeypatch):
    sent = zone_plate_changes(dashboard, monkeypatch)
    dashboard._a0_field.setText("12.5")
    dashboard._a0_field.returnPressed.emit()
    assert sent == [("Energy", "A0", 12.5)]
    assert dashboard._zp_current["A0"].text() == "12.5000"


def test_a1_is_editable_only_in_staff_mode(dashboard, stored_password,
                                           monkeypatch):
    sent = zone_plate_changes(dashboard, monkeypatch)
    assert not dashboard._a1_field.isEnabled()
    answer_password(monkeypatch, "letmein")
    dashboard._toggle_expert()
    assert dashboard._a1_field.isEnabled()
    dashboard._a1_field.setText("13.5")
    dashboard._a1_field.returnPressed.emit()
    assert sent == [("Energy", "A1", 13.5)]


# ── dwell per scan type ─────────────────────────────────────────────────────

def _set_single_dwell(win, value):
    win._single_dwell_field.setText(f"{value}")
    win._single_dwell_field.editingFinished.emit()


def test_each_scan_type_keeps_its_own_dwell(dashboard):
    """Image scans run well under 1 ms and motor scans at 10 ms or more, so a
    dwell set for one type must not carry over to the other."""
    dashboard.scan_type.setCurrentText("Image")
    _set_single_dwell(dashboard, 0.5)
    dashboard.scan_type.setCurrentText("Single Motor")
    _set_single_dwell(dashboard, 20)
    dashboard.scan_type.setCurrentText("Image")
    assert dashboard._single_dwell_field.text() == "0.5"
    assert dashboard.scan_def.single_dwell == 0.5
    dashboard.scan_type.setCurrentText("Single Motor")
    assert dashboard._single_dwell_field.text() == "20"
    assert dashboard.scan_def.single_dwell == 20


def test_region_dwells_follow_the_scan_type(dashboard):
    dashboard._set_energy_mode(single=False)
    dashboard.scan_type.setCurrentText("Image")
    dashboard._energy_fields['dwell'].setText("0.8")
    dashboard._energy_fields['dwell'].editingFinished.emit()
    dashboard.scan_type.setCurrentText("Double Motor")
    dashboard._energy_fields['dwell'].setText("12")
    dashboard._energy_fields['dwell'].editingFinished.emit()
    dashboard.scan_type.setCurrentText("Image")
    assert dashboard._energy_fields['dwell'].text() == "0.8"
    assert dashboard._energy_regions[0]['dwell'] == 0.8


def test_first_visit_takes_the_last_scans_dwell(dashboard):
    """A type not yet used this session starts from the dwell its last scan
    ran with, which the server keeps in lastScan."""
    dashboard.controller.client.main_config = {'lastScan': {'Double Motor': {
        'energy_regions': {'EnergyRegion1': {'dwell': 15.0}}}}}
    dashboard.scan_type.setCurrentText("Image")
    _set_single_dwell(dashboard, 0.5)
    dashboard.scan_type.setCurrentText("Double Motor")
    assert dashboard.scan_def.single_dwell == 15.0
    assert dashboard._single_dwell_field.text() == "15"


def test_type_with_no_history_keeps_the_current_dwell(dashboard):
    dashboard.scan_type.setCurrentText("Image")
    _set_single_dwell(dashboard, 3)
    dashboard.scan_type.setCurrentText("Focus")
    assert dashboard.scan_def.single_dwell == 3


def _overlaps(widgets):
    rects = [w.geometry() for w in widgets]
    return any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])


def test_scan_option_checkboxes_spread_across_the_row(dashboard, qapp):
    dashboard.resize(1700, 1000)
    dashboard.show()
    qapp.processEvents()
    row = dashboard._scan_checks_row
    boxes = list(dashboard._scan_checks.values())
    assert row.columns == len(boxes)
    assert not _overlaps(boxes)
    # spread: the last box ends near the row's right edge, not packed left
    assert boxes[-1].geometry().right() > row.width() - 40


@pytest.mark.parametrize("width", [440, 380, 300, 200])
def test_scan_option_checkboxes_wrap_instead_of_overlapping(qapp, width):
    """A fixed-width column narrower than the labels (a wider font is enough)
    must wrap the row, never overlap the boxes."""
    from PySide6.QtWidgets import QCheckBox
    from pystxmcontrol.gui.dashboard.widgets import SpreadRow
    boxes = [QCheckBox(t) for t in ("autofocus", "show ROI", "tiled",
                                    "defocus", "double exposure")]
    row = SpreadRow(boxes)
    row.resize(width, 200)
    row.show()
    qapp.processEvents()
    assert not _overlaps(boxes)
    assert all(b.width() >= b.sizeHint().width() for b in boxes) or row.columns == 1
