"""Process exit codes (SPEC-001 8.3), importable without loading the CLI package."""

from __future__ import annotations

from typing import Final

EXIT_OK: Final = 0
EXIT_HARD_FAILURE: Final = 1
EXIT_USAGE: Final = 2  # also what Click uses for bad arguments
EXIT_POLICY_REFUSAL: Final = 3  # ineligible source, avoid-tier enable, validation gate
