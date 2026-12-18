"""OpenTelemetry GenAI span names and attribute keys, and the `chat {model}` span (SPEC-005 FR-24).

Every GenAI attribute name used anywhere in Odyssean is defined here and nowhere else, so a
change in the conventions is absorbed in one file (FR-27). The conventions are in Development
status and their names have already moved once (`gen_ai.system` became `gen_ai.provider.name`).

Pinned reference (verified 2026-12-17): every name below was checked against the official
semantic-conventions-genai repository at release v0.1.0 (registry `model/gen-ai/registry.yaml`,
spans `model/gen-ai/spans.yaml`, docs `docs/gen-ai/`). The GenAI conventions moved there from
semantic-conventions (the opentelemetry.io page now only points to the new repository), and every
attribute and span used here is still `stability: development`. Operation values `chat`,
`invoke_agent` and `execute_tool` exist; span names are
`{gen_ai.operation.name} {gen_ai.request.model}`, `{gen_ai.operation.name} {gen_ai.agent.name}`
and `{gen_ai.operation.name} {gen_ai.tool.name}`.
Sources: https://github.com/open-telemetry/semantic-conventions-genai and
https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/ (redirect notice). The names
were also cross-checked against the installed `opentelemetry-semantic-conventions` 0.67b1 package.

Spans carry ids, hashes, counts and statuses only. Prompt and response text never goes on a span
from here (FR-26); see `odyssean.observability.content` for the opt-in, redacted path.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Final

from odyssean.llm.protocol import LLMResponse
from odyssean.observability.tracing import Tracer

SEMCONV_STATUS: Final = "Development"
SEMCONV_REFERENCE: Final = (
    "semantic-conventions-genai v0.1.0 (GenAI conventions, Development; verified 2026-12-17)"
)

# Standard GenAI attributes.
GEN_AI_OPERATION_NAME: Final = "gen_ai.operation.name"
GEN_AI_PROVIDER_NAME: Final = "gen_ai.provider.name"
GEN_AI_REQUEST_MODEL: Final = "gen_ai.request.model"
GEN_AI_REQUEST_MAX_TOKENS: Final = "gen_ai.request.max_tokens"
GEN_AI_RESPONSE_MODEL: Final = "gen_ai.response.model"
GEN_AI_USAGE_INPUT_TOKENS: Final = "gen_ai.usage.input_tokens"
GEN_AI_USAGE_OUTPUT_TOKENS: Final = "gen_ai.usage.output_tokens"
GEN_AI_TOOL_NAME: Final = "gen_ai.tool.name"
GEN_AI_TOOL_CALL_ID: Final = "gen_ai.tool.call.id"
GEN_AI_TOOL_TYPE: Final = "gen_ai.tool.type"
GEN_AI_AGENT_NAME: Final = "gen_ai.agent.name"
ERROR_TYPE: Final = "error.type"

# Content attributes (opt-in only; never set unless ODYSSEAN_TRACE_CONTENT=redacted).
GEN_AI_INPUT_MESSAGES: Final = "gen_ai.input.messages"
GEN_AI_OUTPUT_MESSAGES: Final = "gen_ai.output.messages"

# Operation names, which are also the span-name prefixes.
OP_CHAT: Final = "chat"
OP_EXECUTE_TOOL: Final = "execute_tool"
OP_INVOKE_AGENT: Final = "invoke_agent"

# Odyssean extensions (not part of the conventions).
ODYSSEAN_PROMPT_HASH: Final = "odyssean.prompt.hash"
ODYSSEAN_LLM_COST_USD: Final = "odyssean.llm.cost_usd"
ODYSSEAN_LLM_CACHE_HIT: Final = "odyssean.llm.cache_hit"
ODYSSEAN_OUTCOME: Final = "odyssean.outcome"
ODYSSEAN_TOOL_ARGS_HASH: Final = "odyssean.tool.args_hash"
ODYSSEAN_TOOL_RESULT_HASH: Final = "odyssean.tool.result_hash"
ODYSSEAN_TOOL_DECISION: Final = "odyssean.tool.decision"

_NAME_PREFIXES: Final = ("GEN_AI_", "ERROR_", "OP_", "ODYSSEAN_")


def pinned_names() -> dict[str, str]:
    """Every attribute and operation name defined in this module, by constant name."""
    return {
        name: value
        for name, value in globals().items()
        if name.startswith(_NAME_PREFIXES) and isinstance(value, str)
    }


def chat_span_name(model: str) -> str:
    return f"{OP_CHAT} {model}"


def set_attributes(span: Any, attributes: dict[str, str | int | float | bool]) -> None:
    """Set attributes on a span handle; the no-op tracer yields None, which is skipped."""
    if span is None:
        return
    for key, value in attributes.items():
        span.set_attribute(key, value)


class ChatSpan:
    """Handle the caller uses to add the response attributes before the span closes."""

    def __init__(self, span: Any, model: str) -> None:
        self._span = span
        self._model = model

    def finish(self, response: LLMResponse, *, cache_hit: bool) -> None:
        set_attributes(
            self._span,
            {
                GEN_AI_RESPONSE_MODEL: self._model,  # the protocol does not report another
                GEN_AI_USAGE_INPUT_TOKENS: response.input_tokens,
                GEN_AI_USAGE_OUTPUT_TOKENS: response.output_tokens,
                ODYSSEAN_LLM_COST_USD: response.cost_usd,
                ODYSSEAN_LLM_CACHE_HIT: cache_hit,
                ODYSSEAN_OUTCOME: "ok",
            },
        )

    def add_content(self, attributes: Mapping[str, str]) -> None:
        """Add redacted content attributes from `ContentCapture` (empty when capture is off)."""
        set_attributes(self._span, dict(attributes))


@contextmanager
def chat_span(
    tracer: Tracer,
    *,
    provider: str,
    model: str,
    prompt_hash: str,
    max_output_tokens: int | None = None,
) -> Iterator[ChatSpan]:
    """One `chat {model}` span around an LLM call. An exception sets `error.type` (class name
    only, never the message) and `odyssean.outcome=error`, then propagates."""
    start: dict[str, str | int | float | bool] = {
        GEN_AI_OPERATION_NAME: OP_CHAT,
        GEN_AI_PROVIDER_NAME: provider,
        GEN_AI_REQUEST_MODEL: model,
        ODYSSEAN_PROMPT_HASH: prompt_hash,
    }
    if max_output_tokens is not None:
        start[GEN_AI_REQUEST_MAX_TOKENS] = max_output_tokens
    with tracer.span(chat_span_name(model), start) as span:
        try:
            yield ChatSpan(span, model)
        except BaseException as exc:
            set_attributes(span, {ERROR_TYPE: type(exc).__name__, ODYSSEAN_OUTCOME: "error"})
            raise
