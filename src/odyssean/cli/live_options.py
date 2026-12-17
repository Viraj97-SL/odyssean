"""Shared `--live` and `--approve-usd` options and their refusal exit code (FR-14)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.llm.live_guard import LiveRunRefusedError

LiveOption = Annotated[
    bool, typer.Option("--live", help="Make real (paid) LLM calls. Off by default.")
]
ApprovalOption = Annotated[
    float | None,
    typer.Option("--approve-usd", min=0.0, help="Spend you approve; must cover the estimate."),
]


@contextmanager
def exit_on_live_refusal() -> Iterator[None]:
    """Turn a refused live run into exit code 3 with the reason on stderr."""
    try:
        yield
    except LiveRunRefusedError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(EXIT_POLICY_REFUSAL) from exc
