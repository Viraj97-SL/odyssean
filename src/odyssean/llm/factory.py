"""Build the configured LLM client. The default is the no-op client (decision D2)."""

from __future__ import annotations

import importlib

from odyssean.config.settings import LLMSettings
from odyssean.llm.call_log import CallLogClient, CallSink
from odyssean.llm.null import NullLLM
from odyssean.llm.protocol import LLMClient, LLMUnavailableError

_ADAPTER_MODULES = {
    "gemini": "odyssean.llm.adapters.gemini",
    "openai": "odyssean.llm.adapters.openai",
}


def build_llm_client(settings: LLMSettings, *, call_sink: CallSink | None = None) -> LLMClient:
    """Return `NullLLM` unless a provider is explicitly configured with a key and adapter.

    With a `call_sink` the provider client is wrapped so every call writes an `llm_call` row.
    """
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
    if call_sink is None:
        return client
    return CallLogClient(inner=client, sink=call_sink, model=settings.model or "unknown")
