"""FR-38, T-38: the Windows owner-only check ignores an integrity-label entry but nothing else.

An elevated process (a CI runner) gets a `Mandatory Label` line on files it creates; counting it as
another user's access made every CV store refuse to open on the Windows runner.
"""

import getpass
import sys
from pathlib import Path

import pytest

from odyssean.storage import cv_store

USER = "runneradmin"


def _icacls_output(path: Path, *principals: str) -> str:
    lines = [f"{path} {principals[0]}"] + [f"          {p}" for p in principals[1:]]
    return "\n".join(lines) + "\n\nSuccessfully processed 1 files; Failed processing 0 files\n"


@pytest.fixture
def as_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(getpass, "getuser", lambda: USER)


def _check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *principals: str) -> bool:
    monkeypatch.setattr(cv_store, "_icacls", lambda *_a: _icacls_output(tmp_path, *principals))
    return cv_store.is_owner_only(tmp_path)


def test_owner_system_and_administrators_are_owner_only(
    as_windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _check(
        monkeypatch,
        tmp_path,
        f"WIN-HOST\\{USER}:(F)",
        "NT AUTHORITY\\SYSTEM:(F)",
        "BUILTIN\\Administrators:(F)",
        "OWNER RIGHTS:(OI)(CI)(F)",
    )


def test_an_integrity_label_entry_is_not_another_users_access(
    as_windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _check(
        monkeypatch,
        tmp_path,
        f"WIN-HOST\\{USER}:(F)",
        "Mandatory Label\\High Mandatory Level:(NW)",
    )


def test_another_user_or_everyone_is_not_owner_only(
    as_windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert not _check(monkeypatch, tmp_path, f"WIN-HOST\\{USER}:(F)", "WIN-HOST\\other:(R)")
    assert not _check(monkeypatch, tmp_path, "Everyone:(R)")
