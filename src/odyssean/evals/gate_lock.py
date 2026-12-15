"""The hash lock over `docs/evals/gates.toml` (FR-55, NFR-4).

The tolerances live in one file. Its SHA-256 (line endings normalised to LF) is recorded in
`docs/evals/gates.lock`, which moves into ADR-0012 when that ADR is written (PLAN-005 L43). A
change to a tolerance therefore changes two files, and a test and the gate itself fail when they
disagree.
"""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path


def gates_hash(path: Path) -> str:
    text = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(text).hexdigest()


def read_lock(path: Path) -> str:
    """The recorded hash; raises FileNotFoundError when the lock file is absent."""
    value = tomllib.loads(path.read_text(encoding="utf-8")).get("sha256", "")
    return str(value)
