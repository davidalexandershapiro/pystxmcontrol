"""Configurable top-level tabs (main.json ``gui.tabs``; see ``dashboard.tabs``)."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from pystxmcontrol.gui.dashboard import mainwindow as mwd
from pystxmcontrol.gui.dashboard.tabs import DEFAULT_TABS, resolve_tabs


# ── resolving the list ──────────────────────────────────────────────────────

def keys(entries):
    warnings = []
    specs = resolve_tabs(entries, warn=warnings.append)
    return [s.key for s in specs], warnings


@pytest.mark.parametrize("entries", [None, [], "browser"])
def test_missing_empty_or_malformed_list_gives_the_defaults(entries):
    assert keys(entries)[0] == list(DEFAULT_TABS)


def test_acquisition_is_always_first():
    assert keys(["scripts", "browser"])[0] == ["acquisition", "scripts", "browser"]
    assert keys(["browser", "Acquisition"])[0] == ["acquisition", "browser"]


def test_bad_entries_are_skipped_with_a_warning():
    got, warnings = keys(["browser", "nope", "BROWSER", 3,
                          {"label": "X"}, {"label": "Y", "class": "no_colon"},
                          {"label": "Agent", "class": "m:C"}])
    assert got == ["acquisition", "browser"]
    assert len(warnings) == 6


def test_custom_tab_key_defaults_to_the_label():
    specs = resolve_tabs([{"label": "Tomo", "class": "pkg.mod:TomoApp"},
                          {"label": "Tomo 2", "key": "t2", "class": "pkg.mod:T2"}])
    tomo, t2 = specs[1], specs[2]
    assert (tomo.key, tomo.label, tomo.class_path, tomo.builtin) == \
        ("tomo", "Tomo", "pkg.mod:TomoApp", False)
    assert t2.key == "t2"


# ── the window ──────────────────────────────────────────────────────────────

class DummyApp(QWidget):
    def __init__(self, controller=None, logbook_model=None, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.live_controller = None

    def set_controller(self, controller):
        self.live_controller = controller


@pytest.fixture
def window(qapp, monkeypatch):
    monkeypatch.setattr(mwd.MainWindowDashboard, "_maybe_connect_controller",
                        lambda self, live: None)
    monkeypatch.setattr(mwd.MainWindowDashboard, "_server_endpoint",
                        lambda self: (None, None))
    monkeypatch.setattr(mwd, "find_last_scan_file", lambda: None)
    win = mwd.MainWindowDashboard(live=False, tabs=[
        "browser",
        {"label": "Dummy", "class": f"{__name__}:DummyApp"},
        {"label": "Broken", "class": f"{__name__}:DoesNotExist"},
        "scripts",
    ])
    yield win
    win.close()
    win.deleteLater()


def test_window_builds_the_configured_tabs(window):
    labels = [window.nav_grp.button(i).text() for i in range(window.view_stack.count())]
    assert labels == ["Acquisition", "Browser", "Dummy", "Broken", "Scripts"]
    assert window._tab_index == {"acquisition": 0, "browser": 1, "dummy": 2,
                                 "broken": 3, "scripts": 4}
    assert window.view_stack.widget(2) is window.custom_apps["dummy"]
    assert isinstance(window.custom_apps["dummy"], DummyApp)
    assert "broken" not in window.custom_apps      # placeholder tab instead
    assert getattr(window, "analysis_app", None) is None
    assert getattr(window, "_agent_app", None) is None


def test_navigation_is_by_key(window):
    window._go_view("scripts")
    assert window.view_stack.currentIndex() == 4
    assert window.nav_grp.button(4).isChecked()
    window._go_view("analysis")                    # not configured: no-op
    assert window.view_stack.currentIndex() == 4


def test_browser_hides_send_to_analysis_without_an_analysis_tab(window):
    assert window.browser_app._send_ana_btn.isHidden()
    window._browser_to_analysis("/no/such/file.stxm")   # must not raise
    assert window.view_stack.currentIndex() == 0


def test_script_run_state_finds_the_scripts_tab(window):
    window.script_app.run_state_changed.emit(True)
    assert window.nav_grp.button(4).text().endswith("●")
    window.script_app.run_state_changed.emit(False)
    assert window.nav_grp.button(4).text() == "Scripts"


def test_the_agent_tab_goes_live(qapp):
    """Built without a server it is disabled; it must not stay so until a restart."""
    from pystxmcontrol.gui.dashboard.agent_app import AgentApp
    from pystxmcontrol.gui.models.logbook_model import LogbookModel

    class Live(QObject):
        task_agent_status = Signal(str)
        task_agent_done = Signal(str)
        task_agent_running = Signal(bool)

    app = AgentApp()
    assert not app._input.isEnabled()
    controller, logbook = Live(), LogbookModel()
    app.set_controller(controller, logbook)
    assert app._input.isEnabled() and app.logbook._model is logbook
    controller.task_agent_running.emit(True)
    assert app._task_running


def test_going_live_hands_the_other_tabs_the_controller(window, monkeypatch, tmp_path):
    sentinel = SimpleNamespace()
    monkeypatch.setattr(mwd.MainWindowDashboard, "_maybe_connect_controller",
                        lambda self, live: sentinel)
    for name in ("_adopt_server_config", "_rebuild_acquisition_view",
                 "_connect_controller_signals", "_seed_from_controller",
                 "_prefill_from_last_scan", "_on_scan_type"):
        monkeypatch.setattr(mwd.MainWindowDashboard, name, lambda self, *a: None)
    monkeypatch.setattr(window.script_app, "refresh_functions", lambda: None)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr("pystxmcontrol.connection._server_config",
                        {"server": {"data_dir": str(data)}})
    window._go_live()
    assert window.custom_apps["dummy"].live_controller is sentinel
    assert window.browser_app.controller is sentinel
    assert window.browser_app._root_dir == str(data)       # the server's folder
    window.controller = None
