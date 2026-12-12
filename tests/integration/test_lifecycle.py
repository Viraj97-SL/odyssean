"""FR-31 (AC-31): `closed_at` only on complete fetches; partial or failed fetches close nothing."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from atalanta.dedup.lifecycle import LifecycleStage, close_missing
from atalanta.domain.raw import RawPosting
from atalanta.normalise import store
from atalanta.pipeline.stage import StageContext
from atalanta.storage.tables import job, metadata, run

T1 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
T2 = T1 + timedelta(days=7)
T3 = T2 + timedelta(days=7)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    with db_engine.begin() as conn:
        for run_id in ("r1", "r2", "r3"):
            conn.execute(insert(run).values(run_id=run_id, started_at=T1, status="running"))
    return db_engine


def _raw(job_id: str, at: datetime, source: str = "greenhouse") -> RawPosting:
    fields: dict[str, Any] = {
        "source": source,
        "source_job_id": job_id,
        "fetched_at": at,
        "source_url": f"https://boards.greenhouse.io/acme/jobs/{job_id}",
        "title": f"ML Engineer {job_id}",
        "company_name": "Acme Ltd",
        "location_raw": "London",
        "description": "<p>Build and ship machine learning models for our products.</p>",
        "payload": {},
    }
    return RawPosting(**fields)


def _run(
    engine: Engine, run_id: str, at: datetime, ids: list[str], *, complete: bool = True
) -> dict[str, int]:
    postings = [_raw(i, at) for i in ids]
    with engine.begin() as conn:
        store.normalise_postings(
            conn, run_id, postings, description_max_chars=5_000, raw_retention_days=90
        )
        ctx = StageContext(run_id, {"greenhouse": postings}, lambda: at, {"greenhouse": complete})
        return LifecycleStage().run(conn, ctx)


def _closed(engine: Engine) -> dict[str, datetime | None]:
    with engine.connect() as conn:
        rows = conn.execute(select(job.c.source_job_id, job.c.closed_at)).all()
    return {r.source_job_id: r.closed_at for r in rows}


def test_complete_fetch_closes_missing_job(engine: Engine) -> None:
    """AC-31: a complete fetch that no longer lists a seen job closes it."""
    _run(engine, "r1", T1, ["1", "2", "3", "4"])
    counts = _run(engine, "r2", T2, ["1", "2", "3"])
    assert _closed(engine) == {"1": None, "2": None, "3": None, "4": T2}
    assert counts["closed"] == 1


def test_partial_fetch_does_not_close(engine: Engine) -> None:
    """AC-31: a partial fetch closes nothing, even when jobs are missing."""
    _run(engine, "r1", T1, ["1", "2", "3", "4"])
    counts = _run(engine, "r2", T2, ["1", "2", "3"], complete=False)
    assert set(_closed(engine).values()) == {None}
    assert counts["closed"] == 0


def test_source_absent_from_run_is_untouched(engine: Engine) -> None:
    """AC-31: a source that failed outright (no postings entry) closes nothing."""
    _run(engine, "r1", T1, ["1", "2"])
    with engine.begin() as conn:
        ctx = StageContext("r2", {}, lambda: T2, {"greenhouse": False})
        assert LifecycleStage().run(conn, ctx)["closed"] == 0
    assert set(_closed(engine).values()) == {None}


def test_large_drop_needs_second_sighting(engine: Engine) -> None:
    """SPEC section 9: more than 50% missing closes only after a second complete miss."""
    _run(engine, "r1", T1, ["1", "2", "3", "4"])
    first = _run(engine, "r2", T2, ["1"])
    assert set(_closed(engine).values()) == {None}
    assert first["held_back"] == 3
    second = _run(engine, "r3", T3, ["1"])
    assert _closed(engine) == {"1": None, "2": T3, "3": T3, "4": T3}
    assert second["closed"] == 3


def test_reappearing_job_is_reopened(engine: Engine) -> None:
    """A closed job seen again is open again."""
    _run(engine, "r1", T1, ["1", "2", "3", "4"])
    _run(engine, "r2", T2, ["1", "2", "3"])
    counts = _run(engine, "r3", T3, ["1", "2", "3", "4"])
    assert _closed(engine)["4"] is None
    assert counts["reopened"] == 1


def test_close_missing_is_per_source(engine: Engine) -> None:
    """Jobs of another source are never closed by this source's fetch."""
    _run(engine, "r1", T1, ["1", "2"])
    with engine.begin() as conn:
        counts = close_missing(
            conn, "lever", seen_ids=set(), previous_ids={"x"}, closed_at=T2, complete=True
        )
    assert counts.closed == 0
    assert set(_closed(engine).values()) == {None}
