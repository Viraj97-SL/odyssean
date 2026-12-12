"""Build the configured LLM client. The default is the no-op client (decision D2)."""

from __future__ import annotations

import importlib

from atalanta.config.settings import LLMSettings
from atalanta.llm.null import NullLLM
from atalanta.llm.protocol import LLMClient, LLMUnavailableError

_ADAPTER_MODULES = {
    "gemini": "atalanta.llm.adapters.gemini",
    "openai": "atalanta.llm.adapters.openai",
}


def build_llm_client(settings: LLMSettings) -> LLMClient:
    """Return `NullLLM` unless a provider is explicitly configured with a key and adapter."""
    if settings.provider == "none":
        return NullLLM()
    if settings.api_key is None:
        raise LLMUnavailableError(f"provider {settings.provider!r} needs llm api_key to be set")
    try:
        module = importlib.import_module(_ADAPTER_MODULES[settings.provider])
    except ImportError as exc:
        raise LLMUnavailableError(
            f"adapter for {settings.provider!r} is not installed (extra llm-{settings.provider})"
        ) from exc
    client: LLMClient = module.build(settings)
    return client
