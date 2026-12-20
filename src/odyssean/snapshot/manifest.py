"""Snapshot manifest (FR-43): what went in, under which rules, and a content hash.

The manifest has no wall-clock timestamp, so rebuilding from the same data gives the same hash
(AC-43). `content_hash` covers every other field, including a digest of the `SnapshotData`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import date
from typing import Final

from pydantic import BaseModel, ConfigDict

import odyssean
from odyssean.domain.role_scope import DEFAULT_SNAPSHOT_ROLE_SCOPE
from odyssean.snapshot.gate import ExclusionReason, GateDecision
from odyssean.snapshot.models import Breakdown, SnapshotData

MANIFEST_SCHEMA_VERSION: Final = 1


class SourceRowCount(BaseModel):
    """Canonical postings one source contributed in the report week, and whether they were used."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    rows: int
    included: bool
    reason: ExclusionReason | None = None


class ManifestParameters(BaseModel):
    model_config = ConfigDict(frozen=True)

    min_cell: int
    min_cell_override: bool
    trend_weeks: int
    top_skills: int
    top_companies: int
    movers: int
    role_scope: str = DEFAULT_SNAPSHOT_ROLE_SCOPE.value  # SPEC-006 FR-22


class _ManifestBody(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: int = MANIFEST_SCHEMA_VERSION
    week: str
    data_cutoff: date
    use: str | None
    sources: tuple[SourceRowCount, ...]
    parameters: ManifestParameters
    suppressed_cells: int
    code_version: str
    data_digest: str  # sha256 of the SnapshotData JSON


class SnapshotManifest(_ManifestBody):
    content_hash: str


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _suppressed(breakdowns: tuple[Breakdown, ...]) -> int:
    return sum(1 for b in breakdowns for c in b.cells if c.suppressed)


def source_row_counts(
    decision: GateDecision, rows_by_source: Mapping[str, int]
) -> tuple[SourceRowCount, ...]:
    """One entry per source with rows or a decision, sorted by id."""
    reasons = decision.reasons()
    ids = sorted(set(rows_by_source) | set(decision.eligible) | set(reasons))
    return tuple(
        SourceRowCount(
            source_id=s,
            rows=rows_by_source.get(s, 0),
            included=s in decision.eligible,
            reason=reasons.get(s),
        )
        for s in ids
    )


def build_manifest(
    data: SnapshotData,
    decision: GateDecision,
    rows_by_source: Mapping[str, int],
    parameters: ManifestParameters,
) -> SnapshotManifest:
    """Assemble the manifest and seal it with a content hash."""
    body = _ManifestBody(
        week=data.week,
        data_cutoff=data.week_end,
        use=decision.use,
        sources=source_row_counts(decision, rows_by_source),
        parameters=parameters,
        suppressed_cells=_suppressed(
            (data.role_family, data.seniority, data.work_model, data.location, data.top_skills)
        ),
        code_version=odyssean.__version__,
        data_digest=_sha256(data.model_dump_json()),
    )
    return SnapshotManifest(**body.model_dump(), content_hash=_sha256(body.model_dump_json()))
