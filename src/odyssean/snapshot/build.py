"""Assemble one weekly snapshot: gate, load, aggregate, manifest (FR-37, FR-40, FR-43).

`assemble_snapshot` is the single entry point the CLI (T68), charts (T64) and email (T65) build
on. It never reads description text, and it excludes every source the gate does not clear
before any row is loaded.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import Connection

from odyssean.domain.policy import SourcePolicy
from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.attribution import SnapshotNotes, build_notes
from odyssean.snapshot.gate import (
    ExclusionReason,
    GateDecision,
    SourceExclusion,
    evaluate_gate,
)
from odyssean.snapshot.manifest import ManifestParameters, SnapshotManifest, build_manifest
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import count_rows_by_source, load_rows, parse_week


@dataclass(frozen=True)
class SnapshotBundle:
    """Everything a downstream renderer needs, and the record of how it was produced."""

    data: SnapshotData
    decision: GateDecision
    manifest: SnapshotManifest
    notes: SnapshotNotes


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


def _with_reference(decision: GateDecision, reference: GateDecision) -> GateDecision:
    """Fold reference-source verdicts into the decision recorded in the manifest."""
    return decision.model_copy(
        update={
            "eligible": tuple(sorted(decision.eligible + reference.eligible)),
            "excluded": decision.excluded + reference.excluded,
        }
    )


def assemble_snapshot(
    conn: Connection,
    *,
    policies: Iterable[SourcePolicy],
    use: str | None,
    params: SnapshotParams,
    today: date,
    requested: Collection[str] | None = None,
    reference_policies: Iterable[SourcePolicy] = (),
) -> SnapshotBundle:
    """Run the gate, aggregate the eligible rows and seal a manifest.

    Raises `PublicationRefusedError` (exit code 3) before touching the data when `requested`
    names an ineligible source. `reference_policies` are non-posting sources such as the sponsor
    register: gated the same way, and when one is not eligible the figure it feeds is withheld.
    """
    declared = list(policies)
    decision = evaluate_gate(declared, use=use, today=today, requested=requested)
    monday = parse_week(params.week)
    rows_by_source = count_rows_by_source(conn, current_monday=monday)
    rows = load_rows(
        conn, current_monday=monday, weeks=params.trend_weeks, sources=decision.eligible
    )
    reference = list(reference_policies)
    ref_decision = evaluate_gate(reference, use=use, today=today)
    if reference and not ref_decision.eligible:
        rows = [replace(r, licensed_sponsor=None) for r in rows]
    names = {p.source_id: p.display_name for p in declared}
    params = replace(params, source_names={**names, **params.source_names})
    data = build_snapshot_data(rows, params)
    decision = _with_unlisted(decision, rows_by_source, {p.source_id for p in declared}, requested)
    decision = _with_reference(decision, ref_decision)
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
            role_scope=params.role_scope.value,
        ),
    )
    notes = build_notes(
        data,
        included=[
            p
            for p in declared
            if p.source_id in set(decision.eligible) - set(ref_decision.eligible)
        ],
        source_counts={s: n for s, n in rows_by_source.items() if s in decision.eligible},
        reference=[p for p in reference if p.source_id in ref_decision.eligible],
    )
    return SnapshotBundle(data=data, decision=decision, manifest=manifest, notes=notes)
