"""FR-24 (AC-24): one `chat {model}` span per LLM call, with the pinned attributes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from span_fakes import FakeTracer

from odyssean.llm.call_context import prompt_scope
from odyssean.llm.call_log import CallLogClient, LlmCallRecord
from odyssean.llm.protocol import LLMProviderError, LLMResponse
from odyssean.observability import genai

CANARY = "CANARY-PROMPT-5521"


class _Sink:
    def __init__(self) -> None:
        self.rows: list[LlmCallRecord] = []

    def record(self, call: LlmCallRecord) -> None:
        self.rows.append(call)


class _Inner:
    name = "gemini"
    enabled = True

    def __init__(self, *, fail: bool = False, replays: bool = False) -> None:
        self.fail = fail
        self.replays = replays

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        if self.fail:
            raise LLMProviderError(f"quota {CANARY}", status_code=429)
        return LLMResponse(text="x", input_tokens=120, output_tokens=33, cost_usd=0.0021)


def _client(inner: _Inner, tracer: FakeTracer) -> CallLogClient:
    return CallLogClient(
        inner=inner, sink=_Sink(), model="gemini-x", tracer=tracer, clock=lambda: datetime.now(UTC)
    )


def test_attributes_and_error() -> None:
    """FR-24: success carries tokens, hash, cost, cache hit, outcome; failure carries error.type."""
    tracer = FakeTracer()
    with prompt_scope("c" * 64):
        asyncio.run(_client(_Inner(), tracer).complete(f"prompt {CANARY}", max_output_tokens=64))
        asyncio.run(_client(_Inner(replays=True), tracer).complete("p"))
        with pytest.raises(LLMProviderError):
            asyncio.run(_client(_Inner(fail=True), tracer).complete(f"prompt {CANARY}"))
    ok, hit, bad = tracer.spans
    assert ok.name == "chat gemini-x" == genai.chat_span_name("gemini-x")
    assert ok.attributes == {
        genai.GEN_AI_OPERATION_NAME: "chat",
        genai.GEN_AI_PROVIDER_NAME: "gemini",
        genai.GEN_AI_REQUEST_MODEL: "gemini-x",
        genai.GEN_AI_REQUEST_MAX_TOKENS: 64,
        genai.ODYSSEAN_PROMPT_HASH: "c" * 64,
        genai.GEN_AI_RESPONSE_MODEL: "gemini-x",
        genai.GEN_AI_USAGE_INPUT_TOKENS: 120,
        genai.GEN_AI_USAGE_OUTPUT_TOKENS: 33,
        genai.ODYSSEAN_LLM_COST_USD: 0.0021,
        genai.ODYSSEAN_LLM_CACHE_HIT: False,
        genai.ODYSSEAN_OUTCOME: "ok",
    }
    assert hit.attributes[genai.ODYSSEAN_LLM_CACHE_HIT] is True
    assert bad.attributes[genai.ERROR_TYPE] == "LLMProviderError"
    assert bad.attributes[genai.ODYSSEAN_OUTCOME] == "error"
    assert genai.GEN_AI_USAGE_INPUT_TOKENS not in bad.attributes
    assert CANARY not in repr([s.attributes for s in tracer.spans])


def test_real_sdk_span_has_the_attributes() -> None:
    """FR-24 end to end on the OpenTelemetry SDK (skipped without the otel extra)."""
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from odyssean.observability.tracing import OtelTracer

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    client = CallLogClient(
        inner=_Inner(), sink=_Sink(), model="gemini-x", tracer=OtelTracer(provider)
    )
    with prompt_scope("d" * 64):
        asyncio.run(client.complete("p"))
    [span] = exporter.get_finished_spans()
    assert span.name == "chat gemini-x"
    assert span.attributes is not None
    assert span.attributes[genai.GEN_AI_USAGE_OUTPUT_TOKENS] == 33
    assert span.attributes[genai.ODYSSEAN_PROMPT_HASH] == "d" * 64
