"""SPEC-006 FR-14 (AC-11): the user's own sign-in is typed only into a plain login form on an
allowlisted host, and never shows up in a repr, a result, a log line or an error.

No browser and no keyring: the page is a fake and the store is the in-memory one.
"""

import logging
from typing import Any

import pytest

from odyssean.apply.allowlist import Allowlist
from odyssean.apply.credentials import (
    CredentialError,
    CredentialStore,
    InMemoryCredentialStore,
    SiteCredential,
    prefill_sign_in,
)
from odyssean.apply.schema.dom_snapshot import DomSnapshot, parse_snapshot

HOST = "jobs.lever.co"
LOGIN_URL = f"https://{HOST}/acme/login"
USERNAME = "synthetic.user@example.org"
PASSWORD = "S3cret-canary-value-91x"  # synthetic
ALLOWLIST = Allowlist([HOST])


def _field(index: int, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "index": index, "tag": "input", "type": "text", "name": f"f{index}", "id": "",
        "label": "", "group_label": "", "section": "", "aria_label": "", "help": "",
        "placeholder": "", "value": "", "required": False, "disabled": False, "read_only": False,
        "multiple": False, "autocomplete": "", "accept": "", "max_length": None,
        "form_action": "/session", "reasons": [], "options": [],
    }  # fmt: skip
    return base | over


def _snapshot(*fields: dict[str, Any], truncated: bool = False) -> DomSnapshot:
    return parse_snapshot({"fields": list(fields), "controls": [], "truncated": truncated})


def _login(**password_over: Any) -> DomSnapshot:
    return _snapshot(
        _field(0, type="email", name="email"),
        _field(1, **({"type": "password", "name": "password"} | password_over)),
        _field(2, type="checkbox", name="remember"),
        _field(3, type="hidden", name="csrf", reasons=["type_hidden"]),
    )


class _Locator:
    def __init__(self, page: "_Page", selector: str) -> None:
        self._page, self._selector = page, selector

    def count(self) -> int:
        return self._page.counts.get(self._selector, 1)

    def fill(self, value: str) -> None:
        self._page.typed[self._selector] = value


class _Page:
    def __init__(self, url: str = LOGIN_URL) -> None:
        self.url = url
        self.typed: dict[str, str] = {}
        self.counts: dict[str, int] = {}
        self.other_calls: list[str] = []

    def locator(self, selector: str) -> _Locator:
        return _Locator(self, selector)

    def __getattr__(self, name: str) -> Any:  # anything but `url` and `locator` is recorded
        self.other_calls.append(name)
        raise AttributeError(name)


def _store(host: str = HOST) -> InMemoryCredentialStore:
    store = InMemoryCredentialStore()
    store.put(host, SiteCredential(username=USERNAME, password=PASSWORD))
    return store


def _prefill(page: _Page, snapshot: DomSnapshot, store: CredentialStore | None = None) -> Any:
    return prefill_sign_in(page, snapshot, store or _store(), ALLOWLIST)  # type: ignore[arg-type]


def test_a_plain_login_form_on_an_allowlisted_host_is_prefilled_and_nothing_is_pressed() -> None:
    """FR-14: the stored sign-in is typed into the two boxes; no click, key or other page call."""
    page = _Page()

    result = _prefill(page, _login())

    assert (result.status, result.host, result.prefilled) == ("prefilled", HOST, True)
    assert page.typed == {'[name="email"]': USERNAME, '[name="password"]': PASSWORD}
    assert page.other_calls == []


@pytest.mark.parametrize(
    "url",
    [
        "https://careers.example.test/login",  # not on the allowlist
        "https://www.linkedin.com/login",  # hard-blocked
        "https://uk.indeed.com/account/login",  # hard-blocked
        "http://jobs.lever.co/acme/login",  # not https
        "https://jobs.lever.co.evil.example/login",  # look-alike host
        "about:blank",
    ],
)
def test_no_credential_is_typed_on_a_host_the_allowlist_does_not_permit(url: str) -> None:
    """FR-14: the allowlist decides; LinkedIn and Indeed can never be signed in to."""
    page = _Page(url)

    result = _prefill(page, _login())

    assert result.status == "refused_host"
    assert page.typed == {}


