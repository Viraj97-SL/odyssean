"""FR-47, ADR-0001 D3, EXP-005: LLM adapters against recorded-shape responses.

The fixtures under tests/fixtures/llm are synthetic responses in each vendor's documented
format (no live calls, no keys). Both adapters must satisfy the same `LLMClient` contract.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from odyssean.config.settings import LLMSettings
from odyssean.llm.adapters import openai as openai_adapter
from odyssean.llm.adapters.pricing import Pricing
from odyssean.llm.factory import build_llm_client
from odyssean.llm.protocol import (
    LLMClient,
    LLMProviderError,
    LLMResponseError,
    LLMUnavailableError,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "llm"
KEY = "sk-test-0123456789abcdef0123"
PRICING = Pricing(input_usd_per_mtok=2.0, output_usd_per_mtok=10.0)
EXPECTED_COST = 1200 * 2.0 / 1e6 + 300 * 10.0 / 1e6


def _fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def _openai_client(
    handler: Any, *, base_url: str = "https://llm.example.com/v1"
) -> openai_adapter.OpenAICompatibleClient:
    return openai_adapter.OpenAICompatibleClient(
        api_key=SecretStr(KEY),
        model="example-model",
        base_url=base_url,
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
    )


def test_pricing_cost() -> None:
    assert PRICING.cost_usd(1200, 300) == pytest.approx(EXPECTED_COST)
    assert Pricing().cost_usd(10**9, 10**9) == 0.0


# ---- OpenAI-compatible -------------------------------------------------------------------


async def test_openai_parses_recorded_response() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_fixture("openai_chat_completion.json"))

    client = _openai_client(handler)
    assert isinstance(client, LLMClient)
    response = await client.complete("List skills", max_output_tokens=256)

    assert response.text == "Two skills: python, sql."
    assert (response.input_tokens, response.output_tokens) == (1200, 300)
    assert response.cost_usd == pytest.approx(EXPECTED_COST)
    request = seen[0]
    assert str(request.url) == "https://llm.example.com/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "example-model"
    assert body["messages"] == [{"role": "user", "content": "List skills"}]
    assert body["max_tokens"] == 256


async def test_openai_omits_max_tokens_when_unset_and_trims_base_url_slash() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_fixture("openai_chat_completion.json"))

    await _openai_client(handler, base_url="https://llm.example.com/v1/").complete("x")
    assert "max_tokens" not in json.loads(seen[0].content)
    assert str(seen[0].url) == "https://llm.example.com/v1/chat/completions"


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_openai_http_errors_become_provider_errors_without_the_key(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=f"denied for {KEY}")

    with pytest.raises(LLMProviderError) as info:
        await _openai_client(handler).complete("x")
    assert info.value.status_code == status
    assert KEY not in str(info.value)


async def test_openai_transport_error_becomes_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(LLMProviderError, match="ConnectError"):
        await _openai_client(handler).complete("x")


@pytest.mark.parametrize(
    "payload",
    [
        {"choices": []},
        {"choices": [{"message": {"content": None}}]},
        {"choices": [{"message": {"content": ""}}]},
        {"unexpected": True},
        ["not", "an", "object"],
    ],
)
async def test_openai_malformed_or_empty_responses_are_rejected(payload: Any) -> None:
    """Model output is untrusted: it is validated before use."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with pytest.raises(LLMResponseError):
        await _openai_client(handler).complete("x")


async def test_openai_non_json_body_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>oops</html>")

    with pytest.raises(LLMResponseError):
        await _openai_client(handler).complete("x")


async def test_openai_missing_usage_counts_as_zero_tokens() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    response = await _openai_client(handler).complete("x")
    assert (response.input_tokens, response.output_tokens, response.cost_usd) == (0, 0, 0.0)


def test_api_key_is_not_in_repr() -> None:
    client = _openai_client(lambda r: httpx.Response(200))
    assert KEY not in repr(client)
    assert KEY not in str(vars(client))


# ---- Gemini ------------------------------------------------------------------------------


def _gemini_module() -> Any:
    pytest.importorskip("google.genai")
    from odyssean.llm.adapters import gemini

    return gemini


class FakeGenaiModels:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _gemini_client(response: Any) -> tuple[Any, FakeGenaiModels]:
    gemini = _gemini_module()
    models = FakeGenaiModels(response)
    sdk = SimpleNamespace(aio=SimpleNamespace(models=models))
    return gemini.GeminiClient(model="example-model", pricing=PRICING, sdk_client=sdk), models


def _recorded_gemini_response() -> Any:
    pytest.importorskip("google.genai")
    from google.genai import types

    return types.GenerateContentResponse.model_validate(_fixture("gemini_generate_content.json"))


async def test_gemini_parses_recorded_response() -> None:
    client, models = _gemini_client(_recorded_gemini_response())
    assert isinstance(client, LLMClient)
    response = await client.complete("List skills", max_output_tokens=256)

    assert response.text == "Two skills: python, sql."
    assert (response.input_tokens, response.output_tokens) == (1200, 300)
    assert response.cost_usd == pytest.approx(EXPECTED_COST)
    call = models.calls[0]
    assert call["model"] == "example-model"
    assert call["contents"] == "List skills"
    assert call["config"].max_output_tokens == 256


async def test_gemini_sdk_error_becomes_provider_error() -> None:
    pytest.importorskip("google.genai")
    from google.genai import errors

    error = errors.APIError(429, {"error": {"message": f"quota for {KEY}", "status": "X"}})
    client, _ = _gemini_client(error)
    with pytest.raises(LLMProviderError) as info:
        await client.complete("x")
    assert info.value.status_code == 429
    assert KEY not in str(info.value)


