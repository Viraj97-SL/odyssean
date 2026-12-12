"""FR-38, T-38, C04: the CV store is its own owner-only SQLite file, never the jobs database."""

import os
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.storage.cv_store import (
    CV_STORE_FILENAME,
    cv_store_path,
    ensure_cv_store,
    is_owner_only,
)
from odyssean.storage.engine import DATABASE_FILENAME, resolve_database_url


def _settings(tmp_path: Path, **extra: object) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data", **extra)  # type: ignore[arg-type]


def test_cv_store_outside_jobs_db_and_owner_only(tmp_path: Path) -> None:
    """FR-38: separate file under data_dir/cv, usable, and readable by the owner alone."""
    settings = _settings(tmp_path)
    engine = ensure_cv_store(settings)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE probe (x INTEGER)"))
        conn.execute(text("INSERT INTO probe VALUES (1)"))
    engine.dispose()

    path = cv_store_path(settings)
    assert path == (tmp_path / "data" / "cv" / CV_STORE_FILENAME).resolve()
    assert path.is_file()
    assert path.name != DATABASE_FILENAME
    assert path.as_posix() not in resolve_database_url(settings)
    assert is_owner_only(path.parent)
    assert is_owner_only(path)


def test_jobs_database_never_receives_cv_tables(tmp_path: Path) -> None:
    """T-38: the jobs file is not created or touched by opening the CV store."""
    settings = _settings(tmp_path)
    ensure_cv_store(settings).dispose()
    assert not (settings.data_dir / DATABASE_FILENAME).exists()


def test_refuses_when_database_url_points_at_the_cv_store(tmp_path: Path) -> None:
    """FR-38: a jobs URL that names the CV store file is a configuration error."""
    store = (tmp_path / "data" / "cv" / CV_STORE_FILENAME).resolve()
    settings = _settings(tmp_path, database_url=SecretStr(f"sqlite:///{store.as_posix()}"))
    with pytest.raises(ConfigurationError):
        ensure_cv_store(settings)


def test_is_owner_only_detects_a_loose_path(tmp_path: Path) -> None:
    """The check is real: a freshly made directory with default permissions is not owner-only
    on POSIX; on Windows a path with an extra grant is not."""
    loose = tmp_path / "loose"
    loose.mkdir()
    if sys.platform == "win32":
        import subprocess

        subprocess.run(  # noqa: S603 - fixed argv
            ["icacls", str(loose), "/grant", "*S-1-1-0:(OI)(CI)R"],  # noqa: S607 - Everyone
            check=True,
            capture_output=True,
        )
    else:
        os.chmod(loose, 0o755)  # noqa: S103 - deliberately loose
    assert not is_owner_only(loose)
