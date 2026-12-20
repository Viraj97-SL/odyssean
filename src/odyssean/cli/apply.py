"""`odyssean apply`: assisted, human-approved applications (A55; FR-27, FR-26, SPEC-003 8.3).

A thin wrapper over `odyssean.services.apply`. There is no submit command, verb or path: the
tool opens the form and pre-fills approved values, and the user presses Submit themselves.
Exit codes: 0 done, 1 failure (unknown id, blocked plan, wrong state), 2 usage (Click), 3 policy
refusal (feature off, notice not acknowledged, no approval, a cap, the allowlist, a duplicate).
Every command except `doctor` (a read-only diagnostic) goes through the feature flag and the
responsible-use acknowledgement first.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from collections.abc import Callable, Coroutine, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Annotated, Any, Final

import typer

from odyssean.apply.approval import ApprovalError
from odyssean.apply.doctor import render, run_doctor
from odyssean.apply.flow.machine import IllegalTransitionError, State
from odyssean.apply.launch import LaunchRefused
from odyssean.apply.profile_dir import ProfileRefused
from odyssean.apply.settings import ApplySettings
from odyssean.apply.tracking import OUTCOMES, OutcomeRefusedError
from odyssean.cli import apply_render as view
from odyssean.cli.apply_signin import signin
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL
from odyssean.config.settings import Settings, load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.privacy.consent import ConsentRefusedError, ConsentText

if TYPE_CHECKING:  # the service layer imports the browser layer, which needs the `apply` extra
    from odyssean.apply.open import BrowserSession
    from odyssean.orchestrator.models import RunReport
    from odyssean.services import apply as service
    from odyssean.services.apply_env import ApplyEnvironment
    from odyssean.services.apply_run import RunSummary, StoredRun

apply_app = typer.Typer(
    help="Assisted apply (opt-in, M6).",
    epilog=(
        "Odyssean never submits an application: it pre-fills approved values in a visible "
        "browser and you click Submit yourself. Only allowlisted ATS hosts are used; LinkedIn "
        "and Indeed are never automated."
    ),
    no_args_is_help=True,
)

AppIdArg = Annotated[str, typer.Argument(help="Application id (from `apply plan`).")]
YesOption = Annotated[bool, typer.Option("--yes", help="Do not ask for confirmation.")]
TICK_SECONDS: Final = 1.0  # how often the open browser is observed for confirmation (A37)
TIER_LOWEST: Final = 1  # scripts only
TIER_HIGHEST: Final = 3  # scripts, LLM, browser agent
NO_RUNS: Final = "no runs yet; run `odyssean apply run JOB_ID...`"
OVERRIDE_PROMPT: Final = "An application for this job already exists. Plan another anyway?"
_POLICY_ERRORS: Final = (LaunchRefused, ProfileRefused, ConsentRefusedError)
_FAILURES: Final = (OdysseanError, ApprovalError, OutcomeRefusedError, IllegalTransitionError)


def _wait_in_terminal(session: BrowserSession, tick: Callable[[], None]) -> None:
    """Keep the browser alive until the user is done with it, then the caller closes it.

    The Enter key is read on a helper thread so this thread can keep observing the page (the
    browser API is not thread-safe); `tick` only reads, it never acts (A37).
    """
    typer.echo(
        "The form is open and filled in. Review it, then submit it yourself in the browser.\n"
        "Press Enter here when you are finished (this closes the browser)."
    )
    done = threading.Event()

    def _read_enter() -> None:
        with suppress(EOFError):
            input()
        done.set()

    threading.Thread(target=_read_enter, daemon=True).start()
    while not done.wait(timeout=TICK_SECONDS):
        tick()
    tick()


def build_environment(settings: Settings, apply_settings: ApplySettings) -> ApplyEnvironment:
    """The real browser, allowlist, schema and posting readers (tests replace this)."""
    from odyssean.services.apply_env import production_environment

    return production_environment(settings, apply_settings, wait_for_user=_wait_in_terminal)


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _run_async[T](make: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Run a coroutine to completion, also when this thread already has a running loop.

    Playwright's sync API keeps an event loop alive in the thread that started it, and
    `asyncio.run` refuses to start inside one; a fresh thread has no loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(make())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(make())).result()


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


@contextmanager
def _guarded() -> Iterator[service.ApplyContext]:
    """The feature flag and notice gate, then the command; failures become exit codes."""
    from odyssean.apply.open import OpenError
    from odyssean.services import apply as service

    try:
        with service.apply_session(
            load_settings(),
            lambda settings, apply_settings: build_environment(settings, apply_settings),
            interactive=_is_interactive(),
            show=typer.echo,
            confirm=lambda: typer.confirm("Do you accept this notice?"),
        ) as context:
            yield context
    except typer.Exit:
        raise
    except _POLICY_ERRORS as error:
        raise _fail(str(error), EXIT_POLICY_REFUSAL) from error
    except (*_FAILURES, OpenError) as error:
        code = getattr(error, "exit_code", EXIT_HARD_FAILURE)
        raise _fail(str(error), code) from error
    except RuntimeError as error:  # ApplyRefusedError, ApprovalRequiredError (exit_code 3)
        code = getattr(error, "exit_code", None)
        if code is None:
            raise
        raise _fail(str(error), code) from error


def _ask_consent(text: ConsentText) -> bool:
    typer.echo(text.body)
    return typer.confirm(f"Send redacted CV excerpts to {text.provider}?", default=False)


@apply_app.command("doctor")
def doctor(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Show the pinned Playwright and Chromium versions. Never installs or updates anything."""
    report = run_doctor()
    typer.echo(json.dumps(report.as_dict(), indent=2) if as_json else render(report))
    if report.has_errors:
        raise typer.Exit(EXIT_HARD_FAILURE)


