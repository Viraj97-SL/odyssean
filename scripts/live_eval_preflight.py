"""Preflight for the scheduled live evals (SPEC-005 FR-57, T-65): print the estimate, then refuse.

Reads repository variables from the environment. It refuses (exit 1) unless a monthly cap above
zero is set, both token prices are above zero, the workload bounds are set, and the estimate
(max calls x tokens per call x price) is within the cap. The estimate is printed first, so a
refusal shows what would have been needed. No prices live in this repository. Stdlib only.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

TOKENS_PER_MTOK = 1_000_000
REQUIRED = (
    "LIVE_EVAL_MONTHLY_CAP_USD",
    "LIVE_EVAL_INPUT_USD_PER_MTOK",
    "LIVE_EVAL_OUTPUT_USD_PER_MTOK",
    "LIVE_EVAL_MAX_CALLS",
    "LIVE_EVAL_INPUT_TOKENS_PER_CALL",
    "LIVE_EVAL_OUTPUT_TOKENS_PER_CALL",
)


def _out(line: str) -> None:
    sys.stdout.write(line + "\n")


def _err(line: str) -> None:
    sys.stderr.write(line + "\n")


def _number(env: Mapping[str, str], name: str) -> float | None:
    try:
        value = float(env.get(name, "").strip())
    except ValueError:
        return None
    return value if value > 0 else None


def estimate_usd(env: Mapping[str, str]) -> float | None:
    """Worst-case spend, or None when any workload bound or price is unset or not above zero."""
    values = [_number(env, name) for name in REQUIRED[1:]]
    if any(v is None for v in values):
        return None
    price_in, price_out, calls, tokens_in, tokens_out = (v for v in values if v is not None)
    return calls * (tokens_in * price_in + tokens_out * price_out) / TOKENS_PER_MTOK


def preflight(env: Mapping[str, str]) -> int:
    estimate = estimate_usd(env)
    cap = _number(env, "LIVE_EVAL_MONTHLY_CAP_USD")
    _out(f"estimate: ${estimate:.4f}" if estimate is not None else "estimate: unavailable")
    _out(f"cap: ${cap:.2f} per month" if cap is not None else "cap: not set")
    if cap is None:
        _err("refused: set LIVE_EVAL_MONTHLY_CAP_USD above 0 to enable live evals")
        return 1
    if estimate is None:
        _err("refused: prices and workload bounds must all be set above 0")
        return 1
    if estimate > cap:
        _err("refused: the estimate exceeds the monthly cap")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(preflight(os.environ))
