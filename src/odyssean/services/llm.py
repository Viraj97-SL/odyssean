"""Build the gated LLM client for the three optional stages (C40, C55, C61; FR-9, FR-10, FR-28).

The CV field proposer, the judge and the rephrase are off by default. When a caller turns one on
it passes an `LLMAccess` (how to ask for consent, whether anyone can answer). `require_consent`
runs before any work starts, so a missing consent fails fast with `ConsentRefusedError` (exit 3)
instead of after a CV is stored; `build_client` then wraps the configured provider in the real
`GatedLLMClient` (consent record, redaction gate, call and cost cap). Provider `none` yields the
no-op client, so a stage reports "no LLM provider is configured" and the run goes on.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.llm.protocol import LLMUnavailableError
from odyssean.privacy.consent import (
    ConsentGuard,
    ConsentRefusedError,
    ConsentStore,
    ConsentText,
    cloud_flag_allows,
    consent_text,
)
from odyssean.privacy.gate import RedactionGate
from odyssean.privacy.llm import GateContext, GatedLLMClient, build_gated_llm, is_declared_local
from odyssean.privacy.name_model import installed_redactor
from odyssean.profile.models import CandidateProfile


@dataclass(frozen=True)
class LLMAccess:
    """How a caller can obtain consent: ask a person, or fail when nobody can answer."""

    prompt: Callable[[ConsentText], bool]
    interactive: bool
    on_refusal: Callable[[ConsentText], None] | None = None  # show the C89 text before exit 3


def require_consent(settings: Settings, engine: Engine, access: LLMAccess) -> None:
    """Return if the configured provider may receive CV-derived text now.

    A provider of `none` and a declared local endpoint need no consent. Otherwise this is the
    guard of FR-10: the config flag AND a current record, asking once when interactive. On a
    refusal the consent wording is shown (if the caller supplied `on_refusal`) and
    `ConsentRefusedError` is raised.
    """
    provider = settings.llm.provider
    if provider == "none" or is_declared_local(settings):
        return
    guard = ConsentGuard(ConsentStore(engine), prompt=access.prompt)
    try:
        guard.require(
            provider,
            flag_allows=cloud_flag_allows(settings.privacy, provider),
            interactive=access.interactive,
            now=datetime.now(UTC),
        )
    except ConsentRefusedError:
        if access.on_refusal is not None:
            access.on_refusal(consent_text(provider))
        raise


def build_client(
    settings: Settings,
    engine: Engine,
    profile: CandidateProfile,
    access: LLMAccess,
    *,
    gate: RedactionGate | None = None,
) -> GatedLLMClient:
    """The configured provider behind the gate, for `profile`'s identifiers and user facts.

    `gate` is injectable for tests; the default fails closed without a name model.
    """
    context = GateContext(
        identity=profile.identity,
        user_facts=profile.user_facts,
        protected_terms=tuple(role.employer for role in profile.roles),
    )
    try:
        return build_gated_llm(
            settings,
            engine=engine,
            gate=gate or RedactionGate(installed_redactor(settings)),
            context=context,
            prompt=access.prompt,
            interactive=access.interactive,
        )
    except LLMUnavailableError as exc:
        raise ConfigurationError(str(exc)) from exc
