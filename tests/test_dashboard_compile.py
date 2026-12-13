"""Golden-output tests for the acquisition dashboard's scan compiler.

These are *characterization* tests, written to protect a refactor rather than to
specify new behaviour: they drive ``MainWindowDashboard`` through each supported
scan type and snapshot the scan dictionary it compiles into the scan model.  The
recorded dictionaries in ``tests/data/dashboard_scans/`` are exactly what the
dashboard produced before ``dashboard/mainwindow.py`` was split up, so any phase
of that split which changes what the server would be asked to run shows up here
as a diff instead of as a surprise on the beamline.

Nothing here asserts that a given value is *correct* — only that it has not
changed.  If a change is intentional, regenerate the snapshots with::

    PYSTXM_UPDATE_GOLDEN=1 pytest tests/test_dashboard_compile.py

and review the resulting diff as part of the change.  The window fixture lives
in ``conftest.py``.
"""

import json
import os
from pathlib import Path

import pytest

GOLDEN_DIR = Path(__file__).parent / "data" / "dashboard_scans"
UPDATE_GOLDEN = os.environ.get("PYSTXM_UPDATE_GOLDEN") == "1"


# ── helpers ─────────────────────────────────────────────────────────────────

def set_spatial(win, xc=1.0, yc=-2.0, xr=10.0, yr=8.0, xn=40, yn=32):
    """Type a SampleX/SampleY grid into the fields and let the view react."""
    for name, c, rng, n in (("SampleX", xc, xr, xn), ("SampleY", yc, yr, yn)):
        f = win._spatial_fields[name]
        f["center"].setText(f"{c}")
        f["range"].setText(f"{rng}")
        f["npts"].setText(f"{n}")
    win._on_spatial_edit()


def set_energy(win, start=280.0, stop=290.0, step=0.5, dwell=2.0):
    """Define the energy with the region fields, which Regions mode scans (the
    dashboard starts in Single, which scans the Energy motor's position)."""
    win._set_energy_mode(single=False)
    for key, val in (("start", start), ("stop", stop),
                     ("step", step), ("dwell", dwell)):
        win._energy_fields[key].setText(f"{val}")
    win._recompute_energy_n()
    win._sync_active_energy_region()


def compile_scan(win):
    """Compile the current view and return the scan dict, failing on error."""
    ok = win._compile_scan()
    assert ok, f"compile failed: {win.controller.errors}"
    assert not win.controller.errors, f"compile errors: {win.controller.errors}"
    return win.controller.get_scan_model().to_dict()


def assert_matches_golden(name, produced):
    """Compare against the recorded snapshot, or record it when regenerating."""
    path = GOLDEN_DIR / f"{name}.json"
    # Round-trip through JSON so tuples/numpy scalars compare as what a snapshot
    # can actually hold.
    produced = json.loads(json.dumps(produced, default=str, sort_keys=True))
    if UPDATE_GOLDEN:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(produced, indent=2, sort_keys=True) + "\n")
        pytest.skip(f"regenerated golden snapshot {path.name}")
    if not path.exists():
        pytest.fail(f"no golden snapshot {path.name} — run with "
                    f"PYSTXM_UPDATE_GOLDEN=1 to record it")
    assert produced == json.loads(path.read_text())


# ── tests ───────────────────────────────────────────────────────────────────

def test_window_builds_against_stub_controller(dashboard):
    """The view adopts the stub's scan.json rather than the offline placeholder
    list — without this the compile tests would exercise fallback paths only."""
    types = [dashboard.scan_type.itemText(i)
             for i in range(dashboard.scan_type.count())]
    assert types == dashboard.controller.get_available_scan_types()


def test_image_scan(dashboard):
    dashboard.scan_type.setCurrentText("Image")
    set_spatial(dashboard)
    set_energy(dashboard)
    assert_matches_golden("image", compile_scan(dashboard))


def test_image_scan_multi_region(dashboard):
    """Two spatial regions and two energy regions: the multi-region path that
    carries per-region dwell through to the server."""
    dashboard.scan_type.setCurrentText("Image")
    set_spatial(dashboard)
    set_energy(dashboard)
    dashboard._add_spatial_region()
    set_spatial(dashboard, xc=20.0, yc=15.0, xr=4.0, yr=4.0, xn=16, yn=16)
    dashboard._add_energy_region()
    set_energy(dashboard, start=700.0, stop=710.0, step=1.0, dwell=5.0)
    assert_matches_golden("image_multi_region", compile_scan(dashboard))


