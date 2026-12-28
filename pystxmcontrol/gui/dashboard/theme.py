"""Design tokens, stylesheet, and small custom-painted widgets for the
acquisition dashboard main window (``mainwindow.py``).

The palette and typography here transcribe the design handoff in
``design_handoff_stxm_main_window/README.md`` verbatim.  Numbers are always
rendered in the monospace family — the design forbids the proportional face for
any numeric value.

Fonts: the design specifies IBM Plex Sans / IBM Plex Mono.  Those are not
installed on the target machines, so we fall back to DejaVu Sans / DejaVu Sans
Mono, which are present and metrically reasonable.  If IBM Plex is ever
installed the families below pick it up first.
"""

from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QFont, QPixmap
from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtWidgets import QWidget

import numpy as np


# ── Color tokens (README §"Design tokens") ─────────────────────────────────
# Every theme defines the same token names.  ``C`` is the active theme's table:
# widgets read it while they are built, so the theme is chosen once, before the
# window is created (see ``set_theme`` and ``saved_theme``), and a change takes
# effect at the next start.
#
# The plot_* / hist_ground tokens colour the image and plot areas, which stay
# dark in every theme: colormaps, ROI outlines and data traces read best on a
# dark ground.  doc_ground is the background of text documents and editors
# (script editor, logbook), which follow the theme.
PALETTES = {
    "dark": {
        "canvas":       "#0b0d10",  # window background
        "panel":        "#12161b",  # cards, header
        "panel_footer": "#0f1317",  # card footers, right rail
        "well":         "#0d1116",  # inputs, segmented-control wells
        "plot_ground":  "#07090b",  # image area, plot backgrounds
        "doc_ground":   "#07090b",  # script editor, logbook, document views
        "border":       "#22282f",  # card + panel borders
        "border_strong":"#2c3a48",  # interactive control borders
        "border_hover": "#40566b",  # hovered header toggle
        "separator":    "#191e24",  # list rows
        "button":       "#161b21",  # push-button fill, hovered nav tab
        "text":         "#e6ebef",  # values, headings
        "text_2":       "#cbd5dd",  # button labels
        "text_muted":   "#a8b3bd",  # panel headings, inactive tabs
        "text_dim":     "#9aa6b1",  # field labels
        "text_faint":   "#76828e",  # metadata, log
        "text_hi":      "#ffffff",  # hovered / checked control labels
        "accent":       "#5fd4d6",  # active state, ROI, progress, spectrum
        "accent_text":  "#d6fbfc",  # label on the accent fill
        "accent_fill":  "#144e50",  # begin-scan fill
        "accent_brdr":  "#2b7b7d",  # begin-scan border
        "accent_dim":   "#3c7a7c",  # inactive energy-region ticks
        "ok":           "#8ee06a",  # shutter open, counter trace, healthy
        "motion":       "#ffc45e",  # motors in motion
        "warn":         "#ffc45e",
        "alert":        "#ff6b5e",  # live dot
        "alert_text":   "#ff9a90",  # destructive text
        "alert_text_hi":"#ffb8b0",  # hovered destructive text
        "alert_fill":   "#2a1618",  # destructive fill
        "alert_fill_hi":"#3a1c1f",  # hovered destructive fill
        "alert_brdr":   "#5c2a2c",  # destructive border
        "reject_brdr":  "#3a2830",  # proposal-card reject outline
        "reject_brdr_hi":"#7d3b3b",
        "reject_text":  "#e08b8b",
        "reject_text_hi":"#ffb4b4",
        "inactive_bar": "#3c4a58",  # settled motor travel bars
        "active_hi":    "#1d2833",  # active pill / tab bg
        "scroll_hover": "#3a4b5c",  # hovered scrollbar handle
        "card_ground":  "#0b1116",  # agent confirm / proposal cards
        "tile_selected":"#131a20",  # selected Browser thumbnail
        "on_bright":    "#0b0d10",  # text on a bright ROI-colour fill
        "logo":         "#ffffff",  # header logo (the file is white on clear)
        "card_body":          "#0b0d10",  # plain containers inside cards
        "track":              "#0d1116",  # unfilled part of travel and progress bars
        # header bar (app navigation and instrument readouts)
        "header":             "#12161b",  # header fill
        "header_border":      "#22282f",  # header bottom edge and dividers
        "header_text":        "#e6ebef",  # title, readouts, hovered nav tab
        "header_muted":       "#a8b3bd",  # inactive nav tabs
        "header_dim":         "#9aa6b1",  # readout labels
        "header_faint":       "#76828e",  # beamline, endpoint, unknown LED
        "header_accent":      "#5fd4d6",  # photon energy
        "header_ok":          "#8ee06a",  # server / shutter LEDs
        "header_alert":       "#ff6b5e",
        "header_hover":       "#161b21",  # hovered nav tab fill
        "header_active":      "#1d2833",  # selected nav tab
        "header_active_brdr": "#2c3a48",
        "header_active_text": "#e6ebef",
        # agent conversation: author colours, bubbles and avatars
        "author_human": "#7aa2d6",
        "author_script":"#b48ee0",
        "bubble_op":    "#161b21", "bubble_op_brdr": "#2c3a48",
        "bubble_ta":    "#101820", "bubble_ta_brdr": "#22303c",
        "bubble_ia":    "#171410", "bubble_ia_brdr": "#3a2f1a",
        "bubble_ia_text":"#d8cbb3",
        "avatar_op":    "#1d2833", "avatar_ta": "#0f2a2b", "avatar_ia": "#2a2113",
        # script-editor syntax colours not taken from the tokens above
        "syn_builtin":  "#b9a3ff",
        "syn_string":   "#e2c08d",
        # image and plot areas (dark in every theme)
        "hist_ground":  "#0f1317",  # histogram / LUT rails beside images
        "plot_axis":    "#22282f",
        "plot_text":    "#76828e",
        "plot_accent":  "#5fd4d6",
        "plot_ok":      "#8ee06a",
        "plot_motion":  "#ffc45e",
        "plot_curve":   "#cbd5dd",
    },
    # Soft grey: a light theme without bright white.  Text tokens are chosen to
    # pass WCAG 4.5:1 against "panel"; accents are darker versions of the dark
    # theme's so they read on grey.
    "grey": {
        "canvas":       "#cdd2d7",
        "panel":        "#dce0e4",
        "panel_footer": "#d3d8dd",
        "well":         "#eaedf0",
        "plot_ground":  "#151a20",
        "doc_ground":   "#eef0f2",
        "border":       "#b4bcc4",
        "border_strong":"#8e99a4",
        "border_hover": "#6f7c89",
        "separator":    "#c7cdd3",
        "button":       "#e5e8eb",
        "text":         "#151b21",
        "text_2":       "#26303a",
        "text_muted":   "#3f4a55",
        "text_dim":     "#47525d",
        "text_faint":   "#525d68",
        "text_hi":      "#0b1015",
        "accent":       "#0a6668",
        "accent_text":  "#064e50",
        "accent_fill":  "#bfe0e1",
        "accent_brdr":  "#3d9597",
        "accent_dim":   "#6aa9ab",
        "ok":           "#2c6e17",
        "motion":       "#7d5200",
        "warn":         "#7d5200",
        "alert":        "#c2382b",
        "alert_text":   "#9c2418",
        "alert_text_hi":"#7a1910",
        "alert_fill":   "#f1d7d4",
        "alert_fill_hi":"#e8c4c0",
        "alert_brdr":   "#d49a93",
        "reject_brdr":  "#d4a5a5",
        "reject_brdr_hi":"#b3605a",
        "reject_text":  "#9c2418",
        "reject_text_hi":"#7a1910",
        "inactive_bar": "#99a4af",
        "active_hi":    "#c3cbd3",
        "scroll_hover": "#76828e",
        "card_ground":  "#e4e7ea",
        "tile_selected":"#e8ebee",
        "on_bright":    "#0b0d10",
        "logo":         "#26303a",
        "card_body":          "#cdd2d7",
        "track":              "#eaedf0",
        "header":             "#dce0e4",
        "header_border":      "#b4bcc4",
        "header_text":        "#151b21",
        "header_muted":       "#3f4a55",
        "header_dim":         "#47525d",
        "header_faint":       "#525d68",
        "header_accent":      "#0a6668",
        "header_ok":          "#2c6e17",
        "header_alert":       "#c2382b",
        "header_hover":       "#e5e8eb",
        "header_active":      "#c3cbd3",
        "header_active_brdr": "#8e99a4",
        "header_active_text": "#151b21",
        "author_human": "#2f5f9e",
        "author_script":"#6b44a8",
        "bubble_op":    "#e5e8eb", "bubble_op_brdr": "#8e99a4",
        "bubble_ta":    "#d9e6e7", "bubble_ta_brdr": "#9fbfc1",
        "bubble_ia":    "#ece4d4", "bubble_ia_brdr": "#c9b48a",
        "bubble_ia_text":"#3b2f17",
        "avatar_op":    "#c3cbd3", "avatar_ta": "#bfe0e1", "avatar_ia": "#ecdcb8",
        "syn_builtin":  "#5b3fa8",
        "syn_string":   "#7a5513",
        "hist_ground":  "#151a20",
        "plot_axis":    "#3a434d",
        "plot_text":    "#8a96a2",
        "plot_accent":  "#5fd4d6",
        "plot_ok":      "#8ee06a",
        "plot_motion":  "#ffc45e",
        "plot_curve":   "#cbd5dd",
    },
    # ALS: matches the ALS STXM data viewer (stxmkit) web app: white cards on a
    # light blue-grey ground, sky-blue buttons, and a navy navigation bar.  The
    # viewer's navigation is a sidebar; here it is the header.  Values are the
    # Tailwind slate and sky scales the viewer uses.
    "als": {
        "canvas":       "#f1f5f9",
        "panel":        "#ffffff",
        "panel_footer": "#f8fafc",
        "well":         "#ffffff",
        "plot_ground":  "#0d141c",
        "doc_ground":   "#ffffff",
        "border":       "#e2e8f0",
        "border_strong":"#cbd5e1",
        "border_hover": "#0369a1",
        "separator":    "#e2e8f0",
        "button":       "#f0f9ff",
        "text":         "#0f172a",
        "text_2":       "#075985",
        "text_muted":   "#0c4a6e",
        "text_dim":     "#475569",
        "text_faint":   "#64748b",
        "text_hi":      "#082f49",
        "accent":       "#0369a1",
        "accent_text":  "#082f49",
        "accent_fill":  "#7dd3fc",
        "accent_brdr":  "#0369a1",
        "accent_dim":   "#7dd3fc",
        "ok":           "#15803d",
        "motion":       "#b45309",
        "warn":         "#b45309",
        "alert":        "#dc2626",
        "alert_text":   "#b91c1c",
        "alert_text_hi":"#991b1b",
        "alert_fill":   "#fef2f2",
        "alert_fill_hi":"#fee2e2",
        "alert_brdr":   "#fca5a5",
        "reject_brdr":  "#fca5a5",
        "reject_brdr_hi":"#dc2626",
        "reject_text":  "#b91c1c",
        "reject_text_hi":"#991b1b",
        "inactive_bar": "#94a3b8",
        "active_hi":    "#e0f2fe",
        "scroll_hover": "#64748b",
        "card_ground":  "#f8fafc",
        "tile_selected":"#e0f2fe",
        "on_bright":    "#0b0d10",
        "logo":         "#ffffff",
        "card_body":          "#ffffff",
        "track":              "#e2e8f0",
        "header":             "#082f49",
        "header_border":      "#0c4a6e",
        "header_text":        "#ffffff",
        "header_muted":       "#cbd5e1",
        "header_dim":         "#cbd5e1",
        "header_faint":       "#94a3b8",
        "header_accent":      "#7dd3fc",
        "header_ok":          "#4ade80",
        "header_alert":       "#f87171",
        "header_hover":       "#0c4a6e",
        "header_active":      "#7dd3fc",
        "header_active_brdr": "#7dd3fc",
        "header_active_text": "#082f49",
        "author_human": "#1d4ed8",
        "author_script":"#7c3aed",
        "bubble_op":    "#f1f5f9", "bubble_op_brdr": "#cbd5e1",
        "bubble_ta":    "#f0f9ff", "bubble_ta_brdr": "#7dd3fc",
        "bubble_ia":    "#fffbeb", "bubble_ia_brdr": "#fcd34d",
        "bubble_ia_text":"#451a03",
        "avatar_op":    "#e2e8f0", "avatar_ta": "#e0f2fe", "avatar_ia": "#fef3c7",
        "syn_builtin":  "#6d28d9",
        "syn_string":   "#92400e",
        "hist_ground":  "#0d141c",
        "plot_axis":    "#334155",
        "plot_text":    "#94a3b8",
        "plot_accent":  "#7dd3fc",
        "plot_ok":      "#8ee06a",
        "plot_motion":  "#ffc45e",
        "plot_curve":   "#cbd5e1",
    },
}

