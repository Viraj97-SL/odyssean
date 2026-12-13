"""Cloud consent (C36, FR-10, T-35): the config flag AND a current consent record, both needed.

Order of checks: flag off refuses without prompting; a current record passes; a non-interactive
run is refused (never granted); otherwise the user is asked once, naming the provider and what is
sent. A consent-text version bump or a different provider asks again; `revoke` ends consent.
Records hold a provider, a text version and dates, no CV content, so they survive CV deletion.
`ConsentRefusedError.exit_code` is 3 (policy refusal, SPEC-001 8.3).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, insert, select, update

from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.config.settings import PrivacySettings
from odyssean.privacy.providers import (
    CATALOGUE,
    UnknownProviderError,
    provider_entry,
    render_body,
)
from odyssean.storage.cv_tables import consent as consent_table

CONSENT_TEXT_VERSION: Final = "1"
RefusalReason = Literal["flag_off", "non_interactive", "declined"]


class ConsentText(BaseModel):
    """What the user is shown before saying yes."""

    model_config = ConfigDict(frozen=True)

    provider: str
    version: str
    body: str
    sent: tuple[str, ...] = ()
    not_sent: tuple[str, ...] = ()


class ConsentStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    text_version: str
    granted_at: datetime
    revoked: bool


class ConsentRefusedError(Exception):
    """A CV-derived call to a cloud provider is not allowed; maps to exit code 3."""

    exit_code: Final = EXIT_POLICY_REFUSAL

    def __init__(self, provider: str, reason: RefusalReason) -> None:
        super().__init__(f"cloud use of CV text by {provider!r} is not allowed: {reason}")
        self.provider = provider
        self.reason: RefusalReason = reason


def consent_text(provider: str) -> ConsentText:
    """The versioned consent wording for `provider` from the catalogue (C89).

    An id outside the catalogue gets the generic cloud wording, so the guard never builds a
    prompt without naming what is sent; `cloud_flag_allows` still refuses it.
    """
    try:
        entry = provider_entry(provider)
    except UnknownProviderError:
        entry = CATALOGUE["openai"].model_copy(
            update={
                "id": provider,
                "display_name": provider,
                "consent_version": CONSENT_TEXT_VERSION,
            }
        )
    return ConsentText(
        provider=provider,
        version=entry.consent_version,
        body=render_body(entry),
        sent=entry.sent,
        not_sent=entry.not_sent,
    )


def cloud_flag_allows(settings: PrivacySettings, provider: str) -> bool:
    """The config half of FR-10; an unknown provider has no flag and is refused."""
    return getattr(settings, f"cloud_{provider}_allow_redacted_cv_text", False) is True


class ConsentStore:
    """Consent records in the CV store (table keyed by provider and text version)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def has_consent(self, provider: str, text_version: str) -> bool:
        stmt = select(consent_table.c.revoked_at).where(
            consent_table.c.provider == provider, consent_table.c.text_version == text_version
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return row is not None and row[0] is None

    def grant(self, provider: str, text_version: str, now: datetime) -> None:
        key = (consent_table.c.provider == provider, consent_table.c.text_version == text_version)
        with self._engine.begin() as conn:
            changed = conn.execute(
                update(consent_table).where(*key).values(granted_at=now, revoked_at=None)
            ).rowcount
            if not changed:
                conn.execute(
                    insert(consent_table).values(
                        provider=provider, text_version=text_version, granted_at=now
                    )
                )

    def revoke(self, provider: str, now: datetime) -> int:
        """Revoke every active record for `provider`; returns how many were active."""
        with self._engine.begin() as conn:
            return conn.execute(
                update(consent_table)
                .where(consent_table.c.provider == provider, consent_table.c.revoked_at.is_(None))
                .values(revoked_at=now)
            ).rowcount

    def statuses(self) -> list[ConsentStatus]:
        stmt = select(consent_table).order_by(
            consent_table.c.provider, consent_table.c.text_version
        )
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).all()
        return [
            ConsentStatus(
                provider=r.provider,
                text_version=r.text_version,
                granted_at=r.granted_at,
                revoked=r.revoked_at is not None,
            )
            for r in rows
        ]


class ConsentGuard:
    """Decide whether a cloud provider may receive CV-derived text now."""

    def __init__(
        self,
        store: ConsentStore,
        *,
        prompt: Callable[[ConsentText], bool],
        text_version: str | None = None,
    ) -> None:
        self._store = store
        self._prompt = prompt
        self._pinned_version = text_version  # tests pin one; normally each provider's own

    def _version_for(self, provider: str) -> str:
        return self._pinned_version or consent_text(provider).version

    def require(
        self, provider: str, *, flag_allows: bool, interactive: bool, now: datetime
    ) -> None:
        """Return if allowed; raise `ConsentRefusedError` otherwise. Builds no payload."""
        if not flag_allows:
            raise ConsentRefusedError(provider, "flag_off")
        version = self._version_for(provider)
        if self._store.has_consent(provider, version):
            return
        if not interactive:
            raise ConsentRefusedError(provider, "non_interactive")
        text = consent_text(provider).model_copy(update={"version": version})
        if not self._prompt(text):
            raise ConsentRefusedError(provider, "declined")
        self._store.grant(provider, version, now)