@apply_app.command("ack")
def ack(yes: YesOption = False) -> None:
    """Read and accept the responsible-use notice (once; the UI's notice page does the same)."""
    from odyssean.apply.ack import NOTICE_TEXT, ApplyRefusedError
    from odyssean.services import apply as service

    typer.echo(NOTICE_TEXT)
    if not yes and not typer.confirm("Do you accept this notice?"):
        raise _fail("responsible-use notice declined; nothing was done", EXIT_POLICY_REFUSAL)
    try:
        service.acknowledge_notice(load_settings())
    except ApplyRefusedError as error:
        raise _fail(str(error), EXIT_POLICY_REFUSAL) from error
    typer.echo("notice accepted.")


@apply_app.command("plan")
def plan(
    job_id: Annotated[str, typer.Argument(help="A job id from your database.")],
    override_duplicate: Annotated[
        bool, typer.Option("--override-duplicate", help="Plan again for a job already applied to.")
    ] = False,
    yes: YesOption = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the review pack as JSON.")] = False,
) -> None:
    """Dry run: map the form, propose answers and print the review pack. Opens no browser."""
    from odyssean.services import apply as service

    with _guarded() as ctx:
        if override_duplicate and not yes and not typer.confirm(OVERRIDE_PROMPT):
            raise _fail("duplicate override declined; nothing was planned", EXIT_HARD_FAILURE)
        outcome = _run_async(
            lambda: service.plan_job(
                ctx,
                job_id,
                override_duplicate=override_duplicate,
                interactive=_is_interactive(),
                consent_prompt=_ask_consent if _is_interactive() else (lambda _text: False),
            )
        )
    result = outcome.result
    if result.plan is None:
        for line in service.describe_blockers(result.blockers):
            typer.echo(f"blocked: {line}", err=True)
        raise typer.Exit(outcome.exit_code)
    typer.echo(f"application id: {result.plan.application_id}")
    typer.echo(result.review_json if as_json else result.review_text)
    if outcome.drafting_note:
        typer.echo(f"note: free-text answers were not drafted ({outcome.drafting_note}).")
    typer.echo(f"next: review, then `odyssean apply approve {result.plan.application_id}`")


