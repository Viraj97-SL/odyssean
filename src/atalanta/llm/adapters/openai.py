"""OpenAI-compatible chat-completions adapter over httpx (extra `llm-openai`).

Works with OpenAI and with local or third-party servers that speak the same protocol. The
extra adds no packages: httpx is a core dependency. Error text never includes response bodies
or the API key.
"""

from __future__ import annotations

from typing import Final

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from atalanta.config.settings import LLMSettings
from atalanta.llm.adapters.pricing import Pricing
from atalanta.llm.protocol import (
    LLMClient,
    LLMProviderError,
    LLMResponse,
    LLMResponseError,
    LLMUnavailableError,
)

DEFAULT_BASE_URL: Final = "https://api.openai.com/v1"
DEFAULT_TIMEOUT_SECONDS: Final = 60.0
ALLOWED_SCHEMES: Final = ("http://", "https://")


class _Message(BaseModel):
    content: str | None = None


class _Choice(BaseModel):
    message: _Message


class _Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class _Completion(BaseModel):
    choices: list[_Choice]
    usage: _Usage | None = None


class OpenAICompatibleClient:
    """`LLMClient` for `POST {base_url}/chat/completions`."""

    name = "openai"
    enabled = True

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        base_url: str = DEFAULT_BASE_URL,
        pricing: Pricing | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._pricing = pricing or Pricing()
        self._transport = transport
        self._timeout = timeout_seconds

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        body: dict[str, object] = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
        }
        if max_output_tokens is not None:
            body["max_tokens"] = max_output_tokens
        payload = await self._post(body)
        return self._parse(payload)

    async def _post(self, body: dict[str, object]) -> object:
        headers = {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as http:
                response = await http.post(self._url, json=body, headers=headers)
        except httpx.TransportError as exc:
            raise LLMProviderError(f"{type(exc).__name__} calling the LLM provider") from exc
        if response.status_code >= httpx.codes.BAD_REQUEST:
            raise LLMProviderError(
                f"LLM provider returned HTTP {response.status_code}",
                status_code=response.status_code,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise LLMResponseError("LLM provider returned a non-JSON body") from exc

    def _parse(self, payload: object) -> LLMResponse:
        try:
            completion = _Completion.model_validate(payload)
        except ValidationError as exc:
            raise LLMResponseError("LLM response did not match the expected shape") from exc
        text = completion.choices[0].message.content if completion.choices else None
        if not text:
            raise LLMResponseError("LLM response contained no text")
        usage = completion.usage or _Usage()
        return LLMResponse(
            text=text,
            input_tokens=usage.prompt_tokens,
            output_tokens=usage.completion_tokens,
            cost_usd=self._pricing.cost_usd(usage.prompt_tokens, usage.completion_tokens),
        )


def build(settings: LLMSettings) -> LLMClient:
    """Factory hook used by `atalanta.llm.factory`."""
    if settings.api_key is None or not settings.model:
        raise LLMUnavailableError("the openai provider needs llm api_key and model to be set")
    base_url = settings.base_url or DEFAULT_BASE_URL
    if not base_url.startswith(ALLOWED_SCHEMES):
        raise LLMUnavailableError("llm base_url must start with http:// or https://")
    return OpenAICompatibleClient(
        api_key=settings.api_key,
        model=settings.model,
        base_url=base_url,
        pricing=Pricing.from_settings(settings),
    )
