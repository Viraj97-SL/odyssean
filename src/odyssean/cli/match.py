"""`odyssean match`: run, list and explain (FR-29). A thin wrapper over
`odyssean.services.match`; hidden unless `features.cv_matching` is on (FR-37)."""

from __future__ import annotations

from typing import Annotated

import typer
from sqlalchemy.exc import OperationalError

from odyssean.cli.cv_errors import exit_on_domain_error
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.cli.llm_access import cli_llm_access
from odyssean.cli.match_render import render_explanation, render_listing, render_run
from odyssean.config.settings import load_settings
from odyssean.match.results import Mark
from odyssean.match.run import RunAlreadyActiveError
from odyssean.services import match as match_service

match_app = typer.Typer(
    help="Rank stored jobs against your CV and explain each match.", no_args_is_help=True
)

CvIdOption = Annotated[str | None, typer.Option("--cv-id", help="CV id (default: the latest).")]
NO_JOBS_DB = "the jobs database has no jobs table yet; run `odyssean db init` and ingest first"


def _jobs_db_hint(exc: OperationalError) -> typer.Exit:
    typer.echo(f"error: {NO_JOBS_DB}", err=True)
    return typer.Exit(EXIT_HARD_FAILURE)


@match_app.command("run")
def match_run(
    cv_id: CvIdOption = None,
    top: Annotated[int | None, typer.Option("--top", min=1, help="Keep the best N.")] = None,
) -> None:
    """Match the CV to the stored jobs, save the ranking and print it."""
    settings = load_settings()
    try:
        with exit_on_domain_error():
            result = match_service.run_matching(
                settings, cv_id, top=top, llm_access=cli_llm_access()
            )
    except RunAlreadyActiveError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    except OperationalError as exc:
        raise _jobs_db_hint(exc) from exc
    typer.echo(render_run(result.outcome))
    with exit_on_domain_error():
        listing = match_service.list_matches(settings, result.cv_id)
    typer.echo(render_listing(listing))


@match_app.command("list")
def match_list(
    cv_id: CvIdOption = None,
    saved: Annotated[bool, typer.Option("--saved", help="Only jobs you saved.")] = False,
    dismissed: Annotated[bool, typer.Option("--dismissed", help="Include dismissed.")] = False,
) -> None:
    """The ranked list of the latest run."""
    try:
        with exit_on_domain_error():
            listing = match_service.list_matches(
                load_settings(), cv_id, saved_only=saved, include_dismissed=dismissed
            )
    except OperationalError as exc:
        raise _jobs_db_hint(exc) from exc
    typer.echo(render_listing(listing))


@match_app.command("similar")
def match_similar(
    query: Annotated[str, typer.Argument(help="Text to look for, for example a job title.")],
    top_k: Annotated[int, typer.Option("--top", "-k", min=1, max=100, help="How many.")] = 10,
) -> None:
    """Stored postings most similar to a text: by embedding, or by keywords without a model."""
    from odyssean.memory.recall import recall_from_store

    try:
        with exit_on_domain_error():
            result = recall_from_store(load_settings(), query, top_k=top_k)
    except OperationalError as exc:
        raise _jobs_db_hint(exc) from exc
    typer.echo(f"{result.method} search ({result.model_id}) over {result.searched} postings")
    for hit in result.hits:
        typer.echo(
            f"{hit.rank:3d}  {hit.score:7.3f}  {hit.job_id}  {hit.title} | {hit.company_name}"
        )


@match_app.command("explain")
def match_explain(
    job_id: Annotated[str, typer.Argument(help="A job id from `match list`.")],
    cv_id: CvIdOption = None,
) -> None:
    """Why this job matched, which skills are not evidenced, and where in the texts."""
    try:
        with exit_on_domain_error():
            result = match_service.explain_match(
                load_settings(), job_id, cv_id, llm_access=cli_llm_access()
            )
    except OperationalError as exc:
        raise _jobs_db_hint(exc) from exc
    typer.echo(render_explanation(result))


def _mark(job_id: str, mark: Mark | None, cv_id: str | None, done: str) -> None:
    try:
        with exit_on_domain_error():
            match_service.mark_job(load_settings(), job_id, mark, cv_id)
    except OperationalError as exc:
        raise _jobs_db_hint(exc) from exc
    typer.echo(done)


JobIdArg = Annotated[str, typer.Argument(help="A job id from `match list`.")]


@match_app.command("dismiss")
def match_dismiss(job_id: JobIdArg, cv_id: CvIdOption = None) -> None:
    """Hide a job from the default list (it stays in `match list --dismissed`)."""
    _mark(job_id, "dismissed", cv_id, f"dismissed {job_id}.")


@match_app.command("save")
def match_save(job_id: JobIdArg, cv_id: CvIdOption = None) -> None:
    """Keep a job in your saved list (`match list --saved`)."""
    _mark(job_id, "saved", cv_id, f"saved {job_id}.")


@match_app.command("unmark")
def match_unmark(job_id: JobIdArg, cv_id: CvIdOption = None) -> None:
    """Remove a dismiss or save mark."""
    _mark(job_id, None, cv_id, f"mark removed from {job_id}.")
