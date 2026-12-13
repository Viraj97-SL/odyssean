"""Turn service-layer domain errors into a one-line message and an exit code (FR-29)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL
from odyssean.domain.errors import (
    ConfigurationError,
    CVParseError,
    CVValidationError,
    MatchRunAborted,
    ProfileEditConflict,
    ProfileNotFound,
)
from odyssean.privacy.consent import ConsentRefusedError
from odyssean.privacy.gate import GateBlockedError

_HANDLED = (
    CVValidationError,
    CVParseError,
    ProfileNotFound,
    ProfileEditConflict,
    MatchRunAborted,
    ConfigurationError,
)


@contextmanager
def exit_on_domain_error() -> Iterator[None]:
    """Report a handled domain error on stderr and exit; anything else propagates.

    A policy refusal (consent missing or declined, redaction gate closed) exits 3; the rest exit 1.
    """
    try:
        yield
    except (ConsentRefusedError, GateBlockedError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_POLICY_REFUSAL) from exc
    except _HANDLED as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