def test_focus_scan(dashboard):
    # The focus line is centred on Region 1, so pin Region 1 rather than
    # inheriting the spatial page's placeholder defaults.
    set_spatial(dashboard)
    dashboard.scan_type.setCurrentText("Focus")
    set_energy(dashboard, start=520.0, stop=520.0, step=0.0, dwell=1.0)
    dashboard._line_fields["length"].setText("12.0")
    dashboard._line_fields["angle"].setText("30.0")
    dashboard._on_line_edit()
    dashboard._focus_fields["center"].setText("0.5")
    dashboard._focus_fields["range"].setText("40.0")
    dashboard._focus_fields["points"].setText("25")
    dashboard._on_focus_edit()
    assert_matches_golden("focus", compile_scan(dashboard))


def test_line_spectrum_scan(dashboard):
    set_spatial(dashboard)
    dashboard.scan_type.setCurrentText("Line Spectrum")
    set_energy(dashboard)
    dashboard._line_fields["length"].setText("6.0")
    dashboard._line_fields["angle"].setText("0.0")
    dashboard._on_line_edit()
    assert_matches_golden("line_spectrum", compile_scan(dashboard))


def test_single_motor_scan(dashboard):
    dashboard.scan_type.setCurrentText("Single Motor")
    set_energy(dashboard, start=280.0, stop=280.0, step=0.0, dwell=1.0)
    ax = dashboard._motor_axis_widgets[0]
    ax["center"].setText("0.0")
    ax["range"].setText("2.0")
    ax["npts"].setText("21")
    dashboard._on_motor_edit()
    assert_matches_golden("single_motor", compile_scan(dashboard))


def test_double_motor_scan(dashboard):
    dashboard.scan_type.setCurrentText("Double Motor")
    set_energy(dashboard, start=280.0, stop=280.0, step=0.0, dwell=1.0)
    for widgets, rng, npts in ((dashboard._motor_axis_widgets[0], 2.0, 21),
                               (dashboard._motor_axis_widgets[1], 1.0, 11)):
        widgets["center"].setText("0.0")
        widgets["range"].setText(f"{rng}")
        widgets["npts"].setText(f"{npts}")
    dashboard._on_motor_edit()
    assert_matches_golden("double_motor", compile_scan(dashboard))


def test_preview_does_not_disturb_the_full_definition(dashboard):
    """A preview compiles one region at one energy but must leave the view's
    region lists alone, so the next full compile is unchanged."""
    dashboard.scan_type.setCurrentText("Image")
    set_spatial(dashboard)
    set_energy(dashboard)
    dashboard._add_spatial_region()
    set_spatial(dashboard, xc=20.0, yc=15.0, xr=4.0, yr=4.0, xn=16, yn=16)
    full_before = compile_scan(dashboard)

    assert dashboard._compile_scan(preview=True)
    preview = dashboard.controller.get_scan_model().to_dict()
    assert len(preview["scan_regions"]) == 1
    assert preview["loop_scan"] is False

    assert compile_scan(dashboard) == full_before


def test_osa_focus_scan(dashboard):
    """A line along OSA_X at a parked OSA_Y, repeated at every ZonePlateZ step.

    The line comes from the Motor-scan group and the Z sweep from the Focus Z
    group; OSA_Y contributes only a position, so the region carries one Y point
    and no Y range.
    """
    dashboard.scan_type.setCurrentText("OSA Focus")
    set_energy(dashboard, start=700.0, stop=700.0, step=0.0, dwell=0.5)
    x_axis, y_axis = dashboard._motor_axis_widgets
    x_axis["center"].setText("20.0")
    x_axis["range"].setText("50.0")
    x_axis["npts"].setText("100")
    y_axis["center"].setText("0.0")
    dashboard._on_motor_edit()
    dashboard._focus_fields["center"].setText("1000.0")
    dashboard._focus_fields["range"].setText("500.0")
    dashboard._focus_fields["points"].setText("100")
    dashboard._on_focus_edit()
    assert_matches_golden("osa_focus", compile_scan(dashboard))


