"""Command-line interface. Entry point: `atalanta = atalanta.cli:app`."""

from atalanta.cli.app import app
from atalanta.cli.exit_codes import (
    EXIT_HARD_FAILURE,
    EXIT_OK,
    EXIT_POLICY_REFUSAL,
    EXIT_USAGE,
)

__all__ = ["EXIT_HARD_FAILURE", "EXIT_OK", "EXIT_POLICY_REFUSAL", "EXIT_USAGE", "app"]
