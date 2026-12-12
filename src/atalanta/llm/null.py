"""The default no-op client: no network, no cost, always signals the deterministic path."""

from __future__ import annotations

from atalanta.llm.protocol import LLMDisabledError, LLMResponse


class NullLLM:
    """LLM client used when no provider is configured (the default, decision D2)."""

    name = "none"
    enabled = False

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        raise LLMDisabledError("no LLM provider is configured; use the deterministic path")
