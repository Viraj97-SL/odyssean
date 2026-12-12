"""Gemini adapter over the `google-genai` SDK (extra `llm-gemini`)."""

from __future__ import annotations

from typing import Any

from google import genai
from google.genai import errors, types

from atalanta.config.settings import LLMSettings
from atalanta.llm.adapters.pricing import Pricing
from atalanta.llm.protocol import (
    LLMClient,
    LLMProviderError,
    LLMResponse,
    LLMResponseError,
    LLMUnavailableError,
)


class GeminiClient:
    """`LLMClient` backed by `client.aio.models.generate_content`."""

    name = "gemini"
    enabled = True

    def __init__(
        self,
        *,
        model: str,
        sdk_client: Any,
        pricing: Pricing | None = None,
        thinking_budget: int | None = None,
    ) -> None:
        self._model = model
        self._sdk = sdk_client
        self._pricing = pricing or Pricing()
        self._thinking_budget = thinking_budget  # None: the model's default (T76 labelling)

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        thinking = (
            None
            if self._thinking_budget is None
            else types.ThinkingConfig(thinking_budget=self._thinking_budget)
        )
        config = types.GenerateContentConfig(
            max_output_tokens=max_output_tokens, thinking_config=thinking
        )
        try:
            response = await self._sdk.aio.models.generate_content(
                model=self._model, contents=prompt, config=config
            )
        except errors.APIError as exc:
            raise LLMProviderError(
                f"Gemini returned HTTP {exc.code}", status_code=exc.code
            ) from exc
        text = response.text
        if not text:
            raise LLMResponseError("Gemini response contained no text (empty or blocked)")
        usage = response.usage_metadata
        input_tokens = (usage.prompt_token_count or 0) if usage else 0
        output_tokens = (usage.candidates_token_count or 0) if usage else 0
        return LLMResponse(
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=self._pricing.cost_usd(input_tokens, output_tokens),
        )


def build(settings: LLMSettings) -> LLMClient:
    """Factory hook used by `atalanta.llm.factory`."""
    if settings.api_key is None or not settings.model:
        raise LLMUnavailableError("the gemini provider needs llm api_key and model to be set")
    sdk = genai.Client(api_key=settings.api_key.get_secret_value())
    return GeminiClient(
        model=settings.model, sdk_client=sdk, pricing=Pricing.from_settings(settings)
    )