THEME_LABELS = {"dark": "Dark", "grey": "Soft grey", "als": "ALS"}
DEFAULT_THEME = "dark"

# QSettings location of the saved choice (per OS user, outside the repo configs).
_SETTINGS_ORG = "pystxmcontrol"
_SETTINGS_APP = "dashboard"
_SETTINGS_KEY = "theme"

C = dict(PALETTES[DEFAULT_THEME])
_current = DEFAULT_THEME


def current_theme():
    """Name of the theme ``C`` currently holds."""
    return _current


def set_theme(name):
    """Load theme ``name`` into ``C`` in place, so every module that imported
    ``C`` sees it.  Call before the window (and modules that read ``C`` at import
    time, such as ``mainwindow``) are built: existing widgets keep their colours.
    Unknown names fall back to the default.  Returns the theme applied."""
    global _current
    if name not in PALETTES:
        name = DEFAULT_THEME
    C.clear()
    C.update(PALETTES[name])
    _current = name
    return name


def _settings():
    from PySide6.QtCore import QSettings
    return QSettings(_SETTINGS_ORG, _SETTINGS_APP)


def saved_theme():
    """The theme to start with: $PYSTXM_THEME if set, else the saved choice,
    else the default."""
    import os
    name = os.environ.get("PYSTXM_THEME")
    if not name:
        try:
            name = _settings().value(_SETTINGS_KEY, DEFAULT_THEME)
        except Exception:
            name = DEFAULT_THEME
    return name if name in PALETTES else DEFAULT_THEME


