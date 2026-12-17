"""FR-19 (AC-19): merge audit trail, `dedup explain`, and re-running dedup offline."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import pytest_socket
from sqlalchemy import Engine, insert, select, update
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import DedupSettings, Settings
from odyssean.dedup.audit import explain, render_explanation, run_dedup
from odyssean.domain.raw import RawPosting
from odyssean.normalise import store
from odyssean.storage.engine import create_db_engine
from odyssean.storage.migrate import upgrade_to_head
from odyssean.storage.tables import dedup_merge, job, metadata, run

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
PARAMS = DedupSettings()
BODY = (
    "You will design train and ship machine learning models that rank search results for "
    "millions of shoppers, working with data engineers and product managers in London."
)
OTHER = (
    "Our finance team needs an analyst to prepare monthly management accounts, reconcile "
    "ledgers and support the annual audit for the group's subsidiaries across the UK."
)

runner = CliRunner()


def _raw(sid: str, title: str, body: str, *, source: str = "greenhouse", day: int = 0) -> Any:
    return RawPosting(
        source=source,
        source_job_id=sid,
        fetched_at=T0 + timedelta(days=day),
        source_url=f"https://boards.example.com/acme/jobs/{sid}",
        title=title,
        company_name="Acme Ltd",
        location_raw="London",
        description=f"<p>{body}</p>",
        payload={},
    )


def _seed(engine: Engine) -> dict[str, str]:
    """Four postings: an exact-key repeat on another board, a reworded repost, and a loner."""
    postings = [
        _raw("1", "ML Engineer", BODY, day=0),
        _raw("2", "ML Engineer", OTHER, source="lever", day=1),  # same key as 1
        _raw("3", "Senior Machine Learning Engineer, Search", BODY, source="ashby", day=2),
        _raw("4", "Finance Analyst", OTHER, day=3),
    ]
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=T0, status="running"))
        store.normalise_postings(
            conn, "r1", postings, description_max_chars=5_000, raw_retention_days=90
        )
        rows = conn.execute(select(job.c.job_id, job.c.source_job_id)).all()
    return {r.source_job_id: r.job_id for r in rows}


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _state(engine: Engine) -> dict[str, Any]:
    with engine.connect() as conn:
        jobs = conn.execute(
            select(job.c.job_id, job.c.dedup_cluster_id, job.c.is_canonical).order_by(job.c.job_id)
        ).all()
        merges = conn.execute(
            select(
                dedup_merge.c.job_id,
                dedup_merge.c.merged_into,
                dedup_merge.c.cluster_id,
                dedup_merge.c.rule,
                dedup_merge.c.similarity,
            ).order_by(dedup_merge.c.job_id)
        ).all()
    return {"jobs": [tuple(r) for r in jobs], "merges": [tuple(r) for r in merges]}


def test_dedup_assigns_clusters_and_records_every_merge(engine: Engine) -> None:
    ids = _seed(engine)
    with engine.begin() as conn:
        result = run_dedup(conn, PARAMS)
    assert result.merged == 2
    assert result.by_rule == {"exact_key": 1, "minhash_lsh": 1}
    state = _state(engine)
    clusters = {jid: cluster for jid, cluster, _ in state["jobs"]}
    assert clusters[ids["1"]] == clusters[ids["2"]] == clusters[ids["3"]] == ids["1"]
    assert clusters[ids["4"]] == ids["4"]
    canonical = {jid for jid, _, is_canonical in state["jobs"] if is_canonical}
    assert canonical == {ids["1"], ids["4"]}
    by_job = {m[0]: m for m in state["merges"]}
    assert by_job[ids["2"]][3:] == ("exact_key", 1.0)
    assert by_job[ids["3"]][3] == "minhash_lsh"
    assert by_job[ids["3"]][4] >= PARAMS.threshold


def test_explain_prints_rule_similarity_and_members(engine: Engine) -> None:
    """AC-19: rule, similarity score and member ids are shown for a merged job."""
    ids = _seed(engine)
    with engine.begin() as conn:
        run_dedup(conn, PARAMS)
    with engine.connect() as conn:
        merged = render_explanation(explain(conn, ids["3"]))
        canonical = render_explanation(explain(conn, ids["1"]))
        loner = render_explanation(explain(conn, ids["4"]))
        assert explain(conn, "j_missing") is None
    assert "minhash_lsh" in merged
    assert "similarity" in merged
    for key in ("1", "3"):
        assert ids[key] in merged
    assert "canonical" in canonical
    assert ids["2"] in canonical
    assert ids["3"] in canonical
    assert "no merges" in loner


def test_rerun_from_clean_matches_without_network(engine: Engine) -> None:
    """AC-19: wiping the dedup state and re-running offline reproduces the same result."""
    # `socket_disabled` blocks getaddrinfo even for 127.0.0.1, and pg8000 connects lazily, so a
    # fixture-order guarantee is not enough. Seed first, which leaves an open connection in the
    # engine's pool (QueuePool, pool_pre_ping reuses it with no new lookup), then block sockets.
    _seed(engine)
    with engine.connect():
        pass
    pytest_socket.disable_socket()
    try:
        _assert_rerun_reproduces(engine)
    finally:
        pytest_socket.enable_socket()


def _assert_rerun_reproduces(engine: Engine) -> None:
    with engine.begin() as conn:
        run_dedup(conn, PARAMS)
    first = _state(engine)
    with engine.begin() as conn:
        conn.execute(dedup_merge.delete())
        conn.execute(update(job).values(dedup_cluster_id=job.c.job_id, is_canonical=True))
    assert _state(engine)["merges"] == []
    with engine.begin() as conn:
        run_dedup(conn, PARAMS)
    assert _state(engine) == first
    with engine.begin() as conn:
        run_dedup(conn, PARAMS)  # and a third run changes nothing
    assert _state(engine) == first


@pytest.fixture
def cli_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Engine:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    engine = create_db_engine(Settings(_env_file=None, data_dir=tmp_path / "data"))
    upgrade_to_head(engine, snapshot_dir=tmp_path / "snap")
    return engine


def test_cli_explain(cli_db: Engine) -> None:
    """AC-19: `odyssean dedup explain <job_id>` prints rule, similarity and member ids."""
    ids = _seed(cli_db)
    with cli_db.begin() as conn:
        run_dedup(conn, PARAMS)
    out = runner.invoke(app, ["dedup", "explain", ids["3"]])
    assert out.exit_code == 0, out.output
    assert "minhash_lsh" in out.output
    assert ids["1"] in out.output
    missing = runner.invoke(app, ["dedup", "explain", "j_nope"])
    assert missing.exit_code == 1
    assert "not found" in missing.output
