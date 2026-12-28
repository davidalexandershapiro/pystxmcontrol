"""The Qt-free rules behind the dashboard's Scripts tab."""

import ast
import os

import pytest

from pystxmcontrol.gui.dashboard import script_library as lib
from pystxmcontrol.controller.script_runner import EXIT_INTERRUPTED


class TestScriptsFolder:

    def test_unset_or_blank_is_none(self):
        assert lib.scripts_dir({}) is None
        assert lib.scripts_dir({"gui": {}}) is None
        assert lib.scripts_dir({"gui": {"scripts_dir": "  "}}) is None

    def test_user_folder_is_expanded(self):
        assert lib.scripts_dir({"gui": {"scripts_dir": "~/stxm"}}) == \
            os.path.join(os.path.expanduser("~"), "stxm")

    def test_lists_only_visible_python_files_sorted(self, tmp_path):
        for name in ("b.py", "A.py", ".hidden.py", "notes.txt"):
            (tmp_path / name).write_text("")
        (tmp_path / "dir.py").mkdir()
        assert [os.path.basename(p) for p in lib.list_scripts(str(tmp_path))] == \
            ["A.py", "b.py"]

    def test_missing_folder_lists_nothing(self, tmp_path):
        assert lib.list_scripts(str(tmp_path / "nope")) == []
        assert lib.list_scripts(None) == []

    def test_templates_ship_and_compile(self):
        templates = lib.list_templates()
        assert templates, "the example scripts should ship with the package"
        for path in templates:
            with open(path) as f:
                assert lib.check_syntax(f.read(), path) is None, path


class TestSubfolders:

    def test_lists_visible_folders_sorted(self, tmp_path):
        for name in ("b", "A", ".git", "__pycache__", "snippets", "agent"):
            (tmp_path / name).mkdir()
        (tmp_path / "file.py").write_text("")
        names = lambda ex=(): [os.path.basename(p) for p in lib.list_subfolders(str(tmp_path), ex)]
        assert names() == ["A", "agent", "b", "snippets"]
        assert names(("snippets", "agent")) == ["A", "b"]

    def test_missing_folder(self, tmp_path):
        assert lib.list_subfolders(str(tmp_path / "nope")) == []
        assert lib.list_subfolders(None) == []

    def test_snippets_and_agent_are_hidden_only_at_the_top(self, tmp_path):
        root = str(tmp_path)
        assert set(lib.drawer_excluded(root, root)) == {"snippets", "agent"}
        assert lib.drawer_excluded(str(tmp_path / "tomo"), root) == ()
        assert lib.drawer_excluded(root, None) == ()


class TestLaunching:

    def test_endpoint_from_config(self):
        cfg = {"server": {"stxm_address": "10.1.2.3", "command_port": 5555}}
        assert lib.server_endpoint(cfg) == ("10.1.2.3", 5555)

    def test_wildcard_bind_maps_to_loopback(self):
        assert lib.server_endpoint({"server": {"stxm_address": "*",
                                               "command_port": 9999}}) == ("127.0.0.1", 9999)

    def test_endpoint_defaults(self):
        assert lib.server_endpoint({}) == ("127.0.0.1", 9999)

    def test_runner_command(self, tmp_path):
        script = tmp_path / "s.py"
        program, args = lib.runner_command(str(script), python="/py")
        assert program == "/py"
        assert args == ["-u", "-m", "pystxmcontrol.controller.script_runner", str(script)]

    def test_environment_points_the_scripter_at_the_server(self):
        env = lib.script_environment({"PATH": "/bin"}, "10.0.0.1", 7000)
        assert env["PATH"] == "/bin"
        assert env["PYSTXM_HOST"] == "10.0.0.1"
        assert env["PYSTXM_PORT"] == "7000"
        assert env["PYTHONUNBUFFERED"] == "1"
        assert env["PYSTXM_LOGBOOK"] == "1"

    @pytest.mark.parametrize("code, crashed, abort, state", [
        (0, False, False, "finished"),
        (EXIT_INTERRUPTED, False, False, "stopped"),
        (1, False, False, "failed"),
        (3, False, False, "failed"),
        (9, True, False, "failed"),
        (9, True, True, "aborted"),
        (0, False, True, "aborted"),
    ])
    def test_describe_exit(self, code, crashed, abort, state):
        assert lib.describe_exit(code, crashed, abort)[0] == state

    def test_check_syntax(self):
        assert lib.check_syntax("x = 1\n") is None
        line, _col, msg = lib.check_syntax("x = 1\nif x\n    pass\n")
        assert line == 2 and msg

    def test_scan_finished_file(self):
        assert lib.scan_finished_file("Scan finished: /data/a_001.nxs (12 s)\n") == \
            "/data/a_001.nxs"
        assert lib.scan_finished_file("Scan finished: b.nxs") == "b.nxs"
        assert lib.scan_finished_file("Scan started: Image -> b.nxs") is None
        assert lib.scan_finished_file("print('Scan finished: x')") is None

    def test_logbook_request(self):
        assert lib.logbook_request('@@LOGBOOK {"text": "hi", "attach": "none"}\n') == \
            {"text": "hi", "attach": "none", "file": None}
        assert lib.logbook_request(
            '@@LOGBOOK {"text": "s", "attach": "scan", "file": "/d/a.stxm"}') == \
            {"text": "s", "attach": "scan", "file": "/d/a.stxm"}
        assert lib.logbook_request("Scan finished: b.nxs") is None
        for bad in ('@@LOGBOOK {nope', '@@LOGBOOK {"text": ""}',
                    '@@LOGBOOK {"text": "x", "attach": "pdf"}',
                    '@@LOGBOOK {"text": "x", "attach": "file"}', '@@LOGBOOK [1]'):
            assert "error" in lib.logbook_request(bad), bad


