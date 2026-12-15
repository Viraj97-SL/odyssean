"""SPEC-005 FR-47 (L80): the database handle behind the MCP server is read-only."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_support import synthetic_engine
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.mcp.db import open_readonly_engine
from odyssean.storage.engine import create_db_engine


def test_sqlite_handle_refuses_writes(tmp_path: Path) -> None:
    """FR-47: reads work; an INSERT, UPDATE or DROP fails at the database."""
    synthetic_engine(tmp_path).dispose()
    engine = open_readonly_engine(Settings(_env_file=None, data_dir=tmp_path))
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM job")).scalar_one() == 1
        for statement in (
            "DELETE FROM job",
            "UPDATE job SET title = 'x'",
            "DROP TABLE job",
            "CREATE TABLE evil (id integer)",
        ):
            with pytest.raises(OperationalError), engine.begin() as conn:
                conn.execute(text(statement))
    finally:
        engine.dispose()
    check = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
    with check.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM job")).scalar_one() == 1
    check.dispose()


def test_missing_database_is_a_configuration_error(tmp_path: Path) -> None:
    """A read-only open never creates a database."""
    with pytest.raises(ConfigurationError):
        open_readonly_engine(Settings(_env_file=None, data_dir=tmp_path / "nope"))
    assert not (tmp_path / "nope").exists()
