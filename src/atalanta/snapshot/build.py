"""Assemble one weekly snapshot: gate, load, aggregate, manifest (FR-37, FR-40, FR-43).

`assemble_snapshot` is the single entry point the CLI (T68), charts (T64) and email (T65) build
on. It never reads description text, and it excludes every source the gate does not clear
before any row is loaded.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Connection

from atalanta.domain.policy import SourcePolicy
from atalanta.snapshot.aggregates import SnapshotParams, build_snapshot_data
from atalanta.snapshot.gate import (
    ExclusionReason,
    GateDecision,
    SourceExclusion,
    evaluate_gate,
)
from atalanta.snapshot.manifest import ManifestParameters, SnapshotManifest, build_manifest
from atalanta.snapshot.models import SnapshotData
from atalanta.snapshot.rows import count_rows_by_source, load_rows, parse_week


@dataclass(frozen=True)
class SnapshotBundle:
    """Everything a downstream renderer needs, and the record of how it was produced."""

    data: SnapshotData
    decision: GateDecision
    manifest: SnapshotManifest


def _with_unlisted(
    decision: GateDecision,
    rows_by_source: dict[str, int],
    policies: Collection[str],
    requested: Collection[str] | None,
) -> GateDecision:
    """Add sources that have rows but were never judged: no policy, or not requested."""
    judged = set(decision.eligible) | {e.source_id for e in decision.excluded}
    extra = tuple(
        SourceExclusion(
            source_id=s,
            reason=(
                ExclusionReason.UNKNOWN_SOURCE
                if s not in policies
                else ExclusionReason.NOT_REQUESTED
            ),
        )
        for s in sorted(set(rows_by_source) - judged)
    )
    return decision.model_copy(update={"excluded": decision.excluded + extra})


def assemble_snapshot(
    conn: Connection,
    *,
    policies: Iterable[SourcePolicy],
    use: str | None,
    params: SnapshotParams,
    today: date,
    requested: Collection[str] | None = None,
) -> SnapshotBundle:
    """Run the gate, aggregate the eligible rows and seal a manifest.

    Raises `PublicationRefusedError` (exit code 3) before touching the data when `requested`
    names an ineligible source.
    """
    declared = list(policies)
    decision = evaluate_gate(declared, use=use, today=today, requested=requested)
    monday = parse_week(params.week)
    rows_by_source = count_rows_by_source(conn, current_monday=monday)
    rows = load_rows(
        conn, current_monday=monday, weeks=params.trend_weeks, sources=decision.eligible
    )
    data = build_snapshot_data(rows, params)
    decision = _with_unlisted(decision, rows_by_source, {p.source_id for p in declared}, requested)
    manifest = build_manifest(
        data,
        decision,
        rows_by_source,
        ManifestParameters(
            min_cell=params.min_cell.value,
            min_cell_override=params.min_cell.override_used,
            trend_weeks=params.trend_weeks,
            top_skills=params.top_skills,
            top_companies=params.top_companies,
            movers=params.movers,
        ),
    )
    return SnapshotBundle(data=data, decision=decision, manifest=manifest)
