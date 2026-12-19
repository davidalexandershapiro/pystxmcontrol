import json

import pytest
import zmq
from unittest.mock import Mock, MagicMock, patch
from pystxmcontrol.controller.scripter import (scripter, ScanRejected, ScanFailed,
                                               ScanCancelled)


class TestScripterInit:
    """Test scripter initialization"""

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_scripter_initialization(self, mock_context):
        """Test that scripter initializes with correct defaults"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter(host="192.168.1.1", port=8888, timeout=3000)

        # Verify ZMQ setup
        mock_context.assert_called_once()
        mock_context.return_value.socket.assert_called_once_with(zmq.REQ)
        mock_socket.setsockopt.assert_any_call(zmq.RCVTIMEO, 3000)
        mock_socket.setsockopt.assert_any_call(zmq.SNDTIMEO, 3000)
        mock_socket.connect.assert_called_once_with("tcp://192.168.1.1:8888")

        # Verify default scan parameters
        assert s.scan["proposal"] == "BLS-000001"
        assert s.scan["experimenters"] == "Shapiro"
        assert s.scan["x_center"] == 0
        assert s.scan["x_range"] == 5
        assert s.scan["x_points"] == 50
        assert s.scan["y_center"] == 0
        assert s.scan["y_range"] == 5
        assert s.scan["y_points"] == 50
        assert s.scan["dwell"] == 0.2
        assert s.scan["autofocus"] is True
        assert s.scan["spiral"] is False

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_scripter_default_host_port(self, mock_context):
        """Test scripter with default host and port"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.connect.assert_called_once_with("tcp://127.0.0.1:9999")


