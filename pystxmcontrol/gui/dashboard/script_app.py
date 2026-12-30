"""Scripts App — write, load and run ``scripter`` scripts from the dashboard.

The tab is three columns: a **Scripts** drawer (a tree of the folder named by
``gui.scripts_dir`` in main.json, or chosen on this computer, and its sub-folders, the agent's drafts, and read-only
examples), the **editor** over an **output** pane, and a
**Functions** drawer whose entries (your own snippets, every ``scripter`` method,
ready-made snippets, one move per motor) insert code at the cursor.  Both drawers can
be hidden.

Your own snippets are ``.py`` files in ``<scripts_dir>/snippets``: the file name is the
title, a leading docstring (or ``#`` comment block) the description, the rest the code
inserted.  Select code and press **New snippet…** to make one; **Edit** opens the file
in the editor and **Delete** removes it.  Like editing scripts, these need Staff mode.

A script runs in its own Python process under ``controller.script_runner``, pointed at
the dashboard's server through ``PYSTXM_HOST``/``PYSTXM_PORT``.  That keeps a crashing
or hung script away from the GUI, streams its output live, and makes Stop reliable:

* **Stop** sends SIGINT.  The scripter cancels the scan it is waiting on and the
  script ends with KeyboardInterrupt.  The button then becomes **Abort**.
* **Abort** kills the process and sends ``cancel`` to the server itself, since a
  killed script can't.

Editing and running need Staff mode (:meth:`ScriptApp.set_staff`); in User mode scripts
can be opened and read, and a running script can still be stopped.

The rules (where scripts live, what the drawer offers, how a run is launched and how
its exit is described) are in the Qt-free ``script_library``.
"""

import os
import re
import signal
import textwrap
import sys
import threading
import time

from PySide6.QtCore import (Qt, QRect, QSize, QTimer, QProcess, QProcessEnvironment,
                            QFileSystemWatcher, Signal)
from PySide6.QtGui import (QColor, QFont, QPainter, QSyntaxHighlighter, QTextCharFormat,
                           QTextCursor, QTextDocument, QTextFormat, QKeySequence, QShortcut)
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QLineEdit, QPlainTextEdit, QTextEdit,
    QTreeWidget, QTreeWidgetItem, QSplitter, QCheckBox,
    QVBoxLayout, QHBoxLayout, QFileDialog, QMessageBox, QInputDialog,
)

from pystxmcontrol.gui.dashboard import script_library as lib
from pystxmcontrol.gui.dashboard import widgets as dw
from pystxmcontrol.controller import staff_auth as auth
from pystxmcontrol import connection
from pystxmcontrol.gui.dashboard.scan_files import runtime_main_config
from pystxmcontrol.gui.dashboard.theme import C, build_stylesheet, mono_font

_ICONS_DIR = os.path.join(os.path.dirname(__file__), "..", "icons")

_EXTRA_QSS = f"""
    QPlainTextEdit#scriptEditor, QPlainTextEdit#scriptOutput, QPlainTextEdit#funcDoc {{
        background: {C['doc_ground']}; color: {C['text']}; border: none;
        selection-background-color: {C['accent_fill']};
    }}
    QTreeWidget {{
        background: {C['panel']}; color: {C['text_2']}; border: none;
        outline: none; font-size: 12px;
    }}
    QTreeWidget::item {{ padding: 4px 6px; }}
    QTreeWidget::item:selected {{
        background: {C['active_hi']}; color: {C['text_hi']};
    }}
    QTreeWidget::item:hover {{ background: {C['button']}; }}
    QSplitter::handle {{ background: {C['canvas']}; }}
    QLabel#scriptBanner {{
        background: {C['panel_footer']}; color: {C['warn']};
        border: 1px solid {C['border']}; border-radius: 5px; padding: 7px 12px;
    }}
"""

# Status pill colours per run state.
_STATE_STYLE = {
    "idle":     (C["text_muted"], "Idle"),
    "running":  (C["accent"], "Running"),
    "stopping": (C["warn"], "Stopping…"),
    "finished": (C["ok"], "Finished"),
    "stopped":  (C["warn"], "Stopped"),
    "aborted":  (C["alert_text"], "Aborted"),
    "failed":   (C["alert_text"], "Failed"),
}


# ════════════════════════════════════════════════════════════════════════════
#  Editor
# ════════════════════════════════════════════════════════════════════════════
def _fmt(color, bold=False, italic=False):
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Bold)
    if italic:
        f.setFontItalic(True)
    return f


class PythonHighlighter(QSyntaxHighlighter):
    """Keywords, builtins, numbers, definitions, strings (triple-quoted ones across
    lines) and comments, in the dashboard palette."""

    KEYWORDS = ("and as assert async await break class continue def del elif else "
                "except finally for from global if import in is lambda nonlocal not "
                "or pass raise return try while with yield None True False").split()
    BUILTINS = ("print range len list dict tuple set int float str bool abs min max "
                "sum round enumerate zip sorted open isinstance").split()

    _STRING_OR_COMMENT = re.compile(r'("""|\'\'\')|(#.*$)|("(?:[^"\\]|\\.)*"?)'
                                    r"|('(?:[^'\\]|\\.)*'?)")

    def __init__(self, document):
        super().__init__(document)
        self._rules = [
            (re.compile(r"\b(?:%s)\b" % "|".join(self.KEYWORDS)), _fmt(C["accent"], bold=True)),
            (re.compile(r"\b(?:%s)\b(?=\s*\()" % "|".join(self.BUILTINS)), _fmt(C["syn_builtin"])),
            (re.compile(r"\b\d+(?:\.\d*)?(?:[eE][+-]?\d+)?\b"), _fmt(C["motion"])),
            (re.compile(r"(?<=\bdef\s)\w+|(?<=\bclass\s)\w+"), _fmt(C["text"], bold=True)),
            (re.compile(r"\bS\b(?=\.)"), _fmt(C["ok"])),
        ]
        self._string = _fmt(C["syn_string"])
        self._comment = _fmt(C["text_faint"], italic=True)

    def highlightBlock(self, text):
        for pattern, fmt in self._rules:
            for m in pattern.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)

        self.setCurrentBlockState(0)
        pos = 0
        prev = self.previousBlockState()
        if prev in (1, 2):                       # inside a triple-quoted string
            delim = '"""' if prev == 1 else "'''"
            end = text.find(delim)
            if end < 0:
                self.setFormat(0, len(text), self._string)
                self.setCurrentBlockState(prev)
                return
            self.setFormat(0, end + 3, self._string)
            pos = end + 3

        while True:
            m = self._STRING_OR_COMMENT.search(text, pos)
            if m is None:
                return
            if m.group(1):                       # opening triple quote
                delim = m.group(1)
                end = text.find(delim, m.end())
                if end < 0:
                    self.setFormat(m.start(), len(text) - m.start(), self._string)
                    self.setCurrentBlockState(1 if delim == '"""' else 2)
                    return
                self.setFormat(m.start(), end + 3 - m.start(), self._string)
                pos = end + 3
            elif m.group(2):                     # comment to end of line
                self.setFormat(m.start(), len(text) - m.start(), self._comment)
                return
            else:
                self.setFormat(m.start(), m.end() - m.start(), self._string)
                pos = m.end()


class _LineNumberArea(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self):
        return QSize(self._editor.line_number_width(), 0)

    def paintEvent(self, event):
        self._editor.paint_line_numbers(event)