class TestFunctionsDrawer:

    def test_every_public_scripter_method_is_offered(self):
        from pystxmcontrol.controller.scripter import scripter
        public = [n for n, f in vars(scripter).items()
                  if not n.startswith("_") and callable(f)]
        assert [e.title for e in lib.scripter_functions()] == public

    def test_snippets_are_valid_python(self):
        entries = (lib.scripter_functions() + lib.convenience_snippets()
                   + lib.motor_entries({"SampleX": {}}, {"SampleX": 1.5}))
        for e in entries:
            ast.parse(e.snippet)   # raises on a broken snippet
            assert e.doc, e.key

    def test_generated_calls_fill_required_arguments(self):
        move = next(e for e in lib.scripter_functions() if e.title == "move_motor")
        assert move.snippet == 'S.move_motor("", 0.0)'

    def test_scan_definition_snippet_round_trips(self):
        definition = {"scan_type": "Image", "x_center": 12.5, "x_points": 80,
                      "energy_start": 700.0, "energy_stop": 710.0, "energy_points": 11,
                      "dwell": 2.0, "sample_description": "cells"}
        snippet = lib.scan_definition_snippet(definition, "from a test")
        call = ast.parse(snippet).body[0].value
        kwargs = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
        for key, value in definition.items():
            assert kwargs[key] == value
        assert snippet.startswith("# Scan definition from a test")

    def test_scan_definition_snippet_keeps_energy_regions(self):
        regions = [{"start": 690.0, "stop": 700.0, "n_energies": 5, "dwell": 1.0},
                   {"start": 700.5, "stop": 710.0, "n_energies": 20, "dwell": 3.0}]
        snippet = lib.scan_definition_snippet({"energy_regions": regions})
        call = ast.parse(snippet).body[0].value
        kwargs = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
        assert kwargs["energy_regions"] == regions
        assert "energy_start" not in kwargs

    def test_scan_definition_snippet_is_accepted_by_update_scan(self):
        from unittest.mock import MagicMock, patch
        with patch("pystxmcontrol.controller.scripter.zmq.Context") as ctx:
            ctx.return_value.socket.return_value = MagicMock()
            from pystxmcontrol.controller.scripter import scripter
            S = scripter()
            exec(lib.scan_definition_snippet({"x_range": 3.0}), {"S": S})
            assert S.scan["x_range"] == 3.0

    def test_motor_entries_skip_status_and_use_positions(self):
        entries = lib.motor_entries({"SampleX": {}, "status": {}, "Energy": {}},
                                    {"SampleX": 1.25})
        assert [e.title for e in entries] == ["SampleX", "Energy"]
        assert entries[0].snippet == 'S.move_motor("SampleX", 1.25)'
        assert entries[1].snippet == 'S.move_motor("Energy", 0.0)'

    def test_rotation_imaging_offers_every_public_function(self):
        import inspect
        from pystxmcontrol.utils.rotation import imaging
        public = [n for n, f in vars(imaging).items()
                  if not n.startswith("_") and inspect.isfunction(f)
                  and f.__module__ == imaging.__name__]
        entries = lib.rotation_imaging_functions()
        assert [e.title for e in entries] == ["import"] + public
        assert entries[0].snippet == "from pystxmcontrol.utils.rotation import imaging"
        for e in entries:
            ast.parse(e.snippet)
            assert e.doc, e.key
            assert e.group == lib.IMAGING_GROUP

    def test_rotation_imaging_calls_name_required_arguments(self):
        by_title = {e.title: e for e in lib.rotation_imaging_functions()}
        assert by_title["cc_shift"].snippet == \
            "dy, dx, confidence = imaging.cc_shift(ref, mov)"
        assert by_title["center_mask"].snippet == \
            "mask = imaging.center_mask(image, threshold)"

    def test_rotation_orbit_offers_every_public_function(self):
        import inspect
        from pystxmcontrol.utils.rotation import orbit
        public = [n for n, f in vars(orbit).items()
                  if not n.startswith("_") and inspect.isfunction(f)
                  and f.__module__ == orbit.__name__]
        entries = lib.rotation_orbit_functions()
        assert [e.title for e in entries] == (["import"] + public + [
            "fit.predict", "fit.predict_sigma", "fit.model_sigma", "fit.summary"])
        assert len({e.key for e in entries}) == len(entries)
        assert "asdict" not in public   # imported from dataclasses, not orbit's own
        for e in entries:
            ast.parse(e.snippet)
            assert e.doc, e.key
            assert e.group == lib.ORBIT_GROUP
        by_title = {e.title: e for e in entries}
        assert by_title["fit_from_anchors"].snippet == \
            "fit = orbit.fit_from_anchors(angles, Y, X, Z, GY)"
        assert by_title["fit.predict_sigma"].snippet == \
            "sigma_y, sigma_z = fit.predict_sigma(angles)"
        assert by_title["fit.predict_sigma"].signature == "fit.predict_sigma(angles)"
        assert by_title["fit.summary"].snippet == "summary = fit.summary()"

    def test_indent_snippet(self):
        assert lib.indent_snippet("for x in y:\n    f(x)\n\ng()", "    ") == \
            "for x in y:\n        f(x)\n\n    g()"


