"""`odyssean agent discover run`: employer discovery that leaves proposals only (FR-38, FR-39).

Nothing here writes the employer registry. Boards that pass the acceptance rule become pending
proposals; a person reviews them with `odyssean agent list`, `approve` and `reject`. The agent
mode sends only company names and public ATS data (no CV or profile text) and never spends
without approval (FR-14): `--live` prints an estimate and needs `--approve-usd` to cover it,
answers are recorded under `--recordings`, and `--recordings` alone replays them offline.
`--baseline` runs the rule-based discovery with no model.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final, cast

import typer
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.agents.careers_fetch import CareersFetcher, careers_tools
from odyssean.agents.discovery_agent import DISCOVERY_CAPS, INSTRUCTIONS_FILE, discovery_spec
from odyssean.agents.discovery_arms import ArmOutcome, run_agent_arm, run_baseline_arm
from odyssean.agents.discovery_baseline import Candidate, load_candidates
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import BoardVerifier, SourcesCheckVerifier
from odyssean.agents.proposals import ProposalStore
from odyssean.cli import wiring
from odyssean.cli.errors import exit_on_domain_errors
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_USAGE
from odyssean.cli.live_options import ApprovalOption, LiveOption, exit_on_live_refusal
from odyssean.config.settings import Settings, load_settings
from odyssean.evals.experiments.run import build_llm_client as build_recording_client
from odyssean.llm.factory import build_llm_client
from odyssean.llm.live_guard import LiveNotRequestedError
from odyssean.llm.protocol import LLMClient, LLMUnavailableError
from odyssean.llm.recording import Mode, RecordingStore
from odyssean.llm.status_hint import hint_for_detail
from odyssean.prompts.loader import load_prompt
from odyssean.seed import seed_path
from odyssean.storage.employers import list_employers
from odyssean.storage.engine import create_db_engine, resolve_database_url, sqlalchemy_url
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

discover_app = typer.Typer(help="Discover employers (proposals only).", no_args_is_help=True)
CALLS_PER_CANDIDATE: Final = 3
EST_INPUT_TOKENS: Final = 6000
EST_OUTPUT_TOKENS: Final = 512
NO_AGENT_ARM: Final = (
    "the agent arm makes paid LLM calls: pass --live with --approve-usd and --recordings DIR, "
    "or --recordings DIR alone to replay; use --baseline for no-model discovery"
)


def known_employers(settings: Settings) -> list[KnownEmployer]:
    """Active registry employers; none when the database has not been created yet."""
    url = sqlalchemy_url(resolve_database_url(settings))
    if url.get_backend_name() == "sqlite" and url.database and not Path(url.database).exists():
        return []
    engine = create_db_engine(settings)
    try:
        with engine.connect() as conn:
            rows = list_employers(conn, active_only=True)
    except (OperationalError, ProgrammingError):
        return []
    finally:
        engine.dispose()
    return [
        KnownEmployer(name=e.name, ats_vendor=e.ats_vendor, board_slug=e.board_slug) for e in rows
    ]


def _build_verifier(settings: Settings) -> BoardVerifier:
    """The `sources check` path on the shared HTTP client (replaced in tests)."""
    return SourcesCheckVerifier(
        wiring.load_registry(settings),
        wiring.make_http_client(settings),
        now=lambda: datetime.now(UTC),
    )


def _build_llm(settings: Settings) -> LLMClient:
    return build_llm_client(settings.llm)


def estimated_calls(settings: Settings, candidate_count: int) -> int:
    """Worst-case model calls: a few per candidate, bounded by the agent cap and the config cap."""
    wanted = CALLS_PER_CANDIDATE * candidate_count + 1
    return min(wanted, DISCOVERY_CAPS.max_llm_calls, settings.llm.max_calls_per_run)


def _agent_client(
    settings: Settings,
    recordings: Path | None,
    live: bool,
    approve_usd: float | None,
    calls: int,
) -> LLMClient:
    """Replay from `recordings`, or record live behind the guard; refuse anything else."""
    if recordings is None and not live:
        raise LiveNotRequestedError(NO_AGENT_ARM)
    if recordings is None:
        raise typer.BadParameter("--live needs --recordings DIR to record into", param_hint="live")
    mode: Mode = "record" if live else "replay"
    client = build_recording_client(
        mode=mode,
        store=RecordingStore(recordings),
        settings=settings.llm,
        inner_factory=lambda: _build_llm(settings),
        live=live,
        approve_usd=approve_usd,
        calls=calls,
        input_tokens_per_call=EST_INPUT_TOKENS,
        output_tokens_per_call=EST_OUTPUT_TOKENS,
        echo=typer.echo,
        prompt_hash=load_prompt(*INSTRUCTIONS_FILE).sha256,
    )
    # A RecordingClient has every LLMClient member; only `name` is a read-only property.
    return cast(LLMClient, client)


def _store(settings: Settings) -> ProposalStore:
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine)


def _candidates(path: Path | None) -> list[Candidate]:
    return load_candidates(path if path is not None else seed_path())


async def _agent(
    settings: Settings,
    llm: LLMClient,
    store: ProposalStore,
    known: list[KnownEmployer],
    candidates: list[Candidate],
    run_id: str,
    *,
    careers: bool,
) -> ArmOutcome:
    extra = careers_tools(CareersFetcher(), enabled=careers)
    return await run_agent_arm(
        llm=llm,
        verifier=_build_verifier(settings),
        store=store,
        candidates=candidates,
        known=known,
        run_id=run_id,
        spec=discovery_spec(careers_enabled=careers),
        extra_tools=extra,
    )


@discover_app.command("run")
def discover_run(
    baseline: Annotated[bool, typer.Option(help="Rule-based discovery, no model.")] = False,
    candidates: Annotated[
        Path | None, typer.Option(help="CSV of companies: name, optional ats_vendor, board_slug.")
    ] = None,
    allow_careers_fetch: Annotated[
        bool, typer.Option(help="Let the agent read careers pages (off by default).")
    ] = False,
    recordings: Annotated[
        Path | None, typer.Option(help="Replay (or, with --live, record) model calls here.")
    ] = None,
    live: LiveOption = False,
    approve_usd: ApprovalOption = None,
) -> None:
    """Find employers not yet registered and leave them as proposals for review."""
    settings = load_settings()
    if baseline and allow_careers_fetch:
        typer.echo("error: --allow-careers-fetch applies to the agent, not --baseline.", err=True)
        raise typer.Exit(EXIT_USAGE)
    seeds = _candidates(candidates)
    llm: LLMClient | None = None
    if not baseline:
        try:
            with exit_on_live_refusal():
                llm = _agent_client(
                    settings, recordings, live, approve_usd, estimated_calls(settings, len(seeds))
                )
        except LLMUnavailableError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(EXIT_HARD_FAILURE) from exc
        if not llm.enabled:
            typer.echo(
                "error: no LLM provider is configured; use --baseline for no-model discovery.",
                err=True,
            )
            raise typer.Exit(EXIT_USAGE)
    store, known = _store(settings), known_employers(settings)
    run_id = f"discover-{uuid.uuid4().hex[:12]}"
    with exit_on_domain_errors():
        if llm is None:
            outcome = asyncio.run(
                run_baseline_arm(
                    verifier=_build_verifier(settings), store=store, candidates=seeds,
                    known=known, run_id=run_id,
                )
            )  # fmt: skip
        else:
            outcome = asyncio.run(
                _agent(settings, llm, store, known, seeds, run_id, careers=allow_careers_fetch)
            )
    end = outcome.result.outcome if outcome.result else "completed"
    typer.echo(
        f"run {run_id}: {end}; {len(outcome.accepted)} proposal(s), "
        f"{outcome.fetches} board fetch(es)."
    )
    detail = outcome.result.detail if outcome.result else None
    if end == "error" and detail:
        typer.echo(f"detail: {detail}")
        hint = hint_for_detail(detail)
        if hint:
            typer.echo(f"hint: {hint}")
    typer.echo("review them with: odyssean agent list --status pending")
