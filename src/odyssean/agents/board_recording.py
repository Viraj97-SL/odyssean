"""Record and replay board checks so a discovery experiment sees one frozen set of boards.

A live board changes over time, and a model's prompt contains what `verify_board` returned, so a
replay of recorded model answers is only valid if the boards are replayed too. `RecordingVerifier`
keeps one JSON file of `BoardCheck` results keyed by vendor and slug. In replay mode a board that
is not in the file is an error (`BoardMissError`), never a silent "not found". In record mode a
miss goes to the inner verifier and is written back.

Sampled posting titles are dropped before anything is stored: the experiment needs counts and the
reported name, and the repository does not publish posting text (SPEC-005 non-goals).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.agents.discovery_verify import BoardCheck, BoardVerifier

FILE_VERSION: Final = 1


class BoardMissError(Exception):
    """A replayed run asked for a board that was never recorded; record it deliberately."""


class BoardRecordings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = FILE_VERSION
    checks: dict[str, BoardCheck]


def board_key(ats_vendor: str, board_slug: str) -> str:
    return f"{ats_vendor.strip().lower()}/{board_slug.strip().lower()}"


def _stored(check: BoardCheck) -> BoardCheck:
    """The check as recorded: no sample titles."""
    return check.model_copy(update={"sample_titles": ()})


def load_recordings(path: Path) -> dict[str, BoardCheck]:
    if not path.is_file():
        return {}
    try:
        return dict(BoardRecordings.model_validate_json(path.read_text(encoding="utf-8")).checks)
    except (OSError, ValidationError) as exc:
        raise BoardMissError(f"{path.name} is not a readable board recording") from exc


def write_recordings(path: Path, checks: dict[str, BoardCheck]) -> None:
    """Write sorted and compact, atomically, so a partial run never leaves a half file."""
    ordered = {key: checks[key] for key in sorted(checks)}
    text = json.dumps(
        {
            "version": FILE_VERSION,
            "checks": {
                k: json.loads(v.model_dump_json(exclude_defaults=True)) for k, v in ordered.items()
            },
        },
        indent=1,
        sort_keys=True,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def recordings_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


class RecordingVerifier:
    """A `BoardVerifier` that replays recorded checks, or records an inner verifier's."""

    def __init__(self, path: Path, inner: BoardVerifier | None = None) -> None:
        self._path = path
        self._inner = inner
        self._checks = load_recordings(path)
        self._dirty = False
        self.recorded = 0
        self.misses: list[str] = []

    @property
    def records(self) -> bool:
        return self._inner is not None

    async def verify(self, ats_vendor: str, board_slug: str) -> BoardCheck:
        key = board_key(ats_vendor, board_slug)
        found = self._checks.get(key)
        if found is not None:
            return found
        if self._inner is None:
            self.misses.append(key)  # the agent runtime may swallow the error; the runner checks
            raise BoardMissError(f"board {key} is not in {self._path.name}; record it deliberately")
        check = _stored(await self._inner.verify(ats_vendor, board_slug))
        self._checks[key] = check
        self._dirty = True
        self.recorded += 1
        return check

    def flush(self) -> None:
        """Write new recordings to disk; a no-op when nothing was recorded."""
        if self._dirty:
            write_recordings(self._path, self._checks)
            self._dirty = False
