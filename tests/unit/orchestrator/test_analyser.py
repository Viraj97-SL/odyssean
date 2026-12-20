"""SPEC-006 FR-9: the analyser's rules for what follows a tier's event."""

import pytest

from odyssean.orchestrator.analyser import MAX_ATTEMPTS_PER_TIER, decide
from odyssean.orchestrator.models import Action, Failure, Outcome, Tier, TierEvent

ALL = (Tier.SCRIPTS, Tier.LLM, Tier.BROWSER)


def _failed(failure: Failure, tier: Tier = Tier.SCRIPTS) -> TierEvent:
    return TierEvent(job_id="j1", tier=tier, outcome=Outcome.FAILED, failure=failure)


def test_a_plan_ends_the_task() -> None:
    event = TierEvent(job_id="j1", tier=Tier.SCRIPTS, outcome=Outcome.PLANNED, application_id="a1")
    assert decide(event, attempts=1, available=ALL).action is Action.DONE


@pytest.mark.parametrize(
    "failure",
    [
        Failure.NOT_AUTOMATABLE,
        Failure.NO_FORM_SCHEMA,
        Failure.UNSUPPORTED_FORM,
        Failure.INVALID_OUTPUT,
    ],
)
def test_what_a_stronger_tier_could_handle_is_escalated_to_the_next_one(failure: Failure) -> None:
    """FR-9 (AC-5): tier 1 failing this way goes to tier 2, tier 2 to tier 3, without a retry."""
    first = decide(_failed(failure), attempts=1, available=ALL)
    second = decide(_failed(failure, Tier.LLM), attempts=1, available=ALL)

    assert (first.action, first.next_tier) == (Action.ESCALATE, Tier.LLM)
    assert (second.action, second.next_tier) == (Action.ESCALATE, Tier.BROWSER)


def test_escalation_skips_a_tier_that_is_not_available() -> None:
    decision = decide(
        _failed(Failure.NO_FORM_SCHEMA), attempts=1, available=(Tier.SCRIPTS, Tier.BROWSER)
    )
    assert decision.next_tier is Tier.BROWSER


def test_with_no_higher_tier_the_task_goes_to_the_user() -> None:
    """FR-9: nothing is retried in a loop; the user is told to apply by hand."""
    decision = decide(_failed(Failure.NO_FORM_SCHEMA), attempts=1, available=(Tier.SCRIPTS,))
    top = decide(_failed(Failure.UNSUPPORTED_FORM, Tier.BROWSER), attempts=1, available=ALL)

    assert decision.action is Action.HAND_TO_USER
    assert "by hand" in decision.reason
    assert top.action is Action.HAND_TO_USER


@pytest.mark.parametrize("tier", ALL)
def test_a_challenge_always_goes_to_the_user_and_is_never_escalated_or_retried(tier: Tier) -> None:
    """FR-15 (AC-12): a CAPTCHA or similar is handed to the user at every tier."""
    for attempts in (1, MAX_ATTEMPTS_PER_TIER, 5):
        decision = decide(_failed(Failure.CHALLENGE, tier), attempts=attempts, available=ALL)
        assert decision.action is Action.HAND_TO_USER
        assert decision.next_tier is None


@pytest.mark.parametrize("failure", [Failure.PROFILE, Failure.POLICY])
def test_what_only_the_user_can_fix_goes_to_the_user(failure: Failure) -> None:
    assert decide(_failed(failure), attempts=1, available=ALL).action is Action.HAND_TO_USER


@pytest.mark.parametrize(
    "failure", [Failure.DUPLICATE, Failure.JOB_CLOSED, Failure.JOB_NOT_FOUND, Failure.BUDGET]
)
def test_what_no_one_should_retry_stops(failure: Failure) -> None:
    assert decide(_failed(failure), attempts=1, available=ALL).action is Action.STOP


@pytest.mark.parametrize("failure", [Failure.TRANSIENT, Failure.ERROR])
def test_a_passing_fault_is_retried_once_then_escalated(failure: Failure) -> None:
    first = decide(_failed(failure), attempts=1, available=ALL)
    last = decide(_failed(failure), attempts=MAX_ATTEMPTS_PER_TIER, available=ALL)

    assert first.action is Action.RETRY
    assert (last.action, last.next_tier) == (Action.ESCALATE, Tier.LLM)


def test_a_failure_without_a_code_is_treated_as_an_error() -> None:
    event = TierEvent(job_id="j1", tier=Tier.SCRIPTS, outcome=Outcome.FAILED)
    assert decide(event, attempts=1, available=ALL).action is Action.RETRY
