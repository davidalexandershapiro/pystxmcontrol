"""Small styled widget builders shared across the dashboard.

These are the repeated bits of chrome — a themed label, a titled card, a
right-aligned field, a segmented pill control — that every dashboard window
assembles its panels from.  They were methods on ``MainWindowDashboard`` and
hand-copied into the Motor and Beamline panels; keeping one copy here means a
styling change lands everywhere at once.

Plain functions, not methods: none of them read or write window state, and the
widget they return is the only thing the caller needs.  Import them namespaced
(``from pystxmcontrol.gui.dashboard import widgets as dw``) so ``dw.label`` and
``dw.card`` can't be shadowed by the local variables of the same name that the
callers use freely.

The actual look lives in ``theme.build_stylesheet``, which selects on
the ``role`` property and the object names set here.
"""

from PySide6.QtWidgets import (
    QFrame, QLabel, QLineEdit, QPushButton, QButtonGroup, QWidget,
    QVBoxLayout, QHBoxLayout, QGridLayout,
)
from PySide6.QtCore import Qt, QSize

from pystxmcontrol.gui.dashboard.theme import C


def label(text, role=None, font=None, color=None):
    """A themed QLabel.  ``role`` selects a stylesheet rule; ``color`` overrides
    it outright for the few one-off tints."""
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    if font:
        lbl.setFont(font)
    if color:
        lbl.setStyleSheet(f"color:{color};background:transparent;")
    return lbl


def vline():
    """A one-pixel vertical rule, for separating header groups."""
    f = QFrame()
    f.setFixedWidth(1)
    f.setStyleSheet(f"background:{C['header_border']};border:none;")
    return f


def card(title, note=None, padded=False):
    """A titled card.  Returns ``(card frame, body layout)``.

    The body has no padding by default — panels that fill a card edge to edge
    (a plot, an image) add their own; pass ``padded=True`` for the inset body
    the floating utility windows use.

    The card carries two attributes for callers that need to reach back into the
    header: ``header_layout`` (to append extra controls) and ``note_label`` (the
    right-hand note, or None).  ``note_label`` is returned on the card rather
    than stashed on the caller, so one card's note can't overwrite another's.
    """
    frame = QFrame()
    frame.setObjectName("card")
    cl = QVBoxLayout(frame)
    cl.setContentsMargins(0, 0, 0, 0)
    cl.setSpacing(0)

    header = QFrame()
    header.setObjectName("cardHeader")
    hl = QHBoxLayout(header)
    hl.setContentsMargins(14, 11, 14, 11)
    h = label(title.upper())
    h.setObjectName("panelHeading")
    hl.addWidget(h)
    hl.addStretch(1)
    note_lbl = None
    if note is not None:
        note_lbl = label(note)
        note_lbl.setObjectName("panelNote")
        hl.addWidget(note_lbl)
    cl.addWidget(header)

    body = cl
    if padded:
        body = QVBoxLayout()
        body.setContentsMargins(14, 12, 14, 14)
        body.setSpacing(10)
        cl.addLayout(body)

    frame.header_layout = hl
    frame.note_label = note_lbl
    return frame, body


def field(value="", derived=False, align_right=True):
    """A single-line entry.  ``derived=True`` marks it read-only and styles it as
    a computed value (step sizes, totals) rather than an input."""
    e = QLineEdit(value)
    if derived:
        e.setProperty("derived", "true")
        e.setReadOnly(True)
    if align_right:
        e.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return e


def segmented(items, checked=0, role="pill"):
    """A segmented pill control inside a well.  Returns ``(well, [buttons])``;
    the exclusive QButtonGroup is on the well as ``well.group``."""
    well = QFrame()
    well.setProperty("role", "pillWell")
    wl = QHBoxLayout(well)
    wl.setContentsMargins(2, 2, 2, 2)
    wl.setSpacing(2)
    grp = QButtonGroup(well)
    grp.setExclusive(True)
    btns = []
    for i, name in enumerate(items):
        b = QPushButton(name)
        b.setProperty("role", role)
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        if i == checked:
            b.setChecked(True)
        grp.addButton(b, i)
        wl.addWidget(b)
        btns.append(b)
    well.group = grp
    return well, btns


def group_box(title, note=None, sep=True):
    """A group in a scrolling controls panel: title row + body layout."""
    w = QFrame()
    if sep:
        # Its own object name, not the plain "rowSep" of the motor/parameter
        # lists: a group carries the extra border the scan-type highlight paints
        # into, and those lists must keep their original metrics.
        w.setObjectName("groupSep")
    else:
        w.setObjectName("cardGroup")
    v = QVBoxLayout(w)
    v.setContentsMargins(14, 12, 14, 12)
    v.setSpacing(9)
    top = QHBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.addWidget(label(title.upper(), role="fieldLabel"))
    top.addStretch(1)
    if note:
        top.addWidget(label(note, role="monoFaint"))
    v.addLayout(top)
    return w, v


def set_highlight(widget, state):
    """Set a group's scan-type highlight: ``""`` (off), ``"on"`` (steady box) or
    ``"flash"`` (the brighter just-changed state).  See the ``[highlight=...]``
    rules in ``theme.build_stylesheet``.

    Qt does not restyle a live widget when a dynamic property changes, and the
    rules that tint the group's labels select on the *group's* property — so the
    labels have to be re-polished along with the frame itself.  Only the labels:
    a blanket walk of the descendants reaches the item views inside combo-box
    popups, whose ``update()`` means something else entirely.
    """
    widget.setProperty("highlight", state)
    for w in [widget] + widget.findChildren(QLabel):
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()


