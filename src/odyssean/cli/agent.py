"""The `agent` command group: review what agents proposed (FR-37).

Agents never write. A person lists pending proposals here and approves or rejects each one;
approving an employer proposal writes a CSV for `odyssean employers import`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from odyssean.agents.proposals import (
    EMPLOYER_KIND,
    ProposalError,
    ProposalStore,
    Status,
    export_employer_csv,
)
from odyssean.cli.agent_analyst import analyst_app
from odyssean.cli.agent_discover import discover_app
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings
from odyssean.storage.eval_store import ensure_eval_store, eval_store_path, migrate_eval_store

agent_app = typer.Typer(help="Review proposals made by agents.", no_args_is_help=True)
EXPORT_DIRNAME = "exports"
agent_app.add_typer(analyst_app, name="analyst")
agent_app.add_typer(discover_app, name="discover")


def _store() -> tuple[ProposalStore, Path]:
    settings = load_settings()
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine), eval_store_path(settings).parent / EXPORT_DIRNAME


@agent_app.command("list")
def agent_list(
    status: Annotated[str | None, typer.Option(help="pending, approved or rejected.")] = None,
) -> None:
    """List proposals (all statuses unless --status is given)."""
    if status not in (None, "pending", "approved", "rejected"):
        typer.echo("error: --status must be pending, approved or rejected.", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    store, _ = _store()
    shown: Status | None = status  # type: ignore[assignment]
    items = store.list_proposals(status=shown)
    for item in items:
        label = item.payload.get("name", "")
        typer.echo(f"{item.proposal_id}\t{item.kind}\t{item.status}\t{label}\trun {item.run_id}")
    typer.echo(f"{len(items)} proposal(s).")


@agent_app.command("approve")
def agent_approve(
    proposal_id: Annotated[str, typer.Argument(help="Proposal id.")],
    out: Annotated[
        Path | None, typer.Option(help="CSV path (default: under the eval store).")
    ] = None,
) -> None:
    """Approve a pending employer proposal and write its CSV for `employers import`."""
    store, exports = _store()
    try:
        approved = store.decide(proposal_id, approve=True)
        if approved.kind != EMPLOYER_KIND:
            typer.echo(f"approved {proposal_id} ({approved.kind}); nothing to export.")
            return
        path = export_employer_csv(approved, out or exports / f"{proposal_id}.csv")
    except (ProposalError, OSError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    typer.echo(f"approved {proposal_id}; wrote {path}")
    typer.echo(f"next: odyssean employers import {path}")


@agent_app.command("reject")
def agent_reject(proposal_id: Annotated[str, typer.Argument(help="Proposal id.")]) -> None:
    """Reject a pending proposal."""
    store, _ = _store()
    try:
        store.decide(proposal_id, approve=False)
    except ProposalError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    typer.echo(f"rejected {proposal_id}")