def save_theme(name):
    """Remember ``name`` for the next start (does not change ``C``)."""
    if name not in PALETTES:
        raise ValueError(f"unknown theme {name!r}")
    s = _settings()
    s.setValue(_SETTINGS_KEY, name)
    s.sync()


# Apply the saved theme on import, before any dashboard module reads C.
set_theme(saved_theme())

# Font families, most-preferred first.
SANS = "'IBM Plex Sans', 'DejaVu Sans', 'Noto Sans', 'Liberation Sans', sans-serif"
MONO = "'IBM Plex Mono', 'DejaVu Sans Mono', 'Liberation Mono', monospace"

# Concrete family names for QFont (stylesheet families don't reach QPainter).
SANS_FAMILY = "DejaVu Sans"
MONO_FAMILY = "DejaVu Sans Mono"


def tinted_pixmap(pixmap, color):
    """``pixmap`` with every visible pixel painted ``color``, keeping its alpha.
    For one-colour artwork such as the white-on-transparent facility logo, which
    disappears on the light theme's header."""
    if pixmap.isNull() or QColor(color) == QColor("#ffffff"):
        return pixmap
    out = QPixmap(pixmap.size())
    out.setDevicePixelRatio(pixmap.devicePixelRatio())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawPixmap(0, 0, pixmap)
    p.setCompositionMode(QPainter.CompositionMode_SourceIn)
    p.fillRect(out.rect(), QColor(color))
    p.end()
    return out