def test_reflow_doc_joins_prose_and_keeps_lists():
    doc = ("Move motor and\nreturn the reply.\n\n"
           "Fields:\n\n* scan_type: a scan\n  type from the config\n* dwell: ms\n\n"
           ":param host: server\n:param port: port")
    assert lib.reflow_doc(doc) == (
        "Move motor and return the reply.\n\n"
        "Fields:\n\n* scan_type: a scan\n  type from the config\n* dwell: ms\n\n"
        ":param host: server\n:param port: port")


class TestUserSnippets:

    @pytest.mark.parametrize("text, description, code", [
        ('"""Tilt to zero."""\nS.move_motor("CoarseR", 0.0)\n',
         "Tilt to zero.", 'S.move_motor("CoarseR", 0.0)'),
        ('"""\n    Two\n    lines\n"""\n\nx = 1\n', "Two\nlines", "x = 1"),
        ("# A comment\n# header\n\nfor i in range(2):\n    S.stxm_scan()\n\n",
         "A comment header", "for i in range(2):\n    S.stxm_scan()"),
        ("plain = 1\n", "", "plain = 1"),
        ("    S.stxm_scan()\n", "", "    S.stxm_scan()"),   # a fragment: kept as is
    ])
    def test_parse(self, text, description, code):
        assert lib.parse_snippet(text) == (description, code)

    def test_file_text_round_trips(self):
        code = "for e in (700.0, 710.0):\n    S.stxm_scan()"
        text = lib.snippet_file_text(code + "\n\n", 'Says """hi"""')
        assert lib.parse_snippet(text) == ("Says '''hi'''", code)
        assert lib.parse_snippet(lib.snippet_file_text(code)) == ("", code)

    @pytest.mark.parametrize("title, name", [
        ("Rotate & scan!", "Rotate_scan.py"), ("energy-loop", "energy-loop.py"),
        ("  my snippet  ", "my_snippet.py"), ("***", None), ("", None)])
    def test_filename(self, title, name):
        assert lib.snippet_filename(title) == name

    def test_lists_the_folder(self, tmp_path):
        (tmp_path / "go_home.py").write_text('"""Park the stage."""\nS.move_motor("SampleX", 0.0)\n')
        (tmp_path / "notes.txt").write_text("x")
        [e] = lib.user_snippets(str(tmp_path))
        assert (e.title, e.group, e.snippet) == ("go home", lib.USER_GROUP,
                                                 'S.move_motor("SampleX", 0.0)')
        assert e.doc.startswith("Park the stage.") and e.path.endswith("go_home.py")
        assert lib.user_snippets(None) == [] and lib.user_snippets(str(tmp_path / "x")) == []

    def test_snippets_folder_is_under_the_scripts_folder(self):
        assert lib.snippets_dir({"gui": {"scripts_dir": "/data/scripts"}}) == \
            os.path.join("/data/scripts", "snippets")
        assert lib.snippets_dir({}) is None

    def test_folder_signature_changes_with_contents(self, tmp_path):
        before = lib.folder_signature(str(tmp_path))
        f = tmp_path / "a.py"
        f.write_text("1")
        added = lib.folder_signature(str(tmp_path))
        assert added != before
        os.utime(f, (1, 1))
        assert lib.folder_signature(str(tmp_path)) != added
