"""FR-25 (AC-25): `invoke_agent` parents `execute_tool` and `chat`; hashes and decisions only."""

from __future__ import annotations

import asyncio
import re

import pytest
from span_fakes import FakeTracer

from odyssean.llm.call_log import CallLogClient, LlmCallRecord
from odyssean.llm.protocol import LLMResponse
from odyssean.observability import genai
from odyssean.observability.tool_spans import agent_span, hash_value, tool_span

CANARY_ARG = "CANARY-ARG-CV-TEXT-901"
CANARY_RESULT = "CANARY-RESULT-POSTING-902"
HEX64 = re.compile(r"[0-9a-f]{64}")


class _Sink:
    def record(self, call: LlmCallRecord) -> None:
        return None


class _Inner:
    name = "gemini"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        return LLMResponse(text="x", input_tokens=1, output_tokens=1)


def _run(tracer: FakeTracer) -> None:
    llm = CallLogClient(inner=_Inner(), sink=_Sink(), model="m", tracer=tracer)
    with agent_span(tracer, agent="market-analyst"):
        with tool_span(
            tracer, tool="search_postings", call_id="c1", arguments={"q": CANARY_ARG}
        ) as call:
            call.decide("allow")
            call.result({"rows": [CANARY_RESULT]})
        with tool_span(
            tracer, tool="submit_application", call_id="c2", arguments={"q": CANARY_ARG}
        ) as denied:
            denied.decide("deny")
        asyncio.run(llm.complete("p"))


def test_parenting_and_hashes_only() -> None:
    """FR-25: one agent span parents two tool spans and the chat span; values never appear."""
    tracer = FakeTracer()
    _run(tracer)
    [agent] = tracer.named("invoke_agent")
    first, second = tracer.named("execute_tool")
    [chat] = tracer.named("chat")
    assert agent.name == "invoke_agent market-analyst"
    assert agent.attributes[genai.GEN_AI_AGENT_NAME] == "market-analyst"
    assert agent.parent is None
    assert all(s.parent is agent for s in (first, second, chat))
    assert first.attributes[genai.GEN_AI_TOOL_NAME] == "search_postings"
    assert first.attributes[genai.GEN_AI_TOOL_CALL_ID] == "c1"
    assert first.attributes[genai.GEN_AI_TOOL_TYPE] == "function"
    assert first.attributes[genai.ODYSSEAN_TOOL_DECISION] == "allow"
    assert HEX64.fullmatch(str(first.attributes[genai.ODYSSEAN_TOOL_ARGS_HASH]))
    assert HEX64.fullmatch(str(first.attributes[genai.ODYSSEAN_TOOL_RESULT_HASH]))
    assert second.attributes[genai.ODYSSEAN_TOOL_DECISION] == "deny"
    assert second.attributes[genai.ODYSSEAN_OUTCOME] == "denied"
    assert genai.ODYSSEAN_TOOL_RESULT_HASH not in second.attributes
    dumped = repr([s.attributes for s in tracer.spans])
    assert CANARY_ARG not in dumped
    assert CANARY_RESULT not in dumped


def test_hash_is_canonical_and_stable() -> None:
    assert hash_value({"b": 1, "a": 2}) == hash_value({"a": 2, "b": 1})
    assert hash_value({"a": 1}) != hash_value({"a": 2})


def test_tool_error_records_the_type_only() -> None:
    tracer = FakeTracer()
    with (
        pytest.raises(ValueError, match="secret"),
        tool_span(tracer, tool="t", call_id="c", arguments={}),
    ):
        raise ValueError("secret text in the message")
    [span] = tracer.spans
    assert span.attributes[genai.ERROR_TYPE] == "ValueError"
    assert "secret" not in repr(span.attributes)


def test_real_sdk_parenting() -> None:
    """FR-25 on the OpenTelemetry SDK (skipped without the otel extra)."""
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from odyssean.observability.tracing import OtelTracer

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = OtelTracer(provider)
    with agent_span(tracer, agent="a"), tool_span(tracer, tool="t", call_id="c", arguments={}):
        pass
    spans = {s.name: s for s in exporter.get_finished_spans()}
    tool = spans["execute_tool t"]
    assert tool.parent is not None
    assert tool.parent.span_id == spans["invoke_agent a"].context.span_id
