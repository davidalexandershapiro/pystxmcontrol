"""The two snap buttons: "Zoom to ROI" (view → region) above the image and
"ROI to view" (region → view) in the scan definition."""

import pytest


def _set_region(win, xc, yc, xr, yr):
    win._active_region_dict().update(xCenter=xc, yCenter=yc, xRange=xr, yRange=yr)
    win._load_spatial_region(win._active_region)


def _scan_type(win, family):
    """Select the first scan type of a family through the window's predicates."""
    test = {"image": lambda t: t == "Image", "focus": win._scan_is_focus,
            "motor": win._scan_is_motor}[family]
    combo = win.scan_type
    name = next(combo.itemText(i) for i in range(combo.count())
                if test(combo.itemText(i)))
    combo.setCurrentText(name)


def test_zoom_to_roi_finds_a_small_distant_region(dashboard):
    dashboard.image_area.set_view(0, 0, 50, 50)
    _set_region(dashboard, 2000.0, -900.0, 0.5, 0.25)
    dashboard._scan_checks["show ROI"].setChecked(False)

    dashboard._view_to_roi_btn.click()

    xc, yc, w, h = dashboard.image_area.visible_view()
    assert (xc, yc) == pytest.approx((2000.0, -900.0))
    assert w >= 0.5 / 0.8 - 1e-6 and h >= 0.25 / 0.8 - 1e-6
    # Aspect lock widens one axis only; the other is filled to 80%.
    assert w == pytest.approx(0.625) or h == pytest.approx(0.3125)
    assert "0" in dashboard.image_area._roi_items     # box is shown again
    assert dashboard._active_region_dict()["xRange"] == 0.5


def test_roi_to_view_is_a_square_in_a_rectangular_view(dashboard):
    _set_region(dashboard, 2000.0, -900.0, 0.5, 0.25)
    points = dashboard._active_region_dict()["xPoints"]
    dashboard.image_area.resize(900, 400)
    dashboard.image_area.set_view(30.0, 40.0, 100.0, 20.0)
    before = dashboard.image_area.visible_view()
    assert before[2] != pytest.approx(before[3])

    dashboard._roi_to_view_btn.click()

    reg = dashboard._active_region_dict()
    side = 0.8 * min(before[2:])
    assert (reg["xCenter"], reg["yCenter"]) == pytest.approx((30.0, 40.0))
    assert reg["xRange"] == reg["yRange"] == pytest.approx(side)
    assert reg["xPoints"] == points
    assert dashboard.image_area.visible_view() == pytest.approx(before)
    f = dashboard._spatial_fields["SampleX"]
    assert float(f["range"].text()) == pytest.approx(side, abs=1e-3)


def test_roi_to_view_moves_only_the_active_region(dashboard):
    dashboard._add_spatial_region()
    first = dict(dashboard._scan_regions[0])
    dashboard.image_area.set_view(500.0, 500.0, 10.0, 10.0)
    dashboard._roi_to_view_btn.click()
    assert dashboard._scan_regions[0] == first
    assert dashboard._scan_regions[1]["xCenter"] == pytest.approx(500.0)


def test_focus_line_snaps_and_keeps_its_angle(dashboard):
    _scan_type(dashboard, "focus")
    fr = dashboard._ensure_focus_region()
    fr["angle"] = 30.0
    dashboard.image_area.set_view(70.0, 80.0, 20.0, 20.0)
    side = 0.8 * min(dashboard.image_area.visible_view()[2:])

    dashboard._roi_to_view_btn.click()
    assert dashboard._line_center() == pytest.approx((70.0, 80.0))
    assert (fr["length"], fr["angle"]) == pytest.approx((side, 30.0))
    assert dashboard.image_area._line_geom() == pytest.approx(
        (70.0, 80.0, side, 30.0))

    dashboard.image_area.set_view(0.0, 0.0, 5.0, 5.0)
    dashboard._view_to_roi_btn.click()
    assert dashboard.image_area.visible_view()[:2] == pytest.approx((70.0, 80.0))


def test_buttons_are_off_when_the_view_is_not_in_sample_microns(dashboard):
    buttons = (dashboard._view_to_roi_btn, dashboard._roi_to_view_btn)
    assert all(b.isEnabled() for b in buttons)
    _scan_type(dashboard, "motor")
    assert not any(b.isEnabled() for b in buttons)
    _scan_type(dashboard, "focus")
    assert all(b.isEnabled() for b in buttons)
    dashboard.image_area.set_focus_display(True)      # the streak takes over
    assert not any(b.isEnabled() for b in buttons)
    _scan_type(dashboard, "image")
    assert all(b.isEnabled() for b in buttons)
