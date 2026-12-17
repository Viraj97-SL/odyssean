"""SPEC-004 FR-7 to FR-11: skills, observations, snapshot metrics, companies and views."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select, text

from odyssean.config.settings import SalarySettings
from odyssean.dedup.lifecycle import close_missing
from odyssean.domain.employer import Employer
from odyssean.domain.raw import RawPosting
from odyssean.enrich.company_sync import sync_companies
from odyssean.enrich.skill_store import CONFIDENCE, skill_id_for, skill_rows
from odyssean.enrich.stage import enrich_pending
from odyssean.pipeline.sink import PostingSink
from odyssean.pipeline.stage import NormaliseStage, StageContext
from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.store import flatten, record_snapshot
from odyssean.storage.employers import add_employer
from odyssean.storage.migrate import upgrade_to_head
from odyssean.storage.tables import (
    company,
    job,
    job_observation,
    job_skill,
    run,
    run_source,
    skill,
    snapshot,
    snapshot_metric,
)
from snapshot_helpers import WEEK, many, posting_row

T1 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
T2 = T1 + timedelta(days=7)
SETTINGS = type("S", (), {"description_max_chars": 15_000, "raw_retention_days": 90})()


@pytest.fixture
def engine(db_engine: Engine, tmp_path: Path) -> Engine:
    upgrade_to_head(db_engine, snapshot_dir=tmp_path / "snapshots")
    return db_engine


def _posting(n: int, at: datetime, **fields: Any) -> RawPosting:
    base: dict[str, Any] = {
        "source": "greenhouse",
        "source_job_id": f"gh-{n}",
        "fetched_at": at,
        "title": "Machine Learning Engineer",
        "company_name": "Acme Ltd",
        "location_raw": "London",
        "source_url": f"https://example.com/gh/{n}",
        "description": "We use Python, PyTorch and SQL to build models.",
    }
    return RawPosting(**(base | fields))


def _run_normalise(engine: Engine, run_id: str, at: datetime, postings: list[RawPosting]) -> None:
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id=run_id, started_at=at, status="running"))
        conn.execute(insert(run_source).values(run_id=run_id, source="greenhouse", status="ok"))
    PostingSink(engine, run_id, retention_days=90).write_batch(
        "greenhouse", postings, pages=1, total=len(postings)
    )
    with engine.begin() as conn:
        NormaliseStage(SETTINGS).run(conn, StageContext(run_id, lambda: at))


def _enrich(engine: Engine) -> None:
    with engine.begin() as conn:
        enrich_pending(conn, SalarySettings())


def test_skill_id_is_a_stable_slug() -> None:
    assert skill_id_for("Python") == "python"
    assert skill_id_for("C++") == "c++"
    assert skill_id_for("C#") == "c#"
    assert skill_id_for("Machine learning") == "machine-learning"
    assert skill_id_for("!!!") == "skill"


def test_migration_and_application_agree_on_skill_ids() -> None:
    """The migration keeps its own copy of the slug rule; it must not drift."""
    import importlib

    migration = importlib.import_module("odyssean.storage.migrations.versions.0005_analytics_store")
    for label in ("Python", "C++", "C#", "Machine learning", "Natural-language processing", "R"):
        assert migration.skill_id_for(label) == skill_id_for(label)


def test_skill_rows_dedupe_and_record_the_match_kind() -> None:
    dims, links = skill_rows(
        "j1",
        [
            {"label": "Python", "alias": "python", "esco_uri": None},
            {"label": "Python", "alias": "py", "esco_uri": None},
        ],
    )
    assert [d["skill_id"] for d in dims] == ["python"]
    assert len(links) == 1
    assert links[0]["source"] == "lexicon"
    assert links[0]["confidence"] == CONFIDENCE["lexicon"]


def test_enrichment_fills_skill_and_job_skill(engine: Engine) -> None:
    """AC-8 (FR-7): one job_skill row per extracted skill, pointing at a canonical skill row."""
    _run_normalise(engine, "r1", T1, [_posting(1, T1)])
    _enrich(engine)
    with engine.connect() as conn:
        names = set(
            conn.execute(
                select(skill.c.name).join(job_skill, job_skill.c.skill_id == skill.c.skill_id)
            ).scalars()
        )
        sources = set(conn.execute(select(job_skill.c.source)).scalars())
    assert {"Python", "SQL"} <= names
    assert sources <= {"lexicon", "esco"}


def test_reenriching_replaces_job_skills(engine: Engine) -> None:
    _run_normalise(engine, "r1", T1, [_posting(1, T1)])
    _enrich(engine)
    with engine.begin() as conn:
        before = conn.execute(select(func.count()).select_from(job_skill)).scalar_one()
        conn.execute(text("UPDATE job_enrichment SET enrichment_version = 'old'"))
    _enrich(engine)
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job_skill)).scalar_one() == before


def test_job_observation_keeps_the_salary_seen_each_run(engine: Engine) -> None:
    """AC-9 (FR-8): the job row keeps the first salary; each run's observation has its own."""
    _run_normalise(
        engine, "r1", T1, [_posting(1, T1, salary_min=Decimal(50000), salary_max=Decimal(60000))]
    )
    _run_normalise(
        engine, "r2", T2, [_posting(1, T2, salary_min=Decimal(55000), salary_max=Decimal(65000))]
    )
    with engine.connect() as conn:
        rows = (
            conn.execute(select(job_observation).order_by(job_observation.c.seen_at))
            .mappings()
            .all()
        )
        first = conn.execute(select(job.c.salary_min)).scalar_one()
    assert [r["run_id"] for r in rows] == ["r1", "r2"]
    assert [Decimal(str(r["salary_min"])) for r in rows] == [Decimal(50000), Decimal(55000)]
    assert all(r["is_open"] for r in rows)
    assert Decimal(str(first)) == Decimal(50000)