async def test_gemini_empty_or_blocked_response_is_rejected() -> None:
    pytest.importorskip("google.genai")
    from google.genai import types

    blocked = types.GenerateContentResponse.model_validate({"candidates": []})
    client, _ = _gemini_client(blocked)
    with pytest.raises(LLMResponseError):
        await client.complete("x")


# ---- Factory -----------------------------------------------------------------------------


def test_factory_builds_openai_adapter() -> None:
    client = build_llm_client(
        LLMSettings(provider="openai", api_key=SecretStr(KEY), model="example-model")
    )
    assert client.name == "openai"
    assert client.enabled is True


def test_factory_builds_gemini_adapter_without_network() -> None:
    _gemini_module()
    client = build_llm_client(
        LLMSettings(provider="gemini", api_key=SecretStr(KEY), model="example-model")
    )
    assert client.name == "gemini"


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_factory_requires_a_model(provider: str) -> None:
    if provider == "gemini":
        _gemini_module()
    settings = LLMSettings.model_validate({"provider": provider, "api_key": KEY})
    with pytest.raises(LLMUnavailableError, match="model"):
        build_llm_client(settings)


def test_factory_rejects_non_http_base_url() -> None:
    settings = LLMSettings(
        provider="openai", api_key=SecretStr(KEY), model="m", base_url="file:///etc/passwd"
    )
    with pytest.raises(LLMUnavailableError, match="base_url"):
        build_llm_client(settings)


def test_default_settings_still_select_no_cloud_adapter() -> None:
    """D2: nothing configured means the no-op client, whatever extras are installed."""
    assert build_llm_client(LLMSettings()).enabled is False


# ---- Gemini thinking (Gemini 3.x) --------------------------------------------------------


def _gemini_response(payload: dict[str, Any]) -> Any:
    pytest.importorskip("google.genai")
    from google.genai import types

    return types.GenerateContentResponse.model_validate(payload)


async def test_gemini_bills_thinking_tokens_as_output() -> None:
    """Google bills thinking tokens at the output rate, so the cost cap must count them."""
    response = _gemini_response(
        {
            "candidates": [{"content": {"parts": [{"text": "ok"}], "role": "model"}}],
            "usageMetadata": {
                "promptTokenCount": 1000,
                "candidatesTokenCount": 40,
                "thoughtsTokenCount": 600,
            },
        }
    )
    client, _ = _gemini_client(response)
    result = await client.complete("x", max_output_tokens=1024)

    assert (result.input_tokens, result.output_tokens) == (1000, 640)
    assert result.cost_usd == pytest.approx(PRICING.cost_usd(1000, 640))


async def test_gemini_output_limit_spent_on_thinking_is_named() -> None:
    """An empty answer cut off at MAX_TOKENS says the limit was used up, not 'blocked'."""
    response = _gemini_response(
        {
            "candidates": [{"content": {"role": "model"}, "finishReason": "MAX_TOKENS"}],
            "usageMetadata": {"promptTokenCount": 20, "thoughtsTokenCount": 64},
        }
    )
    client, _ = _gemini_client(response)
    with pytest.raises(LLMResponseError, match="output token limit"):
        await client.complete("x", max_output_tokens=64)


async def test_gemini_thinking_level_is_sent_when_configured() -> None:
    gemini = _gemini_module()
    from google.genai import types

    models = FakeGenaiModels(_recorded_gemini_response())
    sdk = SimpleNamespace(aio=SimpleNamespace(models=models))
    client = gemini.GeminiClient(
        model="example-model", pricing=PRICING, sdk_client=sdk, thinking_level="low"
    )
    await client.complete("x", max_output_tokens=256)

    assert models.calls[0]["config"].thinking_config.thinking_level == types.ThinkingLevel.LOW


def test_gemini_thinking_level_comes_from_settings() -> None:
    gemini = _gemini_module()
    settings = LLMSettings(
        provider="gemini", api_key=SecretStr(KEY), model="example-model", thinking_level="minimal"
    )
    client = gemini.build(settings)

    assert client._thinking_level == "minimal"


async def test_gemini_thinking_budget_zero_turns_thinking_off() -> None:
    gemini = _gemini_module()

    models = FakeGenaiModels(_recorded_gemini_response())
    sdk = SimpleNamespace(aio=SimpleNamespace(models=models))
    client = gemini.GeminiClient(
        model="example-model", pricing=PRICING, sdk_client=sdk, thinking_budget=0
    )
    await client.complete("x", max_output_tokens=50)

    config = models.calls[0]["config"].thinking_config
    assert config.thinking_budget == 0
    assert config.thinking_level is None


def test_gemini_thinking_budget_comes_from_settings() -> None:
    gemini = _gemini_module()
    settings = LLMSettings(
        provider="gemini", api_key=SecretStr(KEY), model="example-model", thinking_budget=0
    )
    client = gemini.build(settings)

    assert client._thinking_budget == 0


def test_thinking_level_and_budget_are_refused_together() -> None:
    with pytest.raises(ValueError, match="thinking_level or thinking_budget"):
        LLMSettings(
            provider="gemini",
            api_key=SecretStr(KEY),
            model="example-model",
            thinking_level="low",
            thinking_budget=0,
        )


def test_negative_thinking_budget_is_refused() -> None:
    with pytest.raises(ValueError, match="thinking_budget"):
        LLMSettings(provider="gemini", api_key=SecretStr(KEY), model="m", thinking_budget=-1)
