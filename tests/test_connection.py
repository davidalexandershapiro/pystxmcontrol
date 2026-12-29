"""Which server a client connects to, and where its settings come from."""

import json

import pytest

from pystxmcontrol import connection as cn


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    for name in (cn.HOST_ENV, cn.PORT_ENV, cn.MAIN_JSON_ENV):
        monkeypatch.setenv(name, "")          # set, so use_server's change is undone
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "user"))
    monkeypatch.setenv("PYSTXM_CFG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(cn, "_server_config", {})


def local_server(tmp_path, address, port):
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "main.json").write_text(json.dumps(
        {"server": {"stxm_address": address, "command_port": port}}))


def test_order_of_preference(tmp_path, monkeypatch):
    assert cn.server_address() == cn.ServerAddress("127.0.0.1", 9999, "default")
    local_server(tmp_path, "10.0.0.1", 1001)
    assert cn.server_address() == cn.ServerAddress("10.0.0.1", 1001, "this machine")
    cn.save_server(cn.parse_address("beamline:1002"))
    assert cn.server_address() == cn.ServerAddress("beamline", 1002, "saved")
    mounted = tmp_path / "mounted.json"
    mounted.write_text('{"server": {"stxm_address": "container", "command_port": 1003}}')
    monkeypatch.setenv(cn.MAIN_JSON_ENV, str(mounted))
    assert cn.server_address() == cn.ServerAddress("container", 1003, "main.json")
    cn.use_server(cn.parse_address("override:1004"))
    assert cn.server_address() == cn.ServerAddress("override", 1004, "environment")


@pytest.mark.parametrize("bind", ["*", "0.0.0.0", "::"])
def test_a_wildcard_bind_address_maps_to_loopback(tmp_path, bind):
    local_server(tmp_path, bind, 9999)
    assert cn.server_address().host == "127.0.0.1"


@pytest.mark.parametrize("text, host, port", [
    ("stxm", "stxm", 9999), (" stxm:12 ", "stxm", 12), ("tcp://10.0.0.1:12", "10.0.0.1", 12),
    ("[fe80::1]:12", "fe80::1", 12), ("fe80::1", "fe80::1", 9999)])
def test_parsing(text, host, port):
    address = cn.parse_address(text)
    assert (address.host, address.port) == (host, port)
    assert cn.parse_address(str(address)) == address


@pytest.mark.parametrize("text", ["", ":9999", "stxm:x", "stxm:0", "stxm:70000", "a b",
                                  "http://stxm/"])
def test_bad_addresses_are_refused(text):
    with pytest.raises(ValueError):
        cn.parse_address(text)


def test_a_damaged_saved_file_is_ignored():
    cn.save_server(cn.parse_address("beamline"))
    with open(cn.saved_address_file(), "w") as f:
        f.write("{not json")
    assert cn.server_address().source == "default"


def test_the_servers_config_replaces_the_local_one(tmp_path):
    assert cn.main_config() == {}
    local_server(tmp_path, "10.0.0.1", 1)
    assert cn.main_config()["server"]["stxm_address"] == "10.0.0.1"
    cn.remember_config({"server": {"name": "Nanosurveyor"}})
    assert cn.main_config() == {"server": {"name": "Nanosurveyor"}}


def test_the_client_needs_no_config_file(monkeypatch):
    """The data port comes from the server's reply."""
    client_mod = pytest.importorskip("pystxmcontrol.controller.client")
    monkeypatch.setattr(client_mod.stxm_client, "send_message", lambda self, m, timeout_ms=None: {
        "data": ({}, {}, {}, {}, {"server": {"stxm_data_port": 4242, "name": "X"}})})
    started = []
    monkeypatch.setattr(client_mod.stxm_client, "start_monitors",
                        lambda self, address, port: started.append((address, port)))
    cn.use_server(cn.parse_address("127.0.0.1:4241"))
    client = client_mod.stxm_client()
    assert (client.server_address, client.command_port, client.data_port) == \
        ("127.0.0.1", 4241, 4242)
    assert started == [("127.0.0.1", 4242)]
    assert cn.main_config()["server"]["name"] == "X"
    client.command_sock.close()


def test_a_standalone_app_asks_the_server_for_its_settings(monkeypatch):
    replies = iter([{"status": True, "data": {"gui": {"scripts_dir": "/s"}}}, {"status": False}])
    monkeypatch.setattr(cn, "ask", lambda address, message, timeout_ms: next(replies))
    assert cn.fetch_config() is True
    assert cn.main_config()["gui"]["scripts_dir"] == "/s"
    assert cn.fetch_config() is False                 # an older server: keep what we have
    assert cn.main_config()["gui"]["scripts_dir"] == "/s"

    def silent(*a, **k):
        raise TimeoutError
    monkeypatch.setattr(cn, "ask", silent)
    assert cn.fetch_config() is False


def test_the_first_start_asks_only_when_nothing_is_known(monkeypatch):
    dialog = pytest.importorskip("pystxmcontrol.gui.dashboard.server_dialog")
    asked = []
    monkeypatch.setattr(dialog, "ask_for_server", lambda: asked.append(1) or
                        (cn.parse_address("beamline:12"), True))
    monkeypatch.setattr(dialog, "server_answers", lambda a: True)
    dialog.ensure_server_known()
    assert not asked                                  # one is running right here
    monkeypatch.setattr(dialog, "server_answers", lambda a: False)
    dialog.ensure_server_known()
    assert asked == [1] and str(cn.server_address()) == "beamline:12"
    dialog.ensure_server_known()
    assert asked == [1]                               # known now, so not asked again


def test_the_server_and_the_scripts_folder_are_saved_side_by_side(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv(cn.HOST_ENV, raising=False)
    assert cn.saved_scripts_dir() is None
    cn.save_scripts_dir("/my/scripts")
    cn.save_server(cn.parse_address("beamline:1002"))
    assert cn.saved_scripts_dir() == "/my/scripts"
    cn.save_scripts_dir(None)
    assert cn.saved_scripts_dir() is None
    assert str(cn.server_address()) == "beamline:1002"