def mono_font(size_pt=10, weight=QFont.Normal):
    f = QFont(MONO_FAMILY)
    # Where DejaVu Sans Mono isn't installed (macOS), fall back to the system's
    # monospace face rather than a proportional one.
    f.setStyleHint(QFont.Monospace)
    f.setFixedPitch(True)
    f.setPointSizeF(size_pt)
    f.setWeight(weight)
    return f


def sans_font(size_pt=10, weight=QFont.Normal):
    f = QFont(SANS_FAMILY)
    f.setPointSizeF(size_pt)
    f.setWeight(weight)
    return f


def build_stylesheet():
    """Return the application-wide QSS for the dashboard window.

    Widget roles are targeted by ``objectName`` (``#name``) and by dynamic
    ``property`` selectors (``[role="..."]``).  Keeping this in one place mirrors
    the single design-token table in the handoff.
    """
    return f"""
    /* ── base ─────────────────────────────────────────────── */
    QWidget {{
        background: {C['canvas']};
        color: {C['text']};
        font-family: {SANS};
        font-size: 13px;
    }}
    /* Labels and checkboxes sit on whatever card they are in; without this
       they paint the canvas colour behind their text (a visible box on cards,
       above all in the light theme).  A widget's own stylesheet still wins. */
    QLabel, QCheckBox {{ background: transparent; }}
    /* The header's sections are plain QWidgets: let the header fill show. */
    QFrame#header > QWidget {{ background: transparent; }}
    QToolTip {{
        background: {C['panel']}; color: {C['text']};
        border: 1px solid {C['border_strong']};
    }}

    /* ── cards & panels ───────────────────────────────────── */
    QFrame#card {{
        background: {C['panel']};
        border: 1px solid {C['border']};
        border-radius: 8px;
    }}
    /* Plain containers in a card (the leading dot matches that exact class only,
       so inputs and buttons keep their own fills). */
    QFrame#card .QWidget, QFrame#favoritesBar,
    QFrame#cardGroup {{ background: {C['card_body']}; }}
    QFrame#cardHeader {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {C['border']};
    }}
    QFrame#cardFooter {{
        background: {C['panel_footer']};
        border: none;
        border-top: 1px solid {C['border']};
    }}
    QLabel#panelHeading {{
        color: {C['text_muted']};
        font-size: 11px; font-weight: 600;
        letter-spacing: 2px;
    }}
    QLabel#panelNote {{
        color: {C['text_faint']};
        font-family: {MONO};
        font-size: 10px;
    }}
    QFrame#header {{
        background: {C['header']};
        border: none;
        border-bottom: 1px solid {C['header_border']};
    }}
    QFrame#rowSep {{ background: transparent; border: none;
                     border-bottom: 1px solid {C['separator']}; }}
    /* A group in a scrolling controls panel.  The transparent 1px/3px borders
       are placeholders for the scan-type highlight below: carrying them in the
       base rule means turning the highlight on recolours the box instead of
       growing one, so the group's contents never shift. */
    QFrame#groupSep {{ background: transparent;
                       border: 1px solid transparent;
                       border-left: 3px solid transparent;
                       border-bottom: 1px solid {C['separator']}; }}

    /* ── scan-type highlight ──────────────────────────────────
       Acquisition-control groups the selected scan type drives (Focus Z, Line,
       Motor scan) wear a steady accent box; a group the latest scan-type change
       just turned on flashes brighter for a moment first.  Border-only: every
       child widget paints the base QWidget background, so a fill on the group
       frame would show through in patches. */
    QFrame#groupSep[highlight="on"] {{
        border: 1px solid {C['accent_brdr']};
        border-left: 3px solid {C['accent_brdr']};
        border-radius: 6px;
    }}
    QFrame#groupSep[highlight="flash"] {{
        border: 1px solid {C['accent']};
        border-left: 3px solid {C['accent']};
        border-radius: 6px;
    }}
    QFrame#groupSep[highlight="on"] QLabel[role="fieldLabel"],
    QFrame#groupSep[highlight="on"] QLabel[role="axisLabel"] {{
        color: {C['accent']};
    }}
    QFrame#groupSep[highlight="flash"] QLabel[role="fieldLabel"],
    QFrame#groupSep[highlight="flash"] QLabel[role="axisLabel"] {{
        color: {C['accent_text']}; font-weight: 600;
    }}

    /* ── labels ───────────────────────────────────────────── */
    QLabel[role="fieldLabel"] {{
        color: {C['text_dim']}; font-size: 10px; letter-spacing: 1px;
    }}
    QLabel[role="microLabel"] {{
        color: {C['text_dim']}; font-size: 9px; letter-spacing: 1px;
    }}
    /* Like microLabel, but names a control the scan type selects (the motor
       scan's X/Y axes) — these take the accent when their group is highlighted. */
    QLabel[role="axisLabel"] {{
        color: {C['text_dim']}; font-size: 9px; letter-spacing: 1px;
    }}
    QLabel[role="value"]      {{ font-family: {MONO}; color: {C['text']}; }}
    QLabel[role="valueBig"]   {{ font-family: {MONO}; color: {C['text']};
                                 font-size: 16px; font-weight: 500; }}
    QLabel[role="mono"]       {{ font-family: {MONO}; color: {C['text_2']}; }}
    QLabel[role="monoFaint"]  {{ font-family: {MONO}; color: {C['text_faint']};
                                 font-size: 10px; }}
    QLabel[role="accent"]     {{ font-family: {MONO}; color: {C['accent']}; }}
    QLabel[role="ok"]         {{ font-family: {MONO}; color: {C['ok']}; }}
    /* The live-detector current-value readout — the number the operator reads
       from across the room.  Sized here rather than with setFont: a stylesheet
       font-size overrides a widget's own QFont, so the base QWidget rule above
       silently wins over any setFont call on a styled label. */
    QLabel[role="detectorValue"] {{
        font-family: {MONO}; color: {C['ok']};
        font-size: 22px; font-weight: 500;
    }}
    QLabel[role="motion"]     {{ font-family: {MONO}; color: {C['motion']}; }}

    /* Labels in the header, whose fill may differ from the cards'. */
    QFrame#header QLabel {{ color: {C['header_text']}; }}
    QFrame#header QLabel[role="fieldLabel"] {{ color: {C['header_dim']}; }}
    QFrame#header QLabel[role="monoFaint"]  {{ color: {C['header_faint']}; }}
    QFrame#header QLabel[role="accent"]     {{ color: {C['header_accent']}; }}

    /* ── inputs ───────────────────────────────────────────── */
    QLineEdit {{
        background: {C['well']};
        border: 1px solid {C['border_strong']};
        border-radius: 4px;
        padding: 6px 8px;
        font-family: {MONO}; font-size: 12px;
        color: {C['text']};
        selection-background-color: {C['accent']};
    }}
    QLineEdit:focus {{ border: 1px solid {C['accent']}; }}
    QLineEdit[derived="true"] {{
        border: 1px solid {C['border']};
        color: {C['text_muted']};
    }}
    QLineEdit[derived="true"]:focus {{ border: 1px solid {C['border']}; }}
    /* A control the scan type has taken out of play — a motor pinned by the
       scan config, an axis the driver parks.  Without this it paints exactly
       like an editable field, since the rules above set colour unconditionally
       and the disabled palette never gets a say. */
    QLineEdit:disabled {{
        background: {C['panel_footer']};
        border: 1px solid {C['border']};
        color: {C['text_faint']};
    }}

    QComboBox {{
        background: {C['well']};
        border: 1px solid {C['border_strong']};
        border-radius: 5px;
        padding: 6px 9px;
        color: {C['text']};
        font-weight: 500;
    }}
    QComboBox:focus {{ border: 1px solid {C['accent']}; }}
    QComboBox:disabled {{
        background: {C['panel_footer']};
        border: 1px solid {C['border']};
        color: {C['text_muted']};
    }}
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox QAbstractItemView {{
        background: {C['well']};
        border: 1px solid {C['border_strong']};
        selection-background-color: {C['active_hi']};
        color: {C['text']};
    }}

    /* ── buttons ──────────────────────────────────────────── */
    QPushButton {{
        background: {C['button']};
        border: 1px solid {C['border_strong']};
        border-radius: 5px;
        padding: 6px 11px;
        color: {C['text_2']};
        font-weight: 500; font-size: 12px;
    }}
    QPushButton:hover {{ border: 1px solid {C['accent']}; color: {C['text_hi']}; }}
    QPushButton:pressed {{ background: {C['active_hi']}; }}
    QPushButton:disabled {{
        background: {C['panel_footer']};
        border: 1px solid {C['border']};
        color: {C['text_faint']};
    }}

    QPushButton#beginScan {{
        background: {C['accent_fill']};
        border: 1px solid {C['accent_brdr']};
        color: {C['accent_text']};
        border-radius: 6px; padding: 11px; font-size: 13px; font-weight: 600;
    }}
    QPushButton#beginScan:hover {{ border: 1px solid {C['accent']}; color: {C['text_hi']}; }}
    QPushButton#cancelScan {{
        background: {C['alert_fill']};
        border: 1px solid {C['alert_brdr']};
        color: {C['alert_text']};
        border-radius: 6px; padding: 11px; font-size: 13px; font-weight: 600;
    }}
    QPushButton#cancelScan:hover {{ background: {C['alert_fill_hi']}; color: {C['alert_text_hi']}; }}
    /* The id rules above outrank QPushButton:disabled, so restate it for them. */
    QPushButton#beginScan:disabled, QPushButton#cancelScan:disabled,
    QPushButton#stopAll:disabled {{
        background: {C['panel_footer']};
        border: 1px solid {C['border']};
        color: {C['text_faint']};
    }}
    QPushButton#stopAll {{
        background: {C['alert_fill']};
        border: 1px solid {C['alert_brdr']};
        color: {C['alert_text']};
        font-weight: 600;
    }}
    QPushButton#stopAll:hover {{ background: {C['alert_fill_hi']}; color: {C['alert_text_hi']};
                                 border: 1px solid {C['alert_brdr']}; }}
    QPushButton[role="jog"] {{
        font-family: {MONO}; padding: 5px 0; font-size: 13px;
    }}

    /* proposal-card reject (destructive, outline) */
    QPushButton#rejectBtn {{
        background: transparent; border: 1px solid {C['reject_brdr']};
        color: {C['reject_text']};
        border-radius: 6px; padding: 8px 16px; font-weight: 500;
    }}
    QPushButton#rejectBtn:hover {{ border: 1px solid {C['reject_brdr_hi']}; color: {C['reject_text_hi']}; }}

    /* segmented-control pill buttons (checkable) */
    QPushButton[role="pill"] {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 5px;
        padding: 5px 10px;
        color: {C['text_muted']};
        font-family: {MONO}; font-size: 11px; font-weight: 500;
    }}
    QPushButton[role="pill"]:hover {{ color: {C['text']}; border: 1px solid transparent; }}
    QPushButton[role="pill"]:checked {{
        background: {C['active_hi']};
        border: 1px solid {C['border_strong']};
        color: {C['text_hi']};
    }}

    /* app-nav tab buttons in header */
    QPushButton[role="navtab"] {{
        background: transparent; border: 1px solid transparent;
        border-radius: 5px; padding: 7px 16px;
        color: {C['header_muted']}; font-size: 13px; font-weight: 500;
    }}
    QPushButton[role="navtab"]:hover {{ background: {C['header_hover']}; color: {C['header_text']}; }}
    QPushButton[role="navtab"]:checked {{
        background: {C['header_active']}; border: 1px solid {C['header_active_brdr']};
        color: {C['header_active_text']};
    }}

    /* config sub-tabs (Spatial/Energy/Detector): underline style */
    QPushButton[role="subtab"] {{
        background: transparent; border: none;
        border-bottom: 2px solid transparent;
        border-radius: 0px; padding: 8px 14px;
        color: {C['text_muted']}; font-size: 12px; font-weight: 500;
    }}
    QPushButton[role="subtab"]:hover {{ color: {C['text']}; }}
    QPushButton[role="subtab"]:checked {{
        background: {C['active_hi']};
        border-bottom: 2px solid {C['accent']};
        color: {C['text_hi']};
    }}

    QPushButton[role="preset"] {{ padding: 6px 10px; font-size: 11px; }}
    QPushButton[role="small"]  {{ padding: 6px 11px; font-size: 11px; }}

    /* mode toggle in header */
    QPushButton#modeToggle {{
        background: {C['active_hi']}; border: 1px solid {C['border_strong']};
        color: {C['text_2']}; border-radius: 5px; padding: 6px 13px; font-size: 12px;
    }}
    QPushButton#modeToggle:hover {{ border: 1px solid {C['border_hover']}; color: {C['text']}; }}

    /* ── checkboxes ───────────────────────────────────────── */
    QCheckBox {{ color: {C['text_2']}; font-size: 12px; spacing: 6px; }}
    QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 3px;
        border: 1px solid {C['border_strong']}; background: {C['well']}; }}
    QCheckBox::indicator:checked {{ background: {C['accent']};
        border: 1px solid {C['accent']}; }}
    QCheckBox:disabled {{ color: {C['text_faint']}; }}
    QCheckBox::indicator:disabled {{ border: 1px solid {C['border']};
        background: {C['panel_footer']}; }}
    QCheckBox::indicator:checked:disabled {{ background: {C['inactive_bar']};
        border: 1px solid {C['inactive_bar']}; }}

    /* ── scrollbars ───────────────────────────────────────── */
    QScrollArea {{ border: none; background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {C['border_strong']};
        border-radius: 5px; min-height: 24px; }}
    QScrollBar::handle:vertical:hover {{ background: {C['scroll_hover']}; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
    QScrollBar::handle:horizontal {{ background: {C['border_strong']};
        border-radius: 5px; min-width: 24px; }}
    QScrollBar::handle:horizontal:hover {{ background: {C['scroll_hover']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    /* ── segmented well container ─────────────────────────── */
    QFrame[role="pillWell"] {{
        background: {C['well']};
        border: 1px solid {C['border']};
        border-radius: 5px;
    }}
    """


