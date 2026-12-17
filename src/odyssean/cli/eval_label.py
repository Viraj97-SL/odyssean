"""`eval label show | set | status`: the labelling commands (SPEC-005 FR-4, FR-5, FR-8).

Thin wrappers over `odyssean.evals.service`, the same functions the labelling page calls. No
option has a default value that could become a label: every choice is typed by the human, and
`--skip` is its own flag. Nothing printed here is a system belief about the item.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from odyssean.cli.exit_codes import EXIT_USAGE
from odyssean.config.settings import load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals import service
from odyssean.evals.labels import choices_for
from odyssean.evals.rubric import DEFAULT_RUBRIC

label_app = typer.Typer(
    help="Label postings, pairs and CV-job pairs by hand.", no_args_is_help=True
)

_RUBRIC = typer.Option("--rubric", help="The approved rubric file.")
_SET = typer.Argument(help="postings, pairs or relevance.")


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(EXIT_USAGE)


def _echo_view(view: service.ItemView) -> None:
    typer.echo(f"item {view.item_id}  ({view.position} of {view.total})")
    if view.persona_text:
        typer.echo("\n--- CV summary (synthetic) ---\n" + view.persona_text)
    for part in view.parts:
        typer.echo(f"\n--- {part.heading} ---")
        typer.echo(part.text if part.text is not None else "(text unavailable: skip this item)")
    typer.echo("\nchoices (type your own; none is pre-selected):")
    for field, values in view.choices.items():
        typer.echo(f"  {field}: {' | '.join(str(v) for v in values)}")


@label_app.command("show")
def label_show(
    set_name: Annotated[str, _SET],
    item: Annotated[
        str | None, typer.Option("--item", help="An item id (default: the next).")
    ] = None,
) -> None:
    """Show the next item to label (text and allowed values only)."""
    try:
        view = service.show_item(load_settings().data_dir, set_name, item)
    except OdysseanError as exc:
        raise _fail(exc) from exc
    if view is None:
        typer.echo("nothing left to label in this set.")
        return
    _echo_view(view)


def _salary(
    not_stated: bool, low: str | None, high: str | None, currency: str | None, period: str | None
) -> dict[str, Any] | None:
    if not_stated:
        return {"stated": False}
    if not any((low, high, currency, period)):
        return None
    return {"stated": True, "min": low, "max": high, "currency": currency, "period": period}


@label_app.command("set")
def label_set(
    set_name: Annotated[str, _SET],
    item: Annotated[str, typer.Argument(help="The item id shown by `label show`.")],
    role_family: Annotated[str | None, typer.Option(help="Postings: role family.")] = None,
    seniority: Annotated[str | None, typer.Option(help="Postings: seniority.")] = None,
    salary_not_stated: Annotated[
        bool, typer.Option(help="Postings: the pay is not stated.")
    ] = False,
    salary_min: Annotated[str | None, typer.Option(help="Postings: stated minimum.")] = None,
    salary_max: Annotated[str | None, typer.Option(help="Postings: stated maximum.")] = None,
    salary_currency: Annotated[
        str | None, typer.Option(help="Postings: ISO code, e.g. GBP.")
    ] = None,
    salary_period: Annotated[
        str | None, typer.Option(help="year, month, week, day or hour.")
    ] = None,
    duplicate: Annotated[str | None, typer.Option(help="Pairs: yes, no or unsure.")] = None,
    grade: Annotated[str | None, typer.Option(help="Relevance: 0, 1, 2, 3 or unsure.")] = None,
    skip: Annotated[bool, typer.Option("--skip", help="Skip this item (recorded).")] = False,
    rubric: Annotated[Path, _RUBRIC] = DEFAULT_RUBRIC,
) -> None:
    """Save your label for one item. Nothing is filled in for you."""
    typed: dict[str, Any] = {}
    for name, value in (("role_family", role_family), ("seniority", seniority),
                        ("duplicate", duplicate), ("grade", grade)):  # fmt: skip
        if value is not None:
            typed[name] = int(value) if name == "grade" and value.isdigit() else value
    pay = _salary(salary_not_stated, salary_min, salary_max, salary_currency, salary_period)
    if pay is not None:
        typed["salary"] = pay
    try:
        record = service.save_label(
            load_settings().data_dir, set_name, item, typed or None, skip=skip, rubric=rubric
        )
    except OdysseanError as exc:
        raise _fail(exc) from exc
    typer.echo(
        f"saved {record.decision.value} for {record.item_id} (rubric {record.rubric_version})."
    )


@label_app.command("status")
def label_status(set_name: Annotated[str, _SET]) -> None:
    """How many items are labelled, skipped and left."""
    try:
        got = service.status(load_settings().data_dir, set_name)
    except OdysseanError as exc:
        raise _fail(exc) from exc
    typer.echo(
        f"{got.set_name}: {got.labelled} labelled, {got.skipped} skipped, "
        f"{got.remaining} left of {got.total}; repeats {got.repeats_done} of {got.repeats_total}."
    )
    typer.echo(f"allowed values: {choices_for(set_name)}")