class CodeEditor(QPlainTextEdit):
    """A plain-text Python editor: line numbers, current-line highlight, four-space
    indentation (Tab/Shift-Tab indent and dedent a selection), auto-indent after
    Enter, Backspace through indentation, and Ctrl+/ to toggle comments."""

    INDENT = "    "

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("scriptEditor")
        self.setFont(mono_font(11))
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self._area = _LineNumberArea(self)
        self._matches = []               # cursors over the find bar's matches
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_area)
        self.cursorPositionChanged.connect(self._update_highlights)
        self.cursorPositionChanged.connect(self._area.update)
        self._update_margin()
        self._update_highlights()
        self.highlighter = PythonHighlighter(self.document())
        QShortcut(QKeySequence("Ctrl+/"), self, self.toggle_comment)

    # line numbers
    def line_number_width(self):
        digits = max(3, len(str(max(1, self.blockCount()))))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, _=0):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_area(self, rect, dy):
        if dy:
            self._area.scroll(0, dy)
        else:
            self._area.update(0, rect.y(), self._area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margin()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_width(),
                                     cr.height()))

    def paint_line_numbers(self, event):
        painter = QPainter(self._area)
        painter.fillRect(event.rect(), QColor(C["panel_footer"]))
        painter.setFont(self.font())
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current = self.textCursor().blockNumber()
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(QColor(C["text"] if number == current else C["text_faint"]))
                painter.drawText(0, top, self._area.width() - 7, height,
                                 Qt.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1
        painter.end()

    def _update_highlights(self):
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(QColor(C["panel"]))
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        sel.cursor = self.textCursor()
        sel.cursor.clearSelection()
        selections = [sel]
        tint = QColor(C["motion"])
        tint.setAlpha(90)
        for cursor in self._matches:
            match = QTextEdit.ExtraSelection()
            match.format.setBackground(tint)
            match.cursor = cursor
            selections.append(match)
        self.setExtraSelections(selections)

    def set_matches(self, cursors):
        """Highlight the text under each of *cursors* (the find bar's matches)."""
        self._matches = list(cursors)
        self._update_highlights()

    def goto(self, line, column=1):
        """Put the cursor at 1-based *line*, *column* and show it."""
        block = self.document().findBlockByNumber(max(0, line - 1))
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.Right, n=max(0, min(column - 1, block.length() - 1)))
        self.setTextCursor(cursor)
        self.centerCursor()
        self.setFocus()

    # indentation
    def _selected_blocks(self):
        c = self.textCursor()
        doc = self.document()
        first = doc.findBlock(c.selectionStart())
        last = doc.findBlock(c.selectionEnd())
        if c.hasSelection() and last.position() == c.selectionEnd() and last != first:
            last = last.previous()          # selection ends at the start of a line
        blocks, b = [], first
        while b.isValid():
            blocks.append(b)
            if b == last:
                break
            b = b.next()
        return blocks

    def _edit_blocks(self, edit):
        c = self.textCursor()
        c.beginEditBlock()
        for block in self._selected_blocks():
            edit(QTextCursor(block), block.text())
        c.endEditBlock()

    def indent_selection(self, direction):
        def edit(cur, text):
            if direction > 0:
                cur.insertText(self.INDENT)
            else:
                n = len(text) - len(text.lstrip(" "))
                for _ in range(min(n, len(self.INDENT))):
                    cur.deleteChar()
        self._edit_blocks(edit)

    def toggle_comment(self):
        if self.isReadOnly():
            return
        blocks = self._selected_blocks()
        code = [b.text() for b in blocks if b.text().strip()]
        uncomment = bool(code) and all(t.lstrip().startswith("#") for t in code)

        def edit(cur, text):
            if not text.strip():
                return
            n = len(text) - len(text.lstrip())
            cur.movePosition(QTextCursor.Right, n=n)
            if uncomment:
                strip = 2 if text[n:].startswith("# ") else 1
                for _ in range(strip):
                    cur.deleteChar()
            else:
                cur.insertText("# ")
        self._edit_blocks(edit)

    def keyPressEvent(self, e):
        if self.isReadOnly():
            return super().keyPressEvent(e)
        key, mods = e.key(), e.modifiers()
        c = self.textCursor()
        if key == Qt.Key_Tab and not mods & (Qt.ControlModifier | Qt.AltModifier):
            if c.hasSelection() and c.block() != self.document().findBlock(c.selectionEnd()):
                self.indent_selection(+1)
            else:
                c.insertText(" " * (4 - c.positionInBlock() % 4))
            return
        if key == Qt.Key_Backtab:
            self.indent_selection(-1)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter) and not mods & Qt.ShiftModifier:
            before = c.block().text()[:c.positionInBlock()]
            indent = before[:len(before) - len(before.lstrip())]
            if before.rstrip().endswith(":"):
                indent += self.INDENT
            c.insertText("\n" + indent)
            self.ensureCursorVisible()
            return
        if key == Qt.Key_Backspace and not c.hasSelection() and not mods:
            before = c.block().text()[:c.positionInBlock()]
            if before and not before.strip(" "):
                n = len(before) % 4 or 4
                c.beginEditBlock()
                for _ in range(min(n, len(before))):
                    c.deletePreviousChar()
                c.endEditBlock()
                return
        super().keyPressEvent(e)


class FindBar(QFrame):
    """Search bar for a :class:`CodeEditor`: highlights every match, selects them one
    at a time (wrapping at the ends) and shows which one is selected.  It only reads
    the script, so it also works in User mode."""

    def __init__(self, editor, parent=None):
        super().__init__(parent)
        self._editor = editor
        self._matches = []
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(6)
        self.field = QLineEdit()
        self.field.setPlaceholderText("Find…")
        self.field.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        row.addWidget(self.field, 1)
        self.count_label = dw.label("", font=mono_font(10), color=C["text_faint"])
        self.count_label.setMinimumWidth(80)
        row.addWidget(self.count_label)
        self.case_box = QCheckBox("Match case")
        row.addWidget(self.case_box)
        self.prev_btn = QPushButton("↑")
        self.prev_btn.setToolTip("Previous match (Shift+Enter or Shift+F3)")
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        self.next_btn = QPushButton("↓")
        self.next_btn.setToolTip("Next match (Enter or F3)")
        self.next_btn.clicked.connect(lambda: self.step(+1))
        self.close_btn = QPushButton("✕")
        self.close_btn.setToolTip("Close (Esc)")
        self.close_btn.clicked.connect(self.close_bar)
        for b in (self.prev_btn, self.next_btn, self.close_btn):
            b.setProperty("role", "small")
            row.addWidget(b)

        self.field.textChanged.connect(self._search_changed)
        self.case_box.toggled.connect(self._search_changed)
        editor.textChanged.connect(self._refresh)
        editor.selectionChanged.connect(self._update_count)
        self.hide()

    def open_bar(self):
        """Show the bar, searching for the editor's selection if it is within a line."""
        selected = self._editor.textCursor().selectedText()
        self.show()
        if selected and "\u2029" not in selected:      # Qt's line separator
            self.field.setText(selected)
        self._refresh()
        self.field.setFocus()
        self.field.selectAll()

    def close_bar(self):
        self.hide()
        self._refresh()
        self._editor.setFocus()

    def step(self, direction):
        """Select the next (+1) or previous (-1) match, wrapping around."""
        if self.isHidden():
            self.open_bar()
        if not self._matches:
            return
        c = self._editor.textCursor()
        if direction > 0:
            after = [m for m in self._matches if m.selectionStart() >= c.selectionEnd()]
            self._select(after[0] if after else self._matches[0])
        else:
            before = [m for m in self._matches if m.selectionEnd() <= c.selectionStart()]
            self._select(before[-1] if before else self._matches[-1])

    def _select(self, match):
        self._editor.setTextCursor(match)
        self._editor.ensureCursorVisible()

    def _search_changed(self, *_):
        """Search again, moving to the first match at or after the current one."""
        self._refresh()
        if self._matches:
            start = self._editor.textCursor().selectionStart()
            self._select(next((m for m in self._matches if m.selectionStart() >= start),
                              self._matches[0]))

    def _refresh(self):
        """Find the matches again, without moving the cursor."""
        self._matches = []
        text = self.field.text()
        if text and not self.isHidden():
            flags = QTextDocument.FindFlags()
            if self.case_box.isChecked():
                flags |= QTextDocument.FindCaseSensitively
            doc = self._editor.document()
            match = doc.find(text, 0, flags)
            while not match.isNull():
                self._matches.append(match)
                match = doc.find(text, match, flags)
        self._editor.set_matches(self._matches)
        self._update_count()

    def _update_count(self):
        if not self.field.text():
            self.count_label.setText("")
            return
        if not self._matches:
            self.count_label.setText("No matches")
            return
        c = self._editor.textCursor()
        here = (c.selectionStart(), c.selectionEnd())
        index = next((i for i, m in enumerate(self._matches, 1)
                      if (m.selectionStart(), m.selectionEnd()) == here), None)
        total = len(self._matches)
        self.count_label.setText(f"{index} of {total}" if index else f"{total} found")


