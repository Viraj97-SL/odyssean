"""Bot-wall detector and stop (A38; FR-6; AC-6; G4).

On a CAPTCHA frame, a "verify you are human" page or a 403/429 on the form document, all
automation on that page stops, the browser stays open, the application becomes `blocked_captcha`
and the user is told what to do. Nothing here solves, bypasses, waits out or reloads a challenge:
the detector only reads (selectors, title, text, the status of the response the page already
loaded). A single 403 or 429 on the form document stops, because confirming "repeated" would
mean reloading, which FR-6 forbids. After the user clears the wall, `resume_after_block` re-checks
the allowlist and returns only the planned fields that are still empty on the page.

Page text and titles are untrusted: they are only ever matched against fixed phrases, and no page
text is copied into the reason or the user message.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from odyssean.apply.allowlist import Allowlist
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.guard import Action, ActionGuard

BotWallKind = Literal["captcha_widget", "challenge_page", "http_status", "unsupported_form"]
BLOCKING_STATUSES: Final = frozenset({403, 429})
CHALLENGE_PHRASES: Final = (
    "verify you are human",
    "verify you are a human",
    "checking your browser",
    "just a moment",
    "attention required",
    "are you a robot",
    "unusual traffic",
    "press and hold",
    "security check",
    "access denied",
)
USER_INSTRUCTION: Final = (
    "The page is asking you to prove you are human, or has blocked the request. Automation has "
    "stopped and the browser is left open. Complete the check yourself, then run resume; or "
    "finish this application manually."
)


class AutomationHalted(RuntimeError):  # noqa: N818 - a stop signal, not a fault
    """An action was attempted after a bot wall stopped automation on this page."""


class ResumeRefused(RuntimeError):  # noqa: N818 - a refusal, not a fault
    """Resume is not allowed (not blocked, or the page is off the allowlist)."""


@dataclass(frozen=True)
class BotWall:
    kind: BotWallKind
    detail: str  # a fixed indicator or phrase from this module or the adapter, never page text

    @property
    def reason(self) -> str:
        return f"{self.kind}:{self.detail}"


def status_wall(status: int | None) -> BotWall | None:
    """A blocking response status on the form document."""
    if status in BLOCKING_STATUSES:
        return BotWall("http_status", str(status))
    return None


def phrase_wall(title: str, text: str) -> BotWall | None:
    """A challenge page, recognised by fixed phrases in its title or visible text."""
    haystack = f"{title}\n{text}".casefold()
    return next(
        (BotWall("challenge_page", p) for p in CHALLENGE_PHRASES if p in haystack),
        None,
    )


def indicator_wall(indicators: Iterable[str], is_present: Callable[[str], bool]) -> BotWall | None:
    """A CAPTCHA widget, recognised by the adapter's CSS selectors."""
    return next((BotWall("captcha_widget", s) for s in indicators if is_present(s)), None)


class BotWallMonitor:
    """Holds the halted flag for one page; the fill layer asks it before every action."""

    def __init__(self, indicators: Iterable[str]) -> None:
        self._indicators = tuple(indicators)
        self._wall: BotWall | None = None

    @property
    def wall(self) -> BotWall | None:
        return self._wall

    @property
    def halted(self) -> bool:
        return self._wall is not None

    def require_clear(self) -> None:
        """Raise `AutomationHalted` once a wall was found; the caller must not act further."""
        if self._wall is not None:
            raise AutomationHalted(self._wall.reason)

    def scan(
        self,
        *,
        status: int | None,
        title: str,
        text: str,
        is_present: Callable[[str], bool],
    ) -> BotWall | None:
        """Inspect what the page already shows. Sticky: the first wall found stays."""
        if self._wall is None:
            self._wall = (
                status_wall(status)
                or indicator_wall(self._indicators, is_present)
                or phrase_wall(title, text)
            )
        return self._wall

    def scan_page(self, page: Any, guard: ActionGuard, *, status: int | None) -> BotWall | None:
        """`scan` over a Playwright page, with every read approved by the guard."""
        guard.authorize(Action("read"))
        return self.scan(
            status=status,
            title=str(page.title()),
            text=str(page.inner_text("body")) if status not in BLOCKING_STATUSES else "",
            is_present=lambda selector: page.query_selector(selector) is not None,
        )

    def halt(self, wall: BotWall) -> None:
        """Stop all further actions on this page for a non-CAPTCHA reason (unsupported form)."""
        if self._wall is None:
            self._wall = wall

    def clear_after_user(self) -> None:
        """Forget the wall once the user dealt with it (`resume_after_block` is the only caller)."""
        self._wall = None


def stop_for_bot_wall(flow: ApplyFlow, application_id: str, wall: BotWall) -> State:
    """Record the stop: `blocked_captcha` plus a `captcha_stop` audit record. Closes nothing."""
    return flow.stop(application_id, State.BLOCKED_CAPTCHA, wall.reason)


@dataclass(frozen=True)
class ResumePlan:
    state: State
    to_fill: tuple[str, ...]


def resume_after_block(
    flow: ApplyFlow,
    application_id: str,
    allowlist: Allowlist,
    monitor: BotWallMonitor,
    current_url: str,
    planned_field_ids: Sequence[str],
    page_values: Mapping[str, str],
) -> ResumePlan:
    """After the user cleared the wall: re-check the allowlist, then only still-empty fields."""
    if flow.state_of(application_id) is not State.BLOCKED_CAPTCHA:
        raise ResumeRefused("the application is not blocked by a bot wall")
    if not allowlist.permits(current_url):
        raise ResumeRefused("the page is no longer on the apply allowlist; continue manually")
    state = flow.begin_fill(application_id)
    monitor.clear_after_user()
    empty = tuple(f for f in planned_field_ids if not page_values.get(f, "").strip())
    return ResumePlan(state, empty)
