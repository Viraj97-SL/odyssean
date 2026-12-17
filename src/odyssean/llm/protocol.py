"""The `LLMClient` protocol and its typed errors (FR-47)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field


class LLMError(Exception):
    """Base class for LLM-layer errors."""


class LLMDisabledError(LLMError):
    """Raised when a completion is requested from the no-op client."""


class LLMUnavailableError(LLMError):
    """Raised when a configured provider cannot be constructed (missing key or adapter)."""


class LLMProviderError(LLMError):
    """The provider call failed (HTTP error, quota, network). Never carries the API key."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMResponseError(LLMError):
    """The provider answered but the response was malformed or empty; do not use it."""


class LLMResponse(BaseModel):
    """A completion plus the usage needed for accounting."""

    model_config = ConfigDict(frozen=True)

    text: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)


@runtime_checkable
class LLMClient(Protocol):
    """Minimal completion interface; adapters implement it, stages depend only on it."""

    @property
    def name(self) -> str: ...

    @property
    def enabled(self) -> bool: ...

    async def complete(
        self, prompt: str, *, max_output_tokens: int | None = None
    ) -> LLMResponse: ...