# ── colormaps (control points transcribed from the mock) ───────────────────
_CMAP_STOPS = {
    "gray":    [(0, 0, 0), (255, 255, 255)],
    "viridis": [(68, 1, 84), (59, 82, 139), (33, 145, 140), (94, 201, 98), (253, 231, 37)],
    "inferno": [(0, 0, 4), (87, 16, 110), (188, 55, 84), (249, 142, 9), (252, 255, 164)],
}


def make_lut(name, n=256):
    """Return an (n, 3) uint8 LUT interpolated from the mock's colour stops."""
    stops = np.array(_CMAP_STOPS[name], dtype=float)
    xs = np.linspace(0, 1, len(stops))
    grid = np.linspace(0, 1, n)
    lut = np.stack([np.interp(grid, xs, stops[:, c]) for c in range(3)], axis=1)
    return lut.astype(np.uint8)


# ROI outline colours are picked to stand OUT from the image colormap (a hue the
# LUT itself never contains), so boxes stay legible on any background.  Returns
# (region_color, spectrum_color).
_ROI_COLORS = {
    "gray":    ("#ff3b30", "#37d7ff"),   # red + cyan on grayscale (red = default)
    "viridis": ("#ff5db1", "#ff6b3f"),   # magenta + red-orange (viridis has none)
    "inferno": ("#37d7ff", "#4dff9e"),   # cyan + spring-green (inferno has none)
}


