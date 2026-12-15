"""An `AgentObserver` that emits the GenAI `invoke_agent` and `execute_tool` spans (FR-25, L61).

Spans carry names, ids, hashes and the allow or deny decision only; no argument or result value
reaches a span. The run is one `invoke_agent {agent}` span that stays open from `on_run_start`
to `on_run_end`. The runtime reports a tool call after it ran, so its `execute_tool` span is a
short event-style span inside the agent span rather than one that times the call.
"""

from __future__ import annotations

from contextlib import ExitStack
from typing import Literal

from odyssean.agents.runtime import AgentResult, AgentSpec, StepKindName
from odyssean.observability.tool_spans import agent_span, tool_span
from odyssean.observability.tracing import Tracer


class SpanObserver:
    def __init__(self, tracer: Tracer) -> None:
        self._tracer = tracer
        self._stacks: dict[str, ExitStack] = {}
        self._calls: dict[str, int] = {}

    def on_run_start(self, run_id: str, spec: AgentSpec) -> None:
        stack = ExitStack()
        stack.enter_context(agent_span(self._tracer, agent=spec.name))
        self._stacks[run_id] = stack
        self._calls[run_id] = 0

    def on_step(self, run_id: str, step: int, kind: StepKindName) -> None:
        return None

    def on_tool_call(
        self,
        run_id: str,
        tool: str,
        status: Literal["ok", "refused"],
        *,
        arguments_hash: str | None = None,
        result_hash: str | None = None,
    ) -> None:
        self._calls[run_id] = self._calls.get(run_id, 0) + 1
        with tool_span(
            self._tracer,
            tool=tool,
            call_id=f"{run_id}-{self._calls[run_id]}",
            arguments=arguments_hash,
        ) as span:
            span.decide("allow" if status == "ok" else "deny")
            if result_hash is not None:
                span.result(result_hash)

    def on_run_end(self, run_id: str, result: AgentResult) -> None:
        self._calls.pop(run_id, None)
        stack = self._stacks.pop(run_id, None)
        if stack is not None:
            stack.close()
