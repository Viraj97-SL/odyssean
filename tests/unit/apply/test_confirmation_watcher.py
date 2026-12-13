"""FR-23, FR-4, G3 (A37 wiring): the watcher only reads, skips foreign pages and stops on close."""

from typing import Any

from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.flow.watch import ConfirmationWatcher


class _Observer:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str, bool]] = []

    def observe(
        self, app: str, adapter: Any, url: str, text: str, *, submit_observed: bool
    ) -> None:
        self.seen.append((url, text, submit_observed))


class _Request:
    def __init__(self, body: str | None, navigation: bool) -> None:
        self.post_data = body
        self._navigation = navigation

    def is_navigation_request(self) -> bool:
        return self._navigation


class _Page:
    """A fake page that records every call; anything but url, inner_text and on would show."""

    def __init__(self, url: str, text: str = "page") -> None:
        self.url = url
        self.text = text
        self.calls: list[str] = []
        self.handler: Any = None
        self.broken = False

    def on(self, event: str, handler: Any) -> None:
        self.calls.append(f"on:{event}")
        self.handler = handler

    def inner_text(self, selector: str) -> str:
        self.calls.append("inner_text")
        if self.broken:
            raise RuntimeError("Target page, context or browser has been closed")
        return self.text


def _watcher(page: _Page, observer: _Observer) -> ConfirmationWatcher:
    adapter = default_registry().get("greenhouse")
    assert adapter is not None
    return ConfirmationWatcher(
        application_id="app-1",
        page=page,
        adapter=adapter,
        allowlist=Allowlist(["job-boards.greenhouse.io"]),
        observer=observer,  # type: ignore[arg-type]
    )


def test_reads_allowlisted_page_and_flags_a_post_navigation() -> None:
    page, observer = _Page("https://job-boards.greenhouse.io/acme/jobs/1"), _Observer()
    watcher = _watcher(page, observer)
    watcher.tick()
    page.handler(_Request(None, True))
    page.handler(_Request("POST", False))  # a background POST is not a submission
    watcher.tick()
    page.handler(_Request("x=1", True))
    watcher.tick()
    assert [s[2] for s in observer.seen] == [False, False, True]
    assert set(page.calls) == {"on:request", "inner_text"}  # reads only: no click, key or script


def test_page_off_the_allowlist_is_never_read() -> None:
    page, observer = _Page("https://elsewhere.example.test/x"), _Observer()
    _watcher(page, observer).tick()
    assert observer.seen == []
    assert "inner_text" not in page.calls


def test_stops_for_good_once_the_browser_is_closed() -> None:
    page, observer = _Page("https://job-boards.greenhouse.io/acme/jobs/1"), _Observer()
    watcher = _watcher(page, observer)
    page.broken = True
    watcher.tick()
    assert watcher.closed
    page.broken = False
    watcher.tick()
    assert observer.seen == []
