"""Privacy actions: status and preview (FR-12, C38).

`privacy_status` reads local settings and the consent table only. `preview_payload` re-extracts
the stored CV text, runs the same redaction gate a real call would, and returns the exact text
that would be sent, or the same text marked as blocked when the gate would refuse. Neither
builds an LLM client, asks for consent or opens a network connection (AC-12).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.privacy.consent import (
    ConsentGuard,
    ConsentStatus,
    ConsentStore,
    ConsentText,
    cloud_flag_allows,
    consent_text,
)
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.model_fetch import InstalledModel, installed_models
from odyssean.privacy.name_model import installed_redactor
from odyssean.privacy.providers import (
    CATALOGUE,
    ProviderEntry,
    UnknownProviderError,
    provider_entry,
)
from odyssean.privacy.redaction import Redactor
from odyssean.services import cv as cv_service
from odyssean.services.store import cv_engine


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    kind: str
    flag_allows: bool  # config half of FR-10; for `local`, whether you declared it
    consent_text_version: str
    consent_granted_at: datetime | None  # latest active record, any version
    consent_current: bool  # an active record exists for the current text version


@dataclass(frozen=True)
class PrivacyStatus:
    configured_provider: str
    providers: tuple[ProviderStatus, ...]
    redactor_version: str
    models: tuple[InstalledModel, ...]  # redaction models present locally and verified


@dataclass(frozen=True)
class PreviewResult:
    """The payload as the gate would release it; `blocked_reason` is set if it would refuse."""

    text: str
    counts: dict[str, int]
    provider: str
    local: bool
    redactor_version: str
    blocked_reason: str | None
    blocked_kinds: tuple[str, ...]


def consent_prompt_text(text: ConsentText) -> str:
    """The consent wording shown before a yes: the CLI prints it and the UI shows it verbatim."""
    lines = [text.body]
    if text.sent:
        lines.append("will be sent: " + "; ".join(text.sent))
    if text.not_sent:
        lines.append("will not be sent: " + "; ".join(text.not_sent))
    return "\n".join(lines)


def consent_question(text: ConsentText) -> str:
    return f"Allow {text.provider} to receive your redacted CV text?"


def _flag_allows(settings: Settings, entry: ProviderEntry) -> bool:
    if entry.kind == "local":
        return settings.privacy.local_llm_declared
    return cloud_flag_allows(settings.privacy, entry.id)


def _provider_status(
    settings: Settings, entry: ProviderEntry, records: list[ConsentStatus]
) -> ProviderStatus:
    version = consent_text(entry.id).version
    active = [r for r in records if r.provider == entry.id and not r.revoked]
    return ProviderStatus(
        provider=entry.id,
        kind=entry.kind,
        flag_allows=_flag_allows(settings, entry),
        consent_text_version=version,
        consent_granted_at=max((r.granted_at for r in active), default=None),
        consent_current=any(r.text_version == version for r in active),
    )


def privacy_status(settings: Settings) -> PrivacyStatus:
    """Which providers are allowed, consent dates and the redaction version in use."""
    with cv_engine(settings) as engine:
        records = ConsentStore(engine).statuses()
    return PrivacyStatus(
        configured_provider=settings.llm.provider,
        providers=tuple(_provider_status(settings, e, records) for e in CATALOGUE.values()),
        redactor_version=Redactor().version,
        models=installed_models(settings),
    )


def preview_payload(
    settings: Settings, cv_id: str | None = None, *, redactor: Redactor | None = None
) -> PreviewResult:
    """The redacted CV text a call to the configured provider would carry. Sends nothing."""
    stored, text = cv_service.load_cv_text(settings, cv_id)
    active = redactor or installed_redactor(settings)
    local = settings.privacy.local_llm_declared and settings.llm.provider == "openai"
    terms = tuple(r.employer for r in stored.roles)
    try:
        prepared = RedactionGate(active).prepare(
            text, stored.identity, user_facts=stored.user_facts, protected_terms=terms, local=local
        )
    except GateBlockedError as blocked:
        shown = active.redact(text, protected_terms=terms)
        return PreviewResult(
            shown.text, shown.counts, settings.llm.provider, local, shown.redactor_version,
            blocked.reason, blocked.kinds,
        )  # fmt: skip
    return PreviewResult(
        prepared.text, prepared.counts, settings.llm.provider, local, prepared.redactor_version,
        None, (),
    )  # fmt: skip


def _cloud_entry(provider: str) -> ProviderEntry:
    try:
        entry = provider_entry(provider)
    except UnknownProviderError as exc:
        raise ConfigurationError(f"unknown provider {provider!r}") from exc
    if entry.kind != "cloud":
        raise ConfigurationError(f"{provider} runs locally and needs no consent")
    return entry


@dataclass(frozen=True)
class ConsentReview:
    """Everything a consent screen needs: the wording, the question and the current state."""

    provider: str
    prompt: str
    question: str
    version: str
    flag_allows: bool
    already_consented: bool


def review_consent(settings: Settings, provider: str) -> ConsentReview:
    """The consent wording for a cloud `provider`; raises `ConfigurationError` for others."""
    entry = _cloud_entry(provider)
    text = consent_text(provider)
    with cv_engine(settings) as engine:
        consented = ConsentStore(engine).has_consent(provider, text.version)
    return ConsentReview(
        provider=provider,
        prompt=consent_prompt_text(text),
        question=consent_question(text),
        version=text.version,
        flag_allows=_flag_allows(settings, entry),
        already_consented=consented,
    )


def grant_consent(
    settings: Settings, provider: str, *, prompt: Callable[[ConsentText], bool]
) -> bool:
    """Ask the user (via `prompt`) and record consent for `provider`'s current text version.

    Returns False when consent already exists. Raises `ConsentRefusedError` if the config flag is
    off or the user declines; nothing is stored then (FR-10).
    """
    entry = _cloud_entry(provider)
    with cv_engine(settings) as engine:
        store = ConsentStore(engine)
        if store.has_consent(provider, consent_text(provider).version):
            return False
        guard = ConsentGuard(store, prompt=prompt)
        guard.require(
            provider,
            flag_allows=_flag_allows(settings, entry),
            interactive=True,
            now=datetime.now(UTC),
        )
    return True


def revoke_consent(settings: Settings, provider: str) -> int:
    """Revoke every active consent record for `provider`; returns how many were active."""
    _cloud_entry(provider)
    with cv_engine(settings) as engine:
        return ConsentStore(engine).revoke(provider, datetime.now(UTC))