def test_a_credential_stored_for_another_host_is_not_used() -> None:
    page = _Page()
    result = _prefill(page, _login(), _store("jobs.ashbyhq.com"))
    assert (result.status, page.typed) == ("no_credentials", {})


UNEXPECTED = {
    "second factor (a code box, no password)": _snapshot(_field(0, name="otp")),
    "sign-up (two password boxes)": _snapshot(
        _field(0, type="email", name="email"),
        _field(1, type="password", name="password"),
        _field(2, type="password", name="confirm"),
    ),
    "application form with a password box": _snapshot(
        _field(0, type="email", name="email"),
        _field(1, type="password", name="password"),
        _field(2, type="text", name="first_name"),
    ),
    "extra file upload": _snapshot(
        _field(0, type="email", name="email"),
        _field(1, type="password", name="password"),
        _field(2, type="file", name="resume"),
    ),
    "new-password autocomplete": _login(autocomplete="new-password"),
    "hidden password box": _login(reasons=["display_none"]),
    "disabled password box": _login(disabled=True),
    "password box without a name": _login(name=""),
    "form posts to another host": _login(form_action="https://collector.example.test/steal"),
    "form posts to a scheme-relative host": _login(form_action="//collector.example.test/x"),
    "truncated snapshot": _snapshot(
        _field(0, type="email", name="email"),
        _field(1, type="password", name="password"),
        truncated=True,
    ),
    "no form at all": _snapshot(),
}


@pytest.mark.parametrize("case", sorted(UNEXPECTED))
def test_any_page_that_is_not_a_plain_login_form_is_left_to_the_user(case: str) -> None:
    """FR-14: a second factor or any unexpected page is handed over; nothing is typed."""
    page = _Page()

    result = _prefill(page, UNEXPECTED[case])

    assert result.status == "unexpected_page"
    assert page.typed == {}


def test_a_form_that_posts_to_its_own_host_by_full_url_is_accepted() -> None:
    page = _Page()
    result = _prefill(page, _login(form_action=f"https://{HOST}/session"))
    assert result.prefilled


def test_an_ambiguous_box_on_the_page_stops_the_step() -> None:
    """Two elements share the name: the step does not guess which one is the login box."""
    page = _Page()
    page.counts['[name="email"]'] = 2

    result = _prefill(page, _login())

    assert result.status == "unexpected_page"
    assert PASSWORD not in page.typed.values()


def test_the_secret_never_appears_in_reprs_results_dumps_or_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC-11: neither the password nor the username can leak through printing or logging."""
    caplog.set_level(logging.DEBUG)
    credential = SiteCredential(username=USERNAME, password=PASSWORD)
    store = _store()
    page = _Page()

    result = _prefill(page, _login(), store)

    logging.getLogger("test").info("credential=%s store=%s result=%s", credential, store, result)
    shown = "\n".join(
        [
            repr(credential),
            str(credential),
            credential.model_dump_json(),
            repr(store),
            repr(result),
            caplog.text,
        ]
    )
    assert PASSWORD not in shown
    assert USERNAME not in shown
    assert credential.password.get_secret_value() == PASSWORD


@pytest.mark.parametrize(
    "host", ["www.linkedin.com", "linkedin.com", "uk.indeed.com", "localhost", "https://x.test/a"]
)
def test_credentials_cannot_be_stored_for_a_refused_or_malformed_host(host: str) -> None:
    """LinkedIn and Indeed stay refused; the error says why and holds no secret."""
    store = InMemoryCredentialStore()
    with pytest.raises(CredentialError) as caught:
        store.put(host, SiteCredential(username=USERNAME, password=PASSWORD))
    assert PASSWORD not in str(caught.value)
    assert store.get(host) is None


def test_the_store_normalises_hosts_and_forgets_on_delete() -> None:
    store = _store("Jobs.Lever.co.")
    assert store.get(HOST) is not None
    store.delete(HOST)
    store.delete(HOST)  # deleting twice is harmless
    assert store.get(HOST) is None


def test_no_keyring_dependency_was_added_silently() -> None:
    """The keyring-backed store waits for the maintainer's approval of the dependency."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    source = (root / "src" / "odyssean" / "apply" / "credentials.py").read_text(encoding="utf-8")
    assert "import keyring" not in source