def test_rerunning_the_normalise_stage_adds_no_second_observation(engine: Engine) -> None:
    _run_normalise(engine, "r1", T1, [_posting(1, T1)])
    with engine.begin() as conn:
        NormaliseStage(SETTINGS).run(conn, StageContext("r1", lambda: T1))
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job_observation)).scalar_one() == 1


def test_closing_a_job_records_a_closed_observation(engine: Engine) -> None:
    _run_normalise(engine, "r1", T1, [_posting(1, T1), _posting(2, T1)])
    _run_normalise(engine, "r2", T2, [_posting(1, T2)])
    with engine.begin() as conn:
        counts = close_missing(
            conn,
            "greenhouse",
            seen_ids={"gh-1"},
            previous_ids={"gh-1", "gh-2"},
            closed_at=T2,
            complete=True,
            run_id="r2",
        )
        assert counts.closed == 1
    with engine.connect() as conn:
        closed = conn.execute(
            select(job_observation.c.run_id, job_observation.c.is_open).where(
                job_observation.c.is_open.is_(False)
            )
        ).all()
    assert [tuple(r) for r in closed] == [("r2", False)]


def _snapshot_data() -> SnapshotData:
    rows = [
        *many(30, role_family="ml_engineer", salary_gbp=70000.0),
        *many(25, role_family="data_scientist", skills=frozenset({"Python", "SQL"})),
        *[posting_row(role_family="research", seniority="lead_plus") for _ in range(3)],
    ]
    return build_snapshot_data(rows, SnapshotParams(week=WEEK))


def test_flatten_marks_suppressed_cells_without_values() -> None:
    """AC-10 (FR-9): a suppressed cell is flagged and carries no value or count."""
    rows = flatten(_snapshot_data())
    suppressed = [r for r in rows if r.suppressed]
    assert suppressed
    assert all(r.value is None and r.n is None for r in suppressed)
    cells = {
        r.key: r for r in rows if r.metric == "breakdown_cell" and r.dimension == "role_family"
    }
    assert cells["ml_engineer"].n == 30
    assert cells["ml_engineer"].suppressed is False
    assert cells["research"].suppressed is True


def test_record_snapshot_writes_one_snapshot_and_its_metrics(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=T1, status="ok"))
        sid = record_snapshot(
            conn, _snapshot_data(), run_id="r1", built_at=T2, params={"min_cell": 20}
        )
    with engine.connect() as conn:
        head = conn.execute(select(snapshot).where(snapshot.c.snapshot_id == sid)).mappings().one()
        metrics = (
            conn.execute(
                select(snapshot_metric.c.metric).where(snapshot_metric.c.snapshot_id == sid)
            )
            .scalars()
            .all()
        )
        hidden = conn.execute(
            select(snapshot_metric.c.value, snapshot_metric.c.n).where(
                snapshot_metric.c.suppressed.is_(True)
            )
        ).all()
    assert (head["week"], head["run_id"], head["params"]) == (WEEK, "r1", {"min_cell": 20})
    assert {"open_roles", "breakdown_cell", "salary_median", "sponsorship_share"} <= set(metrics)
    assert hidden
    assert all(v is None and n is None for v, n in hidden)


def test_snapshot_metrics_are_deleted_with_their_snapshot(engine: Engine) -> None:
    with engine.begin() as conn:
        sid = record_snapshot(conn, _snapshot_data(), run_id=None, built_at=T2, params={})
        conn.execute(snapshot.delete().where(snapshot.c.snapshot_id == sid))
        assert conn.execute(select(func.count()).select_from(snapshot_metric)).scalar_one() == 0


