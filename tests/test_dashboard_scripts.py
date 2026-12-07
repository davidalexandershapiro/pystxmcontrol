"""The Scripts tab mounted in the dashboard: nav, Staff mode, the acquisition lock
while a script runs, the scan-definition snippet, and closing with a script running.

Uses the offline ``dashboard`` fixture from conftest (stub controller, repo configs).
"""

import pytest
from PySide6.QtGui import QCloseEvent

from pystxmcontrol.controller.scan_model import ScanModel
from pystxmcontrol.gui.dashboard import script_app as sa


@pytest.fixture(autouse=True)
def no_dialogs(monkeypatch):
    """A message box here would block the headless run forever; fail instead."""
    def refuse(*a, **k):
        raise AssertionError(f"unexpected dialog: {a[1:3]}")
    monkeypatch.setattr(sa.QMessageBox, "question", refuse)


def test_scripts_tab_is_mounted(dashboard):
    i = dashboard._SCRIPTS_VIEW
    assert dashboard.nav_grp.button(i).text() == "Scripts"
    assert dashboard.view_stack.widget(i) is dashboard.script_app
    dashboard._go_view(i)
    assert dashboard.view_stack.currentIndex() == i


def test_staff_mode_reaches_the_scripts_tab(dashboard):
    assert not dashboard.script_app._staff          # User mode at start
    dashboard._expert = True
    dashboard._apply_mode()
    assert dashboard.script_app._staff
    assert not dashboard.script_app.editor.isReadOnly()
    dashboard._expert = False
    dashboard._apply_mode()
    assert dashboard.script_app.editor.isReadOnly()


def test_a_running_script_locks_acquisition(dashboard):
    begin, preview = dashboard.begin_btn, dashboard.preview_btn
    before = (begin.isEnabled(), preview.isEnabled())
    assert before[0], "the fixture pins a proposal, so Begin starts enabled"

    dashboard.script_app.run_state_changed.emit(True)
    assert not begin.isEnabled()
    assert not preview.isEnabled()
    assert "script" in begin.toolTip().lower()
    assert dashboard.nav_grp.button(dashboard._SCRIPTS_VIEW).text().endswith("●")
    # Proposal/mode changes re-run the gate; it must stay locked.
    dashboard._update_begin_enabled()
    assert not begin.isEnabled()

    dashboard.script_app.run_state_changed.emit(False)
    assert (begin.isEnabled(), preview.isEnabled()) == before
    assert dashboard.nav_grp.button(dashboard._SCRIPTS_VIEW).text() == "Scripts"


def test_scan_definition_comes_from_the_acquisition_fields(dashboard):
    f = dashboard._spatial_fields
    f["SampleX"]["center"].setText("12.5")
    f["SampleX"]["range"].setText("4")
    f["SampleY"]["npts"].setText("80")
    d = dashboard._script_scan_definition()
    assert d["scan_type"] == dashboard.scan_type.currentText()
    assert (d["x_center"], d["x_range"], d["y_points"]) == (12.5, 4.0, 80)
    assert d["proposal"] == "TEST-0000"
    assert d["experimenters"] == "Test Experimenter"
    assert d["sample_description"] == "golden sample"
    ScanModel(**d)                                   # a definition the scripter accepts

    # ...and it is what the snippet inserts.
    dashboard._expert = True
    dashboard._apply_mode()
    app = dashboard.script_app
    app.editor.setPlainText("")
    app.insert_entry("snippet.scan_definition")
    text = app.editor.toPlainText()
    assert "x_center=12.5" in text and "proposal='TEST-0000'" in text
    assert "from the Acquisition tab" in text
    app.editor.document().setModified(False)    # nothing to save at teardown


def test_close_is_refused_when_the_scripts_tab_says_so(dashboard, monkeypatch):
    monkeypatch.setattr(dashboard.script_app, "can_close", lambda: False)
    event = QCloseEvent()
    dashboard.closeEvent(event)
    assert not event.isAccepted()
