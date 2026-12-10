"""The scripting guide and script checker the agents write scripts with."""

import json

import pytest

from pystxmcontrol.controller import script_authoring as sa
from pystxmcontrol.gui.dashboard import script_library as lib

HEADER = ("from pystxmcontrol.controller.scripter import scripter\n"
          "S = scripter()\n")

INST = sa.Instrument(
    motors={"status": "ok",
            "CoarseR": {"minValue": -70.0, "maxValue": 70.0, "unit": "deg"},
            "SampleX": {"minValue": -50.0, "maxValue": 50.0, "unit": "um"},
            "SampleY": {"minValue": -50.0, "maxValue": 50.0},
            "Energy": {"minValue": 200.0, "maxValue": 2500.0, "unit": "eV"},
            "POLARIZATION": {}, "OSA_Z": {}},
    scan_types=["Image", "Focus", "Line Spectrum"],
    daqs=["default", "CCD"])


def check(body, inst=INST):
    return sa.check_script(HEADER + body, inst)


def messages(result):
    return [i.message for i in result.errors]


class TestChecker:

    def test_shipped_examples_are_clean(self):
        for path in lib.list_templates():
            with open(path) as f:
                result = sa.check_script(f.read(), INST)
            assert result.ok, (path, sa.format_check(result))

    def test_syntax_error(self):
        result = check("for x in [1, 2]\n    pass\n")
        assert not result.ok and "SyntaxError" in messages(result)[0]
        assert result.errors[0].line == 3

    def test_unknown_method_suggests_the_right_one(self):
        result = check("S.stxm_scn()\n")
        assert messages(result) == ["S.stxm_scn does not exist. Did you mean 'stxm_scan'?"]
        assert result.errors[0].line == 3

    def test_old_meta_api_is_explained(self):
        result = check("meta = {}\nS.stxm_scan(meta)\n")
        assert "old API" in messages(result)[0]

    def test_update_scan_fields_and_values(self):
        result = check('S.update_scan(x_rnge=5.0, dwell="fast")\n')
        msgs = messages(result)
        assert any("no field 'x_rnge'" in m and "'x_range'" in m for m in msgs)
        assert any("dwell" in m for m in msgs)

    def test_update_scan_checks_names_against_the_config(self):
        result = check('S.update_scan(scan_type="Imag", x_motor="SampleZ", '
                       'daq_list=["defalt"])\n')
        msgs = " ".join(messages(result))
        assert "scan_type 'Imag'" in msgs and "'Image'" in msgs
        assert "x_motor 'SampleZ'" in msgs
        assert "detector 'defalt'" in msgs

    def test_unknown_motor_and_detector(self):
        result = check('S.move_motor("POLARISATION", 1)\nS.read_daq("ccd", 10)\n')
        msgs = messages(result)
        assert "Unknown motor 'POLARISATION'" in msgs[0]
        assert "Unknown detector 'ccd'" in msgs[1]

    def test_forbidden_motor(self):
        assert "OSA_Z" in messages(check('S.move_motor("OSA_Z", 0.0)\n'))[0]

    def test_literal_and_computed_targets_against_limits(self):
        result = check('E0 = 700.0\nS.move_motor("Energy", E0 - 600)\n'
                       'S.move_motor("SampleX", 10.0)\n')
        assert messages(result) == ["Energy target 100 is outside its limits [200.0, 2500.0]."]

    def test_tilt_series_overrunning_the_limit(self):
        result = check("import numpy as np\n"
                       "for angle in np.linspace(-80.0, 60.0, 15):\n"
                       '    S.move_motor("CoarseR", float(angle))\n'
                       "    S.stxm_scan()\n")
        assert messages(result) == ["CoarseR target -80 is outside its limits [-70.0, 70.0]."]
        assert result.scans == 1 and result.moves == 1

    def test_loop_over_range_and_literals(self):
        result = check("for i in range(5):\n"
                       '    S.move_motor("SampleX", 20.0 * i)\n')
        assert messages(result) == ["SampleX target 60 is outside its limits [-50.0, 50.0].",
                                    "SampleX target 80 is outside its limits [-50.0, 50.0]."]

    def test_unknown_values_are_not_guessed(self):
        result = check("import random\n"
                       "x = random.uniform(-100, 100)\n"
                       'S.move_motor("SampleX", x)\n'
                       "def go(pos):\n"
                       '    S.move_motor("SampleX", pos)\n'
                       "go(500.0)\n")
        assert result.ok, sa.format_check(result)

    def test_reassignment_forgets_the_old_value(self):
        result = check("x = 500.0\nx = float(input())\n"
                       'S.move_motor("SampleX", x)\n')
        assert result.ok

    def test_wrong_argument_count(self):
        assert "missing a required argument: 'pos'" in messages(check('S.move_motor("SampleX")\n'))[0]

    def test_helper_functions_are_checked(self):
        result = check("from pystxmcontrol.utils.rotation import imaging, orbit\n"
                       "od = imaging.od_imag(counts)\n"
                       "dy, dx, c = imaging.cc_shift(ref)\n"
                       "fit = orbit.fit_from_anchors(a, Y, X, Z, GY)\n")
        msgs = messages(result)
        assert "imaging.od_imag does not exist. Did you mean 'od_image'?" in msgs
        assert any("cc_shift" in m and "'mov'" in m for m in msgs)
        assert len(msgs) == 2

    def test_bad_import(self):
        result = check("from pystxmcontrol.utils.rotation import imagng\n")
        assert "imagng" in messages(result)[0]
        result = check("import pystxmcontrol.utils.rotaton\n")
        assert "cannot be imported" in messages(result)[0]

    def test_without_config_names_are_not_judged(self):
        result = check('S.move_motor("Anything", 1e9)\nS.update_scan(scan_type="X")\n',
                       sa.Instrument())
        assert result.ok
        assert not check('S.move_motor("OSA_Z", 0)\n', sa.Instrument()).ok

    def test_scripter_never_created_is_a_warning(self):
        result = sa.check_script('S.move_motor("OSA_Z", 0)\n', INST)
        assert result.ok and "never creates it" in result.warnings[0].message

    def test_send_is_flagged(self):
        result = check('S.send({"command": "getStatus"})\n')
        assert result.ok and "raw server command" in result.warnings[0].message

    def test_result_dict(self):
        d = check('S.move_motor("OSA_Z", 0)\n').as_dict()
        assert d["ok"] is False and d["errors"][0]["line"] == 3
        assert d["move_motor_calls"] == 1 and d["scan_calls"] == 0