def roi_colors(cmap):
    """(region_color, spectrum_color) that contrast the given colormap."""
    return _ROI_COLORS.get(cmap, _ROI_COLORS["gray"])


# ── small custom-painted widgets ───────────────────────────────────────────
class TravelBar(QWidget):
    """3px travel-range bar under a motor value.  ``frac`` in [0,1];
    amber when moving, else the settled inactive colour."""

    def __init__(self, frac=0.5, moving=False, parent=None):
        super().__init__(parent)
        self._frac = frac
        self._moving = moving
        self.setFixedHeight(3)

    def set_state(self, frac, moving):
        self._frac = max(0.0, min(1.0, frac))
        self._moving = moving
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C["track"]))
        fill = QColor(C["motion"] if self._moving else C["inactive_bar"])
        w = int(self.width() * self._frac)
        p.fillRect(0, 0, w, self.height(), fill)
        p.end()


class ProgressBar(QWidget):
    """8px progress bar: well track, accent fill, 1px border, radius 4."""

    def __init__(self, frac=0.0, parent=None):
        super().__init__(parent)
        self._frac = frac
        self.setFixedHeight(8)

    def set_frac(self, frac):
        self._frac = max(0.0, min(1.0, frac))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(QColor(C["border"]), 1))
        p.setBrush(QBrush(QColor(C["track"])))
        p.drawRoundedRect(r, 4, 4)
        if self._frac > 0:
            fr = QRectF(1, 1, (self.width() - 2) * self._frac, self.height() - 2)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor(C["accent"])))
            p.drawRoundedRect(fr, 3, 3)
        p.end()