def logbook_snapshot(attach, path):
    """``(qimage, meta, error)`` for a script logbook entry.

    *attach* "scan" renders the first detector image of the .stxm file *path* (as the
    browser's thumbnails do); "file" loads the image file *path*; "none" gives no
    image.  On failure qimage is None and error says why.
    """
    if attach == "none" or not path:
        return None, {}, ""
    meta = {"filename": os.path.basename(path)}
    if attach == "file":
        from pystxmcontrol.agent_tools.rendering import RenderTools
        qimg, err = RenderTools._qimage_from_file(path)
        return qimg, meta, err
    if not os.path.isfile(path):
        return None, {}, f"no scan file at {path}"
    try:
        from pystxmcontrol.gui.data_browser_widget import _load_preview
        from pystxmcontrol.agent_tools.rendering import RenderTools
        arr, scan_type, _start, _x_range = _load_preview(path)
    except Exception as e:
        return None, {}, f"could not read {os.path.basename(path)} ({e})"
    if scan_type:
        meta["scan_type"] = scan_type
    qimg = RenderTools._array_to_qimage(arr) if arr is not None else None
    if qimg is None:
        return None, meta, f"{os.path.basename(path)} has no image to attach"
    return qimg, meta, ""


# ════════════════════════════════════════════════════════════════════════════
#  The tab
# ════════════════════════════════════════════════════════════════════════════
class ScriptApp(QWidget):
    """The Scripts tab.

    :param controller: the dashboard's MainController, or None.  Used for the server
        address and the motor list in the Functions drawer.
    :param logbook_model: the shared LogbookModel; a script's ``S.log(...)`` adds its
        entries there (to whichever logbook is open).
    :param scan_definition_provider: callable returning the Acquisition tab's current
        scan as a flat ScanModel dict (or None), for the "New STXM scan definition"
        snippet.  Without one the snippet uses the defaults.
    :param staff: start in Staff mode (editing and running allowed).
    """

    #: True when a script starts, False when it ends.
    run_state_changed = Signal(bool)
    #: The data file named by each "Scan finished:" line a script prints.
    scan_file_finished = Signal(str)
    #: ``(state, text)`` when a script ends; state as in script_library.describe_exit.
    script_finished = Signal(str, str)

    _cancel_result = Signal(str)     # from the Abort thread back to the GUI thread

    def __init__(self, controller=None, logbook_model=None,
                 scan_definition_provider=None, staff=False, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.logbook_model = logbook_model
        self._scan_definition_provider = scan_definition_provider
        self._staff = bool(staff)
        self._standalone = parent is None

        self._path = None                # file being edited; None = untitled
        self._origin = None              # label for an untitled buffer (example copy)
        self._process = None
        self._run_path = None
        self._run_started = None
        self._endpoint = None
        self._stop_requested = False
        self._abort_requested = False
        self._line_buf = {"out": "", "err": ""}
        self._entries = {}

        self.setStyleSheet(build_stylesheet() + _EXTRA_QSS)
        self._cancel_result.connect(lambda msg: self._append(msg + "\n", "info"))
        self._build_ui()

        # Watch the scripts folder, debounced: a save fires several events, and on
        # macOS (re)adding a watched path fires one too, so refreshing straight
        # from the signal can loop.
        self._watcher = QFileSystemWatcher(self)
        self._listed = None              # what the scripts tree currently shows
        self._expanded = set()           # folders open in the scripts tree (normpaths)
        self._rebuilding = False         # tree being rebuilt: ignore expand signals
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(250)
        self._refresh_timer.timeout.connect(self.refresh_scripts)
        self._snippet_sig = None         # folder_signature the drawer was built from
        self._snippet_timer = QTimer(self)
        self._snippet_timer.setSingleShot(True)
        self._snippet_timer.setInterval(250)
        self._snippet_timer.timeout.connect(self._refresh_snippets_if_changed)
        self._watcher.directoryChanged.connect(self._on_directory_changed)
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed)

        self.refresh_scripts()
        self.refresh_functions()
        self.new_script(confirm=False)
        self.set_staff(self._staff)
        self._set_state("idle")

    # ── layout ──────────────────────────────────────────────────────────────
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(10)

        # toolbar
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.scripts_toggle = self._toggle_button("Scripts")
        self.functions_toggle = self._toggle_button("Functions")
        bar.addWidget(self.scripts_toggle)
        bar.addWidget(self.functions_toggle)
        bar.addSpacing(10)
        self.file_label = dw.label("", font=mono_font(11), color=C["text"])
        bar.addWidget(self.file_label)
        bar.addStretch(1)
        if self._standalone:
            self.staff_btn = QPushButton("User mode")
            self.staff_btn.setObjectName("modeToggle")
            self.staff_btn.setCursor(Qt.PointingHandCursor)
            self.staff_btn.clicked.connect(self._toggle_staff_standalone)
            bar.addWidget(self.staff_btn)
            bar.addSpacing(10)
        self.state_label = QLabel()
        self.state_label.setFont(mono_font(10))
        bar.addWidget(self.state_label)
        self.elapsed_label = dw.label("", font=mono_font(10), color=C["text_faint"])
        self.elapsed_label.setMinimumWidth(48)
        bar.addWidget(self.elapsed_label)
        self.run_btn = QPushButton("▶  Run")
        self.run_btn.setObjectName("beginScan")
        self.run_btn.setToolTip("Save the script and run it (Ctrl+R)")
        self.run_btn.clicked.connect(self.run_script)
        self.stop_btn = QPushButton("■  Stop")
        self.stop_btn.setObjectName("cancelScan")
        self.stop_btn.clicked.connect(self.stop_script)
        for b in (self.run_btn, self.stop_btn):
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumWidth(110)
            bar.addWidget(b)
        root.addLayout(bar)

        self.banner = QLabel("Scripts are read-only in User mode. Switch to Staff mode "
                             "to edit and run them.")
        self.banner.setObjectName("scriptBanner")
        root.addWidget(self.banner)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_scripts_drawer())
        center = QSplitter(Qt.Vertical)
        center.setChildrenCollapsible(False)
        center.addWidget(self._build_editor_card())
        center.addWidget(self._build_output_card())
        center.setSizes([640, 260])
        self.splitter.addWidget(center)
        self.splitter.addWidget(self._build_functions_drawer())
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([260, 900, 340])
        root.addWidget(self.splitter, 1)

        self.scripts_toggle.toggled.connect(self.scripts_card.setVisible)
        self.functions_toggle.toggled.connect(self.functions_card.setVisible)

        QShortcut(QKeySequence("Ctrl+S"), self, self.save_script)
        QShortcut(QKeySequence("Ctrl+R"), self, self.run_script)
        QShortcut(QKeySequence("Ctrl+F"), self, self.find_bar.open_bar)
        QShortcut(QKeySequence("F3"), self, lambda: self.find_bar.step(+1))
        QShortcut(QKeySequence("Shift+F3"), self, lambda: self.find_bar.step(-1))

    def _toggle_button(self, text):
        b = QPushButton(text)
        b.setProperty("role", "small")
        b.setCheckable(True)
        b.setChecked(True)
        b.setCursor(Qt.PointingHandCursor)
        return b

    def _build_scripts_drawer(self):
        card, body = dw.card("Scripts", note="")
        self.scripts_card = card
        card.setMinimumWidth(200)
        refresh = QPushButton("↻")
        refresh.setProperty("role", "small")
        refresh.setToolTip("Refresh the list")
        refresh.clicked.connect(lambda: self.refresh_scripts(force=True))
        card.header_layout.addWidget(refresh)

        self.scripts_tree = QTreeWidget()
        self.scripts_tree.setHeaderHidden(True)
        self.scripts_tree.setIndentation(14)
        self.scripts_tree.setFont(mono_font(10))
        self.scripts_tree.itemDoubleClicked.connect(self._open_list_item)
        self.scripts_tree.itemExpanded.connect(self._on_folder_expanded)
        self.scripts_tree.itemCollapsed.connect(self._on_folder_collapsed)
        body.addWidget(self.scripts_tree, 1)

        self.folder_label = dw.label("", role="monoFaint")
        self.folder_label.setWordWrap(True)
        self.folder_label.setContentsMargins(12, 8, 12, 10)
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.folder_label)
        row = QHBoxLayout()
        row.setContentsMargins(12, 0, 12, 10)
        self.choose_folder_btn = QPushButton("Choose folder…")
        self.choose_folder_btn.setToolTip("Keep scripts in another folder, on this computer only")
        self.choose_folder_btn.clicked.connect(lambda: self.choose_scripts_folder())
        self.server_folder_btn = QPushButton("Use server's")
        self.server_folder_btn.setToolTip("Go back to the folder named in the server's configuration")
        self.server_folder_btn.clicked.connect(lambda: self.set_scripts_folder(None))
        for b in (self.choose_folder_btn, self.server_folder_btn):
            b.setProperty("role", "small")
            row.addWidget(b)
        row.addStretch(1)
        body.addLayout(row)
        return card

    def _build_editor_card(self):
        card, body = dw.card("Editor")
        self.editor_card = card
        self.file_buttons = {}
        for name, slot in (("New", self.new_script), ("Open…", self.open_script_dialog),
                           ("Save", self.save_script), ("Save As…", self.save_script_as)):
            b = QPushButton(name)
            b.setProperty("role", "small")
            b.clicked.connect(lambda _=False, s=slot: s())
            card.header_layout.addWidget(b)
            self.file_buttons[name] = b
        self.file_buttons["Save"].setToolTip("Save the script (Ctrl+S)")
        self.editor = CodeEditor()
        self.editor.document().modificationChanged.connect(lambda _m: self._update_title())
        body.addWidget(self.editor, 1)
        self.find_bar = FindBar(self.editor)
        body.addWidget(self.find_bar)
        for keys, slot in (("Return", lambda: self.find_bar.step(+1)),
                           ("Enter", lambda: self.find_bar.step(+1)),
                           ("Shift+Return", lambda: self.find_bar.step(-1)),
                           ("Shift+Enter", lambda: self.find_bar.step(-1))):
            QShortcut(QKeySequence(keys), self.find_bar.field, slot,
                      context=Qt.WidgetShortcut)
        QShortcut(QKeySequence("Esc"), card, self.find_bar.close_bar,
                  context=Qt.WidgetWithChildrenShortcut)
        return card

    def _build_output_card(self):
        card, body = dw.card("Output")
        clear = QPushButton("Clear")
        clear.setProperty("role", "small")
        clear.clicked.connect(lambda: self.output.clear())
        card.header_layout.addWidget(clear)
        self.output = QPlainTextEdit()
        self.output.setObjectName("scriptOutput")
        self.output.setReadOnly(True)
        self.output.setFont(mono_font(10))
        self.output.setMaximumBlockCount(5000)
        self.output.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        body.addWidget(self.output, 1)
        self._out_formats = {
            "out": _fmt(C["text_2"]),
            "err": _fmt(C["alert_text"]),
            "info": _fmt(C["text_faint"], italic=True),
            "head": _fmt(C["accent"], bold=True),
        }
        return card

    def _build_functions_drawer(self):
        card, body = dw.card("Functions")
        self.functions_card = card
        card.setMinimumWidth(240)
        refresh = QPushButton("↻")
        refresh.setProperty("role", "small")
        refresh.setToolTip("Refresh motors and the scan definition")
        refresh.clicked.connect(self.refresh_functions)
        card.header_layout.addWidget(refresh)

        self.func_search = QLineEdit()
        self.func_search.setPlaceholderText("Filter…")
        self.func_search.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.func_search.textChanged.connect(self._filter_functions)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(10, 8, 10, 6)
        wrap.addWidget(self.func_search)
        body.addLayout(wrap)

        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        self.func_tree = QTreeWidget()
        self.func_tree.setHeaderHidden(True)
        self.func_tree.setIndentation(14)
        self.func_tree.currentItemChanged.connect(self._show_function_doc)
        self.func_tree.itemDoubleClicked.connect(lambda item, _c: self._insert_item(item))
        split.addWidget(self.func_tree)

        doc_box = QWidget()
        dl = QVBoxLayout(doc_box)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)
        self.func_doc = QPlainTextEdit()
        self.func_doc.setObjectName("funcDoc")
        self.func_doc.setReadOnly(True)
        self.func_doc.setFont(mono_font(9.5))
        dl.addWidget(self.func_doc, 1)
        row = QHBoxLayout()
        row.setContentsMargins(10, 8, 10, 10)
        row.setSpacing(6)
        self.new_snippet_btn = QPushButton("New snippet…")
        self.new_snippet_btn.setToolTip("Save the selected lines as one of your snippets")
        self.new_snippet_btn.clicked.connect(self.save_selection_as_snippet)
        self.edit_snippet_btn = QPushButton("Edit")
        self.edit_snippet_btn.setToolTip("Open this snippet's file in the editor")
        self.edit_snippet_btn.clicked.connect(self.edit_snippet)
        self.delete_snippet_btn = QPushButton("Delete")
        self.delete_snippet_btn.setToolTip("Delete this snippet's file")
        self.delete_snippet_btn.clicked.connect(self.delete_snippet)
        self.insert_btn = QPushButton("Insert")
        self.insert_btn.setToolTip("Insert at the cursor (or double-click the entry)")
        self.insert_btn.clicked.connect(lambda: self._insert_item(self.func_tree.currentItem()))
        for b in (self.new_snippet_btn, self.edit_snippet_btn, self.delete_snippet_btn):
            b.setProperty("role", "small")
            row.addWidget(b)
        row.addStretch(1)
        self.insert_btn.setProperty("role", "small")
        row.addWidget(self.insert_btn)
        dl.addLayout(row)
        self.func_tree.currentItemChanged.connect(lambda *_: self._update_snippet_buttons())
        split.addWidget(doc_box)
        split.setSizes([420, 220])
        body.addWidget(split, 1)
        return card

    # ── staff mode ──────────────────────────────────────────────────────────
    def set_staff(self, staff):
        """Allow (True) or forbid (False) editing and running scripts."""
        self._staff = bool(staff)
        self.editor.setReadOnly(not self._staff)
        for name in ("New", "Save", "Save As…"):
            self.file_buttons[name].setEnabled(self._staff)
        self.insert_btn.setEnabled(self._staff)
        self._update_snippet_buttons()
        self.banner.setVisible(not self._staff)
        if self._standalone:
            self.staff_btn.setText("Staff mode" if self._staff else "User mode")
        self._update_buttons()

    def _toggle_staff_standalone(self):
        if self._staff:
            self.set_staff(False)
            return
        server = connection.server_address()
        try:
            if not auth.password_is_set(server):
                QMessageBox.information(self, "Staff mode",
                                        "No staff password is set. Set one from the "
                                        "dashboard's mode button first.")
                return
            password, ok = QInputDialog.getText(self, "Staff Access", "Enter staff password:",
                                                QLineEdit.Password)
            if not ok:
                return
            accepted = auth.verify(server, password)
        except auth.AuthError as e:
            QMessageBox.warning(self, "Staff mode", str(e))
            return
        if accepted:
            self.set_staff(True)
        else:
            QMessageBox.warning(self, "Staff mode", "Incorrect password.")

    # ── scripts drawer ──────────────────────────────────────────────────────
    def scripts_folder(self):
        """The scripts folder chosen here, or else configured on the server, or None."""
        return lib.scripts_dir(runtime_main_config())

    def choose_scripts_folder(self):
        """Ask for the scripts folder to use on this computer."""
        start = self.scripts_folder()
        if not start or not os.path.isdir(start):
            start = os.path.expanduser("~")
        folder = QFileDialog.getExistingDirectory(self, "Choose the scripts folder", start)
        return self.set_scripts_folder(folder) if folder else False

    def set_scripts_folder(self, folder):
        """Use *folder* from now on, on this computer; None for the server's setting."""
        try:
            connection.save_scripts_dir(folder)
        except OSError as e:
            QMessageBox.warning(self, "Scripts folder", f"The choice could not be saved: {e}")
            return False
        self._expanded.clear()
        self.refresh_scripts(force=True)
        self.refresh_functions()
        self._update_snippet_buttons()
        return True

    def snippets_folder(self):
        """The user's snippets folder (``<scripts_dir>/snippets``), or None."""
        return lib.snippets_dir(runtime_main_config())

    def agent_drafts_folder(self):
        """Where the task agent saves scripts (``<scripts_dir>/agent``), or None."""
        return lib.agent_drafts_dir(runtime_main_config())

    def _open_folders(self):
        """The expanded sub-folders that are actually showing: each exists and sits
        under the scripts folder with every folder above it expanded too."""
        root = self.scripts_folder()
        if not root:
            return []
        root = os.path.normpath(root)
        shown = {root}
        # Sorted, a parent comes before anything inside it.
        for path in sorted(self._expanded):
            if os.path.dirname(path) in shown and os.path.isdir(path):
                shown.add(path)
        return sorted(shown - {root})

    def _watch(self):
        """Watch the scripts, snippets and agent-drafts folders and every open
        sub-folder (those that exist), touching the watcher only when that set
        changes.  QFileSystemWatcher is not recursive, so each one is named."""
        want = sorted(os.path.normpath(f) for f in (self.scripts_folder(),
                                                    self.snippets_folder(),
                                                    self.agent_drafts_folder(),
                                                    *self._open_folders())
                      if f and os.path.isdir(f))
        have = sorted(os.path.normpath(p) for p in self._watcher.directories())
        if have == want:
            return
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        if want:
            self._watcher.addPaths(want)

    def _on_directory_changed(self, path):
        snippets = self.snippets_folder()
        if snippets and os.path.normpath(path) == os.path.normpath(snippets):
            self._snippet_timer.start()
        else:
            self._refresh_timer.start()

    def _refresh_snippets_if_changed(self):
        if lib.folder_signature(self.snippets_folder()) != self._snippet_sig:
            self.refresh_functions()

    def refresh_scripts(self, force=False):
        """Re-list the scripts folder and the examples.  The list is rebuilt only
        when its contents changed, so a selection survives a no-op refresh."""
        folder = self.scripts_folder()
        self._watch()
        drafts = lib.list_scripts(self.agent_drafts_folder())
        open_folders = self._open_folders()
        listing = tuple((d, tuple(self._folder_listing(d, folder)))
                        for d in ([folder] if folder else []) + open_folders)
        listed = (folder, listing, tuple(drafts),
                  os.path.isdir(folder) if folder else False)
        if listed == self._listed and not force:
            return
        self._listed = listed

        tree = self.scripts_tree
        current = tree.currentItem()
        current_data = current.data(0, Qt.UserRole) if current else None
        scroll = tree.verticalScrollBar().value()
        self._rebuilding = True
        try:
            tree.clear()
            top = self._section("Folder")
            if not self._fill_folder(top, folder):
                self._placeholder(top, "(no scripts yet)")
            if drafts:
                section = self._section("Agent drafts")
                for path in drafts:
                    self._script_item(section, path, "script",
                                      f"Written by the agent: review before running\n{path}")
            section = self._section("Examples")
            for path in lib.list_templates():
                self._script_item(section, path, "template", "Opens an untitled copy")
        finally:
            self._rebuilding = False

        self.server_folder_btn.setVisible(connection.saved_scripts_dir() is not None)
        if folder is None:
            self.scripts_card.note_label.setText("not set")
            self.folder_label.setText("Choose a folder to keep your scripts in.")
        else:
            self.scripts_card.note_label.setText(os.path.basename(folder) or folder)
            missing = "" if os.path.isdir(folder) else "\n(not on this computer; created on first save)"
            self.folder_label.setText(folder + missing)

        if current_data:
            item = self._find_item(current_data[1], kind=current_data[0])
            if item is not None:
                tree.setCurrentItem(item)
        tree.verticalScrollBar().setValue(scroll)

    # ── the scripts tree ──
    def _folder_listing(self, directory, root):
        """``(subfolders, scripts)`` the tree shows for *directory*."""
        if not directory:
            return [], []
        return (lib.list_subfolders(directory, lib.drawer_excluded(directory, root)),
                lib.list_scripts(directory))

    def _section(self, title):
        item = QTreeWidgetItem([title.upper()])
        item.setFlags(Qt.ItemIsEnabled)
        item.setFont(0, mono_font(8.5))
        item.setForeground(0, QColor(C["text_faint"]))
        self.scripts_tree.addTopLevelItem(item)
        item.setExpanded(True)
        return item

    def _placeholder(self, parent, text):
        item = QTreeWidgetItem([text])
        item.setFlags(Qt.NoItemFlags)
        item.setForeground(0, QColor(C["text_faint"]))
        parent.addChild(item)
        return item

    def _script_item(self, parent, path, kind, tip):
        item = QTreeWidgetItem([os.path.basename(path)])
        item.setData(0, Qt.UserRole, (kind, path))
        item.setToolTip(0, tip)
        parent.addChild(item)
        return item

    def _fill_folder(self, parent, directory):
        """Add *directory*'s sub-folders and scripts under *parent*.  Sub-folders are
        listed when first expanded; those already open are filled straight away, so a
        rebuild keeps the tree as the user left it.  Returns how many entries it added."""
        root = self.scripts_folder()
        subfolders, scripts = self._folder_listing(directory, root)
        for path in subfolders:
            item = QTreeWidgetItem([os.path.basename(path) + "/"])
            item.setData(0, Qt.UserRole, ("folder", path))
            item.setToolTip(0, path)
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            parent.addChild(item)
            if os.path.normpath(path) in self._expanded:
                if not self._fill_folder(item, path):
                    self._placeholder(item, "(empty)")
                item.setData(0, Qt.UserRole + 1, True)        # filled
                item.setExpanded(True)
        for path in scripts:
            self._script_item(parent, path, "script", path)
        return len(subfolders) + len(scripts)

    def _on_folder_expanded(self, item):
        data = item.data(0, Qt.UserRole)
        if not data or data[0] != "folder" or self._rebuilding:
            return
        if not item.data(0, Qt.UserRole + 1):
            if not self._fill_folder(item, data[1]):
                self._placeholder(item, "(empty)")
            item.setData(0, Qt.UserRole + 1, True)
        self._expanded.add(os.path.normpath(data[1]))
        self._watch()

    def _on_folder_collapsed(self, item):
        data = item.data(0, Qt.UserRole)
        if not data or data[0] != "folder" or self._rebuilding:
            return
        path = os.path.normpath(data[1])
        # Folders inside close with it, so the next expand starts tidy.
        self._expanded = {p for p in self._expanded
                          if p != path and not p.startswith(path + os.sep)}
        self._watch()

    def _items(self, parent=None):
        """Every item under *parent* (the whole tree by default), depth first."""
        tree = self.scripts_tree
        children = ([tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
                    if parent is None else [parent.child(i) for i in range(parent.childCount())])
        for child in children:
            yield child
            yield from self._items(child)

    def _find_item(self, path, kind=None):
        target = os.path.normpath(path)
        for item in self._items():
            data = item.data(0, Qt.UserRole)
            if data and os.path.normpath(data[1]) == target and kind in (None, data[0]):
                return item
        return None

    def _select_script(self, path):
        """Select *path* in the tree, opening the folders above it if they are closed."""
        item = self._find_item(path)
        if item is None:
            root = self.scripts_folder()
            target = os.path.normpath(path)
            if not root or not target.startswith(os.path.normpath(root) + os.sep):
                return False
            folder = os.path.dirname(target)
            while folder != os.path.normpath(root):
                self._expanded.add(folder)
                folder = os.path.dirname(folder)
            self.refresh_scripts(force=True)
            item = self._find_item(path)
            if item is None:
                return False
        self.scripts_tree.setCurrentItem(item)
        self.scripts_tree.scrollToItem(item)
        return True

    def selected_folder(self):
        """The folder new and saved scripts default to: the selected folder, or the
        folder of the selected script, when it is inside the scripts folder; else the
        scripts folder itself (None when unset)."""
        root = self.scripts_folder()
        item = self.scripts_tree.currentItem()
        data = item.data(0, Qt.UserRole) if item else None
        if root and data and data[0] in ("folder", "script"):
            path = os.path.normpath(data[1] if data[0] == "folder"
                                    else os.path.dirname(data[1]))
            r = os.path.normpath(root)
            if path == r or path.startswith(r + os.sep):
                return path
        return root

    def show_agent_draft(self, path, description=""):
        """Show a script the agent just saved: list and select it under Agent drafts,
        and open it in the editor unless that would disturb the user (unsaved edits, or
        a script running).  True if it was opened."""
        self.refresh_scripts(force=True)
        self._select_script(path)
        name = os.path.basename(path)
        reason = ("a script is running" if self.is_running()
                  else "the editor has unsaved changes" if self.has_unsaved_changes()
                  else None)
        if reason is None and self.open_script(path):
            note = f"— {description}" if description else ""
            self._append(f"Agent draft opened: {name} {note}\n"
                         "Review it before running.\n", "info")
            return True
        reason = reason or "it could not be read"
        self._append(f"Agent saved {name} (Agent drafts). Not opened because {reason}: "
                     "double-click it in the Scripts list.\n", "info")
        return False

    def _open_list_item(self, item):
        data = item.data(0, Qt.UserRole) if item else None
        if not data:
            return
        kind, path = data
        if kind == "script":
            self.open_script(path)
        elif kind == "template":
            self.open_template(path)
        # a folder: the tree's own double-click expands or collapses it

    # ── files ───────────────────────────────────────────────────────────────
    def has_unsaved_changes(self):
        return self.editor.document().isModified()

    def _confirm_discard(self):
        """True if the current buffer may be replaced (saving it first if asked)."""
        if not self.has_unsaved_changes():
            return True
        reply = QMessageBox.question(
            self, "Unsaved changes", f"Save changes to {self._display_name()}?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if reply == QMessageBox.Save:
            return self.save_script()
        return reply == QMessageBox.Discard

    def _load_text(self, text, path=None, origin=None):
        self.editor.setPlainText(text)
        self.editor.document().setModified(False)
        self._path, self._origin = path, origin
        self._update_title()
        self.editor.moveCursor(QTextCursor.Start)

    def new_script(self, confirm=True):
        if confirm and not self._confirm_discard():
            return
        self._load_text(lib.CONNECT_SNIPPET + "\n")
        self.editor.moveCursor(QTextCursor.End)

    def open_script(self, path):
        """Open *path* in the editor (asking about unsaved changes first)."""
        if not self._confirm_discard():
            return False
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            QMessageBox.warning(self, "Open script", f"Could not open {path}:\n{e}")
            return False
        self._load_text(text, path=os.path.abspath(path))
        return True

    def open_template(self, path):
        """Open an example as an untitled copy, so the original stays untouched."""
        if not self._confirm_discard():
            return False
        with open(path, encoding="utf-8") as f:
            self._load_text(f.read(), origin=f"{os.path.basename(path)} (example copy)")
        return True

    def open_script_dialog(self):
        start = self.selected_folder() or os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(self, "Open script", start,
                                              "Python scripts (*.py);;All files (*)")
        if path:
            self.open_script(path)

    def save_script(self):
        """Save to the current file (Save As for an untitled buffer).  True on success."""
        if not self._staff:
            return False
        if self._path is None:
            return self.save_script_as()
        return self._write(self._path)

    def save_as_folder(self):
        """Where Save As starts: the current file's folder, else the folder selected in
        the Scripts drawer (or the scripts folder).  Agent drafts are the exception: a
        draft being kept is meant to leave ``agent/``, so it starts at the selection."""
        drafts = self.agent_drafts_folder()
        if self._path and not (drafts and os.path.normpath(os.path.dirname(self._path))
                               == os.path.normpath(drafts)):
            return os.path.dirname(self._path)
        selected = self.selected_folder()
        if selected and drafts and os.path.normpath(selected) == os.path.normpath(drafts):
            return self.scripts_folder()
        return selected

    def save_script_as(self):
        if not self._staff:
            return False
        start_dir = self.save_as_folder()
        if start_dir:
            try:
                os.makedirs(start_dir, exist_ok=True)
            except OSError:
                start_dir = None
        start_dir = start_dir or os.path.expanduser("~")
        name = os.path.basename(self._path) if self._path else "untitled.py"
        if self._origin:
            name = self._origin.split(" ", 1)[0]
        path, _ = QFileDialog.getSaveFileName(self, "Save script",
                                              os.path.join(start_dir, name),
                                              "Python scripts (*.py)")
        if not path:
            return False
        if not path.endswith(".py"):
            path += ".py"
        return self._write(path)

    def _write(self, path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.editor.toPlainText())
        except OSError as e:
            QMessageBox.warning(self, "Save script", f"Could not save {path}:\n{e}")
            return False
        self._path, self._origin = os.path.abspath(path), None
        self.editor.document().setModified(False)
        self._update_title()
        self.refresh_scripts()
        self._refresh_snippets_if_changed()      # saving an edited snippet
        return True

    def _display_name(self):
        if self._path:
            return os.path.basename(self._path)
        return self._origin or "untitled.py"

    def _update_title(self):
        mark = "  •" if self.has_unsaved_changes() else ""
        self.file_label.setText(self._display_name() + mark)
        self.file_label.setToolTip(self._path or "Not saved yet")

    # ── functions drawer ────────────────────────────────────────────────────
    def _scan_definition(self):
        """``(flat scan dict or None, source label)`` for the scan-definition snippet."""
        if self._scan_definition_provider is None:
            return None, None
        try:
            definition = self._scan_definition_provider()
        except Exception as e:
            self._append(f"Could not read the Acquisition scan definition: {e}\n", "info")
            return None, None
        if not definition:
            return None, None
        return definition, f"from the Acquisition tab ({time.strftime('%H:%M')})"

    def _motor_info(self):
        """``(motor definitions, positions)``: from the dashboard's motor model when
        there is one (its positions are live), else from the server client."""
        mm = None
        try:
            if self.controller is not None and hasattr(self.controller, "get_motor_model"):
                mm = self.controller.get_motor_model()
        except Exception:
            mm = None
        if mm is not None:
            motors = mm.get("motor_info", {}) or {}
            if motors:
                positions = {n: mm.get_position(n) for n in motors}
                return motors, {n: p for n, p in positions.items() if p is not None}
        client = getattr(self.controller, "client", None)
        motors = getattr(client, "motorInfo", None) or {}
        positions = getattr(client, "currentMotorPositions", None) or {}
        return motors, positions

    def _build_entries(self):
        definition, source = self._scan_definition()
        motors, positions = self._motor_info()
        groups = [(lib.USER_GROUP, lib.user_snippets(self.snippets_folder())),
                  ("Snippets", lib.convenience_snippets(definition, source)),
                  ("Scripter", lib.scripter_functions(definition)),
                  (lib.IMAGING_GROUP, lib.rotation_imaging_functions()),
                  (lib.ORBIT_GROUP, lib.rotation_orbit_functions()),
                  ("Motors", lib.motor_entries(motors, positions))]
        return groups

    def refresh_functions(self):
        current = self.func_tree.currentItem()
        current_key = current.data(0, Qt.UserRole) if current else None
        self.func_tree.clear()
        self._entries = {}
        self._snippet_sig = lib.folder_signature(self.snippets_folder())
        for group, entries in self._build_entries():
            top = QTreeWidgetItem([group])
            top.setFlags(Qt.ItemIsEnabled)
            top.setFont(0, mono_font(9))
            top.setForeground(0, QColor(C["text_muted"]))
            self.func_tree.addTopLevelItem(top)
            placeholder = None
            if not entries and group == "Motors":
                placeholder = "(connect to the server to list motors)"
            elif not entries and group == lib.USER_GROUP:
                placeholder = ("(select code, then New snippet…)" if self.snippets_folder()
                               else "(choose a scripts folder first)")
            if placeholder:
                child = QTreeWidgetItem([placeholder])
                child.setFlags(Qt.NoItemFlags)
                child.setForeground(0, QColor(C["text_faint"]))
                top.addChild(child)
            for entry in entries:
                self._entries[entry.key] = entry
                child = QTreeWidgetItem([entry.title])
                child.setData(0, Qt.UserRole, entry.key)
                child.setToolTip(0, entry.signature)
                if entry.group == "Scripter":
                    child.setFont(0, mono_font(10))
                top.addChild(child)
                if entry.key == current_key:
                    self.func_tree.setCurrentItem(child)
            top.setExpanded(group != "Motors")
        self._filter_functions(self.func_search.text())

    def _filter_functions(self, text):
        needle = text.strip().lower()
        for i in range(self.func_tree.topLevelItemCount()):
            top = self.func_tree.topLevelItem(i)
            any_visible = False
            for j in range(top.childCount()):
                child = top.child(j)
                entry = self._entries.get(child.data(0, Qt.UserRole))
                hay = (entry.title + " " + entry.doc).lower() if entry else ""
                visible = not needle or needle in hay
                child.setHidden(not visible)
                any_visible |= visible
            top.setHidden(bool(needle) and not any_visible)
            if needle and any_visible:
                top.setExpanded(True)

    def _show_function_doc(self, item, _prev=None):
        entry = self._entries.get(item.data(0, Qt.UserRole)) if item else None
        if entry is None:
            self.func_doc.setPlainText("")
            return
        self.func_doc.setPlainText(f"{entry.signature}\n\n{lib.reflow_doc(entry.doc)}\n\n"
                                   f"Inserts:\n{entry.snippet}")

    def _insert_item(self, item):
        key = item.data(0, Qt.UserRole) if item else None
        if key and key in self._entries:
            self.insert_entry(key)

    def insert_entry(self, key):
        """Insert the Functions-drawer entry *key* at the cursor (Staff mode only).

        Snippets that depend on live state (the scan definition, motor positions) are
        rebuilt at insertion time.  A cursor in the middle of a code line inserts on
        a new line below it, at the same indentation.
        """
        if not self._staff:
            return False
        fresh = {e.key: e for _g, entries in self._build_entries() for e in entries}
        entry = fresh.get(key) or self._entries.get(key)
        if entry is None:
            return False
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        cursor.clearSelection()
        line = cursor.block().text()
        before = line[:cursor.positionInBlock()]
        indent = line[:len(line) - len(line.lstrip())]
        if before.strip():
            cursor.movePosition(QTextCursor.EndOfBlock)
            cursor.insertText("\n" + indent)
        else:
            indent = before
        after = cursor.block().text()[cursor.positionInBlock():]
        text = lib.indent_snippet(entry.snippet, indent)
        if after.strip():
            text += "\n" + indent
        cursor.insertText(text)
        cursor.endEditBlock()
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()
        return True

    # ── your own snippets ───────────────────────────────────────────────────
    def _current_user_snippet(self):
        item = self.func_tree.currentItem()
        entry = self._entries.get(item.data(0, Qt.UserRole)) if item else None
        return entry if entry is not None and entry.path else None

    def _update_snippet_buttons(self):
        if not hasattr(self, "new_snippet_btn"):
            return
        own = self._current_user_snippet() is not None
        self.new_snippet_btn.setEnabled(self._staff and self.snippets_folder() is not None)
        self.edit_snippet_btn.setEnabled(self._staff and own)
        self.delete_snippet_btn.setEnabled(self._staff and own)

    def selected_code(self):
        """The editor's selected lines, whole and dedented ('' with no selection).

        Whole lines, so a selection starting part-way into an indented line still
        keeps its block structure; dedented, so the snippet can be inserted at any
        indentation."""
        if not self.editor.textCursor().hasSelection():
            return ""
        text = "\n".join(b.text() for b in self.editor._selected_blocks())
        return textwrap.dedent(text).strip("\n")

    def save_snippet(self, title, code, description="", overwrite=False):
        """Write *code* as the snippet *title* and return its path.

        Raises ValueError for an unusable title or empty code, FileExistsError if
        the snippet exists and *overwrite* is False, OSError if it can't be written.
        """
        folder = self.snippets_folder()
        if folder is None:
            raise ValueError('No scripts folder: use "Choose folder…" in the Scripts panel.')
        name = lib.snippet_filename(title)
        if name is None:
            raise ValueError("Give the snippet a name with at least one letter or digit.")
        if not code.strip():
            raise ValueError("The snippet has no code.")
        path = os.path.join(folder, name)
        if os.path.exists(path) and not overwrite:
            raise FileExistsError(path)
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(lib.snippet_file_text(code, description))
        self._watch()                     # the folder may have just been created
        self.refresh_functions()
        self._select_entry(f"user:{path}")
        return path

    def _select_entry(self, key):
        for i in range(self.func_tree.topLevelItemCount()):
            top = self.func_tree.topLevelItem(i)
            for j in range(top.childCount()):
                if top.child(j).data(0, Qt.UserRole) == key:
                    self.func_tree.setCurrentItem(top.child(j))
                    return

    def save_selection_as_snippet(self):
        """Ask for a name and description, and save the selected lines as a snippet."""
        if not self._staff:
            return False
        code = self.selected_code()
        if not code.strip():
            QMessageBox.information(self, "New snippet",
                                    "Select the lines to save as a snippet first.")
            return False
        title, ok = QInputDialog.getText(self, "New snippet", "Name:")
        if not ok or not title.strip():
            return False
        description, ok = QInputDialog.getMultiLineText(
            self, "New snippet", "Description (optional):")
        if not ok:
            return False
        try:
            self.save_snippet(title, code, description)
        except FileExistsError:
            if QMessageBox.question(
                    self, "New snippet", f'A snippet called "{title}" already exists. '
                    "Replace it?", QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return False
            self.save_snippet(title, code, description, overwrite=True)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "New snippet", str(e))
            return False
        return True

    def edit_snippet(self):
        """Open the selected snippet's file in the editor."""
        entry = self._current_user_snippet()
        if entry is None or not self._staff:
            return False
        return self.open_script(entry.path)

    def delete_snippet_file(self, path):
        """Delete the snippet file *path* and refresh the drawer."""
        os.remove(path)
        self.refresh_functions()

    def delete_snippet(self):
        entry = self._current_user_snippet()
        if entry is None or not self._staff:
            return False
        if QMessageBox.question(
                self, "Delete snippet", f'Delete the snippet "{entry.title}"?\n\n{entry.path}',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        try:
            self.delete_snippet_file(entry.path)
        except OSError as e:
            QMessageBox.warning(self, "Delete snippet", f"Could not delete it:\n{e}")
            return False
        return True

    # ── running ─────────────────────────────────────────────────────────────
    def is_running(self):
        return self._process is not None

    def _server_address(self):
        client = getattr(self.controller, "client", None)
        host = getattr(client, "server_address", None)
        port = getattr(client, "command_port", None)
        if host and port:
            if host in ("*", "0.0.0.0", "::"):
                host = "127.0.0.1"
            return host, int(port)
        address = connection.server_address()
        return address.host, address.port

    def run_script(self):
        """Save the script, check its syntax and run it.  True if it started."""
        if not self._staff or self.is_running():
            return False
        if (self._path is None or self.has_unsaved_changes()) and not self.save_script():
            return False
        error = lib.check_syntax(self.editor.toPlainText(), self._path)
        if error:
            line, col, msg = error
            self._append(f"SyntaxError: {msg} (line {line}). Not run.\n", "err")
            self.editor.goto(line, col)
            return False

        self._endpoint = self._server_address()
        program, args = lib.runner_command(self._path)
        env = QProcessEnvironment()
        for k, v in lib.script_environment(os.environ, *self._endpoint).items():
            env.insert(k, v)

        p = QProcess(self)
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(os.path.dirname(self._path))
        p.readyReadStandardOutput.connect(lambda: self._read(p, "out"))
        p.readyReadStandardError.connect(lambda: self._read(p, "err"))
        p.finished.connect(self._on_finished)
        p.errorOccurred.connect(self._on_process_error)
        self._process = p
        self._run_path = self._path
        self._stop_requested = self._abort_requested = False
        self._line_buf = {"out": "", "err": ""}
        self._run_started = time.monotonic()

        host, port = self._endpoint
        self._append(f"▶ {os.path.basename(self._path)}  ·  {time.strftime('%H:%M:%S')}"
                     f"  ·  server {host}:{port}\n", "head")
        p.start(program, args)
        self._set_state("running")
        self._elapsed_timer.start()
        self._update_elapsed()
        self.run_state_changed.emit(True)
        return True

    def stop_script(self, escalate=True):
        """Stop: SIGINT, so the script cancels its scan and exits.  Called again
        while stopping it aborts, unless *escalate* is False (then a repeat is a
        no-op — what the Acquisition tab's Cancel uses)."""
        if not self.is_running():
            return
        if self._stop_requested:
            if escalate:
                self.abort_script()
            return
        pid = self._process.processId()
        if not pid:
            self.abort_script()
            return
        self._stop_requested = True
        try:
            os.kill(pid, signal.SIGINT)
        except OSError as e:
            self._append(f"Could not signal the script ({e}); aborting.\n", "info")
            self.abort_script()
            return
        self._append("Stop requested: interrupting the script…\n", "info")
        self._set_state("stopping")

    def abort_script(self):
        """Kill the script and cancel whatever scan the server is running."""
        if not self.is_running():
            return
        self._abort_requested = True
        self._append("Aborting: killing the script and cancelling the scan…\n", "info")
        self._process.kill()
        self._cancel_on_server()

    def _cancel_on_server(self):
        host, port = self._endpoint or self._server_address()

        def work():
            try:
                from pystxmcontrol.controller.scripter import scripter
                s = scripter(host, port, timeout=5000)
                try:
                    cancelled = s.cancel()
                finally:
                    s.sock.close(linger=0)
                msg = ("Cancelled the running scan on the server." if cancelled
                       else "No scan was running on the server.")
            except Exception as e:
                msg = f"Could not cancel the scan on the server: {e}"
            self._cancel_result.emit(msg)

        threading.Thread(target=work, name="script-abort-cancel", daemon=True).start()

    def _read(self, process, stream):
        data = (process.readAllStandardOutput() if stream == "out"
                else process.readAllStandardError())
        text = bytes(data).decode("utf-8", errors="replace")
        if not text:
            return
        self._append(text, stream)
        buf = self._line_buf[stream] + text
        *lines, self._line_buf[stream] = buf.split("\n")
        for line in lines:
            self._scan_line(line)

    def _scan_line(self, line):
        path = lib.scan_finished_file(line)
        if path:
            self.scan_file_finished.emit(path)
        request = lib.logbook_request(line)
        if request is not None:
            self._add_logbook_entry(request)

    def _add_logbook_entry(self, request):
        """Add a script's ``S.log(...)`` entry to the open logbook.  Problems are
        reported in the output pane; the script itself carries on regardless."""
        if "error" in request:
            self._append(f"Logbook: {request['error']}; not added.\n", "err")
            return
        model = self.logbook_model
        if model is None:
            self._append("Logbook: not available (no server connection); "
                         "entry not added.\n", "err")
            return
        if not getattr(model, "folder", None):
            self._append("Logbook: no logbook is open (Agent tab → New/Open); "
                         "entry not added.\n", "err")
            return
        qimg, meta, error = logbook_snapshot(request["attach"], request["file"])
        if error:
            self._append(f"Logbook: {error}; entry added without the image.\n", "err")
        try:
            model.add(snap_qimage=qimg, meta=meta, text=request["text"],
                      author="script")
        except Exception as e:
            self._append(f"Logbook: could not add the entry: {e}\n", "err")
            return
        what = f" with {meta['filename']}" if qimg is not None else ""
        self._append(f"Logbook: entry added to {os.path.basename(model.folder)}"
                     f"{what}.\n", "info")

    def _on_finished(self, exit_code, exit_status):
        p = self._process
        if p is None:
            return
        self._read(p, "out")
        self._read(p, "err")
        for stream in ("out", "err"):
            if self._line_buf[stream]:
                self._scan_line(self._line_buf[stream])
                self._line_buf[stream] = ""
        crashed = exit_status == QProcess.CrashExit
        state, text = lib.describe_exit(exit_code, crashed, self._abort_requested)
        self._finish(state, text)

    def _on_process_error(self, error):
        if error == QProcess.FailedToStart and self._process is not None:
            self._append(f"Could not start Python: {self._process.errorString()}\n", "err")
            self._finish("failed", "Failed to start")

    def _finish(self, state, text):
        p, self._process = self._process, None
        if p is not None:
            p.deleteLater()
        self._elapsed_timer.stop()
        elapsed = self._fmt_elapsed()
        self._append(f"■ {text}  ·  {elapsed}\n\n", "head" if state == "finished" else "err"
                     if state == "failed" else "info")
        self._set_state(state)
        self.run_state_changed.emit(False)
        self.script_finished.emit(state, text)

    # ── state, output ───────────────────────────────────────────────────────
    def _set_state(self, state):
        self._state = state
        color, text = _STATE_STYLE[state]
        self.state_label.setText(f"●  {text.upper()}")
        self.state_label.setStyleSheet(
            f"color:{color}; background:{C['well']}; border:1px solid {C['border']};"
            "border-radius:5px; padding:5px 10px;")
        self._update_buttons()

    def _update_buttons(self):
        running = self.is_running()
        self.run_btn.setEnabled(self._staff and not running)
        self.stop_btn.setEnabled(running)
        self.stop_btn.setText("✕  Abort" if running and self._stop_requested else "■  Stop")
        self.stop_btn.setToolTip("Kill the script and cancel the scan" if self._stop_requested
                                 else "Interrupt the script; it cancels its scan and exits")

    def _fmt_elapsed(self):
        if self._run_started is None:
            return ""
        s = int(time.monotonic() - self._run_started)
        return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else \
            f"{s // 60:02d}:{s % 60:02d}"

    def _update_elapsed(self):
        self.elapsed_label.setText(self._fmt_elapsed())

    def _append(self, text, kind="out"):
        cursor = self.output.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(text, self._out_formats[kind])
        sb = self.output.verticalScrollBar()
        sb.setValue(sb.maximum())

    def output_text(self):
        return self.output.toPlainText()

    # ── closing ─────────────────────────────────────────────────────────────
    def can_close(self):
        """Ask about a running script and unsaved changes.  True if closing may go on
        (a running script is aborted)."""
        if self.is_running():
            reply = QMessageBox.question(
                self, "Script running",
                "A script is still running. Abort it (and cancel its scan) and close?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply != QMessageBox.Yes:
                return False
            self.abort_script()
            if self._process is not None:
                self._process.waitForFinished(3000)
        return self._confirm_discard()

    def closeEvent(self, event):
        if self._standalone and not self.can_close():
            event.ignore()
            return
        super().closeEvent(event)


# ════════════════════════════════════════════════════════════════════════════
#  Standalone launcher
# ════════════════════════════════════════════════════════════════════════════
def main():
    from PySide6.QtWidgets import QApplication
    from pystxmcontrol.gui.dashboard.server_dialog import ensure_server_known
    from PySide6.QtGui import QIcon
    args = connection.take_server_option()
    app = QApplication(sys.argv[:1] + args)
    icon = os.path.join(_ICONS_DIR, "pystxmcontrol_icon.png")
    if os.path.isfile(icon):
        app.setWindowIcon(QIcon(icon))
    app.setApplicationName("STXM Control — Scripts")
    ensure_server_known()
    connection.fetch_config()       # the scripts folder is the server's setting
    w = ScriptApp()
    w.setWindowTitle("STXM Scripts")
    w.resize(1600, 1000)
    w.show()
    if args and os.path.isfile(args[0]):
        w.open_script(args[0])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
