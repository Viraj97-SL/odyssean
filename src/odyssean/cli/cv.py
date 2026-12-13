"""`odyssean cv`: add, show, edit, delete and redact-preview (FR-29). A thin wrapper over
`odyssean.services.cv`; the group is hidden unless `features.cv_matching` is on (FR-37)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from odyssean.cli.cv_errors import exit_on_domain_error
from odyssean.cli.cv_render import render_profile, render_report
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.cli.llm_access import cli_llm_access
from odyssean.config.settings import load_settings
from odyssean.domain.errors import ProfileEditConflict
from odyssean.services import cv as cv_service

cv_app = typer.Typer(
    help="Add, inspect, edit and delete your CV (stored locally).", no_args_is_help=True
)

CvIdOption = Annotated[str | None, typer.Option("--cv-id", help="CV id (default: the latest).")]
YesOption = Annotated[bool, typer.Option("--yes", help="Do not ask for confirmation.")]


@cv_app.command("add")
def cv_add(
    file: Annotated[Path, typer.Argument(help="A .pdf or .docx CV.", exists=True, dir_okay=False)],
    yes: YesOption = False,
) -> None:
    """Store a CV, extract its text in a sandbox, parse it and print the parse report."""
    settings = load_settings()
    with exit_on_domain_error():
        try:
            result = cv_service.add_cv_file(
                settings, file, confirm_overwrite=yes, llm_access=cli_llm_access()
            )
        except ProfileEditConflict as exc:
            typer.echo(f"{exc}.")
            if not typer.confirm("Replace your edits with a fresh parse?", default=False):
                raise ProfileEditConflict("kept your edits; nothing was changed") from exc
            result = cv_service.add_cv_file(
                settings, file, confirm_overwrite=True, llm_access=cli_llm_access()
            )
    typer.echo(f"stored {result.cv_id}")
    typer.echo(render_report(result.profile.parse_report))
    if result.llm_status is not None:
        why = f" ({result.llm_reason})" if result.llm_reason else ""
        typer.echo(f"LLM field proposer: {result.llm_status}{why}")


@cv_app.command("show")
def cv_show(cv_id: CvIdOption = None) -> None:
    """Show the parsed profile (local only)."""
    with exit_on_domain_error():
        resolved, stored = cv_service.show_profile(load_settings(), cv_id)
    typer.echo(f"{resolved}\n{render_profile(stored)}")


@cv_app.command("edit")
def cv_edit(
    cv_id: CvIdOption = None,
    remove_role: Annotated[
        int | None, typer.Option("--remove-role", min=0, help="Index of the role to remove.")
    ] = None,
    remove_education: Annotated[
        int | None, typer.Option("--remove-education", min=0, help="Index of the entry to remove.")
    ] = None,
) -> None:
    """Remove a role or education entry (indexes as shown by `cv show`)."""
    if remove_role is None and remove_education is None:
        typer.echo("error: give --remove-role or --remove-education.", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    with exit_on_domain_error():
        cv_service.edit_profile(
            load_settings(),
            cv_id,
            remove_role_index=remove_role,
            remove_education_index=remove_education,
        )
    if remove_role is not None:
        typer.echo(f"removed role {remove_role}.")
    if remove_education is not None:
        typer.echo(f"removed education {remove_education}.")


@cv_app.command("delete")
def cv_delete(
    cv_id: CvIdOption = None,
    verify: Annotated[bool, typer.Option("--verify", help="List what remains afterwards.")] = False,
    yes: YesOption = False,
) -> None:
    """Delete the CV and everything derived from it (profile, redacted text, results)."""
    if not yes and not typer.confirm("Delete this CV and everything derived from it?"):
        raise typer.Exit(EXIT_HARD_FAILURE)
    with exit_on_domain_error():
        outcome = cv_service.delete_cv_everywhere(load_settings(), cv_id, verify=verify)
    typer.echo(f"deleted {outcome.report.cv_id} ({outcome.report.files_removed} file(s)).")
    if outcome.remaining is None:
        return
    if not outcome.remaining:
        typer.echo("verified: no artefacts remain.")
        return
    typer.echo("remaining artefacts:", err=True)
    for item in outcome.remaining:
        typer.echo(f"  {item}", err=True)
    raise typer.Exit(EXIT_HARD_FAILURE)


@cv_app.command("redact-preview")
def cv_redact_preview(cv_id: CvIdOption = None) -> None:
    """Show the redacted text a third-party model would see. Local only: no network call."""
    with exit_on_domain_error():
        preview = cv_service.redact_preview(load_settings(), cv_id)
    typer.echo(preview.text)
    typer.echo(f"\nredactions: {preview.counts or 'none'}")
    if not preview.model_detector:
        typer.echo("note: no name model is loaded, so names are not redacted in this preview.")
    if preview.residual_kinds:
        typer.echo(f"warning: still present: {', '.join(preview.residual_kinds)}.", err=True)
