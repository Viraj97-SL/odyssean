"""The user's own sign-in for a site, and the one step that may use it (SPEC-006 FR-14).

`CredentialStore` is the interface; `InMemoryCredentialStore` is for tests and for one process.
The spec keeps credentials in the OS keyring. The `keyring` package is not a dependency of this
project, and adding one needs the maintainer's approval (CLAUDE.md), so no keyring-backed store
ships here yet: it would be a third implementation of this protocol and nothing else changes.

`prefill_sign_in` types the stored sign-in into a login form and stops. It does not press the
sign-in button, a key, or anything else: the user does that, and any second factor, in the open
browser (the tier hands the page over through its `ChallengeHandler`). It refuses, and leaves the
page to the user, unless all of these hold:

- the page is on a host the apply allowlist permits (so never LinkedIn or Indeed), and the
  credential was stored for exactly that host;
- the page is a plain login form: one visible password box, one visible text or email box and
  nothing else to fill (a second-factor page, a sign-up form or the application form is
  "unexpected" and is left alone);
- the form does not post to another host.

HARD LIMITS (not negotiable): this is the user's own account on a site they chose. Nothing here
bypasses a login, paywall, rate limit or robots rule, solves or avoids a CAPTCHA, hides the
browser's automation, or retries. The secret and the username are never logged, never audited,
never put in an exception message, the database, the whiteboard or a prompt: results and reprs
carry the host and a status code only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr

from odyssean.apply.allowlist import Allowlist, host_of
from odyssean.apply.fill.base import Locator, selector_for
from odyssean.apply.hosts import is_hard_blocked, is_valid_hostname, normalise_host
from odyssean.apply.schema.dom_snapshot import DomSnapshot, SnapshotField

SignInStatus = Literal["prefilled", "no_credentials", "refused_host", "unexpected_page"]
_IDENTIFIER_TYPES: Final = frozenset({"text", "email"})
_IGNORED_TYPES: Final = frozenset({"checkbox", "hidden"})  # "remember me" and form tokens
_NEW_ACCOUNT: Final = "new-password"


class CredentialError(ValueError):
    """A credential cannot be stored for this host. The message never holds a secret."""


class SiteCredential(BaseModel):
    """One site's sign-in. Both values are secret: neither appears in a repr or a dump."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    username: SecretStr
    password: SecretStr


class CredentialStore(Protocol):
    def get(self, host: str) -> SiteCredential | None: ...
    def put(self, host: str, credential: SiteCredential) -> None: ...
    def delete(self, host: str) -> None: ...


def _storable_host(host: str) -> str:
    cleaned = normalise_host(host)
    if not is_valid_hostname(cleaned):
        raise CredentialError("credentials are stored per bare hostname")
    if is_hard_blocked(cleaned):
        raise CredentialError("this site is never automated; no credentials are kept for it")
    return cleaned


class InMemoryCredentialStore:
    """Credentials held for the life of the object only; nothing is written anywhere."""

    def __init__(self) -> None:
        self._items: dict[str, SiteCredential] = {}

    def __repr__(self) -> str:
        return f"InMemoryCredentialStore(hosts={len(self._items)})"

    def get(self, host: str) -> SiteCredential | None:
        return self._items.get(normalise_host(host))

    def put(self, host: str, credential: SiteCredential) -> None:
        self._items[_storable_host(host)] = credential

    def delete(self, host: str) -> None:
        self._items.pop(normalise_host(host), None)


class SignInPage(Protocol):
    """The part of a Playwright page the step uses: where it is, and a way to type into it."""

    @property
    def url(self) -> str: ...
    def locator(self, selector: str) -> Locator: ...


@dataclass(frozen=True)
class SignInResult:
    """What the step did. Safe to log and audit: a status and a host, never a value."""

    status: SignInStatus
    host: str | None = None

    @property
    def prefilled(self) -> bool:
        return self.status == "prefilled"


def _usable(field: SnapshotField) -> bool:
    return bool(field.name) and not field.disabled and not field.read_only


def _login_fields(snapshot: DomSnapshot) -> tuple[SnapshotField, SnapshotField] | None:
    """The (identifier, password) pair of a plain login form, or None for any other page."""
    visible = [f for f in snapshot.fields if f.visible and f.type not in _IGNORED_TYPES]
    passwords = [f for f in visible if f.type == "password"]
    identifiers = [f for f in visible if f.type in _IDENTIFIER_TYPES]
    if snapshot.truncated or len(passwords) != 1 or len(identifiers) != 1 or len(visible) != 2:
        return None
    identifier, password = identifiers[0], passwords[0]
    if not (_usable(identifier) and _usable(password)) or identifier.name == password.name:
        return None
    if password.autocomplete.casefold() == _NEW_ACCOUNT:
        return None
    return identifier, password


def _posts_elsewhere(fields: Sequence[SnapshotField], page_host: str) -> bool:
    """True when a form's `action` names another host (or cannot be read as this one)."""
    for field in fields:
        action = (field.form_action or "").strip()
        if "//" not in action and ":" not in action and "\\" not in action:
            continue  # empty or a path on this site
        if host_of(action) != page_host:
            return True
    return False


def _type_into(page: SignInPage, name: str, value: str) -> bool:
    locator = page.locator(selector_for(name))
    if locator.count() != 1:
        return False
    locator.fill(value)
    return True


def prefill_sign_in(
    page: SignInPage, snapshot: DomSnapshot, store: CredentialStore, allowlist: Allowlist
) -> SignInResult:
    """Type the user's stored sign-in into a plain login form on an allowlisted host; no more."""
    url = str(page.url)
    host = host_of(url)
    if host is None or not allowlist.permits(url):
        return SignInResult("refused_host")
    credential = store.get(host)
    if credential is None:
        return SignInResult("no_credentials", host)
    fields = _login_fields(snapshot)
    if fields is None or _posts_elsewhere(fields, host):
        return SignInResult("unexpected_page", host)
    identifier, password = fields
    typed = _type_into(
        page, identifier.name, credential.username.get_secret_value()
    ) and _type_into(page, password.name, credential.password.get_secret_value())
    return SignInResult("prefilled" if typed else "unexpected_page", host)
