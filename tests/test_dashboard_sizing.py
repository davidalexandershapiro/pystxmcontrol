"""Window sizing and the small layout helpers behind it.

Opening a file in the Browser used to push the main window wider than the
screen: the viewer header's file-name label asked for its whole text as a
minimum width, and a top-level window grows to fit its content's minimum.
The window's content now sits in a scroll area, and data-dependent labels
elide instead of widening their row.
"""

import pytest

from PySide6.QtCore import Qt

from pystxmcontrol.gui.dashboard.widgets import ElidedLabel


# ── ElidedLabel ─────────────────────────────────────────────────────────────

def test_elided_label_minimum_does_not_follow_text(qapp):
    lbl = ElidedLabel("x", min_chars=0)
    short = lbl.minimumSizeHint().width()
    lbl.setText("TEST_261220004_a_very_long_scan_file_name.stxm")
    assert lbl.minimumSizeHint().width() <= short + lbl.fontMetrics().horizontalAdvance("…")
    assert lbl.sizeHint().width() > 200          # but asks for full width if free


def test_elided_label_keeps_full_text_and_tooltip(qapp):
    name = "TEST_261220004.stxm"
    lbl = ElidedLabel(name, mode=Qt.ElideLeft)
    lbl.resize(40, 20)
    assert lbl.text() == name
    assert lbl.toolTip() == name


def test_elide_left_keeps_the_scan_number(qapp):
    lbl = ElidedLabel("TEST_261220004.stxm", mode=Qt.ElideLeft, min_chars=0)
    lbl.show()                      # resize events reach a widget once shown
    lbl.resize(lbl.fontMetrics().horizontalAdvance("…0004.stxm") + 4, 20)
    qapp.processEvents()
    shown = super(ElidedLabel, lbl).text()
    assert shown.startswith("…") and shown.endswith("0004.stxm")


def test_elided_label_shows_everything_with_room(qapp):
    lbl = ElidedLabel("TEST_261220004.stxm")
    lbl.resize(lbl.sizeHint().width() + 20, 20)
    assert super(ElidedLabel, lbl).text() == "TEST_261220004.stxm"


# ── the main window ─────────────────────────────────────────────────────────

def test_window_content_scrolls_instead_of_forcing_size(dashboard):
    """The window's own minimum is tiny: content wider or taller than the
    screen scrolls rather than growing the window past it."""
    ms = dashboard.minimumSizeHint()
    assert ms.width() < 400 and ms.height() < 400
    assert dashboard.centralWidget() is dashboard._root_scroll


def test_opening_a_file_does_not_grow_the_window(dashboard, qapp):
    dashboard.resize(1400, 900)
    dashboard.show()
    qapp.processEvents()
    browser = dashboard.browser_app
    root = dashboard._root_scroll.widget()
    before = root.minimumSizeHint().width()
    browser._fn_lbl.setText("TEST_261220004_with_a_long_descriptive_name.stxm")
    browser._sub_lbl.setText("Image Stack (XANES) · 2026-12-20T19:21:39")
    qapp.processEvents()
    assert dashboard.size().width() == 1400
    assert root.minimumSizeHint().width() <= before + 30


def test_initial_size_fits_the_screen(dashboard, qapp):
    avail = (dashboard.screen() or qapp.primaryScreen()).availableGeometry()
    w, h = dashboard._fit_to_screen(5000, 5000)
    assert (w, h) == (avail.width(), avail.height())
    assert dashboard._fit_to_screen(100, 80) == (100, 80)


# ── agent chat bubbles ──────────────────────────────────────────────────────

def _bubble_row(agent, speaker, text):
    from pystxmcontrol.gui.dashboard.agent_app import _esc
    return agent._bubble(speaker, _esc(text), "12:00:00")


def _row_order(row):
    """Kinds of the bubble row's items, left to right: 'avatar' or 'column'."""
    lay = row.layout()
    kinds = []
    for i in range(lay.count()):
        w = lay.itemAt(i).widget()
        kinds.append("avatar" if w.width() == 26 or w.minimumWidth() == 26 else "column")
    return kinds


def _bubble_side(row):
    """'right' if the bubble is pushed right by a leading stretch, else 'left'."""
    col = next(lay.itemAt(i).widget() for lay in [row.layout()]
               for i in range(lay.count()) if lay.itemAt(i).widget().minimumWidth() != 26)
    brow = col.layout().itemAt(0).layout()
    return "right" if brow.itemAt(0).spacerItem() is not None else "left"


@pytest.fixture
def agent(dashboard):
    from pystxmcontrol.gui.dashboard.agent_app import AgentApp
    return dashboard.findChild(AgentApp)


def test_operator_bubbles_sit_on_the_right(agent):
    row = _bubble_row(agent, "OP", "Take an image at 710 eV.")
    assert _row_order(row) == ["column", "avatar"]
    assert _bubble_side(row) == "right"


@pytest.mark.parametrize("speaker", ["TA", "IA"])
def test_agent_bubbles_sit_on_the_left(agent, speaker):
    row = _bubble_row(agent, speaker, "Started.")
    assert _row_order(row) == ["avatar", "column"]
    assert _bubble_side(row) == "left"


def test_short_operator_bubble_hugs_its_text(agent):
    from pystxmcontrol.gui.dashboard.agent_app import _ideal_text_width, _esc
    assert _ideal_text_width(_esc("Yes."), 700) < 150
    long = "word " * 400
    assert _ideal_text_width(_esc(long), 700) == 700
