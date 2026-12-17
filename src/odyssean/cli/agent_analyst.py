"""`odyssean agent analyst run|show`: the Westwatch analyst's draft and its review (FR-45).

`run` writes a draft file and a pending proposal; `show` prints the draft for the maintainer.
Nothing here sends, publishes or merges the draft into the weekly email (Decision 7). Without
`--recordings` or `--live` the run uses no model and ends `agent_disabled`; a live run goes
through the same guard as the eval runs (`--live`, a printed estimate, `--approve-usd`).
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Annotated, Final, cast

import typer

from odyssean.agents.analyst.run import DRAFT_KIND, DRAFT_ROOT, AnalystOutcome, run_analyst
from odyssean.agents.analyst.source import MetricSource, StaticMetricSource
from odyssean.agents.analyst.spec import ANALYST_CAPS, analyst_prompt
from odyssean.agents.proposals import ProposalError, ProposalStore
from odyssean.cli.analyst_source import SnapshotMetricSource
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL
from odyssean.cli.live_options import ApprovalOption, LiveOption, exit_on_live_refusal
from odyssean.cli.snapshot import _require_database
from odyssean.config.settings import Settings, load_settings
from odyssean.evals.experiments.run import build_llm_client as build_recording_client
from odyssean.llm.factory import build_llm_client as build_provider_client
from odyssean.llm.null import NullLLM
from odyssean.llm.protocol import LLMClient
from odyssean.llm.recording import Mode, RecordingStore
from odyssean.llm.status_hint import hint_for_detail
from odyssean.snapshot.rows import parse_week
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

analyst_app = typer.Typer(
    help="Westwatch analyst (Agent B): draft commentary for maintainer review.",
    no_args_is_help=True,
)
EST_INPUT_TOKENS: Final = 6000
EST_OUTPUT_TOKENS: Final = 1024
STATUS_EXIT: Final = {
    "draft_saved": 0,
    "agent_disabled": EXIT_POLICY_REFUSAL,
    "no_data": EXIT_HARD_FAILURE,
    "not_completed": EXIT_HARD_FAILURE,
    "invalid_draft": EXIT_HARD_FAILURE,
    "checker_rejected": EXIT_HARD_FAILURE,
}


def _client(
    settings: Settings, recordings: Path | None, live: bool, approve_usd: float | None
) -> LLMClient:
    if recordings is None and not live:
        return NullLLM()
    if recordings is None:
        raise typer.BadParameter("--live needs --recordings DIR to record into", param_hint="live")
    mode: Mode = "record" if live else "replay"
    client = build_recording_client(
        mode=mode,
        store=RecordingStore(recordings),
        settings=settings.llm,
        inner_factory=lambda: build_provider_client(settings.llm),
        live=live,
        approve_usd=approve_usd,
        calls=ANALYST_CAPS.max_llm_calls,
        input_tokens_per_call=EST_INPUT_TOKENS,
        output_tokens_per_call=EST_OUTPUT_TOKENS,
        echo=typer.echo,
        prompt_hash=analyst_prompt().sha256,
    )
    # A RecordingClient has every LLMClient member; only `name` is a read-only property.
    return cast(LLMClient, client)


def _report(outcome: AnalystOutcome) -> None:
    typer.echo(f"status: {outcome.status}")
    if outcome.detail:
        typer.echo(f"detail: {outcome.detail}")
    if outcome.run is not None:
        run = outcome.run
        typer.echo(
            f"run {run.run_id}: {run.outcome}, {run.llm_calls} llm call(s), "
            f"{run.tool_calls} tool call(s), ${run.cost_usd:.4f}"
        )
        if run.outcome == "error" and run.detail:
            typer.echo(f"run detail: {run.detail}")
        hint = hint_for_detail(run.detail)
        if hint:
            typer.echo(f"hint: {hint}")
    if outcome.report is not None and not outcome.report.passed:
        for violation in outcome.report.violations:
            typer.echo(
                f"  paragraph {violation.paragraph + 1} claim {violation.claim + 1}: "
                f"{violation.code} ({violation.detail})"
            )
        typer.echo("The draft failed the numeric check and was not saved.")
    if outcome.status == "draft_saved":
        typer.echo(f"draft: {outcome.draft_file} (under the data directory)")
        typer.echo(f"proposal {outcome.proposal_id} is pending. Review it with:")
        typer.echo(f"  odyssean agent analyst show {outcome.proposal_id}")
        typer.echo("The draft is never added to or sent with the weekly email.")


@analyst_app.command("run")
def analyst_run(
    week: Annotated[str, typer.Option("--week", help="ISO week of the snapshot, e.g. 2026-W50.")],
    recordings: Annotated[
        Path | None, typer.Option(help="Replay (or, with --live, record) model calls here.")
    ] = None,
    live: LiveOption = False,
    approve_usd: ApprovalOption = None,
) -> None:
    """Draft commentary for WEEK from the stored snapshot figures."""
    try:
        parse_week(week)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    settings = load_settings()
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    with exit_on_live_refusal():
        llm = _client(settings, recordings, live, approve_usd)
    source: MetricSource = (
        SnapshotMetricSource(_require_database(settings)) if llm.enabled else StaticMetricSource([])
    )
    outcome = asyncio.run(
        run_analyst(
            llm,
            source,
            ProposalStore(engine),
            week=week,
            data_dir=settings.data_dir,
            transcript_dir=settings.data_dir / DRAFT_ROOT / "transcripts",
        )
    )
    _report(outcome)
    raise typer.Exit(STATUS_EXIT[outcome.status])


def _draft_path(settings: Settings, relative: str) -> Path:
    base = (settings.data_dir / DRAFT_ROOT).resolve()
    path = (settings.data_dir / relative).resolve()
    if not path.is_relative_to(base):
        raise ProposalError("the proposal points outside the analyst draft folder")
    return path


@analyst_app.command("show")
def analyst_show(proposal_id: Annotated[str, typer.Argument(help="Proposal id.")]) -> None:
    """Print a saved analyst draft for review. Approve or reject it with `agent approve|reject`."""
    settings = load_settings()
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    try:
        stored = ProposalStore(engine).get(proposal_id)
        if stored.kind != DRAFT_KIND:
            raise ProposalError(f"{proposal_id} is a {stored.kind} proposal, not an analyst draft")
        path = _draft_path(settings, str(stored.payload.get("draft_file", "")))
        text = path.read_text(encoding="utf-8")
    except (ProposalError, OSError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != stored.payload.get("sha256"):
        typer.echo("warning: the draft file changed after it was checked.", err=True)
    typer.echo(text)
    typer.echo(f"status: {stored.status} (week {stored.payload.get('week')}, run {stored.run_id})")
    typer.echo("This draft is not part of the weekly email and is never sent by Odyssean.")
