"""Human challenges: one protocol, one shipped handler, the hand-over (SPEC-006 FR-15, FR-16).

When a tier meets a CAPTCHA, a bot wall or an unexpected login wall it calls a `ChallengeHandler`.
The only implementation that ships is `HumanHandover`: it leaves the visible browser open, tells
the user (through a callback the CLI or UI supplies) to deal with the page themselves, and waits,
up to a timeout, for the challenge to go away. It then says whether the user resolved it.

HARD LIMITS (not negotiable; SPEC-006 section 3, NFR-5):

- No CAPTCHA solving and no solver service. The handler never answers a challenge.
- No stealth or anti-detection: no patching of the browser's automation flag, no fingerprint or
  user-agent spoofing, no proxy rotation, no headless disguise.
- No bypassing of logins, paywalls, rate limits or robots rules.
- No automatic retry of a challenge: the page is never reloaded, re-submitted or re-opened here.
  A challenge is always handed to the human, once; unresolved means the tier reports it and stops.
- LinkedIn and Indeed stay refused (the allowlist can never hold them).

The handler only observes: `Challenge.still_present` is a read-only probe built by the tier from
the project's existing bot-wall detection. It is called on the thread that owns the browser page,
so `handle` must be called on that thread too (Playwright's sync objects are thread-bound).
Messages are fixed text plus the host; no page text is ever copied into them.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal, Protocol

ChallengeKind = Literal["captcha", "bot_wall", "login"]
Notify = Callable[[str], None]

DEFAULT_TIMEOUT_S: Final = 300.0
DEFAULT_POLL_S: Final = 2.0
_INSTRUCTIONS: Final[dict[ChallengeKind, str]] = {
    "captcha": "is asking you to prove you are human. Complete the check yourself",
    "bot_wall": "has blocked or paused the request. Clear the page's check yourself",
    "login": "is asking you to sign in. Sign in yourself, including any extra verification step",
}
PREFILLED_NOTE: Final = " Your saved sign-in was typed into the form; press the sign-in button."


@dataclass(frozen=True)
class Challenge:
    """What the tier saw. `reason` is a fixed code from the detector, never page text."""

    kind: ChallengeKind
    host: str
    reason: str
    still_present: Callable[[], bool]
    prefilled: bool = False  # the user's stored sign-in was typed in; they still press the button


class ChallengeHandler(Protocol):
    def handle(self, challenge: Challenge) -> bool:
        """Deal with the challenge; True when it is gone and the tier may read the page again."""
        ...


def describe(challenge: Challenge, timeout_s: float) -> str:
    """The fixed message shown to the user for this challenge."""
    note = PREFILLED_NOTE if challenge.prefilled else ""
    return (
        f"{challenge.host} {_INSTRUCTIONS[challenge.kind]} in the open browser window.{note} "
        f"Nothing is retried for you; waiting up to {int(timeout_s)} seconds."
    )


class HumanHandover:
    """The shipped handler: tell the user, wait for them, report. It never touches the page."""

    def __init__(
        self,
        notify: Notify,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        poll_s: float = DEFAULT_POLL_S,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if timeout_s < 0 or poll_s <= 0:
            raise ValueError("timeout_s must be >= 0 and poll_s must be > 0")
        self._notify = notify
        self._timeout_s = timeout_s
        self._poll_s = poll_s
        self._monotonic = monotonic
        self._sleep = sleep

    def handle(self, challenge: Challenge) -> bool:
        """Notify once, then poll the read-only probe until it clears or the time runs out."""
        self._notify(describe(challenge, self._timeout_s))
        deadline = self._monotonic() + self._timeout_s
        while challenge.still_present():
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                return False
            self._sleep(min(self._poll_s, remaining))
        return True
