"""The analyser: reads a tier's event and decides what happens next (SPEC-006 FR-9).

Deterministic rules only. A failure a more capable tier could get past is escalated; a failure
only the user can resolve goes to the user; a failure no one should retry stops the task. A
human challenge is never escalated or retried (FR-15): no tier is allowed to get past one.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from odyssean.orchestrator.models import Action, Decision, Failure, Outcome, Tier, TierEvent

MAX_ATTEMPTS_PER_TIER: Final = 2
_ESCALATE: Final = frozenset(
    {
        Failure.NOT_AUTOMATABLE,
        Failure.NO_FORM_SCHEMA,
        Failure.UNSUPPORTED_FORM,
        Failure.INVALID_OUTPUT,
    }
)
_USER: Final[Mapping[Failure, str]] = {
    Failure.CHALLENGE: "solve the challenge in the browser, then resume this application",
    Failure.PROFILE: "add your CV or the missing profile value, then run again",
    Failure.POLICY: "a consent, cap or allowlist rule refused this; see the detail",
}
_STOP: Final[Mapping[Failure, str]] = {
    Failure.DUPLICATE: "an application for this job already exists",
    Failure.JOB_CLOSED: "the posting is closed",
    Failure.JOB_NOT_FOUND: "no such job in your database",
    Failure.BUDGET: "the run budget was reached",
}


def _next_tier(current: Tier, available: Collection[Tier]) -> Tier | None:
    higher = sorted(t for t in available if t > current)
    return higher[0] if higher else None


def _escalate(event: TierEvent, available: Collection[Tier], why: str) -> Decision:
    target = _next_tier(event.tier, available)
    if target is None:
        return Decision(
            action=Action.HAND_TO_USER,
            reason=f"{why}; no higher tier is available, apply by hand using the job link",
        )
    return Decision(action=Action.ESCALATE, reason=why, next_tier=target)


def decide(event: TierEvent, *, attempts: int, available: Collection[Tier]) -> Decision:
    """What to do after `event`, the `attempts`-th try of this task on `event.tier`."""
    if event.outcome is Outcome.PLANNED:
        return Decision(action=Action.DONE, reason="a plan is waiting for your approval")
    failure = event.failure or Failure.ERROR
    if failure in _USER:
        return Decision(action=Action.HAND_TO_USER, reason=_USER[failure])
    if failure in _STOP:
        return Decision(action=Action.STOP, reason=_STOP[failure])
    if failure in _ESCALATE:
        return _escalate(event, available, f"tier {event.tier.value} reported {failure.value}")
    if attempts < MAX_ATTEMPTS_PER_TIER:
        return Decision(action=Action.RETRY, reason=f"{failure.value}; trying once more")
    return _escalate(event, available, f"{failure.value} after {attempts} attempts")
