"""FR-30, C57: persisted match results; dismiss and save lists (no ranking feedback, OQ 6)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert, select

from odyssean.config.settings import Settings
from odyssean.cv.delete import delete_cv, verify_cv_deleted
from odyssean.domain.errors import ProfileNotFound
from odyssean.match.results import ResultsStore, StoredMatch
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import cv_file, job_mark

NOW = datetime(2026, 12, 13, tzinfo=UTC)
CV = "cv_aaaa"


def _insert_cv(engine: Engine, cv_id: str, content_hash: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(cv_file).values(
                cv_id=cv_id,
                content_hash=content_hash,
                extension=".pdf",
                size_bytes=1,
                page_count=1,
                stored_path="x",
                created_at=NOW,
            )
        )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[tuple[ResultsStore, Engine, Settings]]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    _insert_cv(engine, CV, "h1")
    yield ResultsStore(engine), engine, settings
    engine.dispose()


def _matches(*job_ids: str) -> list[StoredMatch]:
    return [
        StoredMatch(
            job_id=job_id,
            rank=rank,
            score=1.0 - rank / 10,
            stage_scores={"rerank": 0.5},
            ordered_by="fusion",
            detail={"flags": []},
        )
        for rank, job_id in enumerate(job_ids, start=1)
    ]


def _run(results: ResultsStore, run_id: str, jobs: tuple[str, ...], at: datetime = NOW) -> None:
    results.start_run(run_id, CV, at)
    results.save_results(run_id, _matches(*jobs))
    results.finish_run(run_id, "ok", {"seed": 1}, at)


def test_dismissed_hidden_from_default_list(
    store: tuple[ResultsStore, Engine, Settings],
) -> None:
    """FR-30: a dismissed job leaves the default list and shows only when asked for."""
    results, _, _ = store
    _run(results, "r1", ("j1", "j2", "j3"))
    results.dismiss(CV, "j2", NOW)
    default = results.list_results(CV)
    assert [m.job_id for m in default] == ["j1", "j3"]
    assert [m.rank for m in default] == [1, 3]  # ranks are the run's, not renumbered
    everything = results.list_results(CV, include_dismissed=True)
    assert [(m.job_id, m.mark) for m in everything] == [
        ("j1", None),
        ("j2", "dismissed"),
        ("j3", None),
    ]


def test_save_list_and_mark_changes(store: tuple[ResultsStore, Engine, Settings]) -> None:
    results, _, _ = store
    _run(results, "r1", ("j1", "j2"))
    results.save(CV, "j1", NOW)
    assert [m.job_id for m in results.list_results(CV, saved_only=True)] == ["j1"]
    results.dismiss(CV, "j1", NOW)  # one mark per job: dismissing replaces saving
    assert results.list_results(CV, saved_only=True) == []
    results.clear_mark(CV, "j1")
    assert [m.job_id for m in results.list_results(CV)] == ["j1", "j2"]


def test_marks_persist_across_runs_and_do_not_change_scores(
    store: tuple[ResultsStore, Engine, Settings],
) -> None:
    """Open question 6: marks only filter; ranks and scores are exactly what the run produced."""
    results, _, _ = store
    _run(results, "r1", ("j1", "j2"))
    before = results.list_results(CV, include_dismissed=True)
    results.dismiss(CV, "j2", NOW)
    after = results.list_results(CV, include_dismissed=True)
    assert [(m.job_id, m.rank, m.score) for m in after] == [
        (m.job_id, m.rank, m.score) for m in before
    ]
    _run(results, "r2", ("j2", "j1"), NOW + timedelta(minutes=1))
    assert [m.job_id for m in results.list_results(CV)] == ["j1"]


def test_latest_finished_run_is_default_and_manifest_roundtrips(
    store: tuple[ResultsStore, Engine, Settings],
) -> None:
    results, _, _ = store
    _run(results, "r1", ("j1",))
    _run(results, "r2", ("j9",), NOW + timedelta(minutes=1))
    results.start_run("r3", CV, NOW + timedelta(minutes=2))  # still running: not listed
    assert [m.job_id for m in results.list_results(CV)] == ["j9"]
    assert [m.job_id for m in results.list_results(CV, run_id="r1")] == ["j1"]
    assert results.manifest("r2") == {"seed": 1}
    stored = results.list_results(CV)[0]
    assert stored.stage_scores == {"rerank": 0.5}
    assert stored.ordered_by == "fusion"


def test_unknown_cv_is_refused(store: tuple[ResultsStore, Engine, Settings]) -> None:
    results, _, _ = store
    with pytest.raises(ProfileNotFound):
        results.dismiss("cv_missing", "j1", NOW)


def test_delete_cv_removes_marks_and_results(
    store: tuple[ResultsStore, Engine, Settings],
) -> None:
    """FR-7 stays true with C57's tables: marks and results go with the CV, others stay."""
    results, engine, settings = store
    _insert_cv(engine, "cv_bbbb", "h2")
    _run(results, "r1", ("j1",))
    results.dismiss(CV, "j1", NOW)
    results.dismiss("cv_bbbb", "j1", NOW)
    delete_cv(engine, settings, CV)
    assert verify_cv_deleted(engine, settings, CV) == []
    assert results.list_results(CV) == []
    with engine.connect() as conn:
        left = conn.execute(select(job_mark.c.cv_id)).scalars().all()
    assert left == ["cv_bbbb"]
