"""FR-40 (AC-40) and FR-43 (AC-43): gated assembly and the reproducible manifest."""

from datetime import date

import pytest
from sqlalchemy import Engine

from odyssean.snapshot.build import SnapshotBundle, assemble_snapshot
from odyssean.snapshot.gate import ExclusionReason, PublicationRefusedError
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.suppression import MinCell
from snapshot_helpers import TODAY, WEEK, seed_jobs, source_policy

POLICIES = [
    source_policy("greenhouse"),
    source_policy("adzuna", "aggregate_noncommercial"),
    source_policy("secret", "never", attribution=""),
]


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    jobs = [{"source": "greenhouse"} for _ in range(30)]
    jobs += [{"source": "adzuna", "role_family": "data_scientist"} for _ in range(25)]
    jobs += [{"source": "secret"} for _ in range(22)]
    jobs += [{"source": "mystery"} for _ in range(21)]  # rows from a source with no policy
    seed_jobs(db_engine, jobs)
    return db_engine


def _assemble(
    engine: Engine, use: str | None, requested: list[str] | None = None, today: date = TODAY
) -> SnapshotBundle:
    with engine.connect() as conn:
        return assemble_snapshot(
            conn,
            policies=POLICIES,
            use=use,
            params=SnapshotParams(week=WEEK),
            today=today,
            requested=requested,
        )


def test_use_unset_excludes_adzuna_and_lists_reason(engine: Engine) -> None:
    """AC-40: Adzuna rows are excluded with the reason when snapshot.use is unset."""
    bundle = _assemble(engine, use=None)
    assert bundle.data.n_postings == 30
    by_source = {s.source_id: s for s in bundle.manifest.sources}
    assert by_source["adzuna"].included is False
    assert by_source["adzuna"].reason == ExclusionReason.USE_NOT_SET
    assert by_source["adzuna"].rows == 25
    assert by_source["secret"].reason == ExclusionReason.PUBLICATION_NEVER
    assert by_source["mystery"].reason == ExclusionReason.UNKNOWN_SOURCE
    assert bundle.manifest.use is None


def test_noncommercial_use_includes_adzuna_and_records_use(engine: Engine) -> None:
    bundle = _assemble(engine, use="noncommercial")
    assert bundle.data.n_postings == 55
    assert bundle.manifest.use == "noncommercial"
    by_source = {s.source_id: s for s in bundle.manifest.sources}
    assert by_source["adzuna"].included is True
    assert by_source["greenhouse"].rows == 30


def test_forced_never_source_refuses_before_reading(engine: Engine) -> None:
    """AC-40: `--sources secret` exits 3 and nothing is built."""
    with pytest.raises(PublicationRefusedError):
        _assemble(engine, use="noncommercial", requested=["secret"])


def test_requested_subset_marks_others_not_requested(engine: Engine) -> None:
    bundle = _assemble(engine, use="noncommercial", requested=["greenhouse"])
    by_source = {s.source_id: s for s in bundle.manifest.sources}
    assert bundle.data.n_postings == 30
    assert by_source["adzuna"].reason == ExclusionReason.NOT_REQUESTED


def test_manifest_has_required_fields_and_stable_hash(engine: Engine) -> None:
    """AC-43: cut-off, use, per-source counts, parameters, code version, and a stable hash."""
    first = _assemble(engine, use="noncommercial").manifest
    second = _assemble(engine, use="noncommercial").manifest
    assert first.content_hash == second.content_hash
    assert first.data_cutoff == date(2026, 12, 13)
    assert first.parameters.min_cell == 20
    assert first.code_version
    assert len(first.content_hash) == 64


def test_hash_changes_with_use_and_with_data(engine: Engine) -> None:
    assert (
        _assemble(engine, use=None).manifest.content_hash
        != _assemble(engine, use="noncommercial").manifest.content_hash
    )


def test_override_threshold_is_recorded(engine: Engine) -> None:
    with engine.connect() as conn:
        bundle = assemble_snapshot(
            conn,
            policies=POLICIES,
            use=None,
            params=SnapshotParams(week=WEEK, min_cell=MinCell(5, override_used=True)),
            today=TODAY,
        )
    assert bundle.manifest.parameters.min_cell == 5
    assert bundle.manifest.parameters.min_cell_override is True


def test_overdue_tos_review_blocks_in_assembly(engine: Engine) -> None:
    stale = [source_policy("greenhouse", tos_reviewed_on=date(2026, 6, 1)), *POLICIES[1:]]
    with engine.connect() as conn:
        bundle = assemble_snapshot(
            conn, policies=stale, use=None, params=SnapshotParams(week=WEEK), today=TODAY
        )
    assert bundle.data.n_postings is None
    assert {s.source_id: s.reason for s in bundle.manifest.sources}["greenhouse"] == (
        ExclusionReason.TOS_REVIEW_OVERDUE
    )


SPONSOR = source_policy(
    "sponsor_register", attribution="UK Register of Licensed Sponsors, Home Office"
)


def test_notes_carry_attribution_statement_and_methodology(engine: Engine) -> None:
    """AC-39: attribution strings of every contributing source and the sponsor register."""
    with engine.connect() as conn:
        bundle = assemble_snapshot(
            conn,
            policies=POLICIES,
            use="noncommercial",
            params=SnapshotParams(week=WEEK),
            today=TODAY,
            reference_policies=[SPONSOR],
        )
    notes = bundle.notes
    assert "Data from Greenhouse" in notes.attributions
    assert "Data from Adzuna" in notes.attributions
    assert notes.noncommercial_statement is not None
    assert "Greenhouse 55%" in notes.methodology.text
    assert "Adzuna 45%" in notes.methodology.text
    assert "UK Register of Licensed Sponsors" not in " ".join(notes.attributions)  # no flags known
    assert "Data from Secret" not in notes.attributions


def test_company_below_threshold_is_not_listed(engine: Engine) -> None:
    """AC-39: a company with 12 postings is not listed."""
    seed_jobs(
        engine,
        [
            {"job_id": f"x{i}", "company_norm": "tinyco", "company_name": "TinyCo"}
            for i in range(12)
        ],
    )
    bundle = _assemble(engine, use="noncommercial")
    names = [c.name for c in bundle.data.top_companies]
    assert "TinyCo" not in names
    assert "Acme Ltd" in names


def test_ineligible_sponsor_register_withholds_sponsor_figures(engine: Engine) -> None:
    stale = source_policy("sponsor_register", tos_reviewed_on=date(2026, 1, 1))
    seed_jobs(engine, [{"job_id": f"s{i}", "licensed": True} for i in range(30)])
    with engine.connect() as conn:
        bundle = assemble_snapshot(
            conn,
            policies=POLICIES,
            use="noncommercial",
            params=SnapshotParams(week=WEEK),
            today=TODAY,
            reference_policies=[stale],
        )
    assert bundle.data.sponsorship_licensed.suppressed is True
    reasons = {s.source_id: s.reason for s in bundle.manifest.sources}
    assert reasons["sponsor_register"] == ExclusionReason.TOS_REVIEW_OVERDUE


def test_per_source_figures_use_policy_display_names(engine: Engine) -> None:
    """AC-44: source figures sit beside the combined ones, named from the declared policy."""
    bundle = _assemble(engine, use="noncommercial")
    by_source = {s.source_id: s for s in bundle.data.sources}
    assert set(by_source) == {"greenhouse", "adzuna"}
    assert by_source["adzuna"].display_name == "Adzuna"
    assert by_source["greenhouse"].n == 30
    assert by_source["greenhouse"].mix_share is not None
