"""Structured logs, counters and `apply status` text for assisted apply (FR-22, NFR-4).

Nothing here can carry a value, an answer or an identity: log fields are limited to a fixed set
of keys whose values must look like identifiers (lower-case tokens), and status text is built
from the state and counters alone. Values only ever reach the audit log, and there as hashes.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Final

logger = logging.getLogger("atalanta.apply")

ALLOWED_LOG_FIELDS: Final = frozenset(
    {"application_id", "from_state", "to_state", "event", "cap", "field_status", "count"}
)
_TOKEN: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")

NEXT_STEP: Final[dict[str, str]] = {
    "planned": "Review the plan, then request approval.",
    "awaiting_approval": "Review the pack and run `apply approve`.",
    "approved": "Run `apply open --fill` to open the form.",
    "opening": "The browser is opening.",
    "filling": "Filling approved values; do not type in the form yet.",
    "filled_awaiting_user": "Check the form and press Submit yourself.",
    "blocked_captcha": "Solve the challenge yourself, then resume.",
    "submit_unconfirmed": "No confirmation seen; check your email or run `apply mark-submitted`.",
}


def safe_log_fields(**fields: str | int) -> dict[str, str | int]:
    """Validate structured log fields: known keys, identifier-shaped values only."""
    for key, value in fields.items():
        if key not in ALLOWED_LOG_FIELDS:
            raise ValueError(f"log field {key!r} is not allowed")
        if isinstance(value, str) and not _TOKEN.fullmatch(value):
            raise ValueError(f"log value for {key!r} is not identifier-shaped")
    return dict(fields)


def log_transition(application_id: str, source: str, target: str) -> None:
    logger.info(
        "transition",
        extra=safe_log_fields(application_id=application_id, from_state=source, to_state=target),
    )


class ApplyCounters:
    """Counts for fields by status, refusals, CAPTCHA stops and cap hits (NFR-4)."""

    def __init__(self) -> None:
        self._counts: Counter[str] = Counter()

    def field(self, *, status: str) -> None:
        self._counts[f"fields.{_checked(status)}"] += 1

    def refusal(self) -> None:
        self._counts["refusals"] += 1

    def captcha_stop(self) -> None:
        self._counts["captcha_stops"] += 1

    def cap_hit(self, cap: str) -> None:
        self._counts[f"cap_hits.{_checked(cap)}"] += 1

    def snapshot(self) -> dict[str, int]:
        return dict(self._counts)


def _checked(token: str) -> str:
    safe_log_fields(event=token)
    return token


def format_status(application_id: str, state: str, counters: ApplyCounters) -> str:
    """The `apply status` text: state, next step and counters; never values or identity."""
    safe_log_fields(application_id=application_id)
    step = NEXT_STEP.get(state, "Finished.")
    lines = [f"{application_id}: {state}", f"Next: {step}"]
    lines += [f"{name}={count}" for name, count in sorted(counters.snapshot().items())]
    return "\n".join(lines)
