"""Playwright wiring for the `NavigationGuard` (FR-1, FR-33; AC-1; T-44).

`context.route` sees every network request of every page in the browser context, so a navigation,
redirect hop, frame or popup to a host that is not on the allowlist is aborted before it leaves
the machine. Each navigation request is adapted to a `NavigationEvent` and judged by the existing
guard; the first violation stops automation for that page (the guard then refuses everything
further there) and is kept for the flow, which ends as failed. A popup that was refused is closed.

Playwright does not route the hops of a redirect chain, so a redirect is caught at the `request`
event instead: the hop to the off-list host has been issued by then (it carries no cookies for
that host and the destination was chosen by the page already loaded), and the page is at once
sent to `about:blank` (a popup is closed) so that nothing is rendered or filled there. Refetching
every navigation with `route.fetch(max_redirects=0)` would prevent the hop, but it replaces the
browser's own network stack with Playwright's for every page load, which changes the TLS and
header fingerprint and invites bot walls; that trade was refused.

Sub-resources (images, scripts, XHR) are not navigations and are left alone: blocking them would
break real forms, and the tool never submits anything. A `framenavigated` backstop catches
top-level URLs that never touch the network (`data:`, `blob:`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from odyssean.apply.navigation import NavigationGuard, NavigationVerdict

_ANY_URL: Final = "**/*"
_BLANK: Final = "about:blank"
_IGNORED_URLS: Final = ("about:blank", "about:srcdoc")


class NavigationEscape(RuntimeError):  # noqa: N818 - a stop signal, not a fault
    """The page tried to leave the allowlist; automation must stop."""


@dataclass(frozen=True)
class _Event:
    url: str
    kind: str
    target_id: str


def _event_for(request: Any) -> _Event:
    """Adapt a navigation request. A popup's first request is issued before its frame exists."""
    # The `apply` extra: imported here so the module loads without it; only a live page gets here.
    from playwright.sync_api import Error as PlaywrightError

    try:
        frame = request.frame
    except PlaywrightError:
        return _Event(request.url, "popup", f"popup:{request.url}")
    target = f"page:{id(frame.page)}"
    if request.redirected_from is not None:
        return _Event(request.url, "redirect", target)
    if frame.parent_frame is not None:
        return _Event(request.url, "frame", target)
    if frame.page.opener() is not None:
        return _Event(request.url, "popup", target)
    return _Event(request.url, "navigation", target)


class NavigationWatch:
    """A guard installed on one browser context; `uninstall` removes it again."""

    def __init__(self, context: Any, guard: NavigationGuard) -> None:
        self._context = context
        self._guard = guard
        self._installed = False

    @property
    def violated(self) -> bool:
        return bool(self._guard.violations)

    @property
    def violations(self) -> tuple[NavigationVerdict, ...]:
        return self._guard.violations

    def raise_if_violated(self) -> None:
        self._close_refused_popups()
        if self.violated:
            raise NavigationEscape(self._guard.violations[0].message)

    def install(self) -> None:
        if self._installed:
            return
        self._context.route(_ANY_URL, self._on_route)
        self._context.on("page", self._watch_page)
        self._context.on("request", self._on_request)
        for page in self._context.pages:
            self._watch_page(page)
        self._installed = True

    def uninstall(self) -> None:
        if not self._installed:
            return
        self._installed = False
        self._context.unroute(_ANY_URL, self._on_route)
        self._context.remove_listener("page", self._watch_page)
        self._context.remove_listener("request", self._on_request)

    def _on_route(self, route: Any, request: Any) -> None:
        if not request.is_navigation_request():
            route.fallback()
            return
        if self._guard.check(_event_for(request)).allowed:
            route.fallback()
            return
        route.abort("blockedbyclient")  # a refused popup page is closed by `_backstop`

    def _on_request(self, request: Any) -> None:
        """Redirect hops are not routed by Playwright: judge them here and neutralise the page."""
        if request.redirected_from is None or not request.is_navigation_request():
            return
        page = request.frame.page
        event = _Event(request.url, "redirect", f"page:{id(page)}")
        if self._guard.check(event).allowed:
            return
        if page.opener() is not None:
            page.close()
        else:
            page.goto(_BLANK)

    def _watch_page(self, page: Any) -> None:
        page.on("framenavigated", lambda frame: self._backstop(page, frame))
        self._close_refused_popups()

    def _close_refused_popups(self) -> None:
        """Close popup pages that sit on the error page left by an aborted navigation."""
        if not self.violated:
            return
        for page in list(self._context.pages):
            if page.opener() is not None and str(page.url).startswith("chrome-error:"):
                page.close()

    def _backstop(self, page: Any, frame: Any) -> None:
        if frame.parent_frame is not None:
            return
        url, is_popup = str(frame.url), page.opener() is not None
        if url.startswith("chrome-error:"):
            if is_popup and self.violated:  # the aborted popup landed on an error page
                page.close()
            return
        if url.startswith(_IGNORED_URLS):
            return
        allowed = self._guard.check(_Event(url, "navigation", f"page:{id(page)}")).allowed
        if is_popup and not allowed:
            page.close()


def install_navigation_guard(context: Any, guard: NavigationGuard) -> NavigationWatch:
    watch = NavigationWatch(context, guard)
    watch.install()
    return watch