def test_company_is_linked_to_its_employer(engine: Engine) -> None:
    """AC-11 (FR-10): a registered employer links its company row and its jobs."""
    with engine.begin() as conn:
        add_employer(
            conn, Employer(employer_id="e1", name="Acme", ats_vendor=None, board_slug=None)
        )
    _run_normalise(engine, "r1", T1, [_posting(1, T1), _posting(2, T1, company_name="Other Co")])
    _enrich(engine)
    with engine.connect() as conn:
        companies = {
            r.company_norm: r.employer_id for r in conn.execute(select(company)).mappings().all()
        }
        linked = conn.execute(
            select(job.c.employer_id).where(job.c.company_norm == "acme")
        ).scalar_one()
    assert companies == {"acme": "e1", "other": None}
    assert linked == "e1"


def test_company_sync_is_idempotent_and_tracks_last_seen(engine: Engine) -> None:
    _run_normalise(engine, "r1", T1, [_posting(1, T1)])
    with engine.begin() as conn:
        assert sync_companies(conn) == 1
        assert sync_companies(conn) == 0
    _run_normalise(engine, "r2", T2, [_posting(1, T2)])
    with engine.begin() as conn:
        assert sync_companies(conn) == 1
        assert conn.execute(select(company.c.last_seen_at)).scalar_one() == T2


def test_views_return_the_job_with_skills_and_the_role_skill_salary(engine: Engine) -> None:
    """AC-12 (FR-11): both views work on this backend."""
    _run_normalise(
        engine,
        "r1",
        T1,
        [
            _posting(
                1,
                T1,
                salary_min=Decimal(50000),
                salary_max=Decimal(70000),
                salary_currency="GBP",
                salary_period_raw="year",
            ),
            _posting(2, T1, title="Machine Learning Engineer II"),
        ],
    )
    _enrich(engine)
    with engine.connect() as conn:
        full = conn.execute(
            text("SELECT job_id, role_family, skills, company_display_name FROM v_job_full")
        ).all()
        stats = conn.execute(
            text(
                "SELECT n_jobs, n_with_salary, avg_salary_gbp FROM v_role_skill_salary "
                "WHERE skill = 'Python'"
            )
        ).all()
    assert len(full) == 2
    assert all("Python" in row.skills for row in full)
    assert all(row.company_display_name == "Acme Ltd" for row in full)
    assert len(stats) == 1
    assert stats[0].n_jobs == 2
    assert stats[0].n_with_salary == 1
    assert float(stats[0].avg_salary_gbp) == pytest.approx(60000.0)


def test_a_resumed_run_closes_jobs_its_earlier_attempt_saw_open(engine: Engine) -> None:
    """Review 7: the open observation of the first attempt becomes the closing one, not skipped."""
    _run_normalise(engine, "r1", T1, [_posting(1, T1), _posting(2, T1)])
    with engine.begin() as conn:
        # The first attempt of r2 saw gh-2 open, then died before the lifecycle stage.
        conn.execute(insert(run).values(run_id="r2", started_at=T2, status="failed"))
    _run_normalise_into(engine, "r2", T2, [_posting(1, T2), _posting(2, T2)])
    with engine.begin() as conn:
        close_missing(
            conn,
            "greenhouse",
            seen_ids={"gh-1"},
            previous_ids={"gh-1", "gh-2"},
            closed_at=T2,
            complete=True,
            run_id="r2",
        )
    with engine.connect() as conn:
        open_flags = dict(
            conn.execute(
                select(job.c.source_job_id, job_observation.c.is_open)
                .join(job_observation, job_observation.c.job_id == job.c.job_id)
                .where(job_observation.c.run_id == "r2")
            ).all()
        )
    assert open_flags == {"gh-1": True, "gh-2": False}


def _run_normalise_into(
    engine: Engine, run_id: str, at: datetime, postings: list[RawPosting]
) -> None:
    """Like `_run_normalise` for a run row that already exists."""
    with engine.begin() as conn:
        conn.execute(insert(run_source).values(run_id=run_id, source="greenhouse", status="ok"))
    PostingSink(engine, run_id, retention_days=90).write_batch(
        "greenhouse", postings, pages=1, total=len(postings)
    )
    with engine.begin() as conn:
        NormaliseStage(SETTINGS).run(conn, StageContext(run_id, lambda: at))


def test_recording_a_snapshot_twice_for_a_run_replaces_the_first(engine: Engine) -> None:
    """Review LOW: re-running the snapshot step must not duplicate rows."""
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=T1, status="ok"))
        record_snapshot(conn, _snapshot_data(), run_id="r1", built_at=T1, params={})
        record_snapshot(conn, _snapshot_data(), run_id="r1", built_at=T2, params={"again": True})
    with engine.connect() as conn:
        heads = conn.execute(select(snapshot.c.params)).scalars().all()
        orphans = conn.execute(
            select(func.count())
            .select_from(snapshot_metric)
            .where(snapshot_metric.c.snapshot_id.not_in(select(snapshot.c.snapshot_id)))
        ).scalar_one()
    assert heads == [{"again": True}]
    assert orphans == 0
