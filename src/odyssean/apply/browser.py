"""The real `BrowserOpener` (FR-3, FR-7, FR-9; AC-3, AC-7, AC-9): Playwright on a throwaway profile.

It is a thin adapter. How the browser starts is decided entirely by `LaunchSpec` (A06): headed
unless the localhost harness asked otherwise, stock Chromium, the fixed argument list and nothing
else. Where it keeps its state is a brand-new `ThrowawayProfile` (A07) bound to the start host,
deleted when the session closes or when the launch fails. The opener adds no user agent, proxy,
fingerprint tweak or init script, and it never decides headless itself.

`playwright_factory` exists so a test can hand in a launch spy; production uses
`playwright.sync_api.sync_playwright`.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from odyssean.apply.allowlist import host_of
from odyssean.apply.launch import LaunchRefused, LaunchSpec
from odyssean.apply.open import BrowserSession
from odyssean.apply.profile_dir import ProfileFactory, ThrowawayProfile


def _default_factory() -> Any:
    from playwright.sync_api import sync_playwright

    return sync_playwright()


class PlaywrightOpener:
    def __init__(
        self,
        profiles: ProfileFactory,
        *,
        playwright_factory: Callable[[], Any] = _default_factory,
    ) -> None:
        self._profiles = profiles
        self._playwright_factory = playwright_factory

    def __call__(self, spec: LaunchSpec) -> BrowserSession:
        host = host_of(spec.start_url)
        if host is None:
            raise LaunchRefused("start URL has no usable host (FR-1)")
        profile = self._profiles.create(host)
        try:
            return self._launch(spec, profile)
        except BaseException:
            profile.cleanup()
            raise

    def _launch(self, spec: LaunchSpec, profile: ThrowawayProfile) -> BrowserSession:
        playwright = self._playwright_factory().start()
        try:
            context = playwright.chromium.launch_persistent_context(
                str(profile.path), **spec.playwright_kwargs()
            )
        except BaseException:
            playwright.stop()
            raise
        page = context.pages[0] if context.pages else context.new_page()
        return BrowserSession(page, _closer(context, playwright, profile), context)


def _playwright_errors() -> tuple[type[Exception], ...]:
    """Playwright's error type; empty when the `apply` extra is absent (only a test spy then)."""
    try:
        from playwright.sync_api import Error as PlaywrightError
    except ImportError:
        return ()
    return (PlaywrightError,)


def _closer(context: Any, playwright: Any, profile: ThrowawayProfile) -> Callable[[], None]:
    closed = False

    def close() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        try:
            with contextlib.suppress(*_playwright_errors()):  # the user may have closed the window
                context.close()
        finally:
            try:
                playwright.stop()
            finally:
                profile.cleanup()

    return close
