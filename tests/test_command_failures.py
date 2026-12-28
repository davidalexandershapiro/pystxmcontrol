"""How server refusals and failed scans are worded for the GUI and the agent."""

import pytest

from pystxmcontrol.agent_tools.scan import ScanTools


class TestAgentScanEndedMessage:

    def test_a_completed_scan_keeps_the_scan_complete_prefix(self):
        """The task agent resets its step budget on this prefix."""
        msg = ScanTools._scan_ended_message(
            {"mode": "idle", "last_scan": {"status": "completed"}})
        assert msg.startswith("Scan complete")

    def test_a_server_without_last_scan_reports_a_finish(self):
        assert ScanTools._scan_ended_message({"mode": "idle"}).startswith("Scan complete")

    def test_a_failed_scan_says_why_and_is_not_complete(self):
        msg = ScanTools._scan_ended_message(
            {"mode": "idle", "last_scan": {"status": "failed", "error": "KeyError: 'x'"}})
        assert not msg.startswith("Scan complete")
        assert "FAILED" in msg and "KeyError: 'x'" in msg

    def test_a_cancelled_scan_is_not_complete(self):
        msg = ScanTools._scan_ended_message(
            {"mode": "idle", "last_scan": {"status": "cancelled"}})
        assert not msg.startswith("Scan complete")
        assert "cancelled" in msg


class TestGuiCommandFailureText:

    @pytest.fixture
    def text(self):
        pytest.importorskip("PySide6")
        from pystxmcontrol.gui.controllers.main_controller import command_failure_text
        return command_failure_text

    def test_a_refused_move_names_the_motor_and_the_reason(self, text):
        assert text({"command": "moveMotor", "axis": "SampleX", "status": False,
                     "data": "Position 99 exceeds upper limit of 50 for axis SampleX"}) == (
            "Move of SampleX failed: Position 99 exceeds upper limit of 50 for axis SampleX")

    def test_other_commands_name_the_command(self, text):
        assert text({"command": "list_scans", "status": False,
                     "data": "Could not list scans: gone"}) == (
            "list_scans failed: Could not list scans: gone")

    @pytest.mark.parametrize("response", [
        {"command": "cancel", "status": False},
        {"command": "getStatus", "status": False, "data": {"scan_type": "Image"}},
        {"command": "moveMotor", "status": False, "data": "   "},
        None,
    ])
    def test_replies_without_a_reason_give_none(self, text, response):
        assert text(response) is None
