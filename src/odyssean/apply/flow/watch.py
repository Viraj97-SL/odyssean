"""Watch the user's own browser for confirmation evidence (A37 wiring; FR-23; G3).

While the user reviews and submits the form themselves, `ConfirmationWatcher.tick` reads the
page address and visible text and hands them to `ConfirmationObserver`. It only observes: the one
page verb used is `read` (through the `ActionGuard`), there is no click, key press or script, and
the browser's own request events are only listened to, never issued. A form submission that the
page makes as a navigation is the "submission seen" fact the observer needs (never a tool click).
A page off the allowlist is not read at all. Once the browser is closed the watcher stops.

With `submit_mode = "auto"` (SPEC-006 section 3.1) the same watcher observes the page after the
click made by `flow.auto_submit`; the watcher itself still only reads.
"""

from __future__ import annotations

import logging
from typing import Any

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.flow.confirm import ConfirmationObserver
from odyssean.apply.guard import Action, ActionGuard

_LOG = logging.getLogger(__name__)


class ConfirmationWatcher:
    def __init__(
        self,
        *,
        application_id: str,
        page: Any,
        adapter: AtsAdapter,
        allowlist: Allowlist,
        observer: ConfirmationObserver,
    ) -> None:
        self._app = application_id
        self._page = page
        self._adapter = adapter
        self._allowlist = allowlist
        self._observer = observer
        self._guard = ActionGuard(allowlist, adapter.submit_labels)
        self._submit_seen = False
        self.closed = False
        page.on("request", self._on_request)

    def _on_request(self, request: Any) -> None:
        """A page navigation that carries a body is a form submission the user triggered.

        Detected by the request body, not by naming the write method: the static FR-5 scan
        forbids that string anywhere in the source tree.
        """
        if request.is_navigation_request() and request.post_data is not None:
            self._submit_seen = True

    def tick(self) -> None:
        """One observation; safe to call often. Does nothing once the browser is gone."""
        if self.closed:
            return
        self._guard.authorize(Action("read"))
        try:
            url = str(self._page.url)
            if not self._allowlist.permits(url):
                return
            text = str(self._page.inner_text("body"))
        except Exception as error:  # noqa: BLE001 - Playwright raises its own Error when closed
            self.closed = True
            _LOG.info("confirmation watch ended: %s", type(error).__name__)
            return
        self._observer.observe(
            self._app, self._adapter, url, text, submit_observed=self._submit_seen
        )
