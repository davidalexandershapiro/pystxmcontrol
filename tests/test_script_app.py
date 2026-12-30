"""The Scripts tab widget, headless: staff gating, the drawers, and real script runs
through QProcess (finish, syntax error, Stop, Abort)."""

import os
import signal
import sys
import time
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pystxmcontrol.gui.dashboard import script_app as sa  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def folder(tmp_path, monkeypatch):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    cfg = {"gui": {"scripts_dir": str(scripts)},
           "server": {"stxm_address": "127.0.0.1", "command_port": 1}}
    monkeypatch.setattr(sa, "runtime_main_config", lambda: cfg)
    # The launched script imports from this checkout, not an installed copy.
    monkeypatch.setenv("PYTHONPATH", REPO + os.pathsep + os.environ.get("PYTHONPATH", ""))
    return scripts


def _app(qapp, staff=True, **kw):
    controller = SimpleNamespace(client=SimpleNamespace(
        motorInfo={"SampleX": {}, "CoarseR": {}}, currentMotorPositions={"CoarseR": 12.0}))
    return sa.ScriptApp(controller=controller, staff=staff, **kw)


def _wait(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _open(app, folder, source, name="s.py"):
    path = folder / name
    path.write_text(source)
    assert app.open_script(str(path))
    return path


def _tree_items(app, parent=None):
    tree = app.scripts_tree
    kids = ([tree.topLevelItem(i) for i in range(tree.topLevelItemCount())] if parent is None
            else [parent.child(i) for i in range(parent.childCount())])
    for k in kids:
        yield k
        yield from _tree_items(app, k)


def _tree_texts(app):
    """Every row of the scripts tree, depth first (open or not)."""
    return [i.text(0) for i in _tree_items(app)]


def _tree_item(app, text):
    return next(i for i in _tree_items(app) if i.text(0) == text)


def _finished(app):
    result = []
    app.script_finished.connect(lambda state, text: result.append(state))
    return result


class TestStaffGating:

    def test_user_mode_is_read_only(self, qapp, folder):
        app = _app(qapp, staff=False)
        assert app.editor.isReadOnly()
        assert not app.run_btn.isEnabled()
        assert not app.banner.isHidden()
        assert app.insert_entry("snippet.energy_loop") is False
        assert app.run_script() is False

    def test_staff_mode_allows_editing_and_running(self, qapp, folder):
        app = _app(qapp, staff=False)
        app.set_staff(True)
        assert not app.editor.isReadOnly()
        assert app.run_btn.isEnabled()
        assert app.banner.isHidden()


class TestDrawers:

    def test_scripts_drawer_lists_folder_and_examples(self, qapp, folder):
        (folder / "mine.py").write_text("print(1)\n")
        app = _app(qapp)
        texts = _tree_texts(app)
        assert "mine.py" in texts
        assert "image_scan.py" in texts
        assert texts.index("mine.py") < texts.index("EXAMPLES")

    def test_example_opens_as_an_untitled_copy(self, qapp, folder):
        app = _app(qapp)
        from pystxmcontrol.gui.dashboard import script_library as lib
        template = lib.list_templates()[0]
        assert app.open_template(template)
        assert app._path is None
        assert "example copy" in app.file_label.text()
        assert not app.has_unsaved_changes()

    def test_functions_drawer_has_motors_from_the_controller(self, qapp, folder):
        app = _app(qapp)
        assert app._entries["motor.CoarseR"].snippet == 'S.move_motor("CoarseR", 12.0)'
        assert "scripter.stxm_scan" in app._entries

    def test_insert_keeps_indentation(self, qapp, folder):
        app = _app(qapp)
        app.editor.setPlainText("for i in range(2):\n    ")
        app.editor.moveCursor(sa.QTextCursor.End)
        assert app.insert_entry("motor.CoarseR")
        assert app.editor.toPlainText() == 'for i in range(2):\n    S.move_motor("CoarseR", 12.0)'

    def test_insert_mid_line_goes_on_a_new_line(self, qapp, folder):
        app = _app(qapp)
        app.editor.setPlainText("    x = 1")
        app.editor.moveCursor(sa.QTextCursor.End)
        app.insert_entry("snippet.run_scan")
        assert app.editor.toPlainText() == \
            "    x = 1\n    file_name = S.stxm_scan()\n    print(file_name)"

    def test_scan_definition_comes_from_the_provider_at_insert_time(self, qapp, folder):
        current = {"x_range": 2.0}
        app = _app(qapp, scan_definition_provider=lambda: dict(current))
        app.editor.setPlainText("")
        current["x_range"] = 7.5           # changed after the drawer was built
        app.insert_entry("snippet.scan_definition")
        text = app.editor.toPlainText()
        assert "x_range=7.5" in text and "from the Acquisition tab" in text


class TestEditorShortcuts:
    """Real key presses, so the shortcuts' wiring is covered too."""

    TEXT = "scan = 1\nx = 2\nScan = 3\nprint(scan)\n"

    def _shown(self, qapp, staff=True, text=TEXT):
        app = _app(qapp, staff=staff)
        app.show()
        app.activateWindow()
        assert QTest.qWaitForWindowActive(app)
        app.editor.setPlainText(text)
        app.editor.setFocus()
        return app

    def _find(self, app, text):
        QTest.keyClick(app.editor, Qt.Key_F, Qt.ControlModifier)
        assert app.find_bar.isVisible()
        app.find_bar.field.setText(text)

    def _at(self, app):
        c = app.editor.textCursor()
        return c.blockNumber() + 1, c.selectedText(), app.find_bar.count_label.text()

    def test_comment_toggles_the_selected_lines(self, qapp, folder):
        text = "def f():\n    a = 1\n\n    b = 2\n"
        app = self._shown(qapp, text=text)
        app.editor.selectAll()
        QTest.keyClick(app.editor, Qt.Key_Slash, Qt.ControlModifier)
        assert app.editor.toPlainText() == "# def f():\n    # a = 1\n\n    # b = 2\n"
        QTest.keyClick(app.editor, Qt.Key_Slash, Qt.ControlModifier)
        assert app.editor.toPlainText() == text

    def test_find_steps_through_matches_and_wraps(self, qapp, folder):
        app = self._shown(qapp)
        self._find(app, "scan")
        field = app.find_bar.field
        assert self._at(app) == (1, "scan", "1 of 3")
        QTest.keyClick(field, Qt.Key_Return)
        assert self._at(app) == (3, "Scan", "2 of 3")
        QTest.keyClick(field, Qt.Key_F3)
        assert self._at(app) == (4, "scan", "3 of 3")
        QTest.keyClick(field, Qt.Key_Return)
        assert self._at(app) == (1, "scan", "1 of 3")
        QTest.keyClick(field, Qt.Key_Return, Qt.ShiftModifier)
        assert self._at(app) == (4, "scan", "3 of 3")
        assert app.editor.toPlainText() == self.TEXT

    def test_match_case_and_no_matches(self, qapp, folder):
        app = self._shown(qapp)
        self._find(app, "Scan")
        app.find_bar.case_box.setChecked(True)
        assert self._at(app) == (3, "Scan", "1 of 1")
        app.find_bar.field.setText("nothing")
        assert app.find_bar.count_label.text() == "No matches"

    def test_find_starts_with_the_selection(self, qapp, folder):
        app = self._shown(qapp)
        app.editor.setTextCursor(app.editor.document().find("print"))
        QTest.keyClick(app.editor, Qt.Key_F, Qt.ControlModifier)
        assert app.find_bar.field.text() == "print"
        assert self._at(app) == (4, "print", "1 of 1")

    def test_matches_follow_edits_until_the_bar_closes(self, qapp, folder):
        app = self._shown(qapp)
        self._find(app, "scan")
        app.editor.appendPlainText("scan")
        assert len(app.editor.extraSelections()) == 5      # current line + 4 matches
        QTest.keyClick(app.find_bar.field, Qt.Key_Escape)
        assert app.find_bar.isHidden()
        assert app.editor.hasFocus()
        assert len(app.editor.extraSelections()) == 1

    def test_find_works_in_user_mode(self, qapp, folder):
        app = self._shown(qapp, staff=False)
        self._find(app, "print")
        assert self._at(app) == (4, "print", "1 of 1")


class TestRunning:

    def test_a_script_runs_and_reports_its_scans(self, qapp, folder):
        app = _app(qapp)
        _open(app, folder, "import os\n"
                           "print('host', os.environ['PYSTXM_HOST'], os.environ['PYSTXM_PORT'])\n"
                           "print('Scan finished: /data/x_001.nxs (3 s)')\n")
        files, done = [], _finished(app)
        app.scan_file_finished.connect(files.append)
        states = []
        app.run_state_changed.connect(states.append)
        assert app.run_script()
        assert _wait(lambda: done)
        assert done == ["finished"]
        assert files == ["/data/x_001.nxs"]
        assert states == [True, False]
        assert "host 127.0.0.1 1" in app.output_text()
        assert not app.is_running() and app.run_btn.isEnabled()

    def test_a_failing_script_reports_failed(self, qapp, folder):
        app = _app(qapp)
        _open(app, folder, "raise RuntimeError('motor fault')\n")
        done = _finished(app)
        app.run_script()
        assert _wait(lambda: done)
        assert done == ["failed"]
        assert "RuntimeError: motor fault" in app.output_text()

    def test_a_syntax_error_is_not_run(self, qapp, folder):
        app = _app(qapp)
        _open(app, folder, "x = 1\nif x\n    pass\n")
        assert app.run_script() is False
        assert "SyntaxError" in app.output_text()
        assert app.editor.textCursor().blockNumber() == 1
        assert not app.is_running()

    def test_run_saves_unsaved_edits_first(self, qapp, folder):
        app = _app(qapp)
        path = _open(app, folder, "print('old')\n")
        cursor = app.editor.textCursor()
        cursor.select(sa.QTextCursor.Document)
        cursor.insertText("print('new')\n")       # an edit, as typing would make
        assert app.has_unsaved_changes()
        done = _finished(app)
        app.run_script()
        assert _wait(lambda: done)
        assert path.read_text() == "print('new')\n"
        assert "new" in app.output_text()

    @pytest.mark.skipif(sys.platform == "win32", reason="Stop uses SIGINT")
    def test_stop_interrupts_the_script(self, qapp, folder):
        app = _app(qapp)
        _open(app, folder, "import time\nprint('ready', flush=True)\ntime.sleep(30)\n")
        done = _finished(app)
        # Launch the way a backgrounded dashboard would: with SIGINT ignored, which
        # the child inherits.  Stop must still work.
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            app.run_script()
        finally:
            signal.signal(signal.SIGINT, previous)
        assert _wait(lambda: "ready" in app.output_text())
        app.stop_script()
        assert app.stop_btn.text().endswith("Abort")
        assert _wait(lambda: done)
        assert done == ["stopped"]
        assert "KeyboardInterrupt" in app.output_text()

    @pytest.mark.skipif(sys.platform == "win32", reason="Stop uses SIGINT")
    def test_second_stop_aborts_a_script_that_ignores_the_interrupt(self, qapp, folder):
        app = _app(qapp)
        cancels = []
        app._cancel_on_server = lambda: cancels.append(True)
        _open(app, folder, "import time\n"
                           "print('ready', flush=True)\n"
                           "while True:\n"
                           "    try:\n"
                           "        time.sleep(30)\n"
                           "    except KeyboardInterrupt:\n"
                           "        print('ignoring', flush=True)\n")
        done = _finished(app)
        app.run_script()
        assert _wait(lambda: "ready" in app.output_text())
        app.stop_script()
        assert _wait(lambda: "ignoring" in app.output_text())
        assert app.is_running()
        app.stop_script(escalate=False)    # a repeat from Acquisition's Cancel: no-op
        _wait(lambda: False, timeout=0.3)
        assert app.is_running()
        app.stop_script()                  # now labelled Abort
        assert _wait(lambda: done)
        assert done == ["aborted"]
        assert cancels == [True]


class TestScriptsTray:
    """Regression: on macOS, re-adding the watched folder on every refresh fired
    directoryChanged, which refreshed again — the list was rebuilt ~65 times a
    second, so a click landed on an item that was deleted a moment later."""

    def test_folder_events_do_not_rebuild_an_unchanged_list(self, qapp, folder):
        # The real trigger (a busy folder, Finder metadata) isn't reproducible in a
        # temp dir, so fire the watcher's signal directly, in a burst.
        (folder / "mine.py").write_text("print(1)\n")
        app = _app(qapp)
        assert app._watcher.directories()
        rebuilds = []
        clear = app.scripts_tree.clear
        app.scripts_tree.clear = lambda: (rebuilds.append(1), clear())
        for _ in range(50):
            app._watcher.directoryChanged.emit(str(folder))
        _wait(lambda: False, timeout=0.6)
        assert rebuilds == []

    def test_double_click_opens_a_script(self, qapp, folder):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        (folder / "mine.py").write_text("print('from the tray')\n")
        app = _app(qapp)
        app.resize(1200, 700)
        app.show()
        _wait(lambda: False, timeout=0.5)
        lst = app.scripts_tree
        item = _tree_item(app, "mine.py")
        pos = lst.visualItemRect(item).center()
        # A real double-click is a click then a double-click event (Qt 6's
        # mouseDClick alone does not emit itemDoubleClicked).
        QTest.mouseClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
        QTest.mouseDClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
        assert app.editor.toPlainText() == "print('from the tray')\n"
        assert app.file_label.text().startswith("mine.py")

    def test_a_new_file_appears_and_the_selection_survives(self, qapp, folder):
        (folder / "a.py").write_text("")
        app = _app(qapp)
        lst = app.scripts_tree
        lst.setCurrentItem(_tree_item(app, "a.py"))
        (folder / "b.py").write_text("")
        assert _wait(lambda: "b.py" in _tree_texts(app), timeout=5.0)
        assert lst.currentItem().text(0) == "a.py"


class TestUserSnippets:

    def _group(self, app, name):
        for i in range(app.func_tree.topLevelItemCount()):
            top = app.func_tree.topLevelItem(i)
            if top.text(0) == name:
                return [top.child(j).text(0) for j in range(top.childCount())]
        raise AssertionError(name)

    def test_my_snippets_comes_first_with_a_hint_when_empty(self, qapp, folder):
        app = _app(qapp)
        assert app.func_tree.topLevelItem(0).text(0) == "My snippets"
        assert self._group(app, "My snippets") == ["(select code, then New snippet…)"]

    def test_save_insert_edit_delete(self, qapp, folder):
        app = _app(qapp)
        path = app.save_snippet("Go home", 'S.move_motor("SampleX", 0.0)', "Park the stage.")
        assert path == str(folder / "snippets" / "Go_home.py")
        assert self._group(app, "My snippets") == ["Go home"]
        assert app.edit_snippet_btn.isEnabled() and app.delete_snippet_btn.isEnabled()

        app.editor.setPlainText("for i in range(2):\n    ")
        app.editor.moveCursor(sa.QTextCursor.End)
        app.insert_entry(f"user:{path}")
        assert app.editor.toPlainText() == 'for i in range(2):\n    S.move_motor("SampleX", 0.0)'
        app.editor.document().setModified(False)

        assert app.edit_snippet()
        assert app._path == path
        cursor = app.editor.textCursor()
        cursor.select(sa.QTextCursor.Document)
        cursor.insertText('"""Park both."""\nS.move_motor("SampleY", 0.0)\n')
        assert app.save_script()
        assert app._entries[f"user:{path}"].snippet == 'S.move_motor("SampleY", 0.0)'

        app.delete_snippet_file(path)
        assert not os.path.exists(path)
        assert self._group(app, "My snippets") == ["(select code, then New snippet…)"]

    def test_existing_snippet_is_not_overwritten_silently(self, qapp, folder):
        app = _app(qapp)
        app.save_snippet("x", "a = 1")
        with pytest.raises(FileExistsError):
            app.save_snippet("x", "a = 2")
        app.save_snippet("x", "a = 2", overwrite=True)
        assert app._entries[f"user:{folder / 'snippets' / 'x.py'}"].snippet == "a = 2"

    def test_bad_name_or_empty_code_is_refused(self, qapp, folder):
        app = _app(qapp)
        with pytest.raises(ValueError):
            app.save_snippet("***", "a = 1")
        with pytest.raises(ValueError):
            app.save_snippet("ok", "   ")

    def test_selection_is_whole_lines_dedented(self, qapp, folder):
        app = _app(qapp)
        app.editor.setPlainText("def f():\n    for i in x:\n        g(i)\n    done()\n")
        cursor = app.editor.textCursor()
        cursor.setPosition(len("def f():\n    for"))           # part-way into line 2
        cursor.setPosition(len("def f():\n    for i in x:\n        g("),
                           sa.QTextCursor.KeepAnchor)
        app.editor.setTextCursor(cursor)
        assert app.selected_code() == "for i in x:\n    g(i)"

    def test_user_mode_cannot_manage_snippets(self, qapp, folder):
        app = _app(qapp)
        path = app.save_snippet("x", "a = 1")
        app.set_staff(False)
        app._select_entry(f"user:{path}")
        assert not app.new_snippet_btn.isEnabled()
        assert not app.edit_snippet_btn.isEnabled()
        assert not app.delete_snippet_btn.isEnabled()
        assert app.edit_snippet() is False and app.delete_snippet() is False

    def test_a_file_added_outside_the_app_appears(self, qapp, folder):
        app = _app(qapp)
        app.save_snippet("first", "a = 1")              # creates and watches the folder
        (folder / "snippets" / "from_outside.py").write_text("b = 2\n")
        assert _wait(lambda: "from outside" in self._group(app, "My snippets"), timeout=5.0)

    def test_no_scripts_folder_disables_new_snippet(self, qapp, monkeypatch):
        monkeypatch.setattr(sa, "runtime_main_config", lambda: {})
        app = _app(qapp)
        assert not app.new_snippet_btn.isEnabled()
        assert self._group(app, "My snippets") == ["(choose a scripts folder first)"]


class TestChoosingTheFolder:
    @pytest.fixture(autouse=True)
    def own_settings(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
        monkeypatch.setenv("APPDATA", str(tmp_path / "settings"))

    def _names(self, app):
        return [i.text(0) for i in _tree_items(app)]

    def test_the_choice_replaces_the_servers_folder_and_is_remembered(
            self, qapp, folder, tmp_path, monkeypatch):
        (folder / "servers.py").write_text("")
        mine = tmp_path / "mine"
        (mine / "snippets").mkdir(parents=True)
        (mine / "local.py").write_text("")
        (mine / "snippets" / "my_bit.py").write_text("a = 1")
        app = _app(qapp)
        assert "servers.py" in self._names(app) and app.server_folder_btn.isHidden()
        monkeypatch.setattr(sa.QFileDialog, "getExistingDirectory", lambda *a: str(mine))
        assert app.choose_scripts_folder()
        for each in (app, _app(qapp)):                          # now, and after a restart
            assert "local.py" in self._names(each) and "servers.py" not in self._names(each)
            assert each.snippets_folder() == str(mine / "snippets")
            assert each.agent_drafts_folder() == str(mine / "agent")
            assert not each.server_folder_btn.isHidden()
        assert app.set_scripts_folder(None)
        assert "servers.py" in self._names(app) and app.server_folder_btn.isHidden()

    def test_works_when_the_server_names_no_folder(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setattr(sa, "runtime_main_config", lambda: {})
        app = _app(qapp)
        assert not app.new_snippet_btn.isEnabled()
        app.set_scripts_folder(str(tmp_path))
        assert app.new_snippet_btn.isEnabled()

    def test_cancelling_changes_nothing(self, qapp, folder, monkeypatch):
        app = _app(qapp)
        monkeypatch.setattr(sa.QFileDialog, "getExistingDirectory", lambda *a: "")
        assert app.choose_scripts_folder() is False
        assert app.scripts_folder() == str(folder)

    def test_a_folder_that_is_not_on_this_computer_is_explained(self, qapp, monkeypatch):
        monkeypatch.setattr(sa, "runtime_main_config",
                            lambda: {"gui": {"scripts_dir": "/home/someone/scripts"}})
        app = _app(qapp)
        assert "not on this computer" in app.folder_label.text()
        assert not app.choose_folder_btn.isHidden()


class TestAgentDrafts:

    def _draft(self, folder, name="tilt.py", text="print('draft')\n"):
        drafts = folder / "agent"
        drafts.mkdir(exist_ok=True)
        path = drafts / name
        path.write_text(text)
        return path

    def _listed(self, app):
        return _tree_texts(app)

    def test_drafts_section_only_when_there_are_drafts(self, qapp, folder):
        app = _app(qapp)
        assert "AGENT DRAFTS" not in self._listed(app)
        self._draft(folder)
        app.refresh_scripts(force=True)
        listed = self._listed(app)
        assert listed.index("AGENT DRAFTS") < listed.index("tilt.py") < listed.index("EXAMPLES")

    def test_new_draft_opens_in_a_clean_editor(self, qapp, folder):
        app = _app(qapp)
        path = self._draft(folder)
        assert app.show_agent_draft(str(path), "A tilt series.")
        assert app.editor.toPlainText() == "print('draft')\n"
        assert app.scripts_tree.currentItem().text(0) == "tilt.py"
        assert "A tilt series." in app.output_text()

    def test_unsaved_edits_are_not_replaced(self, qapp, folder):
        app = _app(qapp)
        app.editor.insertPlainText("my work in progress\n")
        path = self._draft(folder)
        assert not app.show_agent_draft(str(path))
        assert "my work in progress" in app.editor.toPlainText()
        assert "unsaved changes" in app.output_text()
        assert app.scripts_tree.currentItem().text(0) == "tilt.py"


class TestSubfolders:

    def _layout(self, folder):
        (folder / "top.py").write_text("print('top')\n")
        (folder / "tomo" / "2026").mkdir(parents=True)
        (folder / "tomo" / "tilt.py").write_text("print('tilt')\n")
        (folder / "tomo" / "2026" / "dec.py").write_text("print('dec')\n")
        (folder / "empty").mkdir()
        (folder / "snippets").mkdir()
        (folder / "snippets" / "snip.py").write_text("x = 1\n")
        (folder / "__pycache__").mkdir()

    def test_folders_come_first_and_load_when_opened(self, qapp, folder):
        self._layout(folder)
        app = _app(qapp)
        texts = _tree_texts(app)
        assert texts[:4] == ["FOLDER", "empty/", "tomo/", "top.py"]
        assert "snippets/" not in texts and "__pycache__/" not in texts
        assert "tilt.py" not in texts                    # not listed until opened
        tomo = _tree_item(app, "tomo/")
        tomo.setExpanded(True)
        assert [tomo.child(i).text(0) for i in range(tomo.childCount())] == ["2026/", "tilt.py"]
        empty = _tree_item(app, "empty/")
        empty.setExpanded(True)
        assert empty.child(0).text(0) == "(empty)"

    def test_open_folders_survive_a_rebuild_and_are_watched(self, qapp, folder):
        self._layout(folder)
        app = _app(qapp)
        _tree_item(app, "tomo/").setExpanded(True)
        _tree_item(app, "2026/").setExpanded(True)
        watched = {os.path.normpath(p) for p in app._watcher.directories()}
        assert os.path.normpath(str(folder / "tomo" / "2026")) in watched
        (folder / "tomo" / "2026" / "new.py").write_text("")
        assert _wait(lambda: "new.py" in _tree_texts(app), timeout=5.0)
        assert _tree_item(app, "2026/").isExpanded()
        assert _tree_item(app, "tomo/").isExpanded()

    def test_collapsing_closes_the_folders_inside(self, qapp, folder):
        self._layout(folder)
        app = _app(qapp)
        _tree_item(app, "tomo/").setExpanded(True)
        _tree_item(app, "2026/").setExpanded(True)
        _tree_item(app, "tomo/").setExpanded(False)
        assert app._expanded == set()
        app.refresh_scripts(force=True)
        assert not _tree_item(app, "tomo/").isExpanded()

    def test_double_click_opens_a_script_in_a_subfolder(self, qapp, folder):
        self._layout(folder)
        app = _app(qapp)
        _tree_item(app, "tomo/").setExpanded(True)
        app._open_list_item(_tree_item(app, "tilt.py"))
        assert app.editor.toPlainText() == "print('tilt')\n"
        app._open_list_item(_tree_item(app, "2026/"))     # a folder opens nothing
        assert app.editor.toPlainText() == "print('tilt')\n"

    def test_select_script_opens_the_folders_above_it(self, qapp, folder):
        self._layout(folder)
        app = _app(qapp)
        assert app._select_script(str(folder / "tomo" / "2026" / "dec.py"))
        assert app.scripts_tree.currentItem().text(0) == "dec.py"
        assert _tree_item(app, "tomo/").isExpanded()

    def test_save_as_starts_in_the_selected_folder(self, qapp, folder):
        self._layout(folder)
        app = _app(qapp)
        assert app.save_as_folder() == str(folder)       # nothing selected
        _tree_item(app, "tomo/").setExpanded(True)
        app.scripts_tree.setCurrentItem(_tree_item(app, "2026/"))
        assert app.save_as_folder() == os.path.normpath(str(folder / "tomo" / "2026"))
        app.scripts_tree.setCurrentItem(_tree_item(app, "tilt.py"))
        assert app.save_as_folder() == os.path.normpath(str(folder / "tomo"))
        app.scripts_tree.setCurrentItem(_tree_item(app, "image_scan.py"))   # an example
        assert app.save_as_folder() == str(folder)
        # An open file saves beside itself...
        app.open_script(str(folder / "top.py"))
        assert app.save_as_folder() == str(folder)
        # ...except an agent draft, which is being moved out of agent/.
        (folder / "agent").mkdir()
        (folder / "agent" / "d.py").write_text("")
        app.refresh_scripts(force=True)
        app.open_script(str(folder / "agent" / "d.py"))
        app.scripts_tree.setCurrentItem(_tree_item(app, "d.py"))
        assert app.save_as_folder() == str(folder)


class TestLogbook:
    """A script's S.log(...) lands in the shared logbook (author "script")."""

    def _model(self, tmp_path):
        from pystxmcontrol.gui.models.logbook_model import LogbookModel
        book = tmp_path / "book"
        book.mkdir()
        return LogbookModel(str(book))

    def _run(self, app, folder, source):
        _open(app, folder, source)
        done = _finished(app)
        assert app.run_script()
        assert _wait(lambda: done)
        return done

    def test_a_script_adds_text_and_image_entries(self, qapp, folder, tmp_path):
        from PySide6.QtGui import QImage
        png = tmp_path / "plot.png"
        img = QImage(8, 6, QImage.Format_RGB32)
        img.fill(0xff336699)
        img.save(str(png))
        model = self._model(tmp_path)
        app = _app(qapp, logbook_model=model)
        done = self._run(app, folder,
                         "from pystxmcontrol.controller.scripter import scripter\n"
                         "S = scripter.__new__(scripter)   # no server needed to log\n"
                         "S.last_scan_file = None\n"
                         "S.log('series **done**')\n"
                         f"S.log('the plot', attach='file', file={str(png)!r})\n")
        assert done == ["finished"]
        entries = model.entries
        assert [(e["author"], e["text"]) for e in entries] == \
            [("script", "series **done**"), ("script", "the plot")]
        assert entries[0]["snap_file"] == ""
        assert entries[1]["snap_file"] and entries[1]["image_file"] == "plot.png"
        assert "Logbook: entry added to book with plot.png" in app.output_text()

    def test_a_bad_attachment_still_logs_the_text(self, qapp, folder, tmp_path):
        model = self._model(tmp_path)
        app = _app(qapp, logbook_model=model)
        app._scan_line('@@LOGBOOK {"text": "t", "attach": "scan", '
                       '"file": "/no/such/scan.stxm"}')
        assert [e["text"] for e in model.entries] == ["t"]
        assert model.entries[0]["snap_file"] == ""
        assert "no scan file" in app.output_text()

    def test_no_open_logbook_is_reported_not_raised(self, qapp, folder):
        from pystxmcontrol.gui.models.logbook_model import LogbookModel
        app = _app(qapp, logbook_model=LogbookModel())
        app._scan_line('@@LOGBOOK {"text": "t", "attach": "none"}')
        assert "no logbook is open" in app.output_text()

    def test_scan_snapshot_renders_a_stxm_file(self, monkeypatch, tmp_path):
        import numpy as np
        scan = tmp_path / "a_001.stxm"
        scan.write_bytes(b"")
        import pystxmcontrol.gui.data_browser_widget as dbw
        monkeypatch.setattr(dbw, "_load_preview",
                            lambda p: (np.arange(12.0).reshape(3, 4), "Image", "", 1.0))
        qimg, meta, err = sa.logbook_snapshot("scan", str(scan))
        assert err == "" and (qimg.width(), qimg.height()) == (4, 3)
        assert meta == {"filename": "a_001.stxm", "scan_type": "Image"}
