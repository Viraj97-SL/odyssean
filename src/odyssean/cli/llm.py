"""`odyssean llm`: check the configured provider key without generating anything (FR-9)."""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_OK, EXIT_USAGE
from odyssean.config.settings import load_settings
from odyssean.llm import check
from odyssean.llm.check import KeyCheckReason

llm_app = typer.Typer(help="Check the configured LLM provider.", no_args_is_help=True)


@llm_app.command("check")
def llm_check(
    timeout: Annotated[
        float, typer.Option("--timeout", min=0.1, help="Seconds to wait for the provider.")
    ] = check.DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """List the provider's models and confirm the configured one is available.

    Makes no generation call and never prints the key. Exit 0 when the key works and the model
    is listed; 2 when the provider is unconfigured; 1 for every other typed failure.
    """
    settings = load_settings().llm
    result = asyncio.run(check.check_key(settings, timeout_seconds=timeout))
    if result.ok:
        typer.echo(
            f"llm check ok: provider={result.provider} model={result.model} "
            f"({result.model_count} models listed)"
        )
        raise typer.Exit(EXIT_OK)
    typer.echo(f"llm check failed: reason={result.reason.value}: {result.message}", err=True)
    unconfigured = result.reason is KeyCheckReason.UNCONFIGURED
    raise typer.Exit(EXIT_USAGE if unconfigured else EXIT_HARD_FAILURE)
