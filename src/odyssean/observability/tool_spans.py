"""`execute_tool {tool}` and `invoke_agent {agent}` spans (SPEC-005 FR-25).

A tool span carries the tool name, a call id, the tool type, the SHA-256 of the canonical
arguments and of the result, and the allow or deny decision. Argument and result values never
reach a span. An agent span parents the tool spans and the `chat` spans opened inside it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Final, Literal

from odyssean.observability import genai
from odyssean.observability.tracing import Tracer

Decision = Literal["allow", "deny"]
DEFAULT_TOOL_TYPE: Final = "function"


def hash_value(value: Any) -> str:
    """SHA-256 of the canonical JSON of `value` (keys sorted; unknown types by their `repr`)."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=repr)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ToolSpan:
    """Handle for the decision and the result of one tool call."""

    def __init__(self, span: Any) -> None:
        self._span = span

    def decide(self, decision: Decision) -> None:
        genai.set_attributes(
            self._span,
            {
                genai.ODYSSEAN_TOOL_DECISION: decision,
                **({genai.ODYSSEAN_OUTCOME: "denied"} if decision == "deny" else {}),
            },
        )

    def result(self, value: Any) -> None:
        genai.set_attributes(
            self._span,
            {genai.ODYSSEAN_TOOL_RESULT_HASH: hash_value(value), genai.ODYSSEAN_OUTCOME: "ok"},
        )


@contextmanager
def tool_span(
    tracer: Tracer,
    *,
    tool: str,
    call_id: str,
    arguments: Any,
    tool_type: str = DEFAULT_TOOL_TYPE,
) -> Iterator[ToolSpan]:
    """An `execute_tool {tool}` span. An exception sets `error.type` (class name only)."""
    attributes: dict[str, str | int | float | bool] = {
        genai.GEN_AI_OPERATION_NAME: genai.OP_EXECUTE_TOOL,
        genai.GEN_AI_TOOL_NAME: tool,
        genai.GEN_AI_TOOL_CALL_ID: call_id,
        genai.GEN_AI_TOOL_TYPE: tool_type,
        genai.ODYSSEAN_TOOL_ARGS_HASH: hash_value(arguments),
    }
    with tracer.span(f"{genai.OP_EXECUTE_TOOL} {tool}", attributes) as span:
        try:
            yield ToolSpan(span)
        except BaseException as exc:
            genai.set_attributes(
                span, {genai.ERROR_TYPE: type(exc).__name__, genai.ODYSSEAN_OUTCOME: "error"}
            )
            raise


@contextmanager
def agent_span(tracer: Tracer, *, agent: str) -> Iterator[None]:
    """An `invoke_agent {agent}` span that parents the spans opened inside it."""
    attributes: dict[str, str | int | float | bool] = {
        genai.GEN_AI_OPERATION_NAME: genai.OP_INVOKE_AGENT,
        genai.GEN_AI_AGENT_NAME: agent,
    }
    with tracer.span(f"{genai.OP_INVOKE_AGENT} {agent}", attributes) as span:
        try:
            yield
        except BaseException as exc:
            genai.set_attributes(
                span, {genai.ERROR_TYPE: type(exc).__name__, genai.ODYSSEAN_OUTCOME: "error"}
            )
            raise
