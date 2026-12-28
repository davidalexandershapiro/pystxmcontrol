"""The dashboard's colour themes (``dashboard/theme.py``).

Widgets read the palette ``C`` while they are built, so a theme is a second
table of the same token names, loaded into ``C`` before the window exists.  These
tests guard the things that would make a theme quietly break: a token missing
from one palette (a KeyError, but only on the code path that reads it), a colour
left hardcoded in the stylesheet (it stays dark in the light theme), unreadable
text, and the saved choice not round-tripping.
"""

import re

import pytest
from PySide6.QtCore import QSettings

from pystxmcontrol.gui.dashboard import theme


@pytest.fixture
def restore_theme():
    before = theme.current_theme()
    yield
    theme.set_theme(before)


@pytest.fixture
def grey_theme(restore_theme):
    theme.set_theme("grey")
    yield


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    path = str(tmp_path / "dashboard.ini")
    monkeypatch.setattr(theme, "_settings",
                        lambda: QSettings(path, QSettings.IniFormat))
    monkeypatch.delenv("PYSTXM_THEME", raising=False)
    return path


def _luminance(hex_color):
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# ── palettes ────────────────────────────────────────────────────────────────

def test_every_theme_defines_the_same_tokens():
    names = {name: set(p) for name, p in theme.PALETTES.items()}
    reference = names[theme.DEFAULT_THEME]
    for name, tokens in names.items():
        assert tokens == reference, (
            f"{name}: missing {sorted(reference - tokens)}, "
            f"extra {sorted(tokens - reference)}")


def test_every_theme_has_a_label():
    assert set(theme.THEME_LABELS) == set(theme.PALETTES)


@pytest.mark.parametrize("name", sorted(theme.PALETTES))
def test_palette_values_are_hex_colours(name):
    for token, value in theme.PALETTES[name].items():
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", value), (token, value)


@pytest.mark.parametrize("name", sorted(theme.PALETTES))
@pytest.mark.parametrize("token", ["text", "text_2", "text_muted", "text_dim",
                                   "accent", "ok", "motion", "alert_text"])
def test_text_is_readable_on_panels(name, token):
    """WCAG AA (4.5:1) for text tokens on the card background.  text_faint is
    held to the same bar in the light theme; the dark theme's predates it."""
    p = theme.PALETTES[name]
    assert _contrast(p[token], p["panel"]) >= 4.5, (name, token)


@pytest.mark.parametrize("name", ["grey", "als"])
def test_light_theme_faint_text_is_readable(name):
    p = theme.PALETTES[name]
    assert _contrast(p["text_faint"], p["panel"]) >= 4.5


@pytest.mark.parametrize("name", sorted(theme.PALETTES))
def test_header_text_is_readable(name):
    """The header has its own fill (navy in the ALS theme), so its text can't be
    checked against the cards."""
    p = theme.PALETTES[name]
    for token in ("header_text", "header_muted", "header_dim", "header_accent",
                  "header_ok"):
        assert _contrast(p[token], p["header"]) >= 4.5, token
    assert _contrast(p["header_text"], p["header_hover"]) >= 4.5
    assert _contrast(p["header_active_text"], p["header_active"]) >= 4.5


@pytest.mark.parametrize("name", sorted(theme.PALETTES))
def test_button_labels_are_readable(name):
    p = theme.PALETTES[name]
    assert _contrast(p["text_2"], p["button"]) >= 4.5
    assert _contrast(p["accent_text"], p["accent_fill"]) >= 4.5


def test_plot_text_is_readable_on_the_plot_ground():
    """Plot areas stay dark in every theme, so their axis text has its own
    token; a theme that reused its light-ground text colour there would draw
    dark labels on a dark plot."""
    for name, p in theme.PALETTES.items():
        assert _contrast(p["plot_text"], p["plot_ground"]) >= 4.0, name
        assert _contrast(p["plot_text"], p["hist_ground"]) >= 4.0, name


# ── switching ───────────────────────────────────────────────────────────────

def test_set_theme_updates_C_in_place(restore_theme):
    """Modules hold a reference to C from ``from theme import C``; replacing the
    dict instead of filling it would leave them on the old palette."""
    ref = theme.C
    theme.set_theme("grey")
    assert theme.C is ref
    assert ref == theme.PALETTES["grey"]
    assert theme.current_theme() == "grey"
    theme.set_theme("dark")
    assert ref == theme.PALETTES["dark"]


