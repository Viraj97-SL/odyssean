"""SPEC-006 FR-15, FR-16: the challenge hand-over tells the user, waits, and never acts.

No browser: the challenge's probe is a plain callable and time is a fake clock.
"""

import ast
import inspect
from collections.abc import Callable

import pytest

from odyssean.orchestrator import challenge as challenge_module
from odyssean.orchestrator.challenge import (
    Challenge,
    ChallengeHandler,
    HumanHandover,
    describe,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.on_sleep: Callable[[], None] = lambda: None

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        self.on_sleep()


class _Probe:
    """Reports the challenge as present for the first `rounds` checks."""

    def __init__(self, rounds: int) -> None:
        self.rounds = rounds
        self.calls = 0

    def __call__(self) -> bool:
        self.calls += 1
        return self.calls <= self.rounds


def _challenge(probe: Callable[[], bool], **over: object) -> Challenge:
    args: dict[str, object] = {
        "kind": "captcha",
        "host": "jobs.lever.co",
        "reason": "captcha_widget:.h-captcha",
        "still_present": probe,
    }
    return Challenge(**(args | over))  # type: ignore[arg-type]


def _handover(clock: _Clock, said: list[str], **over: float) -> HumanHandover:
    return HumanHandover(said.append, monotonic=clock.monotonic, sleep=clock.sleep, **over)


def test_the_user_is_told_once_and_the_handler_waits_until_the_challenge_is_gone() -> None:
    """FR-15: tell the user, wait, and report resolved once the page no longer shows it."""
    clock, probe = _Clock(), _Probe(rounds=3)
    said: list[str] = []
    handler: ChallengeHandler = _handover(clock, said, timeout_s=60, poll_s=2)

    assert handler.handle(_challenge(probe)) is True

    assert len(said) == 1
    assert "jobs.lever.co" in said[0]
    assert "yourself" in said[0]
    assert clock.sleeps == [2, 2, 2]


def test_an_unresolved_challenge_times_out_and_reports_false() -> None:
    """FR-15: nothing is retried or solved; after the timeout the handler just says no."""
    clock = _Clock()
    said: list[str] = []
    probe = _Probe(rounds=10_000)

    assert _handover(clock, said, timeout_s=5, poll_s=2).handle(_challenge(probe)) is False

    assert clock.sleeps == [2, 2, 1]  # never sleeps past the deadline
    assert len(said) == 1


def test_a_challenge_that_is_already_gone_needs_no_wait() -> None:
    clock = _Clock()
    said: list[str] = []
    assert _handover(clock, said).handle(_challenge(_Probe(rounds=0))) is True
    assert clock.sleeps == []


def test_a_zero_timeout_checks_once_and_does_not_sleep() -> None:
    clock = _Clock()
    said: list[str] = []
    probe = _Probe(rounds=5)
    assert _handover(clock, said, timeout_s=0).handle(_challenge(probe)) is False
    assert (probe.calls, clock.sleeps) == (1, [])


@pytest.mark.parametrize(("timeout_s", "poll_s"), [(-1, 1), (10, 0), (10, -2)])
def test_nonsense_timings_are_refused(timeout_s: float, poll_s: float) -> None:
    with pytest.raises(ValueError, match="timeout_s"):
        HumanHandover(lambda _m: None, timeout_s=timeout_s, poll_s=poll_s)


@pytest.mark.parametrize("kind", ["captcha", "bot_wall", "login"])
def test_each_kind_has_a_fixed_message_that_copies_no_page_text(kind: str) -> None:
    """The message is fixed wording plus the host; the detector's reason code is not shown."""
    message = describe(_challenge(lambda: True, kind=kind, reason="PAGE-TEXT-MARKER"), 30)
    assert "jobs.lever.co" in message
    assert "PAGE-TEXT-MARKER" not in message
    assert "30 seconds" in message


def test_a_prefilled_sign_in_tells_the_user_to_press_the_button_themselves() -> None:
    plain = describe(_challenge(lambda: True, kind="login"), 30)
    prefilled = describe(_challenge(lambda: True, kind="login", prefilled=True), 30)
    assert "press the sign-in button" in prefilled
    assert "press the sign-in button" not in plain


def test_the_hand_over_is_the_only_handler_that_ships() -> None:
    """FR-16: one protocol, one implementation; nothing in the module can act on a page."""
    tree = ast.parse(inspect.getsource(challenge_module))
    classes = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
    assert classes == {"Challenge", "ChallengeHandler", "HumanHandover"}
    calls = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert calls <= {"still_present", "_notify", "_monotonic", "_sleep"}
