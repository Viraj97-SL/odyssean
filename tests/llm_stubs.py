"""Deterministic stub LLM provider behind the real `GatedLLMClient` (C40, C55, C61).

The stub is the provider only: consent, redaction and the gate are the real ones, so a test
exercises the same path a cloud call would take. `reply` maps the (already redacted) prompt to
the answer text, so a stub is a pure function of its input and two runs agree.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine

from odyssean.config.settings import PrivacySettings, Settings
from odyssean.llm.accounting import LLMBudget
from odyssean.llm.protocol import LLMResponse
from odyssean.privacy.consent import ConsentGuard, ConsentStore, consent_text
from odyssean.privacy.gate import RedactionGate
from odyssean.privacy.llm import GateContext, GatedLLMClient, PromptCapture
from odyssean.privacy.redaction import Redactor
from odyssean.profile.models import Identity, UserFacts
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

NOW = datetime(2026, 12, 13, tzinfo=UTC)
PROVIDER = "gemini"


class StubProvider:
    """A provider that answers with `reply(prompt)` and records what it was sent."""

    enabled = True

    def __init__(
        self, reply: Callable[[str], str], *, name: str = PROVIDER, cost: float = 0.001
    ) -> None:
        self.name = name
        self.received: list[str] = []
        self._reply = reply
        self._cost = cost

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.received.append(prompt)
        return LLMResponse(text=self._reply(prompt), cost_usd=self._cost)


@contextmanager
def cv_store(tmp_path: Path) -> Iterator[Engine]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    try:
        yield engine
    finally:
        engine.dispose()


def gated_client(
    engine: Engine,
    provider: StubProvider,
    *,
    consent: bool = True,
    flag: bool = True,
    identity: Identity | None = None,
    max_calls: int = 100,
    capture: PromptCapture | None = None,
    require_model_detector: bool = False,
) -> GatedLLMClient:
    """The real gated client over `provider`; `consent=False` leaves no consent record."""
    store = ConsentStore(engine)
    if consent:
        store.grant(provider.name, consent_text(provider.name).version, NOW)
    return GatedLLMClient(
        provider,
        privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=flag),
        gate=RedactionGate(Redactor(), require_model_detector=require_model_detector),
        guard=ConsentGuard(store, prompt=lambda _text: False),
        context=GateContext(identity=identity or Identity(), user_facts=UserFacts()),
        interactive=False,
        budget=LLMBudget(max_calls=max_calls, max_cost_usd=10.0),
        capture=capture,
        now=lambda: NOW,
    )
