"""FR-2, FR-15 (AC-2, AC-15): normaliser output in the raw, reject and clean tables."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select

from atalanta.config.settings import Settings
from atalanta.domain.raw import RawPosting
from atalanta.normalise import store
from atalanta.storage.engine import create_db_engine
from atalanta.storage.tables import job, metadata, raw_posting, reject, run

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
PLANTED = ["jane.doe@talent.example", "07700 900123", "Jane Doe", "linkedin.com/in/jane-doe-1234"]
BODY = (
    "We are looking for a machine learning engineer to join the team and build models that "
    "are used by people across the company. Contact Jane Doe at jane.doe@talent.example or "
    "07700 900123, profile linkedin.com/in/jane-doe-1234."
)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    eng = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
    metadata.create_all(eng)
    with eng.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
    return eng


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
        "payload": {"recruiter": "Jane Doe", "contact": "jane.doe@talent.example"},
        **overrides,
    }
    return RawPosting(**fields)


def _run(engine: Engine, postings: list[RawPosting]) -> store.NormaliseCounts:
    with engine.begin() as conn:
        return store.normalise_postings(
            conn, "r1", postings, description_max_chars=5_000, raw_retention_days=90
        )


def _count(engine: Engine, table: Any) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()


def test_invalid_records_go_to_rejects_not_the_clean_layer(engine: Engine) -> None:
    """AC-2: three bad postings give no job rows, three distinct reject rows, counted."""
    counts = _run(
        engine,
        [
            _raw("1", title=" "),
            _raw("2", posted_at_raw="sometime soon"),
            _raw("3", company_name=None),
        ],
    )
    assert _count(engine, job) == 0
    assert _count(engine, reject) == 3
    with engine.connect() as conn:
        reasons = {r for (r,) in conn.execute(select(reject.c.reason))}
    assert reasons == {"empty_title", "unparseable_date", "missing_company"}
    assert counts.rejected_postings == 3
    assert counts.reject_reasons == {"empty_title": 1, "unparseable_date": 1, "missing_company": 1}


def test_valid_postings_are_stored_in_raw_and_clean(engine: Engine) -> None:
    counts = _run(engine, [_raw("1"), _raw("2")])
    assert (counts.received, counts.normalised, counts.rejected_postings) == (2, 2, 0)
    assert _count(engine, raw_posting) == 2
    assert _count(engine, job) == 2
    with engine.connect() as conn:
        row = conn.execute(select(job)).first()
        assert row is not None
        assert row.raw_posting_id is not None
        assert row.pii_stripped is True


def test_rejected_postings_still_keep_a_stripped_raw_row(engine: Engine) -> None:
    _run(engine, [_raw("1", title="")])
    assert _count(engine, raw_posting) == 1


def test_no_planted_pii_in_any_stored_value(engine: Engine) -> None:
    """AC-15: raw, reject and clean rows hold none of the planted personal values."""
    _run(engine, [_raw("1"), _raw("2", title="")])
    with engine.connect() as conn:
        stored = repr(
            [tuple(r) for t in (raw_posting, reject, job) for r in conn.execute(select(t))]
        )
    assert "Acme Ltd" in stored
    assert [v for v in PLANTED if v.lower() in stored.lower()] == []


def test_known_job_is_counted_as_existing_not_duplicated(engine: Engine) -> None:
    _run(engine, [_raw("1")])
    counts = _run(engine, [_raw("1")])
    assert (counts.normalised, counts.existing) == (0, 1)
    assert _count(engine, job) == 1


def test_retention_date_uses_the_configured_days(engine: Engine) -> None:
    _run(engine, [_raw("1")])
    with engine.connect() as conn:
        retain = conn.execute(select(raw_posting.c.retain_until)).scalar_one()
    assert (retain - NOW).days == 90


def test_nothing_is_written_if_the_strip_fails(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-15: a failing strip aborts before the first write; the transaction leaves no rows."""
    from atalanta.normalise import pipeline

    def boom(_: RawPosting) -> Any:
        raise RuntimeError("strip failed")

    monkeypatch.setattr(pipeline, "strip_raw_posting", boom)
    with pytest.raises(RuntimeError, match="strip failed"):
        _run(engine, [_raw("1")])
    assert _count(engine, raw_posting) == 0
