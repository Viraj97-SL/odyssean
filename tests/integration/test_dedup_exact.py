"""FR-17 (AC-17): exact de-duplication and the `last_seen_at` update on a repeat sighting."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select

from atalanta.domain.raw import RawPosting
from atalanta.normalise import store
from atalanta.storage.tables import job, metadata, run

FIRST = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
SECOND = FIRST + timedelta(days=7)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    with db_engine.begin() as conn:
        for run_id in ("r1", "r2"):
            conn.execute(insert(run).values(run_id=run_id, started_at=FIRST, status="running"))
    return db_engine


def _raw(fetched_at: datetime, **overrides: Any) -> RawPosting:
    fields: dict[str, Any] = {
        "source": "greenhouse",
        "source_job_id": "42",
        "fetched_at": fetched_at,
        "source_url": "https://boards.greenhouse.io/acme/jobs/42",
        "title": "ML Engineer",
        "company_name": "Acme Ltd",
        "location_raw": "London",
        "description": "<p>Build and ship machine learning models for our products.</p>",
        "payload": {},
        **overrides,
    }
    return RawPosting(**fields)


def _ingest(engine: Engine, run_id: str, postings: list[RawPosting]) -> store.NormaliseCounts:
    with engine.begin() as conn:
        return store.normalise_postings(
            conn, run_id, postings, description_max_chars=5_000, raw_retention_days=90
        )


def test_repeat_sighting_updates_last_seen(engine: Engine) -> None:
    """AC-17: one Job across two runs; first_seen_at is run 1 and last_seen_at is run 2."""
    _ingest(engine, "r1", [_raw(FIRST)])
    counts = _ingest(engine, "r2", [_raw(SECOND)])
    with engine.connect() as conn:
        rows = conn.execute(select(job.c.first_seen_at, job.c.last_seen_at)).all()
    assert len(rows) == 1
    assert rows[0].first_seen_at == FIRST
    assert rows[0].last_seen_at == SECOND
    assert (counts.normalised, counts.existing) == (0, 1)


def test_older_sighting_never_moves_last_seen_back(engine: Engine) -> None:
    """FR-17: re-processing an older fetch must not rewind `last_seen_at`."""
    _ingest(engine, "r1", [_raw(SECOND)])
    _ingest(engine, "r2", [_raw(FIRST)])
    with engine.connect() as conn:
        row = conn.execute(select(job.c.first_seen_at, job.c.last_seen_at)).one()
    assert row.last_seen_at == SECOND
    assert row.first_seen_at == SECOND  # first_seen_at is never rewritten by a repeat


def test_same_source_id_in_another_source_is_a_different_job(engine: Engine) -> None:
    """FR-17: the cross-run key is the pair `(source, source_job_id)`."""
    _ingest(engine, "r1", [_raw(FIRST), _raw(FIRST, source="lever")])
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job)).scalar_one() == 2
