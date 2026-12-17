"""Maps domain errors to the exit codes of SPEC-001 8.3 for the pipeline commands."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, EXIT_USAGE
from odyssean.domain.errors import ConfigurationError, PolicyViolation, UnknownSource
from odyssean.storage.runs import RunAlreadyActiveError, RunNotResumableError


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


@contextmanager
def exit_on_domain_errors() -> Iterator[None]:
    """Turn expected failures into a one-line message and the documented exit code."""
    try:
        yield
    except PolicyViolation as exc:
        raise _fail(str(exc), EXIT_POLICY_REFUSAL) from exc
    except UnknownSource as exc:
        raise _fail(str(exc), EXIT_USAGE) from exc
    except (ConfigurationError, RunAlreadyActiveError, RunNotResumableError) as exc:
        raise _fail(str(exc), EXIT_HARD_FAILURE) from exc
