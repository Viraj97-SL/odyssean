"""Shared pytest configuration: hypothesis profiles and the storage backend fixture."""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, settings
from pydantic import SecretStr
from sqlalchemy import Engine, event, text

from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine

settings.register_profile("default", max_examples=100, deadline=None)
settings.register_profile(
    "ci", max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile("default")

POSTGRES_URL_ENV = "ODYSSEAN_TEST_POSTGRES_URL"
BACKENDS = ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]


def _postgres_engine(url: str) -> Iterator[Engine]:
    """An engine on a throwaway schema, so the database's own tables are never touched."""
    schema = f"t_{uuid.uuid4().hex[:16]}"
    admin = create_db_engine(Settings(_env_file=None, database_url=SecretStr(url)))
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_db_engine(Settings(_env_file=None, database_url=SecretStr(url)))

    @event.listens_for(engine, "connect")
    def _use_schema(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute(f'SET search_path TO "{schema}"')
        cursor.close()
        dbapi_connection.commit()

    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture(params=BACKENDS)
def db_engine(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Engine]:
    """An empty database (no tables) on SQLite, and on PostgreSQL when a test server is given.

    Set ODYSSEAN_TEST_POSTGRES_URL (for example postgresql://user:pass@localhost:5432/db) to run
    the PostgreSQL leg; without it those tests are skipped, not passed (T18, FR-29, AC-29).
    """
    if request.param == "sqlite":
        engine = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
        yield engine
        engine.dispose()
        return
    url = os.environ.get(POSTGRES_URL_ENV)
    if not url:
        pytest.skip(f"set {POSTGRES_URL_ENV} to run the PostgreSQL tests")
    yield from _postgres_engine(url)


def pytest_addoption(parser: pytest.Parser) -> None:
    """`--live` allows the `live` smoke tests; they also need an approval and a priced provider."""
    parser.addoption(
        "--live", action="store_true", default=False, help="run live (paid) LLM smoke tests"
    )


class FakeTime:
    """A clock whose `sleep` advances it: declared request rates then cost no real time."""

    def __init__(self) -> None:
        self.now = 1000.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


# Mock ATS server fixture for the assisted-apply tests (SPEC-003 A17).
pytest_plugins = ["mock_ats.fixtures"]


@pytest.fixture
def make_env(tmp_path: Path) -> Any:
    """A labelling environment factory (SPEC-005): data dir, sample, cached texts, rubric."""
    from label_env import env_factory

    return env_factory(tmp_path)
