"""FR-47, NFR-5 (AC-47): provider-agnostic LLM protocol, no-op default, hard per-run caps."""

import sys

import pytest
from pydantic import SecretStr

from odyssean.config.settings import LLMSettings, Settings
from odyssean.llm.accounting import BudgetedLLM, LLMBudget
from odyssean.llm.factory import build_llm_client
from odyssean.llm.null import NullLLM
from odyssean.llm.protocol import LLMClient, LLMDisabledError, LLMResponse, LLMUnavailableError


class FakeLLM:
    """Deterministic stand-in that charges a fixed cost per call."""

    name = "fake"
    enabled = True

    def __init__(self, cost_usd: float = 0.01) -> None:
        self.cost_usd = cost_usd
        self.calls = 0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(
            text=f"echo:{prompt}", input_tokens=10, output_tokens=5, cost_usd=self.cost_usd
        )


async def test_null_llm_makes_no_calls_and_reports_zero() -> None:
    """AC-47: with no LLM configured, nothing is called and usage is zero."""
    budgeted = BudgetedLLM(NullLLM(), LLMBudget(max_calls=5, max_cost_usd=1.0))
    assert await budgeted.try_complete("hello") is None
    report = budgeted.report()
    assert report.llm_calls == 0
    assert report.cost_usd == 0.0
    assert report.cap_hit is False


async def test_null_llm_complete_raises_typed_error() -> None:
    with pytest.raises(LLMDisabledError):
        await NullLLM().complete("x")


async def test_noop_and_cost_cap() -> None:
    """AC-47: a cap of 5 calls with 10 needed stops at 5, falls back, and records the cap hit."""
    fake = FakeLLM()
    budgeted = BudgetedLLM(fake, LLMBudget(max_calls=5, max_cost_usd=1.0))
    results = [await budgeted.try_complete(f"p{i}") for i in range(10)]
    assert [r is not None for r in results] == [True] * 5 + [False] * 5
    assert fake.calls == 5
    report = budgeted.report()
    assert report.llm_calls == 5
    assert report.cap_hit is True
    assert report.cap_reason == "max_calls"
    assert report.input_tokens == 50
    assert report.output_tokens == 25


async def test_cost_cap_stops_further_calls() -> None:
    """NFR-5: the cost cap is hard; no call starts once spend has reached it."""
    fake = FakeLLM(cost_usd=0.4)
    budgeted = BudgetedLLM(fake, LLMBudget(max_calls=100, max_cost_usd=1.0))
    results = [await budgeted.try_complete("p") for _ in range(5)]
    assert [r is not None for r in results] == [True, True, True, False, False]
    assert budgeted.report().cap_reason == "max_cost_usd"
    assert budgeted.report().cost_usd == pytest.approx(1.2)


async def test_zero_budget_blocks_everything() -> None:
    fake = FakeLLM()
    budgeted = BudgetedLLM(fake, LLMBudget(max_calls=0, max_cost_usd=1.0))
    assert await budgeted.try_complete("p") is None
    assert fake.calls == 0


def test_budget_rejects_negative_values() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        LLMBudget(max_calls=-1, max_cost_usd=1.0)


def test_no_cloud_adapter_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-47/D2: default settings select the null client and import no adapter."""
    for name in [m for m in sys.modules if m.startswith("odyssean.llm.adapters")]:
        monkeypatch.delitem(sys.modules, name)  # other tests may have imported adapters already
    client = build_llm_client(Settings(_env_file=None).llm)
    assert isinstance(client, NullLLM)
    assert not client.enabled
    assert not [m for m in sys.modules if m.startswith("odyssean.llm.adapters")]


def test_cloud_provider_requires_a_key() -> None:
    with pytest.raises(LLMUnavailableError, match="api_key"):
        build_llm_client(LLMSettings(provider="gemini"))


def test_cloud_provider_without_adapter_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Adapters ship as extras (T72); when one is missing the factory says so, never nulls."""
    monkeypatch.setitem(sys.modules, "odyssean.llm.adapters.openai", None)  # import raises
    with pytest.raises(LLMUnavailableError, match="adapter"):
        build_llm_client(LLMSettings(provider="openai", api_key=SecretStr("k")))


def test_fake_satisfies_protocol() -> None:
    client: LLMClient = FakeLLM()
    assert client.name == "fake"


def test_factory_uses_installed_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """An installed adapter module is used when a provider and key are configured."""
    import types

    fake_module = types.SimpleNamespace(build=lambda _settings: FakeLLM())
    monkeypatch.setitem(sys.modules, "odyssean.llm.adapters.gemini", fake_module)
    client = build_llm_client(LLMSettings(provider="gemini", api_key=SecretStr("k")))
    assert client.name == "fake"