@apply_app.command("approve")
def approve(
    application_id: AppIdArg,
    edit: Annotated[
        list[str] | None, typer.Option("--edit", help="FIELD=VALUE; type your own value.")
    ] = None,
    reject: Annotated[
        list[str] | None, typer.Option("--reject", help="FIELD; leave this field for you.")
    ] = None,
    yes: YesOption = False,
) -> None:
    """Record explicit approval of the (edited) review pack. Any later edit voids it."""
    from odyssean.services import apply as service

    edits = _parse_edits(edit or [])
    with _guarded() as ctx:
        if edits or reject:
            service.revise_plan(ctx, application_id, edits=edits, rejects=reject or [])
        typer.echo(service.review_pack(ctx, application_id))
        if not yes and not typer.confirm("Approve exactly these values?"):
            raise _fail("not approved", EXIT_HARD_FAILURE)
        digest = service.approve_application(ctx, application_id)
    typer.echo(f"approved ({digest[:12]}). next: `odyssean apply open {application_id} --fill`")


def _parse_edits(items: list[str]) -> dict[str, str]:
    edits: dict[str, str] = {}
    for item in items:
        field_id, sep, value = item.partition("=")
        if not sep or not field_id:
            raise typer.BadParameter(f"{item!r}: use FIELD=VALUE", param_hint="--edit")
        edits[field_id] = value
    return edits


@apply_app.command("open")
def open_form(
    application_id: AppIdArg,
    fill: Annotated[
        bool, typer.Option("--fill", help="Pre-fill the approved values; never submits.")
    ] = False,
) -> None:
    """Open the visible browser and pre-fill the approved values. You press Submit yourself."""
    from odyssean.services import apply as service

    def opened(state: State, fallback: str | None) -> None:
        typer.echo(f"state: {state.value}")
        if fallback is not None:
            typer.echo(f"stopped: apply by hand at {fallback}")

    with _guarded() as ctx:
        report = service.run_open_session(ctx, application_id, fill=fill, on_opened=opened)
    if report.final_state != report.opened_state.value:
        typer.echo(f"state now: {report.final_state}")
    typer.echo(f"next: {report.next_step}")


@apply_app.command("status")
def status(application_id: AppIdArg) -> None:
    """Current state, history and next step of one application."""
    from odyssean.services import apply as service

    with _guarded() as ctx:
        typer.echo(view.render_status(service.application_status(ctx, application_id)))


@apply_app.command("list")
def list_applications(
    funnel: Annotated[
        bool, typer.Option("--funnel", help="Counts by status, outcome, source.")
    ] = False,
    csv: Annotated[
        bool, typer.Option("--csv", help="Export as CSV (no CV or answer text).")
    ] = False,
) -> None:
    """All applications, or the funnel summary, or a CSV export."""
    from odyssean.services import apply as service

    with _guarded() as ctx:
        if csv:
            typer.echo(service.csv_export(ctx), nl=False)
        elif funnel:
            typer.echo(view.render_funnel(service.funnel_summary(ctx)))
            typer.echo(view.render_list(service.list_all(ctx)))
        else:
            typer.echo(view.render_list(service.list_all(ctx)))


@apply_app.command("outcome")
def outcome(
    application_id: AppIdArg,
    result: Annotated[str, typer.Argument(help=f"One of: {', '.join(OUTCOMES)}.")],
) -> None:
    """Record what happened (your word only; it is never inferred)."""
    from odyssean.services import apply as service

    with _guarded() as ctx:
        service.set_outcome(ctx, application_id, result)
    typer.echo(f"recorded {result}")


@apply_app.command("audit")
def audit(
    application_id: AppIdArg,
    action: Annotated[
        str, typer.Argument(help="Leave out to list; `verify` checks the chain.")
    ] = "show",
) -> None:
    """Show the audit log of an application, or verify its hash chain."""
    from odyssean.services import apply as service

    if action not in {"show", "verify"}:
        raise typer.BadParameter("use `verify` or leave it out", param_hint="ACTION")
    with _guarded() as ctx:
        if action == "show":
            typer.echo(view.render_audit(service.audit_records(ctx, application_id)))
            return
        checked = service.verify_audit(ctx)
    if checked.ok:
        typer.echo(f"audit chain ok ({checked.checked} records)")
        return
    raise _fail(f"audit chain broken at record {checked.first_bad_seq}: {checked.reason}", 1)