class TestScripterMethods:
    """Test scripter methods"""

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_move_motor_success(self, mock_context):
        """Test successful motor move"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()
        s.MOTORS = {"SampleX": {}, "SampleY": {}}

        mock_socket.recv_pyobj.return_value = {"status": True, "data": "Motor moved"}

        result = s.move_motor(axis="SampleX", pos=10.5)

        expected_message = {"command": "moveMotor", "axis": "SampleX", "pos": 10.5}
        mock_socket.send_pyobj.assert_called_once_with(expected_message)
        assert result == {"status": True, "data": "Motor moved"}

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_move_motor_invalid_motor(self, mock_context):
        """Test motor move with invalid motor name"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()
        s.MOTORS = {"SampleX": {}, "SampleY": {}}

        # A typo must stop the script, not let it carry on at the wrong position.
        with pytest.raises(ValueError, match="Unknown motor 'InvalidMotor'"):
            s.move_motor(axis="InvalidMotor", pos=10.5)

        mock_socket.send_pyobj.assert_not_called()

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_get_config_success(self, mock_context):
        """Test successful config retrieval"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        motors = {"SampleX": {}, "SampleY": {}}
        scans = {"Image": {"driver": "line_image"}}
        positions = {"SampleX": 0, "SampleY": 0}
        daqs = {"default": {}}
        config = {"server": {"data_dir": "/data"}}

        mock_socket.recv_pyobj.return_value = {
            "data": [motors, scans, positions, daqs, config]
        }

        result = s.get_config()

        expected_message = {"command": "get_config"}
        mock_socket.send_pyobj.assert_called_once_with(expected_message)

        assert result == [motors, scans, positions, daqs, config]
        assert s.MOTORS == motors
        assert s.SCANS == scans
        assert s.POSITIONS == positions
        assert s.DAQS == daqs
        assert s.CONFIG == config

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_get_config_timeout(self, mock_context):
        """Test config retrieval with timeout"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.recv_pyobj.side_effect = zmq.Again()

        with pytest.raises(TimeoutError, match="Timeout waiting for response"):
            s.get_config()

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_get_config_zmq_error(self, mock_context):
        """Test config retrieval with ZMQ error"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.recv_pyobj.side_effect = zmq.ZMQError("Connection failed")

        with pytest.raises(ConnectionError, match="ZMQ error communicating with server"):
            s.get_config()

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_read_daq(self, mock_context):
        """Test DAQ reading"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.recv_pyobj.return_value = {"data": 12345}

        result = s.read_daq(daq="default", dwell=0.5, shutter=True)

        expected_message = {"command": "get_data", "daq": "default", "dwell": 0.5, "shutter": True}
        mock_socket.send_pyobj.assert_called_once_with(expected_message)
        assert result == 12345

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_start_monitor(self, mock_context):
        """Test starting monitor"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.recv_pyobj.return_value = {"status": True}

        result = s.start_monitor()

        expected_message = {"command": "start_monitor"}
        mock_socket.send_pyobj.assert_called_once_with(expected_message)
        assert result is True

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_stop_monitor(self, mock_context):
        """Test stopping monitor"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.recv_pyobj.return_value = {"status": True}

        result = s.stop_monitor()

        expected_message = {"command": "stop_monitor"}
        mock_socket.send_pyobj.assert_called_once_with(expected_message)
        assert result is True

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_get_motor_position(self, mock_context):
        """Test getting motor position"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()

        mock_socket.recv_pyobj.return_value = {
            'data': {'SampleX': 12.345, 'SampleY': -5.678}
        }

        result = s.get_motor_position('SampleX')

        expected_message = {"command": "getMotorPositions"}
        mock_socket.send_pyobj.assert_called_once_with(expected_message)
        assert result == 12.345


class TestScripterScanMethods:
    """Test scripter scan-related methods"""

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_stxm_scan_success(self, mock_context, mock_sleep):
        """Test successful STXM scan"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()
        s.SCANS = {"Image": {"driver": "line_image", "mode": "raster"}}

        # Mock responses
        mock_socket.recv_pyobj.side_effect = [
            {"status": True, "data": "/data/scan_001.nxs"},  # scan command response
            {"status": False},  # first getStatus (scan in progress)
            {"status": True}   # second getStatus (scan complete)
        ]

        result = s.stxm_scan()

        assert result == "/data/scan_001.nxs"
        assert mock_sleep.call_count == 2

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_stxm_scan_with_energy_list(self, mock_context, mock_sleep):
        """Test STXM scan with energy list"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()
        s.SCANS = {"Image": {"driver": "line_image", "mode": "raster"}}
        s.scan["energy_list"] = [700, 705, 710, 715]

        mock_socket.recv_pyobj.side_effect = [
            {"status": True, "data": "/data/scan_001.nxs"},
            {"status": True}
        ]

        result = s.stxm_scan()

        # The energy list is resolved into the energy region the server receives.
        # (stxm_scan used to also back-fill energy_start/stop/points onto s.scan as a
        # side effect of launching; build_server_scan derives them without mutating the
        # caller's working definition, so assert on what actually goes on the wire.)
        assert result == "/data/scan_001.nxs"
        sent = mock_socket.send_pyobj.call_args_list[0][0][0]["scan"]
        region = sent["energy_regions"]["EnergyRegion1"]
        assert region["start"] == 700
        assert region["stop"] == 715
        assert region["n_energies"] == 4
        assert sent["energy_list"] == [700, 705, 710, 715]

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_stxm_scan_failure(self, mock_context):
        """Test STXM scan failure"""
        mock_socket = MagicMock()
        mock_context.return_value.socket.return_value = mock_socket

        s = scripter()
        s.SCANS = {"Image": {"driver": "line_image", "mode": "raster"}}

        mock_socket.recv_pyobj.return_value = {"status": False}

        with pytest.raises(ScanRejected):
            s.stxm_scan()


def _scripter_with(mock_context, replies=None):
    """A scripter on a mocked socket; *replies* feeds recv_pyobj in order."""
    sock = MagicMock()
    mock_context.return_value.socket.return_value = sock
    if replies is not None:
        sock.recv_pyobj.side_effect = replies
    return scripter(), sock


def _sent(sock):
    return [c[0][0] for c in sock.send_pyobj.call_args_list]


CONFIG = [{"SampleX": {}, "SampleY": {}, "CoarseR": {}},
          {"Image": {"driver": "linear_image", "mode": "continuousLine"},
           "Ptychography Image": {"driver": "ptychography_grid", "mode": "ptychographyGrid"}},
          {"SampleX": 0.0}, {"default": {}}, {"server": {}}]


class TestScripterConnection:

    @patch.dict('os.environ', {"PYSTXM_HOST": "10.0.0.5", "PYSTXM_PORT": "7777"})
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_host_and_port_default_from_the_environment(self, mock_context):
        _s, sock = _scripter_with(mock_context)
        sock.connect.assert_called_once_with("tcp://10.0.0.5:7777")

    @patch.dict('os.environ', {"PYSTXM_HOST": "10.0.0.5", "PYSTXM_PORT": "7777"})
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_explicit_host_and_port_beat_the_environment(self, mock_context):
        sock = MagicMock()
        mock_context.return_value.socket.return_value = sock
        scripter("192.168.1.1", 8888)
        sock.connect.assert_called_once_with("tcp://192.168.1.1:8888")

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_timeout_rebuilds_the_socket(self, mock_context):
        s, sock = _scripter_with(mock_context, [zmq.Again()])
        with pytest.raises(TimeoutError):
            s.get_status()
        sock.close.assert_called_once()
        assert mock_context.return_value.socket.call_count == 2

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_config_is_fetched_on_first_use(self, mock_context):
        s, sock = _scripter_with(mock_context, [{"status": True, "data": CONFIG},
                                                {"status": True, "data": "moved"}])
        s.move_motor("CoarseR", 10)
        assert [m["command"] for m in _sent(sock)] == ["get_config", "moveMotor"]


class TestScripterErrors:

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_failed_move_raises(self, mock_context):
        s, _sock = _scripter_with(mock_context, [{"status": False, "data": "limit"}])
        s.MOTORS = CONFIG[0]
        with pytest.raises(RuntimeError, match="limit"):
            s.move_motor("SampleX", 1e6)

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_update_scan_rejects_unknown_fields(self, mock_context):
        s, _sock = _scripter_with(mock_context)
        before = dict(s.scan)
        with pytest.raises(ValueError, match="x_centre"):
            s.update_scan(x_centre=5)
        assert s.scan == before

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_update_scan_rejects_invalid_values(self, mock_context):
        s, _sock = _scripter_with(mock_context)
        with pytest.raises(ValueError):
            s.update_scan(dwell=-1)
        assert s.scan["dwell"] == 0.2

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_unknown_scan_type_is_not_submitted(self, mock_context):
        s, sock = _scripter_with(mock_context)
        s.SCANS = CONFIG[1]
        s.update_scan(scan_type="image")
        with pytest.raises(ValueError, match="Unknown scan type 'image'"):
            s.stxm_scan()
        sock.send_pyobj.assert_not_called()


class TestScripterScanControl:

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_interrupt_while_waiting_cancels_the_scan(self, mock_context, mock_sleep):
        s, sock = _scripter_with(mock_context, [{"status": True, "data": "f.nxs"},
                                                {"status": True}])  # cancel reply
        s.SCANS = CONFIG[1]
        mock_sleep.side_effect = KeyboardInterrupt
        with pytest.raises(KeyboardInterrupt):
            s.stxm_scan()
        assert _sent(sock)[-1] == {"command": "cancel"}

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_a_scan_that_fails_on_the_server_raises(self, mock_context, _sleep):
        s, _ = _scripter_with(mock_context, [
            {"status": True, "data": "f.nxs"},
            {"status": True, "mode": "idle",
             "last_scan": {"status": "failed", "error": "ValueError: bad trajectory"}}])
        s.SCANS = CONFIG[1]
        with pytest.raises(ScanFailed, match="bad trajectory"):
            s.stxm_scan()

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_a_scan_cancelled_elsewhere_raises(self, mock_context, _sleep):
        s, _ = _scripter_with(mock_context, [
            {"status": True, "data": "f.nxs"},
            {"status": True, "mode": "idle", "last_scan": {"status": "cancelled"}}])
        s.SCANS = CONFIG[1]
        with pytest.raises(ScanCancelled, match="f.nxs"):
            s.stxm_scan()

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_a_completed_scan_returns_its_file(self, mock_context, _sleep):
        s, _ = _scripter_with(mock_context, [
            {"status": True, "data": "f.nxs"},
            {"status": True, "mode": "idle", "last_scan": {"status": "completed"}}])
        s.SCANS = CONFIG[1]
        assert s.stxm_scan() == "f.nxs"

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_a_refused_move_raises_with_the_servers_reason(self, mock_context):
        s, _ = _scripter_with(mock_context, [
            {"status": False, "data": "Position 999 exceeds upper limit of 50 for axis SampleX"}])
        s.MOTORS = {"SampleX": {}}
        with pytest.raises(RuntimeError, match="exceeds upper limit of 50"):
            s.move_motor("SampleX", 999)

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_cancel_pause_and_status(self, mock_context):
        s, sock = _scripter_with(mock_context, [{"status": True}, {"status": True},
                                                {"status": False, "mode": "scanning"}])
        assert s.cancel() is True
        assert s.toggle_pause() is True
        assert s.is_scanning() is True
        assert [m["command"] for m in _sent(sock)] == ["cancel", "pause", "getStatus"]

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_ptychography_scan_uses_the_configured_driver(self, mock_context, _sleep):
        s, sock = _scripter_with(mock_context, [{"status": True, "data": "p.nxs"},
                                                {"status": True}])
        s.SCANS = CONFIG[1]
        assert s.ptychography_scan() == "p.nxs"
        sent = _sent(sock)[0]
        assert sent["command"] == "scan"
        assert sent["scan"]["driver"] == "ptychography_grid"
        assert sent["scan"]["mode"] == "ptychographyGrid"
        assert s.scan["scan_type"] == "Image"   # the working definition is untouched

    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_multi_region_scan(self, mock_context, _sleep):
        s, sock = _scripter_with(mock_context, [{"status": True, "data": "m.nxs"},
                                                {"status": True}])
        s.SCANS = CONFIG[1]
        assert s.multi_region_stxm_scan([(0, 2, 0, 1), (10, 14, 5, 7)],
                                        pixel_size=0.1) == "m.nxs"
        sent = _sent(sock)[0]
        assert sent["command"] == "scan"        # was the nonexistent "doScan"
        r1, r2 = sent["scan"]["scan_regions"]["Region1"], sent["scan"]["scan_regions"]["Region2"]
        assert (r1["xCenter"], r1["xPoints"], r1["yPoints"]) == (1.0, 20, 10)
        assert (r2["xCenter"], r2["yCenter"], r2["xPoints"]) == (12.0, 6.0, 40)
        # GUI convention: pixel centres inset half a step from the field edge.
        assert r1["xStart"] == pytest.approx(0.05)

    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_multi_region_rejects_inverted_regions(self, mock_context):
        s, sock = _scripter_with(mock_context)
        s.SCANS = CONFIG[1]
        with pytest.raises(ValueError, match="Region 1"):
            s.multi_region_stxm_scan([(2, 0, 0, 1)])
        sock.send_pyobj.assert_not_called()


class TestScripterLog:

    def _logged(self, capsys):
        from pystxmcontrol.controller.scripter import LOGBOOK
        lines = [ln for ln in capsys.readouterr().out.splitlines()
                 if ln.startswith(LOGBOOK)]
        return [json.loads(ln[len(LOGBOOK):]) for ln in lines]

    @patch.dict('os.environ', {"PYSTXM_LOGBOOK": "1"})
    @patch('pystxmcontrol.controller.scripter.sleep')
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_log_prints_a_request_for_the_dashboard(self, mock_context, _sleep, capsys,
                                                    tmp_path, monkeypatch):
        s, sock = _scripter_with(mock_context, [
            {"status": True, "data": "/data/f.stxm"},
            {"status": True, "mode": "idle", "last_scan": {"status": "completed"}}])
        s.SCANS = CONFIG[1]
        s.stxm_scan()
        monkeypatch.chdir(tmp_path)
        s.log("text only")
        s.log("with scan", attach="scan")
        s.log("with plot", attach="file", file="plot.png")
        assert self._logged(capsys) == [
            {"text": "text only", "attach": "none"},
            {"text": "with scan", "attach": "scan", "file": "/data/f.stxm"},
            {"text": "with plot", "attach": "file", "file": str(tmp_path / "plot.png")},
        ]
        assert len(_sent(sock)) == 2        # logging never talks to the server

    @patch.dict('os.environ', {"PYSTXM_LOGBOOK": "1"})
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_log_rejects_bad_arguments(self, mock_context, capsys):
        s, _ = _scripter_with(mock_context)
        with pytest.raises(ValueError):
            s.log("  ")
        with pytest.raises(ValueError, match="attach"):
            s.log("x", attach="pdf")
        with pytest.raises(ValueError, match="scan"):
            s.log("x", attach="scan")        # no scan run, no file=
        with pytest.raises(ValueError, match="file"):
            s.log("x", attach="file")
        assert self._logged(capsys) == []

    @patch.dict('os.environ', {}, clear=False)
    @patch('pystxmcontrol.controller.scripter.zmq.Context')
    def test_outside_the_dashboard_log_just_prints(self, mock_context, capsys, monkeypatch):
        monkeypatch.delenv("PYSTXM_LOGBOOK", raising=False)
        s, _ = _scripter_with(mock_context)
        s.log("hello")
        out = capsys.readouterr().out
        assert "@@LOGBOOK" not in out and "hello" in out and "not recorded" in out
