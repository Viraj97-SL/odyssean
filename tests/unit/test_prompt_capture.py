"""FR-9, FR-10, FR-11 (AC-5, AC-10), NFR-5, C37: every CV-derived LLM call goes through the gate
and the consent guard; the default configuration selects no adapter and makes no call."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine

from odyssean.config.settings import LLMSettings, PrivacySettings, Settings
from odyssean.llm.accounting import LLMBudget
from odyssean.llm.protocol import LLMDisabledError, LLMResponse
from odyssean.privacy.consent import (
    CONSENT_TEXT_VERSION,
    ConsentGuard,
    ConsentRefusedError,
    ConsentStore,
)
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.llm import (
    GateContext,
    GatedLLMClient,
    LLMCapReachedError,
    PromptCapture,
    build_gated_llm,
)
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import EntityLabel, PiiSpan
from odyssean.profile.models import Identity, UserFacts
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

NOW = datetime(2026, 12, 12, tzinfo=UTC)
CV = "Marlowe Quill, marlowe.quill@example.com. Python engineer at Northwind Traders."
IDENTITY = Identity(name="Marlowe Quill", email="marlowe.quill@example.com")
FACTS = UserFacts(
    right_to_work="British citizen with full right to work", notice_period="Four weeks"
)


class _Names:
    name = "names"

    def detect(self, text: str) -> list[PiiSpan]:
        label: EntityLabel = "person_name"
        at = text.find("Marlowe Quill")
        return [PiiSpan(start=at, end=at + 13, label=label)] if at >= 0 else []


class FakeProvider:
    enabled = True

    def __init__(self, name: str = "gemini", *, cost: float = 0.01) -> None:
        self.name = name
        self.cost = cost
        self.received: list[str] = []

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.received.append(prompt)
        return LLMResponse(text="ok", input_tokens=3, output_tokens=1, cost_usd=self.cost)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    eng = ensure_cv_store(settings)
    migrate_cv_store(eng, settings)
    yield eng
    eng.dispose()


def _client(
    engine: Engine,
    provider: FakeProvider,
    *,
    flag: bool = True,
    answers: list[bool] | None = None,
    interactive: bool = True,
    budget: LLMBudget | None = None,
    capture: PromptCapture | None = None,
    local: bool = False,
) -> GatedLLMClient:
    responses = answers if answers is not None else [True]
    return GatedLLMClient(
        provider,
        privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=flag),
        gate=RedactionGate(Redactor([_Names()])),
        guard=ConsentGuard(ConsentStore(engine), prompt=lambda _t: responses.pop(0)),
        context=GateContext(
            identity=IDENTITY, user_facts=FACTS, protected_terms=("Northwind Traders",)
        ),
        interactive=interactive,
        budget=budget or LLMBudget(max_calls=5, max_cost_usd=1.0),
        capture=capture,
        local=local,
        now=lambda: NOW,
    )


async def test_user_facts_never_in_prompts(engine: Engine) -> None:
    provider, capture = FakeProvider(), PromptCapture()
    client = _client(engine, provider, capture=capture)
    await client.complete(f"Summarise this CV:\n{CV}")
    assert provider.received == capture.prompts
    sent = provider.received[0]
    assert "Marlowe" not in sent
    assert "marlowe.quill@example.com" not in sent
    assert "Northwind Traders" in sent
    with pytest.raises(GateBlockedError) as caught:  # a caller that puts user facts in a prompt
        await client.complete("CV facts: Four weeks notice. Python engineer.")
    assert caught.value.kinds == ("user_fact",)
    assert len(provider.received) == 1


async def test_consent_and_flag_are_enforced_before_any_payload(engine: Engine) -> None:
    provider = FakeProvider()
    with pytest.raises(ConsentRefusedError) as caught:
        await _client(engine, provider, flag=False).complete(CV)
    assert caught.value.reason == "flag_off"
    with pytest.raises(ConsentRefusedError) as caught:
        await _client(engine, provider, answers=[False]).complete(CV)
    assert caught.value.reason == "declined"
    with pytest.raises(ConsentRefusedError) as caught:
        await _client(engine, provider, interactive=False).complete(CV)
    assert caught.value.reason == "non_interactive"
    assert provider.received == []


async def test_consent_is_asked_once_then_remembered(engine: Engine) -> None:
    provider = FakeProvider()
    client = _client(engine, provider, answers=[True])
    await client.complete(CV)
    await client.complete(CV)  # the answers list is empty: a second prompt would raise
    assert ConsentStore(engine).has_consent("gemini", CONSENT_TEXT_VERSION)
    assert len(provider.received) == 2


async def test_gate_failure_blocks_the_call(engine: Engine) -> None:
    provider = FakeProvider()
    client = _client(engine, provider)
    with pytest.raises(GateBlockedError) as caught:
        await client.complete("Quill wrote this")  # the stub detector cannot see a lone surname
    assert caught.value.reason == "residual_identifier"
    assert provider.received == []


async def test_local_declared_adapter_is_exempt_from_consent_and_redaction(engine: Engine) -> None:
    provider = FakeProvider("openai")
    capture = PromptCapture()
    client = _client(engine, provider, flag=False, answers=[], capture=capture, local=True)
    await client.complete(CV)
    assert provider.received == [CV]
    assert capture.prompts == [CV]


async def test_budget_cap_raises_typed_error(engine: Engine) -> None:
    provider = FakeProvider(cost=0.6)
    client = _client(engine, provider, budget=LLMBudget(max_calls=5, max_cost_usd=0.5))
    await client.complete(CV)
    with pytest.raises(LLMCapReachedError):
        await client.complete(CV)
    report = client.report()
    assert report.llm_calls == 1
    assert report.cap_hit


def test_no_cloud_adapter_default(engine: Engine) -> None:
    client = build_gated_llm(
        Settings(_env_file=None),
        engine=engine,
        gate=RedactionGate(Redactor([_Names()])),
        context=GateContext(identity=IDENTITY, user_facts=FACTS),
        prompt=lambda _t: True,
        interactive=True,
    )
    assert client.enabled is False
    assert client.name == "none"


async def test_default_client_raises_disabled_without_touching_the_gate(engine: Engine) -> None:
    client = build_gated_llm(
        Settings(_env_file=None),
        engine=engine,
        gate=RedactionGate(Redactor([])),  # would block (no model detector) if it were reached
        context=GateContext(identity=IDENTITY, user_facts=FACTS),
        prompt=lambda _t: True,
        interactive=True,
    )
    with pytest.raises(LLMDisabledError):
        await client.complete(CV)


def test_local_needs_declaration_and_loopback_url(engine: Engine) -> None:
    def build(base_url: str, declared: bool) -> GatedLLMClient:
        settings = Settings(
            _env_file=None,
            llm=LLMSettings(
                provider="openai", api_key=SecretStr("k"), model="m", base_url=base_url
            ),
            privacy=PrivacySettings(local_llm_declared=declared),
        )
        return build_gated_llm(
            settings,
            engine=engine,
            gate=RedactionGate(Redactor([])),
            context=GateContext(identity=IDENTITY, user_facts=FACTS),
            prompt=lambda _t: True,
            interactive=True,
        )

    assert build("http://127.0.0.1:11434/v1", True).is_local
    assert not build("http://127.0.0.1:11434/v1", False).is_local
    assert not build("https://api.example.com/v1", True).is_local
    assert not build("http://127.0.0.1.evil.example/v1", True).is_local
