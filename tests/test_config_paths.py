"""Where the configuration is found, and that creating it never loses anything."""

import os

import pytest

from pystxmcontrol import config_paths as cp


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine with no configuration: (standard folder, folder used up to 1.1)."""
    monkeypatch.delenv(cp.CFG_DIR_ENV, raising=False)
    monkeypatch.setattr(cp, "system_dir", lambda: str(tmp_path / "etc"))
    monkeypatch.setattr(cp, "legacy_dir", lambda: str(tmp_path / "old"))
    return tmp_path / "etc", tmp_path / "old"


def fill(folder, **files):
    folder.mkdir(exist_ok=True)
    for name in cp.REQUIRED:
        (folder / name).write_text(files.get(name.split(".")[0], "{}"))


def test_search_order(machine, monkeypatch, tmp_path):
    new, old = machine
    assert cp.config_dir() == str(new)          # nothing anywhere: where to create it
    fill(old)
    new.mkdir()                                  # created by an admin but still empty
    assert cp.config_dir() == str(old)
    fill(new)
    assert cp.config_dir() == str(new)
    monkeypatch.setenv(cp.CFG_DIR_ENV, str(tmp_path / "typo"))
    assert cp.config_dir() == str(tmp_path / "typo")
    monkeypatch.setenv(cp.CFG_DIR_ENV, "  ")
    assert cp.config_dir() == str(new)


def test_init_carries_the_old_config_over_and_keeps_it(machine):
    new, old = machine
    fill(old, motor="site motors")
    (old / "energy_presets").mkdir()
    (old / "energy_presets" / "C.json").write_text("carbon")
    (old / "log.txt").write_text("noise")
    cp.init_config(report=lambda _: None)
    assert (new / "motor.json").read_text() == "site motors"
    assert (new / "energy_presets" / "C.json").read_text() == "carbon"
    assert (new / "xeryon_default.txt").exists()          # filled from the templates
    assert not (new / "log.txt").exists()
    assert (old / "motor.json").read_text() == "site motors"


def test_init_never_overwrites(machine):
    new, old = machine
    fill(new, motor="live")
    fill(old, motor="stale")
    cp.init_config(report=lambda _: None)
    assert (new / "motor.json").read_text() == "live"
    assert cp.init_config(report=lambda _: None) == []


def test_a_new_machine_gets_working_templates(machine):
    cp.init_config(report=lambda _: None)
    assert cp.check_server_config() == str(machine[0])


def test_an_incomplete_config_is_named(machine):
    fill(machine[0])
    (machine[0] / "daq.json").unlink()
    with pytest.raises(cp.ConfigError, match="daq.json"):
        cp.check_server_config()


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root can write")
def test_unwritable_folders_say_what_to_do(machine, tmp_path):
    fill(machine[0])
    (machine[0] / "motor.json").chmod(0o444)
    with pytest.raises(cp.ConfigError, match="write access"):
        cp.check_server_config()
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o555)
    with pytest.raises(cp.ConfigError, match="sudo install -d"):
        cp.init_config(target=str(locked / "stxm"))


def test_a_mistyped_source_is_refused(machine, tmp_path):
    with pytest.raises(cp.ConfigError, match="not a folder"):
        cp.init_config(source=str(tmp_path / "typo"))
    assert not machine[0].exists()


def test_upgrade_guard(machine, monkeypatch, tmp_path):
    new, old = machine
    monkeypatch.setattr(cp.sysconfig, "get_path", lambda _: str(tmp_path / "site"))
    info = tmp_path / "site" / "pystxmcontrol-1.1.1.dist-info"
    info.mkdir(parents=True)
    fill(old)
    (info / "RECORD").write_text("pystxmcontrol/version.py,,\n")
    assert cp.unmigrated_config() is None                  # pip doesn't own the files
    (info / "RECORD").write_text("../../../pystxmcontrol_cfg/main.json,,\n")
    assert cp.unmigrated_config() == str(old)
    fill(new)
    assert cp.unmigrated_config() is None                  # already copied
