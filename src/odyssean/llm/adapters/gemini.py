"""Gemini adapter over the `google-genai` SDK (extra `llm-gemini`)."""

from __future__ import annotations

from typing import Any

from google import genai
from google.genai import errors, types

from odyssean.config.settings import LLMSettings
from odyssean.llm.adapters.pricing import Pricing
from odyssean.llm.protocol import (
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
        thinking_level: str | None = None,
    ) -> None:
        self._model = model
        self._sdk = sdk_client
        self._pricing = pricing or Pricing()
        self._thinking_budget = thinking_budget  # None: the model's default (T76 labelling)
        self._thinking_level = thinking_level  # Gemini 3.x effort; None: the model's default

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        thinking = self._thinking_config()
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
            raise LLMResponseError(_empty_reason(response))
        if _hit_limit(response):
            raise LLMResponseError(
                "Gemini's answer was cut off at the output token limit (thinking counts against"
                " it); raise max_output_tokens"
            )
        input_tokens, output_tokens = _billed_tokens(response.usage_metadata)
        return LLMResponse(
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=self._pricing.cost_usd(input_tokens, output_tokens),
        )

    def _thinking_config(self) -> types.ThinkingConfig | None:
        if self._thinking_level is not None:
            return types.ThinkingConfig(
                thinking_level=types.ThinkingLevel(self._thinking_level.upper())
            )
        if self._thinking_budget is not None:
            return types.ThinkingConfig(thinking_budget=self._thinking_budget)
        return None


def _billed_tokens(usage: Any) -> tuple[int, int]:
    """Input and output tokens as Google bills them: thinking is charged at the output rate."""
    if usage is None:
        return 0, 0
    input_tokens = (usage.prompt_token_count or 0) + (usage.tool_use_prompt_token_count or 0)
    output_tokens = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
    return input_tokens, output_tokens


def _hit_limit(response: Any) -> bool:
    candidates = response.candidates or []
    finish = candidates[0].finish_reason if candidates else None
    return finish is not None and getattr(finish, "name", str(finish)) == "MAX_TOKENS"


def _empty_reason(response: Any) -> str:
    if _hit_limit(response):
        return (
            "Gemini used up the output token limit before answering (thinking counts against it);"
            " raise max_output_tokens or set llm thinking_level to minimal or low"
        )
    return "Gemini response contained no text (empty or blocked)"


def build(settings: LLMSettings) -> LLMClient:
    """Factory hook used by `odyssean.llm.factory`."""
    if settings.api_key is None or not settings.model:
        raise LLMUnavailableError("the gemini provider needs llm api_key and model to be set")
    sdk = genai.Client(api_key=settings.api_key.get_secret_value())
    return GeminiClient(
        model=settings.model,
        sdk_client=sdk,
        pricing=Pricing.from_settings(settings),
        thinking_level=settings.thinking_level,
    )