def test_osa_focus_region_matches_the_server_side_builder(dashboard):
    """The dashboard and the task agent must ask for the same geometry.

    ``configure_focus_scan`` builds its region with
    ``scan_conversion.build_scan_region``; an OSA focus scan compiled from the
    dashboard has to land on the same numbers, or the two paths silently scan
    different fields.
    """
    from pystxmcontrol.controller.scan_conversion import build_scan_region

    dashboard.scan_type.setCurrentText("OSA Focus")
    set_energy(dashboard, start=700.0, stop=700.0, step=0.0, dwell=0.5)
    x_axis, y_axis = dashboard._motor_axis_widgets
    x_axis["center"].setText("20.0")
    x_axis["range"].setText("50.0")
    x_axis["npts"].setText("100")
    y_axis["center"].setText("0.0")
    dashboard._on_motor_edit()
    for key, val in (("center", "1000.0"), ("range", "500.0"), ("points", "100")):
        dashboard._focus_fields[key].setText(val)
    dashboard._on_focus_edit()

    region = compile_scan(dashboard)["scan_regions"]["Region1"]
    expected = build_scan_region(20.0, 50.0, 100,   # line along OSA_X
                                 0.0, 0.0, 1,      # OSA_Y parked
                                 1000.0, 500.0, 100)  # ZonePlateZ sweep
    for key, want in expected.items():
        assert region[key] == pytest.approx(want), key


def test_unsupported_scan_type_is_refused(dashboard):
    """A scan type whose driver the dashboard does not implement must fail
    loudly rather than compile something wrong."""
    dashboard.controller.client.scanConfig["Tomography"] = {
        "driver": "tomography_scan", "mode": "continuousLine",
        "x_motor": "SampleX", "y_motor": "SampleY",
    }
    dashboard.scan_type.addItem("Tomography")
    dashboard.scan_type.setCurrentText("Tomography")
    assert dashboard._compile_scan() is False
    assert dashboard.controller.errors


# ── scanning the energy motor ───────────────────────────────────────────────
#
# ``single_motor_scan`` branches on ``x_motor == "Energy"``: it then takes one
# point per entry in the energy list and never steps x_motor.  So for that scan
# the Motor-scan Center/Range/Points must *become* the energy list.  Sending the
# Energy tab's regions as well leaves two competing definitions of one axis, and
# the server silently runs the wrong one.

def setup_single_motor(win, motor, center, rng, npts):
    win.scan_type.setCurrentText("Single Motor")
    ax = win._motor_axis_widgets[0]
    ax["combo"].setCurrentText(motor)
    ax["center"].setText(str(center))
    ax["range"].setText(str(rng))
    ax["npts"].setText(str(npts))
    win._on_motor_edit()
    return ax


def test_energy_motor_scan_takes_its_energies_from_the_motor_axis(dashboard):
    set_energy(dashboard, start=700.0, stop=730.0, step=0.25, dwell=3.0)  # must be ignored
    setup_single_motor(dashboard, "Energy", center=710.0, rng=20.0, npts=41)
    d = compile_scan(dashboard)

    assert len(d["energy_regions"]) == 1
    e = d["energy_regions"]["EnergyRegion1"]
    assert (e["start"], e["stop"]) == (700.0, 720.0)   # centre ± range/2
    assert e["n_energies"] == 41                        # the motor axis's points
    assert e["step"] == pytest.approx(0.5)              # inclusive endpoints


def test_energy_motor_scan_keeps_the_dwell_from_the_energy_tab(dashboard):
    """The Motor-scan group has no dwell field, so the Energy tab still supplies
    it even though it no longer supplies the energies."""
    set_energy(dashboard, start=700.0, stop=730.0, step=0.25, dwell=7.5)
    setup_single_motor(dashboard, "Energy", center=710.0, rng=20.0, npts=41)
    d = compile_scan(dashboard)
    assert d["energy_regions"]["EnergyRegion1"]["dwell"] == 7.5
    assert d["dwell"] == 7.5


def test_energy_motor_scan_does_not_inherit_the_energy_tab_regions(dashboard):
    """The reported bug: a multi-region Energy tab drove the scan instead of the
    motor axis, so the typed range was ignored."""
    set_energy(dashboard, start=700.0, stop=730.0, step=0.25, dwell=1.0)
    dashboard._add_energy_region()
    set_energy(dashboard, start=850.0, stop=860.0, step=0.5, dwell=1.0)
    setup_single_motor(dashboard, "Energy", center=710.0, rng=20.0, npts=41)
    d = compile_scan(dashboard)
    assert len(d["energy_regions"]) == 1
    assert d["energy_regions"]["EnergyRegion1"]["stop"] == 720.0


def test_a_single_point_energy_motor_scan_is_marked_single_energy(dashboard):
    set_energy(dashboard, start=700.0, stop=700.0, step=0.0, dwell=1.0)
    setup_single_motor(dashboard, "Energy", center=705.0, rng=0.0, npts=1)
    d = compile_scan(dashboard)
    assert d["single_energy"] is True
    assert d["energy_regions"]["EnergyRegion1"]["n_energies"] == 1