def test_unknown_theme_falls_back_to_default(restore_theme):
    assert theme.set_theme("neon") == theme.DEFAULT_THEME
    assert theme.C == theme.PALETTES[theme.DEFAULT_THEME]


@pytest.mark.parametrize("name", ["grey", "als"])
def test_stylesheet_uses_only_the_active_palette(restore_theme, name):
    """Every colour in the generated stylesheet must come from the active
    palette: a literal left in the QSS paints the dark value in a light theme."""
    theme.set_theme(name)
    qss = theme.build_stylesheet()
    allowed = {v.lower() for v in theme.PALETTES[name].values()}
    stray = {c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b", qss)} - allowed
    assert not stray, f"hardcoded colours in the stylesheet: {sorted(stray)}"
    assert theme.PALETTES[name]["canvas"] in qss


# ── the saved choice ────────────────────────────────────────────────────────

def test_saved_theme_defaults_when_nothing_saved(temp_settings):
    assert theme.saved_theme() == theme.DEFAULT_THEME


def test_save_theme_round_trips(temp_settings):
    theme.save_theme("grey")
    assert theme.saved_theme() == "grey"


def test_save_theme_rejects_unknown_names(temp_settings):
    with pytest.raises(ValueError):
        theme.save_theme("neon")


def test_environment_overrides_saved_choice(temp_settings, monkeypatch):
    theme.save_theme("grey")
    monkeypatch.setenv("PYSTXM_THEME", "dark")
    assert theme.saved_theme() == "dark"


def test_bad_saved_value_falls_back(temp_settings):
    QSettings(temp_settings, QSettings.IniFormat).setValue("theme", "neon")
    assert theme.saved_theme() == theme.DEFAULT_THEME


# ── the window ──────────────────────────────────────────────────────────────

def test_window_builds_in_grey(grey_theme, dashboard):
    """The whole window, all tabs included, builds with the grey palette."""
    assert theme.PALETTES["grey"]["canvas"] in dashboard.styleSheet()


def test_als_cards_are_white(restore_theme, qapp):
    """Plain containers inside a card take the card's colour, not the canvas's."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QWidget, QVBoxLayout
    from pystxmcontrol.gui.dashboard import widgets as dw
    theme.set_theme("als")
    p = theme.PALETTES["als"]
    root = QWidget()
    root.setStyleSheet(theme.build_stylesheet())
    lay = QVBoxLayout(root)
    card, cl = dw.card("Test")
    inner = QWidget()
    cl.addWidget(inner)
    lay.addWidget(card)
    root.resize(300, 200)
    img = root.grab().toImage()
    centre = inner.mapTo(root, inner.rect().center())
    assert img.pixelColor(centre) == QColor(p["panel"])
    assert img.pixelColor(2, 2) == QColor(p["canvas"])


def test_theme_menu_saves_choice(dashboard, temp_settings, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information",
                        lambda *a, **k: shown.append(a[2]))
    menu = dashboard.theme_btn.menu()
    labels = [a.text() for a in menu.actions()]
    assert labels == [theme.THEME_LABELS[n] for n in theme.PALETTES]
    grey = next(a for a in menu.actions() if a.data() == "grey")
    grey.trigger()
    assert theme.saved_theme() == "grey"
    assert grey.isChecked()
    assert shown and "next time" in shown[0]


# ── header logo ─────────────────────────────────────────────────────────────

def _opaque_colours(pixmap):
    img = pixmap.toImage()
    return {img.pixelColor(x, y).name()
            for y in range(img.height()) for x in range(img.width())
            if img.pixelColor(x, y).alpha() == 255}


def test_tinted_pixmap_recolours_and_keeps_the_shape(qapp):
    from PySide6.QtGui import QPixmap, QPainter, QColor
    from PySide6.QtCore import Qt
    src = QPixmap(10, 10)
    src.fill(Qt.transparent)
    p = QPainter(src)
    p.fillRect(2, 2, 4, 4, QColor("#ffffff"))
    p.end()
    out = theme.tinted_pixmap(src, "#26303a")
    assert _opaque_colours(out) == {"#26303a"}
    img = out.toImage()
    assert img.pixelColor(0, 0).alpha() == 0          # background stays clear
    assert img.pixelColor(3, 3).alpha() == 255


def test_white_tint_returns_the_original(qapp):
    from PySide6.QtGui import QPixmap
    src = QPixmap(4, 4)
    assert theme.tinted_pixmap(src, "#ffffff") is src


def test_logo_reads_on_each_header():
    for name, p in theme.PALETTES.items():
        assert _contrast(p["logo"], p["header"]) >= 4.5, name