@apply_app.command("mark-submitted")
def mark_submitted(application_id: AppIdArg, yes: YesOption = False) -> None:
    """Say that you submitted it yourself (recorded as user_attested, not confirmed)."""
    from odyssean.services import apply as service

    if not yes and not typer.confirm("Did you submit this application yourself?"):
        raise _fail("nothing recorded", EXIT_HARD_FAILURE)
    with _guarded() as ctx:
        state = service.attest_submitted(ctx, application_id)
    typer.echo(f"state: {state.value}")


@apply_app.command("abandon")
def abandon(application_id: AppIdArg, yes: YesOption = False) -> None:
    """End the application without submitting."""
    from odyssean.services import apply as service

    if not yes and not typer.confirm("Abandon this application?"):
        raise _fail("nothing changed", EXIT_HARD_FAILURE)
    with _guarded() as ctx:
        state = service.abandon_application(ctx, application_id)
    typer.echo(f"state: {state.value}")


def _render_report(report: RunReport) -> str:
    lines = [f"run id: {report.run_id}"]
    lines += [
        f"{t.job_id}  {t.status}  tier {'-' if t.tier is None else t.tier.value}  "
        f"attempts {t.attempts}  {t.user_action or '-'}"
        for t in report.tasks
    ]
    lines.append(f"next: `odyssean apply run-show {report.run_id}`")
    return "\n".join(lines)


def _render_runs(runs: Sequence[RunSummary]) -> str:
    if not runs:
        return NO_RUNS
    return "\n".join(
        f"{r.run_id}  {r.status:<9} {r.started_at:%Y-%m-%d %H:%M}  {r.job_count} job(s)"
        for r in runs
    )


def _render_run(stored: StoredRun) -> str:
    run = stored.run
    lines = [
        f"run id: {run.run_id}",
        f"status: {run.status}   started: {run.started_at:%Y-%m-%d %H:%M}   jobs: {run.job_count}",
        "tasks:",
    ]
    lines += [
        f"{t.job_id}  {t.status}  tier {'-' if t.tier is None else t.tier}  "
        f"attempts {t.attempts}  {t.user_action or t.detail or '-'}"
        for t in stored.tasks
    ]
    lines.append("whiteboard:")
    lines += [
        f"{e.seq:>5}  {e.at:%Y-%m-%d %H:%M:%S}  {e.author}  {e.kind.value}  "
        f"{json.dumps(e.payload, sort_keys=True, default=str)}"
        for e in stored.entries
    ]
    return "\n".join(lines)


@apply_app.command("run")
def run(
    job_ids: Annotated[list[str], typer.Argument(help="One or more job ids from your database.")],
    max_tier: Annotated[
        int,
        typer.Option(
            "--max-tier",
            min=TIER_LOWEST,
            max=TIER_HIGHEST,
            help="Highest tier a job may reach: 1 scripts, 2 LLM, 3 browser agent.",
        ),
    ] = TIER_HIGHEST,
) -> None:
    """Hand the jobs to the supervisor: it plans each one and says what is left for you."""
    from odyssean.orchestrator.models import Tier
    from odyssean.services import apply_run

    with _guarded() as ctx:
        report = _run_async(
            lambda: apply_run.run_jobs(ctx, job_ids, max_tier=Tier(max_tier), notify=typer.echo)
        )
    typer.echo(_render_report(report))


@apply_app.command("runs")
def runs() -> None:
    """All supervisor runs, the latest first."""
    from odyssean.services import apply_run

    with _guarded() as ctx:
        typer.echo(_render_runs(apply_run.list_runs(ctx)))


@apply_app.command("run-show")
def run_show(run_id: Annotated[str, typer.Argument(help="Run id (from `apply run`).")]) -> None:
    """The tasks of one run and its whiteboard: every delegation, event and decision in order."""
    from odyssean.services import apply_run

    with _guarded() as ctx:
        typer.echo(_render_run(apply_run.get_run(ctx, run_id)))


apply_app.command("signin")(signin)
