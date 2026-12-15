"""`eval export-metrics`: copy aggregate AI figures into the jobs database for dashboards."""

from __future__ import annotations

import typer
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings
from odyssean.evals.export_metrics import export_metrics
from odyssean.storage.engine import create_db_engine
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store
from odyssean.storage.tables import ai_metric


def export_metrics_command() -> None:
    """Write LLM cost per day and model and judge kappa to the `ai_metric` table (no content)."""
    settings = load_settings()
    eval_engine = ensure_eval_store(settings)
    target = create_db_engine(settings)
    try:
        migrate_eval_store(eval_engine, settings)
        if not inspect(target).has_table(ai_metric.name):
            typer.echo(
                "error: the database is not at the latest schema; run `odyssean db migrate`.",
                err=True,
            )
            raise typer.Exit(EXIT_HARD_FAILURE)
        count = export_metrics(eval_engine, target)
    except SQLAlchemyError as exc:
        typer.echo(f"error: export failed ({type(exc).__name__}).", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    finally:
        eval_engine.dispose()
        target.dispose()
    typer.echo(f"exported {count} aggregate row(s) to ai_metric (no content).")