class TestGuide:

    def test_overview_has_rules_api_fields_and_instrument(self):
        g = sa.scripting_guide(INST)
        assert "S = scripter()" in g
        assert "S.move_motor(axis: str, pos: float)" in g
        assert "energy_regions" in g
        assert "CoarseR [-70.0, 70.0] deg" in g
        assert "OSA_Z" in g and "DO NOT MOVE" in g
        assert "Line Spectrum" in g and "CCD" in g
        assert "status" not in g.split("INSTRUMENT")[1].split("MORE")[0]

    def test_overview_without_config_says_so(self):
        assert "configuration unavailable" in sa.scripting_guide(sa.Instrument())

    def test_sections(self):
        assert "Run the working scan definition" in sa.scripting_guide(INST, "scripter")
        helpers = sa.scripting_guide(INST, "helpers")
        assert "from pystxmcontrol.utils.rotation import imaging" in helpers
        assert "fit.predict_sigma" in helpers
        assert "rotation_series.py" in sa.scripting_guide(INST, "examples")
        assert "Energy loop" in sa.scripting_guide(INST, "snippets")
        all_ = sa.scripting_guide(INST, "all")
        assert "HOW TO WRITE" in all_ and "EXAMPLE SCRIPTS" in all_
        with pytest.raises(ValueError):
            sa.scripting_guide(INST, "nope")

    def test_user_snippets_come_from_scripts_dir(self, tmp_path):
        (tmp_path / "snippets").mkdir()
        (tmp_path / "snippets" / "Park_sample.py").write_text(
            '"""Move the sample out of the beam."""\nS.move_motor("SampleX", 40.0)\n')
        inst = sa.Instrument(motors=INST.motors, scripts_dir=str(tmp_path))
        assert "Park sample" in sa.scripting_guide(inst)
        snippets = sa.scripting_guide(inst, "snippets")
        assert "Move the sample out of the beam." in snippets
        assert 'S.move_motor("SampleX", 40.0)' in snippets


class TestTools:
    """The ToolSet surface: both tools run without a server round trip."""

    class Client:
        motorInfo = INST.motors
        scanConfig = {t: {} for t in INST.scan_types}
        currentMotorPositions = {}
        daqConfig = {"default": {}, "CCD": {}}
        main_config = {"gui": {"scripts_dir": ""}, "lastScan": {}}

        def get_config(self):
            pass

    def toolset(self):
        from pystxmcontrol.agent_tools import ToolSet
        return ToolSet(self.Client())

    def test_check_script_tool(self):
        out = json.loads(self.toolset().check_script(HEADER + 'S.move_motor("CoarseR", 90)\n'))
        assert out["ok"] is False
        assert "outside its limits" in out["errors"][0]["message"]

    def test_guide_tool(self):
        ts = self.toolset()
        assert "CoarseR [-70.0, 70.0]" in ts.get_scripting_guide()
        assert ts.get_scripting_guide("nope").startswith("Error:")