def grid4(specs):
    """A 4-column labelled-field grid.  ``specs`` = ``[(label, value, derived)]``.
    Returns ``(grid layout, [line edits])``."""
    g = QGridLayout()
    g.setContentsMargins(0, 0, 0, 0)
    g.setHorizontalSpacing(6)
    g.setVerticalSpacing(4)
    edits = []
    for col, (lbl, val, derived) in enumerate(specs):
        g.addWidget(label(lbl, role="microLabel"), 0, col)
        e = field(val, derived=derived)
        g.addWidget(e, 1, col)
        edits.append(e)
    return g, edits


def style_plot(pw):
    """Apply the dashboard's plot chrome (ground, faint grid, themed axes)."""
    pw.setBackground(C["plot_ground"])
    pw.showGrid(x=True, y=True, alpha=0.15)
    for ax in ("bottom", "left"):
        pw.getAxis(ax).setPen(C["plot_axis"])
        pw.getAxis(ax).setTextPen(C["plot_text"])
    return pw


class SpreadRow(QWidget):
    """A row of small widgets (checkboxes) spread evenly across the available
    width, which wraps onto more rows when one row would not fit.

    A plain QHBoxLayout inside a fixed-width column overlaps its widgets once
    their text is wider than the column (a wider font on another platform is
    enough), so this lays them out in a grid whose column count follows the
    width it is given."""

    def __init__(self, widgets, spacing=12, parent=None):
        super().__init__(parent)
        self._widgets = list(widgets)
        self._spacing = spacing
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(spacing)
        self._grid.setVerticalSpacing(6)
        self._columns = 0
        self._arrange(len(self._widgets))

    @property
    def columns(self):
        return self._columns

    def _row_width(self, columns):
        """Width a layout of ``columns`` columns needs: the widest widget of each
        column, plus the spacing between them."""
        hints = [w.sizeHint().width() for w in self._widgets]
        cols = [max(hints[c::columns]) for c in range(columns)]
        return sum(cols) + self._spacing * (columns - 1)

    def _columns_for(self, width):
        for columns in range(len(self._widgets), 1, -1):
            if self._row_width(columns) <= width:
                return columns
        return 1

    def _arrange(self, columns):
        """Lay the widgets out in ``columns`` equal-stretch columns and size the
        row for that many rows (fixed heights: the grid alone reports one row's
        height to the parent layout, which then squeezes the row to nothing)."""
        if not self._widgets:
            return
        if columns != self._columns:
            self._columns = columns
            for w in self._widgets:
                self._grid.removeWidget(w)
            for c in range(self._grid.columnCount()):
                self._grid.setColumnStretch(c, 0)
            for i, w in enumerate(self._widgets):
                self._grid.addWidget(w, i // columns, i % columns)
            for c in range(columns):
                self._grid.setColumnStretch(c, 1)
        rows = -(-len(self._widgets) // columns)
        h = max(w.sizeHint().height() for w in self._widgets)
        self.setFixedHeight(rows * h + (rows - 1) * self._grid.verticalSpacing())
        # Never ask for more width than two rows need, so a fixed-width parent
        # can always fit the row without overlap.
        self.setMinimumWidth(self._row_width(-(-len(self._widgets) // 2)))

    def _rearrange(self):
        self._arrange(self._columns_for(self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rearrange()

    def showEvent(self, event):
        super().showEvent(event)
        self._rearrange()      # size hints are final once styled

    def changeEvent(self, event):
        super().changeEvent(event)
        from PySide6.QtCore import QEvent
        if event.type() in (QEvent.StyleChange, QEvent.FontChange):
            self._rearrange()


class ElidedLabel(QLabel):
    """A label that shortens its text with an ellipsis instead of widening its
    parent: it asks for its full width when there is room, but its minimum is a
    few characters.  The full text is in the tooltip.

    Use it for text that varies with data (file names, timestamps) in a row of
    fixed controls: a plain QLabel's minimum width is its whole text, so a long
    value pushes the layout, and a top-level window, wider."""

    def __init__(self, text="", mode=Qt.ElideRight, min_chars=8, parent=None):
        super().__init__(parent)
        self._full = ""
        self._mode = mode
        self._min_chars = min_chars
        self.setText(text)

    def setText(self, text):
        self._full = "" if text is None else str(text)
        self.setToolTip(self._full)
        self._refit()
        self.updateGeometry()

    def text(self):
        return self._full

    def _refit(self):
        shown = self.fontMetrics().elidedText(self._full, self._mode, max(0, self.width()))
        QLabel.setText(self, shown)

    def sizeHint(self):
        h = super().sizeHint()
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, h.height())

    def minimumSizeHint(self):
        """Room for ``min_chars`` characters plus the ellipsis (just the ellipsis
        at 0), taken from the end that ``mode`` keeps."""
        h = super().minimumSizeHint()
        n = self._min_chars
        if len(self._full) <= n:
            kept = self._full
        elif self._mode == Qt.ElideLeft:
            kept = "…" + (self._full[-n:] if n else "")
        else:
            kept = self._full[:n] + "…"
        return QSize(self.fontMetrics().horizontalAdvance(kept) + 2, h.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refit()

    def changeEvent(self, event):
        super().changeEvent(event)
        from PySide6.QtCore import QEvent
        if event.type() in (QEvent.StyleChange, QEvent.FontChange):
            self._refit()
            self.updateGeometry()

