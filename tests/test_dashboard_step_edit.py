"""Typing a spatial step in the scan definition grid: N pts follows Range / Step,
Range snaps to N pts × Step around the same centre, and the active region gets
the new grid."""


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
