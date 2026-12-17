"""The CV store: a separate, owner-only SQLite file under `data_dir/cv/` (FR-38, T-38).

CV files, profiles, redacted text, embeddings and match results never go into the jobs
database that the weekly snapshot reads. The engine comes from `storage.engine`; this module only
chooses the path, refuses to share the jobs database, and locks permissions down. POSIX uses mode
0700/0600. Windows removes inherited ACL entries and grants the current user alone, then `icacls`
output is checked on the way back (allowing SYSTEM and Administrators, which the owner cannot
shut out).
"""

from __future__ import annotations

import getpass
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Final

from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.engine.url import make_url

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.storage.engine import create_db_engine, resolve_database_url
from odyssean.storage.migrate import CV_MIGRATIONS_DIR, MigrationResult, upgrade_to_head

CV_STORE_DIRNAME: Final = "cv"
CV_STORE_FILENAME: Final = "cv_store.db"
CV_BACKUP_DIRNAME: Final = "backups"
_DIR_MODE: Final = 0o700
_FILE_MODE: Final = 0o600
# "OWNER RIGHTS" is the owner's own implicit-rights entry; a directory created by a member of
# Administrators (the Windows CI runner) carries it. It names the owner, not another user.
_WINDOWS_ALWAYS_ALLOWED: Final = frozenset(
    {"NT AUTHORITY\\SYSTEM", "BUILTIN\\ADMINISTRATORS", "OWNER RIGHTS"}
)
# An elevated process (a CI runner, an administrator shell) gets an integrity-label entry such as
# "Mandatory Label\High Mandatory Level:(NW)" on files it creates. It is not a user's access.
_WINDOWS_LABEL_PREFIX: Final = "MANDATORY LABEL\\"


def cv_store_path(settings: Settings) -> Path:
    """Absolute path of the CV store file."""
    return (settings.data_dir / CV_STORE_DIRNAME / CV_STORE_FILENAME).resolve()


def _icacls(*args: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["icacls", *args],  # noqa: S607 - Windows system tool
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ConfigurationError(f"could not set or read permissions with icacls: {result.stderr}")
    return result.stdout


def _restrict_windows(path: Path) -> None:
    grant = f"{getpass.getuser()}:(OI)(CI)F" if path.is_dir() else f"{getpass.getuser()}:F"
    _icacls(str(path), "/inheritance:r", "/grant:r", grant)


def _windows_principals(path: Path) -> set[str]:
    principals: set[str] = set()
    for line in _icacls(str(path)).splitlines():
        entry = line.removeprefix(str(path)).strip()
        if ":(" in entry:
            principals.add(entry.split(":(", 1)[0].strip().upper())
    return principals


def restrict_to_owner(path: Path) -> None:
    """Make `path` accessible to its owner alone."""
    if sys.platform == "win32":
        _restrict_windows(path)
    else:
        os.chmod(path, _DIR_MODE if path.is_dir() else _FILE_MODE)


def is_owner_only(path: Path) -> bool:
    """True if no group, world or other user has any access to `path`."""
    if sys.platform != "win32":
        return stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    user = getpass.getuser().upper()
    allowed = _WINDOWS_ALWAYS_ALLOWED
    return all(
        p.rsplit("\\", 1)[-1] == user or p in allowed or p.startswith(_WINDOWS_LABEL_PREFIX)
        for p in _windows_principals(path)
    )


def access_summary(path: Path) -> str:
    """Who can reach `path`, for an error message: octal mode on POSIX, principals on Windows."""
    if sys.platform != "win32":
        return f"{path.name}: mode {stat.S_IMODE(path.stat().st_mode):o}"
    return f"{path.name}: {', '.join(sorted(_windows_principals(path)))} (user {getpass.getuser()})"


def _refuse_shared_database(settings: Settings, store: Path) -> None:
    url = make_url(resolve_database_url(settings))
    same_file = url.database is not None and Path(url.database).resolve() == store
    if url.get_backend_name() == "sqlite" and same_file:
        raise ConfigurationError("the jobs database must not be the CV store file")


def ensure_cv_store(settings: Settings) -> Engine:
    """Create the CV store directory and file with owner-only permissions; return an engine."""
    store = cv_store_path(settings)
    _refuse_shared_database(settings, store)
    store.parent.mkdir(parents=True, exist_ok=True)
    restrict_to_owner(store.parent)
    cv_settings = settings.model_copy(
        update={"database_url": SecretStr(f"sqlite:///{store.as_posix()}")}
    )
    engine = create_db_engine(cv_settings)
    with engine.connect() as conn:  # creates the file inside the already-locked directory
        conn.execute(text("SELECT 1"))
    restrict_to_owner(store)
    if not (is_owner_only(store.parent) and is_owner_only(store)):
        engine.dispose()
        found = f"{access_summary(store.parent)}; {access_summary(store)}"
        raise ConfigurationError(f"could not make the CV store owner-only ({found})")
    return engine


def migrate_cv_store(
    engine: Engine, settings: Settings, *, script_location: Path | None = None
) -> MigrationResult:
    """Bring the CV store to its newest schema (forward-only, NFR-3).

    A pending migration on a populated store first copies it into `cv/backups/`, owner-only.
    `script_location` exists so a test can supply a further revision.
    """
    backups = cv_store_path(settings).parent / CV_BACKUP_DIRNAME
    backups.mkdir(parents=True, exist_ok=True)
    restrict_to_owner(backups)
    result = upgrade_to_head(
        engine, snapshot_dir=backups, script_location=script_location or CV_MIGRATIONS_DIR
    )
    if result.snapshot is not None:
        restrict_to_owner(result.snapshot)
    return result
