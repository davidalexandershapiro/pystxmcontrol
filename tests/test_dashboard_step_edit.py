"""Typing a step size: Points follows Range / Step and Range snaps so the typed
step is exact, in the spatial grid, Focus Z, Line, motor axes and the loop
sequence (whose points sit on both ends of its range)."""


def _type(edit, text):
    """Type into a field as the user would (marks it modified), then leave it."""
    edit.setText(text)
    edit.setModified(True)
    edit.editingFinished.emit()


def test_step_sets_points_and_snaps_range(dashboard):
    f = dashboard._spatial_fields["SampleX"]
    f["center"].setText("5.0")
    f["range"].setText("10.0")
    f["npts"].setText("40")
    dashboard._on_spatial_edit()

    _type(f["step"], "0.3")

    assert f["npts"].text() == "33"          # round(10 / 0.3)
    assert float(f["range"].text()) == 9.9   # 33 × 0.3
    assert float(f["step"].text()) == 0.3
    assert float(f["center"].text()) == 5.0
    reg = dashboard._active_region_dict()
    assert reg["xPoints"] == 33
    assert abs(reg["xRange"] - 9.9) < 1e-9


def test_leaving_step_unedited_changes_nothing(dashboard):
    f = dashboard._spatial_fields["SampleY"]
    f["range"].setText("10.0")
    f["npts"].setText("30")              # step shows the rounded 0.333
    dashboard._on_spatial_edit()
    f["step"].setModified(False)
    f["step"].editingFinished.emit()     # focus passed through, nothing typed
    assert f["range"].text() == "10.0"
    assert f["npts"].text() == "30"


def test_invalid_step_restores_derived_value(dashboard):
    f = dashboard._spatial_fields["SampleX"]
    f["range"].setText("12.0")
    f["npts"].setText("120")
    dashboard._on_spatial_edit()
    _type(f["step"], "0")
    assert f["npts"].text() == "120"
    assert f["step"].text() == "0.100"


def test_focus_z_step(dashboard):
    f = dashboard._focus_fields
    f["center"].setText("10.0")
    f["range"].setText("100.0")
    f["points"].setText("50")
    dashboard._on_focus_edit()
    _type(f["step"], "3")
    assert f["points"].text() == "33"
    assert float(f["range"].text()) == 99.0
    fr = dashboard._ensure_focus_region()
    assert fr["zPoints"] == 33
    assert fr["zRange"] == 99.0
    assert fr["zCenter"] == 10.0


def test_line_step(dashboard):
    f = dashboard._line_fields
    f["length"].setText("10.0")
    f["angle"].setText("30.0")
    f["points"].setText("50")
    dashboard._on_line_edit()
    _type(f["step"], "0.25")
    assert f["points"].text() == "40"
    assert float(f["length"].text()) == 10.0
    fr = dashboard._ensure_focus_region()
    assert fr["points"] == 40
    assert fr["angle"] == 30.0


def test_motor_axis_step(dashboard):
    ax = dashboard._motor_axis_widgets[1]
    ax["range"].setText("10.0")
    ax["npts"].setText("50")
    dashboard._on_motor_edit()
    _type(ax["step"], "0.3")
    assert ax["npts"].text() == "33"
    assert float(ax["range"].text()) == 9.9
    assert float(ax["step"].text()) == 0.3


def test_loop_step_counts_both_ends(dashboard):
    """The loop visits both ends of its range: Step = Range / (Points - 1)."""
    f = dashboard._loop_fields
    f["range"].setText("20.0")
    f["points"].setText("6")
    f["range"].editingFinished.emit()
    assert f["step"].text() == "4.000"      # follows Range/Points edits now
    _type(f["step"], "3")
    assert f["points"].text() == "8"        # round(20 / 3) = 7 gaps, 8 points
    assert float(f["range"].text()) == 21.0
    assert f["step"].text() == "3.000"