class EnergyRegionStrip(QWidget):
    """Energy-region strip: each region a translucent cyan band with a tick per
    energy point.  ``regions`` is a list of dicts: {start, stop, n, active}.

    Clicking a band emits ``region_clicked`` with the region's list index."""

    region_clicked = Signal(int)

    def __init__(self, regions=None, parent=None):
        super().__init__(parent)
        self._regions = regions or []
        self.setMinimumHeight(56)
        self.setCursor(Qt.PointingHandCursor)

    def set_regions(self, regions):
        self._regions = regions
        self.update()

    def _bounds(self):
        lo = min(r["start"] for r in self._regions)
        hi = max(r["stop"] for r in self._regions)
        return lo, hi, max(1e-9, hi - lo)

    def mousePressEvent(self, ev):
        if not self._regions:
            return
        lo, hi, span = self._bounds()
        w = self.width()
        e = lo + (ev.position().x() - 1) / max(1, w - 2) * span
        # nearest region whose [start, stop] contains e, else nearest by centre
        for i, r in enumerate(self._regions):
            if min(r["start"], r["stop"]) <= e <= max(r["start"], r["stop"]):
                self.region_clicked.emit(i)
                return
        i = min(range(len(self._regions)),
                key=lambda j: abs((self._regions[j]["start"]
                                   + self._regions[j]["stop"]) / 2 - e))
        self.region_clicked.emit(i)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(C["well"]))
        if not self._regions:
            p.end()
            return
        lo, hi, span = self._bounds()
        w, h = self.width(), self.height()

        def x_of(e):
            return (e - lo) / span * (w - 2) + 1

        for r in self._regions:
            x0, x1 = x_of(r["start"]), x_of(r["stop"])
            band = QColor(C["accent"])
            band.setAlphaF(0.14 if r.get("active") else 0.06)
            p.fillRect(QRectF(x0, 2, x1 - x0, h - 4), band)
            tick = QColor(C["accent"] if r.get("active") else C["accent_dim"])
            p.setPen(QPen(tick, 2))
            n = max(1, r["n"])
            for i in range(n):
                ex = r["start"] + (r["stop"] - r["start"]) * (i / max(1, n - 1))
                x = x_of(ex)
                p.drawLine(int(x), 4, int(x), h - 4)
        p.end()