def test_a_non_energy_motor_scan_still_uses_the_energy_tab(dashboard):
    """The other branch must be untouched: an ordinary motor scan is crossed
    with the Energy tab's axis, as an Image scan is."""
    set_energy(dashboard, start=700.0, stop=702.0, step=1.0, dwell=2.0)
    setup_single_motor(dashboard, "ZonePlateZ", center=0.0, rng=2.0, npts=21)
    d = compile_scan(dashboard)
    assert d["scan_regions"]["Region1"]["xPoints"] == 21
    assert d["energy_regions"]["EnergyRegion1"]["n_energies"] == 3


def test_energy_motor_scan_counts_one_point_per_energy(dashboard):
    """The stats readout must not multiply the motor axis by the Energy tab —
    the scan measures one point per energy, not points x energies."""
    set_energy(dashboard, start=700.0, stop=730.0, step=0.25, dwell=2.0)
    setup_single_motor(dashboard, "Energy", center=710.0, rng=20.0, npts=41)
    _est, points, _vel = dashboard._scan_stats_from_view()
    assert points == 41


def test_a_double_motor_scan_is_never_treated_as_an_energy_scan(dashboard):
    """Only the single-motor driver has the Energy branch."""
    dashboard.scan_type.setCurrentText("Double Motor")
    dashboard._motor_axis_widgets[0]["combo"].setCurrentText("Energy")
    assert dashboard._motor_axis_is_energy("Double Motor") is False


# ── Single / Regions energy mode ────────────────────────────────────────────

def _energy(d):
    regs = d["energy_regions"]
    return [(r["start"], r["stop"], r["n_energies"], r["dwell"]) for r in regs.values()]


def test_dashboard_starts_in_single_mode_at_the_motor_energy(dashboard):
    dashboard.scan_type.setCurrentText("Image")
    set_spatial(dashboard)
    assert dashboard.scan_def.single_energy
    dashboard._on_motor_position("Energy", 708.25)
    dashboard._single_dwell_field.setText("3")
    dashboard._sync_active_energy_region()
    assert dashboard._single_energy_field.text() == "708.25"
    d = compile_scan(dashboard)
    assert _energy(d) == [(708.25, 708.25, 1, 3.0)]
    assert d["single_energy"] is True


def test_single_mode_follows_an_energy_move(dashboard):
    dashboard.scan_type.setCurrentText("Image")
    set_spatial(dashboard)
    dashboard._on_motor_position("Energy", 700.0)
    dashboard._on_motor_position("Energy", 855.5)
    assert _energy(compile_scan(dashboard))[0][0] == 855.5


def test_switching_back_to_regions_restores_them(dashboard):
    dashboard.scan_type.setCurrentText("Image")
    set_spatial(dashboard)
    set_energy(dashboard)                        # Regions: 280-290 eV, 21 points
    dashboard._add_energy_region()
    set_energy(dashboard, start=700.0, stop=710.0, step=1.0, dwell=5.0)
    dashboard._set_energy_mode(single=True)
    dashboard._on_motor_position("Energy", 708.0)
    assert len(_energy(compile_scan(dashboard))) == 1
    dashboard._set_energy_mode(single=False)
    assert [e[2] for e in _energy(compile_scan(dashboard))] == [21, 11]


def test_line_spectrum_forces_regions_and_remembers_single(dashboard):
    dashboard._set_energy_mode(single=True)
    dashboard.scan_type.setCurrentText("Line Spectrum")
    assert not dashboard.scan_def.single_energy
    assert not dashboard._energy_mode_well.isEnabled()
    assert not dashboard._regions_energy_box.isHidden()
    assert dashboard._single_energy_box.isHidden()
    dashboard.scan_type.setCurrentText("Image")
    assert dashboard.scan_def.single_energy
    assert dashboard._energy_mode_well.isEnabled()


def test_loading_a_preset_switches_to_regions(dashboard):
    dashboard._set_energy_mode(single=True)
    ok = dashboard._apply_energy_regions_dict({
        "EnergyRegion1": {"start": 700.0, "stop": 710.0, "step": 1.0,
                          "dwell": 2.0, "n_energies": 11}})
    assert ok
    assert not dashboard.scan_def.single_energy
    assert dashboard._energy_mode_btns[1].isChecked()


def test_a_bad_single_dwell_is_put_back(dashboard):
    dashboard._single_dwell_field.setText("2.5")
    dashboard._sync_active_energy_region()
    dashboard._single_dwell_field.setText("-1")
    dashboard._sync_active_energy_region()
    assert dashboard.scan_def.single_dwell == 2.5
    assert dashboard._single_dwell_field.text() == "2.5"
