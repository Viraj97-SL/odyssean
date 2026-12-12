"""FR-29, NFR-6: database URLs map onto the right SQLAlchemy driver; a missing driver is clear."""

import sys

import pytest
from pydantic import SecretStr

from atalanta.config.settings import Settings
from atalanta.domain.errors import ConfigurationError
from atalanta.storage.engine import create_db_engine, sqlalchemy_url


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgresql://u:p@db.example:5432/atalanta", "postgresql+pg8000"),
        ("postgres://u:p@db.example/atalanta", "postgresql+pg8000"),
        ("postgresql+pg8000://u:p@db.example/atalanta", "postgresql+pg8000"),
        ("postgresql+psycopg://u:p@db.example/atalanta", "postgresql+psycopg"),
        ("sqlite:///x.db", "sqlite"),
    ],
)
def test_driver_mapping(given: str, expected: str) -> None:
    """Plain postgres URLs (as Railway and most hosts hand them out) use the pg8000 driver."""
    assert sqlalchemy_url(given).drivername == expected


def test_mapping_keeps_credentials_and_database() -> None:
    url = sqlalchemy_url("postgres://user:s3cret@db.example:6543/atalanta")
    assert (url.username, url.password, url.host, url.port, url.database) == (
        "user",
        "s3cret",
        "db.example",
        6543,
        "atalanta",
    )


def test_missing_driver_gives_an_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pg8000", None)
    settings = Settings(_env_file=None, database_url=SecretStr("postgresql://u:p@db.example/x"))
    with pytest.raises(ConfigurationError, match="--extra postgres") as caught:
        create_db_engine(settings)
    assert "p@db" not in str(caught.value)  # the URL (and its password) is never echoed
