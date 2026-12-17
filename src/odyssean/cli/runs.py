"""`odyssean runs list | show`: the run history and one run's timeline (SPEC-004 FR-15)."""

from __future__ import annotations

from typing import Annotated

import typer
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings
from odyssean.observability.timeline import (
    DEFAULT_LIST_LIMIT,
    list_runs,
    load_run,
    render_list,
    render_run,
)
from odyssean.storage.engine import create_db_engine
from odyssean.storage.runs import force_unlock

runs_app = typer.Typer(help="Show past and running runs.", no_args_is_help=True)
NOT_READY = "the database is not ready; run `odyssean db migrate` first."


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_HARD_FAILURE)


@runs_app.command("list")
def runs_list(
    limit: Annotated[int, typer.Option(min=1, help="How many runs to show.")] = DEFAULT_LIST_LIMIT,
) -> None:
    """List recent runs, newest first."""
    engine = create_db_engine(load_settings())
    try:
        runs = list_runs(engine, limit)
    except (OperationalError, ProgrammingError) as exc:
        raise _fail(NOT_READY) from exc
    finally:
        engine.dispose()
    typer.echo(render_list(runs) if runs else "no runs recorded yet.")


@runs_app.command("show")
def runs_show(run_id: Annotated[str, typer.Argument(help="A run id from `runs list`.")]) -> None:
    """Show one run: its per-source table and event timeline (works while it is running)."""
    engine = create_db_engine(load_settings())
    try:
        detail = load_run(engine, run_id)
    except (OperationalError, ProgrammingError) as exc:
        raise _fail(NOT_READY) from exc
    finally:
        engine.dispose()
    if detail is None:
        raise _fail(f"run {run_id} not found; see `odyssean runs list`.")
    typer.echo(render_run(detail))


@runs_app.command("unlock")
def runs_unlock(
    force: Annotated[
        bool, typer.Option("--force", help="Release the run lock even if its lease is live.")
    ] = False,
) -> None:
    """Release a run lock left by a killed process; its run is marked `abandoned`.

    Normally unnecessary: a lock lapses 30 minutes after the last heartbeat and the next run
    takes it over. Use this to resume at once after a redeploy.
    """
    if not force:
        raise _fail("refusing to release the lock without --force.")
    engine = create_db_engine(load_settings())
    try:
        holder = force_unlock(engine)
    except (OperationalError, ProgrammingError) as exc:
        raise _fail(NOT_READY) from exc
    finally:
        engine.dispose()
    if holder is None:
        typer.echo("no run lock is held.")
    else:
        typer.echo(
            f"released the lock held by run {holder} (now abandoned); resume it with --resume."
        )
