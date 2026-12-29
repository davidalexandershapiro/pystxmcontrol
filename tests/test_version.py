"""Version reporting: where the version comes from, and that it reaches the
dashboard and the data files (see ``pystxmcontrol.version``)."""

import json
import shutil
import subprocess

import h5py
import pytest

from pystxmcontrol import version

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

A = {"version": "v1.1.0", "commit": "a" * 40, "dirty": False, "source": "git"}
B = {"version": "v1.2.0", "commit": "b" * 40, "dirty": False, "source": "git"}


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def clone(tmp_path):
    """A repository holding a package directory, one commit, no tags."""
    package = tmp_path / "clone" / "pystxmcontrol"
    package.mkdir(parents=True)
    (package / "code.py").write_text("x = 1\n")
    git(package.parent, "init", "-q")
    git(package.parent, "add", ".")
    git(package.parent, "commit", "-qm", "first")
    return package


@needs_git
class TestGitInfo:
    def test_a_tagged_commit_is_the_release(self, clone):
        git(clone.parent, "tag", "-a", "v1.1.0", "-m", "r")
        info = version.git_info(str(clone))
        assert info["version"] == "v1.1.0"
        assert info["dirty"] is False
        assert len(info["commit"]) == 40

    def test_local_edits_are_flagged(self, clone):
        git(clone.parent, "tag", "-a", "v1.1.0", "-m", "r")
        (clone / "code.py").write_text("x = 2\n")
        info = version.git_info(str(clone))
        assert (info["version"], info["dirty"]) == ("v1.1.0-dirty", True)

    def test_files_rewritten_by_pip_are_not_local_edits(self, clone):
        egg = clone.parent / "pystxmcontrol.egg-info"
        egg.mkdir()
        (egg / "PKG-INFO").write_text("Version: 1.0\n")
        git(clone.parent, "add", ".")
        git(clone.parent, "commit", "-qm", "egg")
        git(clone.parent, "tag", "-a", "v1.1.0", "-m", "r")
        (egg / "PKG-INFO").write_text("Version: 1.1\n")
        assert version.git_info(str(clone))["version"] == "v1.1.0"

    def test_commits_after_the_release_are_counted(self, clone):
        git(clone.parent, "tag", "-a", "v1.1.0", "-m", "r")
        git(clone.parent, "commit", "-qm", "next", "--allow-empty")
        assert version.git_info(str(clone))["version"].startswith("v1.1.0-1-g")

    def test_without_tags_the_commit_is_still_named(self, clone):
        info = version.git_info(str(clone))
        assert info["commit"].startswith(info["version"])

    def test_a_tag_that_is_not_a_release_is_ignored(self, clone):
        git(clone.parent, "tag", "-a", "beamtime-june", "-m", "r")
        assert "beamtime" not in version.git_info(str(clone))["version"]

    def test_another_repository_around_the_install_is_not_ours(self, clone):
        installed = clone.parent / "env" / "site-packages" / "pystxmcontrol"
        installed.mkdir(parents=True)
        assert version.git_info(str(installed)) is None


def test_git_missing_is_not_an_error(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("PATH", "")
    assert version.git_info(str(tmp_path / "pystxmcontrol")) is None


@pytest.mark.parametrize("text", ["", "[]", "{}", "not json"])
def test_an_unusable_stamp_is_ignored(tmp_path, text):
    (tmp_path / version.STAMP_NAME).write_text(text)
    assert version._stamp_info(str(tmp_path)) is None


def test_the_build_stamp_is_read(tmp_path):
    (tmp_path / version.STAMP_NAME).write_text(json.dumps(A))
    assert version._stamp_info(str(tmp_path)) == {**A, "source": "build"}


def test_same_version():
    assert version.same_version(A, dict(A))
    assert not version.same_version(A, B)
    assert not version.same_version(A, {**A, "dirty": True})
    # The same commit described differently (tags not fetched on one machine).
    assert version.same_version(A, {**A, "version": "aaaaaaa"})
    # Without a commit on both sides only the names can be compared.
    assert version.same_version(A, {**A, "commit": None})


def test_data_files_name_the_software(tmp_path, monkeypatch):
    from pystxmcontrol.utils import writeNX
    monkeypatch.setattr(writeNX, "version_info", lambda: dict(A))
    path = tmp_path / "scan.stxm"
    region = {"xStart": 0, "xStop": 1, "xPoints": 3, "xStep": .5, "xRange": 1, "xCenter": .5,
              "yStart": 0, "yStop": 1, "yPoints": 2, "yStep": 1, "yRange": 1, "yCenter": .5,
              "zStart": 0, "zStop": 0, "zPoints": 1, "zStep": 0, "zRange": 0, "zCenter": 0}
    scan = {"file_name": str(path), "scan_type": "Image", "proposal": "p",
            "experimenters": "e", "sample": "s", "source_type": "t",
            "source_name": "n", "source_probe": "x-ray", "comment": "", "nx_file_version": 3,
            "x_motor": "SampleX", "y_motor": "SampleY", "energy_motor": "Energy",
            "scan_regions": {"Region1": region}, "daq_list": ["default"],
            "energy_regions": {"EnergyRegion1": {"start": 700, "stop": 700, "step": 1,
                                                 "n_energies": 1, "dwell": 1}}}
    writeNX.stxm(scan).close()
    with h5py.File(path) as f:
        program = f["entry0/program_name"]
        assert program[()] == b"pystxmcontrol"
        assert program.attrs["version"] == b"v1.1.0"
        assert program.attrs["commit"] == b"a" * 40
        assert f["entry0/version"][()] == 3      # still the file format's version


class TestDashboard:
    @pytest.fixture
    def win(self, dashboard):
        dashboard._gui_version = dict(A)
        dashboard.logged = []
        dashboard._log_activity = lambda text, level="info": dashboard.logged.append(text)
        return dashboard

    def test_matching_versions(self, win):
        win._on_server_version(dict(A))
        assert win.version_label.text() == "GUI v1.1.0  ·  server v1.1.0"
        assert "different" not in win.version_label.toolTip()
        assert not win.logged

    def test_a_mismatch_is_announced(self, win):
        win._on_server_version(dict(B))
        assert "server v1.2.0" in win.version_label.text()
        assert "different" in win.version_label.toolTip()
        assert len(win.logged) == 1

    def test_a_server_without_version_reporting(self, win):
        win._on_server_version({})
        assert "version not reported" in win.version_label.text()
        assert len(win.logged) == 1

    def test_before_any_server_answers(self, win):
        win._show_versions(None)
        assert win.version_label.text() == "GUI v1.1.0  ·  server not connected"
