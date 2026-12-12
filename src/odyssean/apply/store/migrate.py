"""Create or upgrade the apply store (forward-only, snapshot before any migration)."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from sqlalchemy import Engine

from odyssean.storage.migrate import MigrationResult, upgrade_to_head

APPLY_MIGRATIONS_DIR: Final = Path(__file__).parent / "migrations"


def upgrade_apply_store(engine: Engine, *, snapshot_dir: Path) -> MigrationResult:
    """Bring the apply store to head; a no-op when it is already there."""
    return upgrade_to_head(engine, snapshot_dir=snapshot_dir, script_location=APPLY_MIGRATIONS_DIR)
