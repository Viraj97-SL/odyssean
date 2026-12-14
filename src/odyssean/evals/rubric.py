"""The labelling rubric gate (SPEC-005 FR-8).

The committed rubric (`docs/evals/human/rubric.md`) must carry a `Version:` line and a
`Status: approved` line, which only the maintainer writes. Until both are present no label can be
saved, and every saved label records the version it was made under.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from odyssean.domain.errors import OdysseanError

DEFAULT_RUBRIC: Final = Path("docs/evals/human/rubric.md")
_VERSION: Final = re.compile(r"^\s*Version:\s*(\S+)\s*$", re.IGNORECASE | re.MULTILINE)
_APPROVED: Final = re.compile(r"^\s*Status:\s*approved\b", re.IGNORECASE | re.MULTILINE)


class RubricNotApprovedError(OdysseanError):
    """No approved rubric version: the first label may not be saved (FR-8)."""


def approved_rubric_version(path: Path = DEFAULT_RUBRIC) -> str:
    """The version of the approved rubric at `path`, or `RubricNotApprovedError`."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RubricNotApprovedError(
            f"no rubric at {path.as_posix()}: write it and mark it approved first"
        ) from exc
    version = _VERSION.search(text)
    if version is None or _APPROVED.search(text) is None:
        raise RubricNotApprovedError(
            f"{path.as_posix()} needs a 'Version:' line and a 'Status: approved' line "
            "(the maintainer approves the rubric before the first label is saved)"
        )
    return version.group(1)
