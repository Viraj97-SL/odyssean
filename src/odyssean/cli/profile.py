"""`odyssean profile`: skills and preferences (FR-29). A thin wrapper over
`odyssean.services.profile`; hidden unless `features.cv_matching` is on (FR-37)."""

from __future__ import annotations

from typing import Annotated

import typer

from odyssean.cli.cv_errors import exit_on_domain_error
from odyssean.config.settings import load_settings
from odyssean.domain.job import Seniority, WorkModel
from odyssean.services import profile as profile_service

profile_app = typer.Typer(
    help="Edit the skills and preferences on your profile.", no_args_is_help=True
)
skills_app = typer.Typer(help="List, add or remove skills.", no_args_is_help=True)
prefs_app = typer.Typer(help="Job preferences (filters, never scored).", no_args_is_help=True)
profile_app.add_typer(skills_app, name="skills")
profile_app.add_typer(prefs_app, name="prefs")

CvIdOption = Annotated[str | None, typer.Option("--cv-id", help="CV id (default: the latest).")]


@skills_app.command("list")
def skills_list(cv_id: CvIdOption = None) -> None:
    """List skills with their provenance."""
    with exit_on_domain_error():
        skills = profile_service.list_skills(load_settings(), cv_id)
    for s in skills:
        typer.echo(f"{s.skill.label}\t{s.strength}\t{s.provenance}")
    typer.echo(f"{len(skills)} skill(s).")


@skills_app.command("add")
def skills_add(
    label: Annotated[str, typer.Argument(help="Skill name.")], cv_id: CvIdOption = None
) -> None:
    """Add a skill you assert (mapped to the canonical name where known)."""
    with exit_on_domain_error():
        profile_service.add_user_skill(load_settings(), label, cv_id)
    typer.echo(f"added skill {label}.")


@skills_app.command("remove")
def skills_remove(
    label: Annotated[str, typer.Argument(help="Skill name.")], cv_id: CvIdOption = None
) -> None:
    """Remove a skill."""
    with exit_on_domain_error():
        profile_service.remove_user_skill(load_settings(), label, cv_id)
    typer.echo(f"removed skill {label}.")


@prefs_app.command("set")
def prefs_set(
    cv_id: CvIdOption = None,
    location: Annotated[list[str] | None, typer.Option("--location", help="Repeatable.")] = None,
    work_model: Annotated[
        list[WorkModel] | None, typer.Option("--work-model", help="Repeatable.")
    ] = None,
    salary_floor: Annotated[
        int | None, typer.Option("--salary-floor", min=0, help="GBP a year.")
    ] = None,
    seniority_min: Annotated[Seniority | None, typer.Option("--seniority-min")] = None,
    seniority_max: Annotated[Seniority | None, typer.Option("--seniority-max")] = None,
    needs_sponsorship: Annotated[
        bool | None, typer.Option("--needs-sponsorship/--no-sponsorship")
    ] = None,
) -> None:
    """Set the given preferences; the others keep their value."""
    with exit_on_domain_error():
        profile_service.update_preferences(
            load_settings(),
            cv_id,
            locations=location,
            work_models=work_model,
            salary_floor_gbp=salary_floor,
            seniority_min=seniority_min,
            seniority_max=seniority_max,
            needs_sponsorship=needs_sponsorship,
        )
    typer.echo("preferences saved.")
