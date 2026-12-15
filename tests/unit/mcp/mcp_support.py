"""Helpers for the MCP tests: a synthetic database and the stdio server command (no real data)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine
from snapshot_helpers import seed_jobs

SERVER_ARGS = ["-c", "from odyssean.cli import app; app()", "mcp", "serve"]


def synthetic_engine(data_dir: Path, jobs: list[dict[str, Any]] | None = None) -> Engine:
    """A SQLite database at `data_dir/odyssean.db` holding synthetic jobs only."""
    engine = create_db_engine(Settings(_env_file=None, data_dir=data_dir))
    seed_jobs(engine, jobs if jobs is not None else [{"job_id": "j0"}])
    return engine


def server_env(data_dir: Path) -> dict[str, str]:
    """The environment for a server subprocess: a throwaway data directory, no secrets."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ODYSSEAN_")}
    env["ODYSSEAN_DATA_DIR"] = str(data_dir)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    return env
