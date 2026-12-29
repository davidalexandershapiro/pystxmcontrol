"""The ptychography scan's CCD dwell padding comes from main.json
ptychography.ccd_dwell_pad_ms, defaulting to the old fixed 10 ms."""

import json
from pathlib import Path
from types import SimpleNamespace

from pystxmcontrol.controller.scans.derived_ptychography_image import ccd_dwell_pad_ms


def _controller(main_config):
    return SimpleNamespace(main_config=main_config)


def test_pad_read_from_config():
    assert ccd_dwell_pad_ms(_controller({"ptychography": {"ccd_dwell_pad_ms": 4}})) == 4.0


def test_pad_defaults_to_10_ms_when_unset():
    assert ccd_dwell_pad_ms(_controller({"ptychography": {"defocus": 15.0}})) == 10.0
    assert ccd_dwell_pad_ms(_controller({})) == 10.0


def test_repo_config_sets_the_pad():
    cfg = json.loads((Path(__file__).parents[1] / "pystxmcontrol" / "config_templates" / "main.json").read_text())
    assert ccd_dwell_pad_ms(_controller(cfg)) == 10.0
