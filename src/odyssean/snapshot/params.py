"""Parameters that change a snapshot's output; recorded in the manifest (FR-43)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from odyssean.domain.role_scope import DEFAULT_SNAPSHOT_ROLE_SCOPE, RoleScope
from odyssean.snapshot.suppression import DEFAULT_MIN_CELL, MinCell


@dataclass(frozen=True)
class SnapshotParams:
    """Inputs that change the output; recorded in the manifest (FR-43)."""

    week: str
    min_cell: MinCell = field(default_factory=lambda: MinCell(DEFAULT_MIN_CELL))
    trend_weeks: int = 12
    top_skills: int = 10
    top_companies: int = 10
    movers: int = 5
    source_names: Mapping[str, str] = field(default_factory=dict)
    # SPEC-006 FR-22: `ai_ml` counts IT families as `other`; `it` breaks them out.
    role_scope: RoleScope = DEFAULT_SNAPSHOT_ROLE_SCOPE
