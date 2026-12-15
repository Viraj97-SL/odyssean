"""FR-53: `eval export-metrics` copies aggregates, never content, into `ai_metric` (L86)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert, select
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.evals.export_metrics import export_metrics
from odyssean.storage.eval_tables import eval_metadata, eval_result, eval_run, llm_call
from odyssean.storage.tables import ai_metric, metadata

DAY = datetime(2026, 12, 9, 10, tzinfo=UTC)


def _call(call_id: str, model: str, usd: float, at: datetime = DAY) -> dict[str, object]:
    return {
        "call_id": call_id, "provider": "p", "model": model, "prompt_hash": "",
        "input_tokens": 10, "output_tokens": 5, "cost_usd": usd, "latency_ms": 1,
        "cache_hit": False, "outcome": "ok", "error_type": None, "created_at": at,
    }  # fmt: skip


def _seed_eval(engine: Engine) -> None:
    eval_metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            insert(llm_call),
            [_call("c1", "m-x", 0.25), _call("c2", "m-x", 0.25), _call("c3", "m-y", 1.0)],
        )
        conn.execute(
            insert(eval_run),
            [
                {"run_id": "e1", "experiment": "EXP-021", "arm": "judge-a", "status": "ok",
                 "reason": None, "exp_blob_hash": "h", "manifest": {}, "per_query": {},
                 "created_at": DAY},
                {"run_id": "e2", "experiment": "EXP-019", "arm": "bm25", "status": "ok",
                 "reason": None, "exp_blob_hash": "h", "manifest": {}, "per_query": {},
                 "created_at": DAY},
            ],
        )  # fmt: skip
        conn.execute(
            insert(eval_result),
            [
                {"run_id": "e1", "metric": "kappa", "value": 0.61, "n": 150},
                {"run_id": "e2", "metric": "kappa", "value": 0.99, "n": 150},
            ],
        )


def test_export_writes_aggregates_only_and_is_idempotent(db_engine: Engine, tmp_path: Path) -> None:
    """FR-53: cost per day and model plus judge kappa; a second export changes nothing."""
    from sqlalchemy import create_engine

    eval_engine = create_engine(f"sqlite:///{(tmp_path / 'eval.db').as_posix()}")
    _seed_eval(eval_engine)
    metadata.create_all(db_engine)

    assert export_metrics(eval_engine, db_engine, now=DAY) == 5
    assert export_metrics(eval_engine, db_engine, now=DAY) == 5

    with db_engine.connect() as conn:
        rows = {
            (r.metric, r.day, r.dimension): (r.value, r.n) for r in conn.execute(select(ai_metric))
        }
    assert rows[("llm_cost_usd", date(2026, 12, 9), "m-x")] == (pytest.approx(0.5), 2)
    assert rows[("llm_cost_usd", date(2026, 12, 9), "m-y")] == (pytest.approx(1.0), 1)
    assert rows[("judge_kappa", date(2026, 12, 9), "judge-a")] == (pytest.approx(0.61), 150)
    assert not any(k[2] == "bm25" for k in rows), "only the EXP-021 judge is exported"
    assert len(rows) == 5


def test_export_cli_needs_a_migrated_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FR-53: the command refuses, with the fix, when `ai_metric` does not exist yet."""
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)
    result = CliRunner().invoke(app, ["eval", "export-metrics"])
    assert result.exit_code == 1
    assert "db migrate" in result.output


def test_export_cli_end_to_end(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """FR-53: after `db migrate` the command exports; with an empty eval store it writes none."""
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)
    runner = CliRunner()
    assert runner.invoke(app, ["db", "migrate"]).exit_code == 0
    result = runner.invoke(app, ["eval", "export-metrics"])
    assert result.exit_code == 0, result.output
    assert "exported 0 aggregate row(s)" in result.output
