"""FR-29, NFR-6 (AC-29): one storage suite, two backends (SQLite always, PostgreSQL on request).

The storage test modules take the parametrised `db_engine` fixture from `tests/conftest.py`, so
every one of their tests runs on SQLite and, when ATALANTA_TEST_POSTGRES_URL is set, on a throwaway
schema of that PostgreSQL database. Without the variable the PostgreSQL legs are reported as
skipped. CI sets it from a service container.
"""

import os
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from atalanta.config.settings import Settings
from atalanta.storage.engine import POSTGRES_DRIVER, create_db_engine

POSTGRES_URL_ENV = "ATALANTA_TEST_POSTGRES_URL"  # same name as tests/conftest.py
HERE = Path(__file__).resolve().parent
SUITE_MODULES = (
    HERE / "test_layers.py",
    HERE / "test_migrations.py",
    HERE / "test_run_lock.py",
    HERE / "test_no_pii_in_storage.py",
    HERE / "test_normalise_store.py",
    HERE.parent / "unit" / "test_employers.py",
)


@pytest.mark.parametrize("module", SUITE_MODULES, ids=lambda p: p.name)
def test_storage_modules_use_the_backend_fixture(module: Path) -> None:
    """AC-29: a storage test module must not build its own SQLite engine and skip PostgreSQL."""
    source = module.read_text(encoding="utf-8")
    assert "db_engine" in source


@pytest.mark.postgres
def test_plain_postgres_url_uses_pg8000_and_is_parameterised() -> None:
    """FR-29: a plain postgresql:// URL reaches the server through pg8000 with bound parameters."""
    url = os.environ.get(POSTGRES_URL_ENV)
    if not url:
        pytest.skip(f"set {POSTGRES_URL_ENV} to run the PostgreSQL tests")
    engine = create_db_engine(Settings(_env_file=None, database_url=SecretStr(url)))
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.url.drivername == POSTGRES_DRIVER
        with engine.connect() as conn:
            assert conn.execute(
                text("SELECT :value"), {"value": "x'; DROP TABLE run; --"}
            ).scalar_one() == ("x'; DROP TABLE run; --")
    finally:
        engine.dispose()
