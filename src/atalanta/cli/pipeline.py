"""Top-level pipeline commands: ingest, process, run."""

from __future__ import annotations

from typing import Annotated

import typer

from atalanta.cli.stub import not_implemented


def ingest(
    source: Annotated[list[str] | None, typer.Option("--source", help="Limit to a source.")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Fetch but store nothing.")] = False,
) -> None:
    """Fetch postings into the raw layer (PII stripped)."""
    not_implemented("ingest", "T57")


def process(
    from_layer: Annotated[str, typer.Option("--from", help="Start from `raw` or `clean`.")] = "raw",
) -> None:
    """Normalise, dedup and enrich."""
    not_implemented("process", "T57")


def run(
    weekly: Annotated[bool, typer.Option("--weekly", help="Also build the snapshot.")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Store nothing.")] = False,
) -> None:
    """Ingest and process (and, with --weekly, build the snapshot)."""
    not_implemented("run", "T57")
