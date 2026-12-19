"""`normalise_run` in bounded chunks: same results as one-by-one, few statements."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, func, insert, select

from odyssean.domain.raw import RawPosting
from odyssean.normalise import store
from odyssean.normalise.pipeline import normalise_posting
from odyssean.pii.posting import strip_raw_posting
from odyssean.storage.tables import job, job_observation, metadata, raw_posting, reject, run

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
BODY = (
    "We are looking for a machine learning engineer to join the team and build models that "
    "are used by people across the company. Contact Jane Doe at jane.doe@talent.example."
)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    with db_engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
    return db_engine


def _raw(source_job_id: str, **overrides: Any) -> RawPosting:
    fields: dict[str, Any] = {
        "source": "greenhouse",
        "source_job_id": source_job_id,
        "fetched_at": NOW,
        "source_url": f"https://boards.greenhouse.io/acme/jobs/{source_job_id}",
        "title": "ML Engineer",
        "company_name": "Acme Ltd",
        "location_raw": "London",
        "description": f"<p>{BODY}</p>",
        **overrides,
    }
    return RawPosting(**fields)


def _store_raw(engine: Engine, postings: list[RawPosting], run_id: str = "r1") -> None:
    """Write raw rows the way the sink does: stripped first."""
    with engine.begin() as conn:
        conn.execute(
            insert(raw_posting),
            [
                {
                    "run_id": run_id,
                    "source": p.source,
                    "source_job_id": p.source_job_id,
                    "fetched_at": p.fetched_at,
                    "retain_until": p.fetched_at + timedelta(days=90),
                    "payload": strip_raw_posting(p).posting.model_dump(mode="json"),
                }
                for p in postings
            ],
        )


def _normalise(engine: Engine, chunk_size: int = 1_000) -> store.NormaliseCounts:
    with engine.begin() as conn:
        return store.normalise_run(conn, "r1", description_max_chars=5_000, chunk_size=chunk_size)


def test_known_jobs_are_sighted_new_ones_inserted_and_duplicates_in_a_chunk_collapse(
    engine: Engine,
) -> None:
    later = NOW + timedelta(days=7)
    earlier = NOW - timedelta(days=7)
    _store_raw(engine, [_raw("known"), _raw("moved-back")])
    _normalise(engine)
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r2", started_at=later, status="running"))
    _store_raw(
        engine,
        [
            _raw("known", fetched_at=later),
            _raw("moved-back", fetched_at=earlier),
            _raw("fresh", fetched_at=later),
            _raw("fresh", fetched_at=later + timedelta(days=1)),
            _raw("bad", title=" "),
        ],
        run_id="r2",
    )
    with engine.begin() as conn:
        counts = store.normalise_run(conn, "r2", description_max_chars=5_000, chunk_size=2)
    assert (counts.received, counts.normalised, counts.existing) == (5, 1, 3)
    assert counts.rejected_postings == 1
    with engine.connect() as conn:
        seen = {
            sjid: (first, last)
            for sjid, first, last in conn.execute(
                select(job.c.source_job_id, job.c.first_seen_at, job.c.last_seen_at)
            )
        }
        assert conn.execute(select(func.count()).select_from(reject)).scalar_one() == 1
    assert seen["known"] == (NOW, later)
    assert seen["moved-back"] == (NOW, NOW)  # last_seen_at never moves backwards
    assert seen["fresh"] == (later, later + timedelta(days=1))


def test_stored_rows_normalise_to_the_same_jobs_as_the_full_pipeline(engine: Engine) -> None:
    """Rows are stripped when written, so the stage need not strip them again."""
    postings = [_raw(str(n), payload={"recruiter": "Jane Doe"}) for n in range(5)]
    _store_raw(engine, postings)
    _normalise(engine, chunk_size=2)
    with engine.connect() as conn:
        stored = {r.source_job_id: r for r in conn.execute(select(job))}
    for posting in postings:
        full = normalise_posting(strip_raw_posting(posting).posting, description_max_chars=5_000)
        assert full.job is not None
        row = stored[posting.source_job_id]
        assert row.description_text == full.job.description_text
        assert row.description_hash == full.job.description_hash
        assert "jane.doe@talent.example" not in row.description_text


def test_statement_count_does_not_grow_with_the_number_of_postings(engine: Engine) -> None:
    _store_raw(engine, [_raw(str(n)) for n in range(60)])
    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _count(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    counts = _normalise(engine, chunk_size=1_000)
    event.remove(engine, "before_cursor_execute", _count)
    assert counts.normalised == 60
    assert len(statements) < 15, len(statements)
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job_observation)).scalar_one() == 60
