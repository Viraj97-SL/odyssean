"""Navigation guard (FR-1, FR-33; T-44): every navigation, redirect, frame, popup and new tab.

The guard is driven by `NavigationEvent` objects so it can be tested with fakes; the Playwright
event wiring (A39) only adapts browser events to this protocol. The first off-allowlist target on
a page aborts automation on that page: the guard then refuses everything further for it, so the
user takes over manually.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

from odyssean.apply.allowlist import Allowlist, host_of

KINDS: Final = frozenset({"navigation", "redirect", "frame", "popup", "new_tab"})
# Inert documents that embedded widgets legitimately use; never acceptable as a top-level target.
INERT_FRAME_URLS: Final = frozenset({"about:blank", "about:srcdoc"})
_MAX_SHOWN: Final = 80


class NavigationEvent(Protocol):
    """What the browser layer reports. `url` is attacker-influenced and never trusted."""

    @property
    def url(self) -> str: ...
    @property
    def kind(self) -> str: ...
    @property
    def target_id(self) -> str: ...


@dataclass(frozen=True)
class NavigationVerdict:
    allowed: bool
    url: str
    kind: str
    target_id: str
    reason: str
    message: str


def _shown(url: str) -> str:
    return ascii(url[:_MAX_SHOWN])[1:-1]


class NavigationGuard:
    def __init__(self, allowlist: Allowlist) -> None:
        self._allowlist = allowlist
        self._aborted: set[str] = set()
        self._violations: list[NavigationVerdict] = []

    @property
    def violations(self) -> tuple[NavigationVerdict, ...]:
        return tuple(self._violations)

    def is_aborted(self, target_id: str) -> bool:
        return target_id in self._aborted

    def check(self, event: NavigationEvent) -> NavigationVerdict:
        url, kind, target = event.url, event.kind, event.target_id
        if target in self._aborted:
            return self._deny(url, kind, target, "aborted", "Automation already stopped here.")
        if kind not in KINDS:
            return self._deny(url, kind, target, "unknown_kind", "Unknown navigation kind.")
        if kind == "frame" and url in INERT_FRAME_URLS:
            return NavigationVerdict(True, url, kind, target, "inert_frame", "")
        if self._allowlist.permits(url):
            return NavigationVerdict(True, url, kind, target, "allowlisted", "")
        shown = host_of(url) or _shown(url)
        message = (
            f"Stopped automation: {kind} to {shown} is not an allowed apply host. "
            "Continue manually in your own browser."
        )
        return self._deny(url, kind, target, "off_allowlist", message)

    def _deny(
        self, url: str, kind: str, target: str, reason: str, message: str
    ) -> NavigationVerdict:
        verdict = NavigationVerdict(False, url, kind, target, reason, message)
        if reason != "aborted":
            self._aborted.add(target)
            self._violations.append(verdict)
        return verdict
