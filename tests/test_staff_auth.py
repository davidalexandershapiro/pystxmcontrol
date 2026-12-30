"""Tests for the staff-mode password, held and checked by the server.

Staff mode unhides motors users should not drive by accident and unlocks editing of the
beamline parameter database, so the paths that can wrongly return True are what matter
here: no password set, a malformed salt, an empty entry.  None of them may read as a
successful login.
"""

import json
from types import SimpleNamespace

import pytest

from pystxmcontrol.controller import staff_auth as auth


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A server's controller, reached without a socket; ``sent`` records the requests."""
    path = tmp_path / "main.json"
    path.write_text(json.dumps({"server": {"command_port": 9999}}))
    s = SimpleNamespace(mainConfigFile=str(path), main_config=json.loads(path.read_text()),
                        sent=[], file=path)

    def ask(address, message, timeout_ms=None):
        s.sent.append(message)
        try:
            return {"status": True, "data": auth.handle(s, message)}
        except auth.AuthError as e:
            return {"status": False, "error": str(e)}
    monkeypatch.setattr(auth.connection, "ask", ask)
    return s


def test_right_wrong_and_empty_passwords(server):
    auth.change(None, "correct horse")
    assert auth.verify(None, "correct horse") is True
    for wrong in ("wrong", "Correct Horse", "", None):
        assert auth.verify(None, wrong) is False


def test_nothing_authenticates_when_no_password_is_set(server):
    assert auth.password_is_set(None) is False
    assert auth.verify(None, "anything") is False
    assert auth.handle(server, {"action": "verify", "hash": None}) is False
    assert auth.handle(server, {"action": "verify", "hash": ""}) is False


@pytest.mark.parametrize("broken", [
    {auth.HASH_KEY: "abc"},                              # salt missing
    {auth.SALT_KEY: "abc"},                              # hash missing
    {auth.HASH_KEY: "abc", auth.SALT_KEY: ""},           # empty salt
])
def test_half_a_credential_is_not_a_password(server, broken):
    server.main_config.update(broken)
    assert auth.password_is_set(None) is False
    assert auth.verify(None, "x") is False


def test_an_unusable_salt_is_explained(server):
    server.main_config.update({auth.HASH_KEY: "abc", auth.SALT_KEY: "not-hex"})
    with pytest.raises(auth.AuthError, match="damaged"):
        auth.verify(None, "x")


def test_changing_a_password_needs_the_current_one(server):
    auth.change(None, "first")
    for current in (None, "", "guess"):
        with pytest.raises(auth.AuthError, match="current"):
            auth.change(None, "second", current)
    assert auth.verify(None, "first")
    auth.change(None, "second", "first")
    assert auth.verify(None, "second") and not auth.verify(None, "first")


def test_neither_password_nor_stored_hash_is_sent_by_the_server(server):
    auth.change(None, "hunter2")
    assert "hunter2" not in json.dumps(server.sent)
    assert "hunter2" not in server.file.read_text()
    assert server.main_config[auth.HASH_KEY] not in json.dumps(
        auth.handle(server, {"action": "info"}))


def test_the_rest_of_main_json_survives(server):
    """Including an edit made to the file since the server read it."""
    server.file.write_text(json.dumps({"server": {"command_port": 1}, "edited": True}))
    auth.change(None, "pw")
    saved = json.loads(server.file.read_text())
    assert saved["server"] == {"command_port": 1} and saved["edited"] is True
    assert auth.has_password(saved)


@pytest.mark.parametrize("request_", [
    {"action": "set"}, {"action": "set", "hash": "zz", "salt": "zz"},
    {"action": "set", "hash": "ab", "salt": "cd"}, {"action": "nonsense"}, {}])
def test_malformed_requests_are_refused(server, request_):
    before = server.file.read_text()
    with pytest.raises(auth.AuthError):
        auth.handle(server, request_)
    assert server.file.read_text() == before


def test_each_set_uses_a_fresh_salt(server):
    auth.change(None, "same")
    first = dict(server.main_config)
    auth.change(None, "same", "same")
    assert first[auth.SALT_KEY] != server.main_config[auth.SALT_KEY]
    assert first[auth.HASH_KEY] != server.main_config[auth.HASH_KEY]


def test_the_iteration_count_is_not_lowered_by_accident():
    """A drop here would weaken every stored credential, and any change locks out the
    existing ones; make it a deliberate, visible change."""
    assert auth.HASH_ITERATIONS == 260000


def test_clients_are_never_sent_the_credential(server):
    auth.change(None, "pw")
    visible = auth.without_credential(server.main_config)
    assert visible == {"server": {"command_port": 9999}}
    assert auth.has_password(server.main_config)
