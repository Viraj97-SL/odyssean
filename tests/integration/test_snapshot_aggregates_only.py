"""FR-37 (AC-37): the snapshot holds aggregates only, built from the curated layer."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine

from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import load_rows, parse_week, week_label, week_offset
from snapshot_helpers import MONDAY, WEEK, seed_jobs


@pytest.fixture
def seeded(db_engine: Engine) -> Engine:
    jobs = [
        {"source": "greenhouse", "role_family": "ml_engineer", "salary_min": 50_000,
         "salary_max": 70_000, "licensed": True}
        for _ in range(30)
    ]  # fmt: skip
    jobs += [
        {"source": "adzuna", "role_family": "data_scientist", "city": "Leeds",
         "region": "Yorkshire"}
        for _ in range(25)
    ]  # fmt: skip
    jobs += [{"is_canonical": False} for _ in range(5)]  # merged duplicates are not counted
    jobs += [{"weeks_back": 1} for _ in range(22)]
    jobs += [{"weeks_back": 30} for _ in range(10)]  # outside the trend window
    seed_jobs(db_engine, jobs)
    return db_engine


def test_aggregates_reconcile_and_exclude_duplicates(seeded: Engine) -> None:
    """AC-37: totals equal the canonical rows of the week; duplicates and old rows are out."""
    with seeded.connect() as conn:
        rows = load_rows(conn, current_monday=MONDAY, weeks=12, sources={"greenhouse", "adzuna"})
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK))
    # ADR-0008: the base is open roles. The 22 postings seen on 2 Dec are still live this week
    # (last seen 2 Dec, never closed, stale only after 7 days), so they count in both weeks.
    assert data.n_postings == 77  # was 55 (new postings)
    assert data.n_postings_prev_week == 22
    assert data.n_new == 55  # the old headline figure, now secondary
    assert data.n_new_prev_week == 22
    assert data.role_family.total == 77  # was 55
    assert {c.label: c.n for c in data.location.cells} == {"London": 52, "Rest of UK": 25}


def test_outputs_contain_no_descriptions_or_job_ids(seeded: Engine) -> None:
    """AC-37: serialised output never holds description text or any job id."""
    with seeded.connect() as conn:
        rows = load_rows(conn, current_monday=MONDAY, weeks=12, sources={"greenhouse", "adzuna"})
    dumped = build_snapshot_data(rows, SnapshotParams(week=WEEK)).model_dump_json()
    assert "SECRET-DESC" not in dumped
    assert "j0000" not in dumped
    assert "job_id" not in dumped


def test_sources_filter_limits_rows(seeded: Engine) -> None:
    with seeded.connect() as conn:
        rows = load_rows(conn, current_monday=MONDAY, weeks=12, sources={"greenhouse"})
    assert {r.source for r in rows} == {"greenhouse"}


def test_week_helpers_round_trip() -> None:
    assert parse_week("2026-W50") == MONDAY
    assert week_label(MONDAY) == "2026-W50"
    assert week_offset(MONDAY, datetime(2026, 12, 1, tzinfo=UTC).date()) == 1
    with pytest.raises(ValueError, match="ISO week"):
        parse_week("2026-50")
    with pytest.raises(ValueError, match="valid ISO week"):
        parse_week("2026-W60")