class HistColorBar(QWidget):
    """Image right-rail: a right-to-left histogram beside a vertical colorbar
    rendered from the active LUT.  Static placeholder content for the skeleton."""

    def __init__(self, lut_name="gray", parent=None):
        super().__init__(parent)
        self._lut_name = lut_name
        rng = np.random.default_rng(3)
        h = np.exp(-((np.linspace(0, 1, 64) - 0.35) ** 2) / 0.04)
        h += 0.15 * rng.random(64)
        self._hist = h / h.max()

    def set_lut(self, name):
        self._lut_name = name
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        bar_w = 14
        gap = 6
        hist_w = w - bar_w - gap
        # histogram (bars drawn right-to-left, sqrt-scaled)
        p.fillRect(0, 0, hist_w, h, QColor(C["well"]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["accent"]))
        n = len(self._hist)
        for i in range(n):
            v = np.sqrt(self._hist[i])
            bw = v * hist_w
            y0 = int(i / n * h)
            y1 = int((i + 1) / n * h)
            p.fillRect(int(hist_w - bw), y0, int(bw), max(1, y1 - y0), QColor(C["accent"]))
        # colorbar
        lut = make_lut(self._lut_name)
        x0 = hist_w + gap
        for row in range(h):
            t = 1 - row / max(1, h - 1)          # high value at top
            r, g, b = lut[int(t * 255)]
            p.setPen(QColor(int(r), int(g), int(b)))
            p.drawLine(x0, row, x0 + bar_w, row)
        p.setPen(QPen(QColor(C["border_strong"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(x0, 0, bar_w - 1, h - 1)
        p.end()
