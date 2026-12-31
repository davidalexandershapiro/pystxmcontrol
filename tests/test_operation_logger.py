"""Finding entries in the operations databases, of which there is one per month."""

import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest

from pystxmcontrol.controller import operation_logger
from pystxmcontrol.controller.controller import controller
from pystxmcontrol.controller.operation_logger import OperationLogger
from pystxmcontrol.mcp import utilities


def at(*when):
    return datetime(*when).timestamp()


@pytest.fixture
def positions(tmp_path):
    """A logger, and a function that adds a position to the file of a month."""
    logger = OperationLogger(db_path=str(tmp_path), readonly=True)

    def add(month, when, position, motor="SampleX"):
        path = logger._get_monthly_db_path(f"{month}-01")
        logger._create_database(path)
        db = sqlite3.connect(path)
        db.execute("INSERT INTO motor_positions (timestamp, datetime, motor_name, actual_position)"
                   " VALUES (?, '', ?, ?)", (when, motor, position))
        db.commit()
        db.close()
    return logger, add


def found(logger, begin, end, **more):
    rows = logger.query_motor_positions("SampleX", begin, end, **more)
    others = utilities.query_motor_positions("SampleX", begin, end, db_base_dir=logger.db_base_dir, **more)
    assert rows == others               # the agent's tools have their own copy of the query
    return [r["actual_position"] for r in rows]


def test_last_month_is_found_after_a_restart_in_the_new_month(positions):
    logger, add = positions
    add("2026-12", at(2026, 12, 30), 1.0)
    add("2027-01", at(2027, 1, 4), 2.0)
    logger.db_path = logger._get_monthly_db_path("2027-01-04")      # the file being written
    assert found(logger, at(2026, 12, 30), at(2026, 12, 31)) == [1.0]
    assert found(logger, at(2026, 12, 1), at(2027, 1, 31)) == [2.0, 1.0]
    assert found(logger, at(2026, 12, 1), at(2027, 1, 31), limit=1) == [2.0]


def test_a_server_that_ran_into_the_next_months(positions):
    """It started in November and was restarted on January 10."""
    logger, add = positions
    add("2026-10", at(2026, 10, 5), 0.0)
    add("2026-11", at(2026, 11, 5), 1.0)
    add("2026-11", at(2026, 12, 5), 2.0)
    add("2026-11", at(2027, 1, 5), 3.0)
    add("2027-01", at(2027, 1, 15), 4.0)
    assert found(logger, at(2026, 12, 1), at(2026, 12, 31)) == [2.0]
    assert found(logger, at(2027, 1, 5), at(2027, 1, 6)) == [3.0]
    assert found(logger, at(2027, 1, 1), at(2027, 1, 31)) == [4.0, 3.0]


def test_the_last_position_is_restored_after_a_restart_in_the_new_month(positions, monkeypatch):
    """For the motors with ``use_last_position``."""
    logger, add = positions
    add("2026-12", at(2026, 12, 20), 5.0)
    add("2026-12", at(2026, 12, 30), 7.0)
    add("2027-01", at(2027, 1, 4), 9.0, motor="SampleY")
    logger.db_path = logger._get_monthly_db_path("2027-01-04")
    monkeypatch.setattr(operation_logger.time, "time", lambda: at(2027, 1, 4, 12))
    set_to = []
    motor = SimpleNamespace(config={"use_last_position": True}, setPosition=set_to.append)
    server = SimpleNamespace(motors={"SampleX": {"motor": motor}}, operation_logger=logger, _logger=None)
    server.getLastMotorPosition = lambda name: controller.getLastMotorPosition(server, name)
    controller._confirm_motor_positions(server)
    assert set_to == [7.0]


def test_other_files_in_the_folder_are_ignored(tmp_path):
    for name in ("operations_2026-12.db-wal", "operations_backup.db", "beamline_params.db"):
        (tmp_path / name).touch()
    assert operation_logger.files_for_range(str(tmp_path), 0, at(2027, 1, 1)) == []
