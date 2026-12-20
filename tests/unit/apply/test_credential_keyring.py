"""SPEC-006 FR-14: site sign-ins in the OS keyring, and the `apply signin` command.

A dictionary stands in for the keyring; the real OS store is never touched.
"""

import json

import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from odyssean.apply import credential_keyring
from odyssean.apply.credential_keyring import SERVICE, KeyringCredentialStore
from odyssean.apply.credentials import CredentialError, SiteCredential
from odyssean.cli.apply import apply_app

HOST = "jobs.lever.co"
USER = "ellis@example.test"
SECRET = "correct-horse-battery"


class FakeKeyring:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.items.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.items[(service_name, username)] = password

    def delete_password(self, service_name: str, username: str) -> None:
        del self.items[(service_name, username)]


class BrokenKeyring(FakeKeyring):
    def get_password(self, service_name: str, username: str) -> str | None:
        raise OSError(f"backend failed while holding {SECRET}")

    def set_password(self, service_name: str, username: str, password: str) -> None:
        raise OSError(f"backend failed while holding {password}")


def _credential() -> SiteCredential:
    return SiteCredential(username=SecretStr(USER), password=SecretStr(SECRET))


def test_a_sign_in_round_trips_through_the_keyring_under_its_host() -> None:
    """FR-14: one keyring entry per host, under this project's service name."""
    backend = FakeKeyring()
    store = KeyringCredentialStore(backend)

    store.put("Jobs.Lever.co", _credential())
    found = store.get(HOST)

    assert list(backend.items) == [(SERVICE, HOST)]
    assert json.loads(backend.items[(SERVICE, HOST)]) == {"username": USER, "password": SECRET}
    assert found is not None
    assert found.password.get_secret_value() == SECRET
    assert store.get("jobs.ashbyhq.com") is None


def test_forgetting_removes_the_entry_and_is_safe_to_repeat() -> None:
    backend = FakeKeyring()
    store = KeyringCredentialStore(backend)
    store.put(HOST, _credential())

    store.delete(HOST)
    store.delete(HOST)

    assert backend.items == {}


def test_an_entry_of_another_shape_reads_as_absent_and_can_still_be_removed() -> None:
    backend = FakeKeyring()
    backend.items[(SERVICE, HOST)] = "not json"
    store = KeyringCredentialStore(backend)

    assert store.get(HOST) is None
    store.delete(HOST)
    assert backend.items == {}


@pytest.mark.parametrize("host", ["www.linkedin.com", "uk.indeed.com", "not a host"])
def test_no_sign_in_is_kept_for_a_refused_or_malformed_host(host: str) -> None:
    """FR-14: LinkedIn and Indeed are never automated, so nothing is stored for them."""
    backend = FakeKeyring()
    with pytest.raises(CredentialError):
        KeyringCredentialStore(backend).put(host, _credential())
    assert backend.items == {}


def test_a_failing_backend_is_reported_without_the_secret() -> None:
    """FR-14: no error message, repr or cause carries the username or the password."""
    store = KeyringCredentialStore(BrokenKeyring())

    with pytest.raises(CredentialError) as put_error:
        store.put(HOST, _credential())
    with pytest.raises(CredentialError) as get_error:
        store.get(HOST)

    for caught in (put_error, get_error):
        assert SECRET not in str(caught.value)
        assert USER not in str(caught.value)
        assert caught.value.__cause__ is None
    assert SECRET not in repr(store)


def test_a_missing_keyring_package_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _absent() -> object:
        raise CredentialError("no usable OS keyring on this machine")

    monkeypatch.setattr(credential_keyring, "_system_backend", _absent)
    with pytest.raises(CredentialError, match="no usable OS keyring"):
        KeyringCredentialStore().get(HOST)


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> FakeKeyring:
    fake = FakeKeyring()
    monkeypatch.setattr(credential_keyring, "_system_backend", lambda: fake)
    return fake


def test_signin_saves_from_a_hidden_prompt_and_prints_no_value(backend: FakeKeyring) -> None:
    """FR-14: the command stores the sign-in and never echoes it."""
    result = CliRunner().invoke(apply_app, ["signin", HOST], input=f"{USER}\n{SECRET}\n")

    assert result.exit_code == 0, result.output
    assert json.loads(backend.items[(SERVICE, HOST)])["password"] == SECRET
    assert SECRET not in result.output
    assert "saved" in result.output


def test_signin_check_and_forget(backend: FakeKeyring) -> None:
    runner = CliRunner()
    assert "no sign-in saved" in runner.invoke(apply_app, ["signin", HOST, "--check"]).output
    runner.invoke(apply_app, ["signin", HOST], input=f"{USER}\n{SECRET}\n")

    checked = runner.invoke(apply_app, ["signin", HOST, "--check"])
    forgotten = runner.invoke(apply_app, ["signin", HOST, "--forget"])

    assert "a sign-in is saved" in checked.output
    assert SECRET not in checked.output
    assert USER not in checked.output
    assert forgotten.exit_code == 0
    assert backend.items == {}


def test_signin_refuses_a_host_off_the_allowlist_before_asking(backend: FakeKeyring) -> None:
    """FR-14: a sign-in is only kept for a host the apply allowlist permits."""
    result = CliRunner().invoke(apply_app, ["signin", "careers.example.test"], input="a\nb\n")

    assert result.exit_code == 3
    assert "not on the apply allowlist" in result.output
    assert backend.items == {}


def test_signin_refuses_linkedin(backend: FakeKeyring) -> None:
    result = CliRunner().invoke(apply_app, ["signin", "www.linkedin.com"], input="a\nb\n")
    assert result.exit_code == 1
    assert backend.items == {}
