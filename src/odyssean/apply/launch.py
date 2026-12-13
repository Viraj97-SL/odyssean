"""Launch policy (FR-3, FR-7; AC-3, AC-7): a pure function that decides how the browser starts.

The result, `LaunchSpec`, is the only thing the browser layer may use to start Chromium. It is
headed by default; headless is allowed solely for the localhost test harness, with an allowlist
that holds no real hosts. Launch arguments and Playwright keyword arguments come from fixed
positive lists, so a user agent, proxy, fingerprint or init script cannot be added by accident or
by a later change without editing (and reviewing) this module and its tests.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

from odyssean.apply.allowlist import LOCALHOSTS, Allowlist, parse_url

# Stock Chromium as built by Playwright. The only extra flags keep extensions off and auto-deny
# permission prompts, so a stray click cannot grant geolocation, camera or notifications (FR-9).
ALLOWED_ARGS: Final = frozenset({"--disable-extensions", "--deny-permission-prompts"})
# Keyword arguments that may reach `launch_persistent_context`. Everything else is refused.
ALLOWED_KWARGS: Final = frozenset({"headless", "args", "accept_downloads"})


class LaunchRefused(Exception):  # noqa: N818 - a refusal, not an error condition
    """The requested launch is outside the policy."""


class HeadlessRefused(LaunchRefused):
    """Headless was requested for something other than the localhost test harness (FR-3)."""


def check_launch_args(args: Iterable[str]) -> None:
    """Raise unless every argument is on the fixed positive list."""
    for arg in args:
        if arg not in ALLOWED_ARGS:
            raise LaunchRefused(f"launch argument not permitted: {arg[:40]!r}")


@dataclass(frozen=True)
class LaunchSpec:
    start_url: str
    headless: bool
    args: tuple[str, ...]

    def playwright_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for `launch_persistent_context` (the profile dir is added by A07)."""
        kwargs: dict[str, Any] = {
            "headless": self.headless,
            "args": list(self.args),
            "accept_downloads": False,  # FR-9: downloads denied
        }
        if not set(kwargs) <= ALLOWED_KWARGS:  # defence in depth against future edits
            raise LaunchRefused("launch keyword arguments outside the policy")
        return kwargs


def _check_headless(start_url: str, allowlist: Allowlist) -> None:
    parsed = parse_url(start_url)
    if parsed is None or parsed.host not in LOCALHOSTS:
        raise HeadlessRefused("headless is only allowed for localhost test pages (FR-3)")
    if not allowlist.is_localhost_harness or not allowlist.hosts <= LOCALHOSTS:
        raise HeadlessRefused("headless needs a localhost-only harness allowlist (FR-3)")


def build_launch_spec(
    start_url: str, allowlist: Allowlist, *, harness_headless: bool = False
) -> LaunchSpec:
    """Decide the launch. Raises `LaunchRefused` for an off-list start URL or a headless request
    outside the localhost harness."""
    if harness_headless:
        _check_headless(start_url, allowlist)
    if not allowlist.permits(start_url):
        raise LaunchRefused("start URL is not on the apply allowlist (FR-1)")
    args = tuple(sorted(ALLOWED_ARGS))
    check_launch_args(args)
    return LaunchSpec(start_url=start_url, headless=harness_headless, args=args)
