"""Site sign-ins kept in the operating system's keyring (SPEC-006 FR-14).

Windows Credential Manager, macOS Keychain or the Secret Service on Linux hold the secret; this
project's database, config file, logs, audit log and whiteboard never do. One keyring entry per
host: the entry name is the host and its secret is a small JSON object with the username and
password. `keyring` (MIT, maintained by the Python Packaging Authority's jaraco) is imported
lazily, so the module loads without the `apply` extra.

No message, repr or log line here carries a username or a password.
"""

from __future__ import annotations

import json
from typing import Final, Protocol

from pydantic import SecretStr, ValidationError

from odyssean.apply.credentials import CredentialError, SiteCredential, storable_host
from odyssean.apply.hosts import normalise_host

SERVICE: Final = "odyssean-apply"
_UNAVAILABLE: Final = (
    "no usable OS keyring on this machine; sign-ins cannot be saved (install the `apply` extra, "
    "and on Linux a Secret Service keyring)"
)


class KeyringBackend(Protocol):
    """The three calls used, as the `keyring` module offers them."""

    def get_password(self, service_name: str, username: str) -> str | None: ...
    def set_password(self, service_name: str, username: str, password: str) -> None: ...
    def delete_password(self, service_name: str, username: str) -> None: ...


def _system_backend() -> KeyringBackend:
    try:
        import keyring
    except ImportError as error:
        raise CredentialError(_UNAVAILABLE) from error
    backend: KeyringBackend = keyring
    return backend


def _parse(raw: str) -> SiteCredential | None:
    """A stored entry back into a credential; an entry of another shape is treated as absent."""
    try:
        data = json.loads(raw)
        return SiteCredential(
            username=SecretStr(data["username"]), password=SecretStr(data["password"])
        )
    except (ValueError, KeyError, TypeError, ValidationError):
        return None


class KeyringCredentialStore:
    """`CredentialStore` over the OS keyring. Every backend failure is a `CredentialError`."""

    def __init__(self, backend: KeyringBackend | None = None) -> None:
        self._backend = backend

    def __repr__(self) -> str:
        return "KeyringCredentialStore()"

    def _keyring(self) -> KeyringBackend:
        if self._backend is None:
            self._backend = _system_backend()
        return self._backend

    def get(self, host: str) -> SiteCredential | None:
        try:
            raw = self._keyring().get_password(SERVICE, normalise_host(host))
        except CredentialError:
            raise
        except Exception as error:  # noqa: BLE001 - backends raise their own unrelated types
            raise CredentialError(
                f"the OS keyring could not be read ({type(error).__name__})"
            ) from None
        return None if raw is None else _parse(raw)

    def put(self, host: str, credential: SiteCredential) -> None:
        secret = json.dumps(
            {
                "username": credential.username.get_secret_value(),
                "password": credential.password.get_secret_value(),
            }
        )
        try:
            self._keyring().set_password(SERVICE, storable_host(host), secret)
        except CredentialError:
            raise
        except Exception as error:  # noqa: BLE001 - backends raise their own unrelated types
            raise CredentialError(
                f"the OS keyring could not be written ({type(error).__name__})"
            ) from None

    def delete(self, host: str) -> None:
        """Remove the host's sign-in; removing one that is not there is not an error."""
        cleaned = normalise_host(host)
        if self.get(cleaned) is None and not self._has_entry(cleaned):
            return
        try:
            self._keyring().delete_password(SERVICE, cleaned)
        except CredentialError:
            raise
        except Exception as error:  # noqa: BLE001 - backends raise their own unrelated types
            raise CredentialError(
                f"the OS keyring entry could not be removed ({type(error).__name__})"
            ) from None

    def _has_entry(self, host: str) -> bool:
        try:
            return self._keyring().get_password(SERVICE, host) is not None
        except CredentialError:
            raise
        except Exception:  # noqa: BLE001 - an unreadable keyring holds nothing we can remove
            return False
