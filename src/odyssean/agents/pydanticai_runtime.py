"""Pydantic AI behind the runtime protocol: the second arm of EXP-022 (FR-32, FR-33).

Needs the `agents-pydanticai` extra and is never imported by the default install. Pydantic AI
drives the step loop only. Our model (`LLMClient` through `BudgetedLLM`) is wrapped as a
`FunctionModel`; every tool is exposed with a permissive schema so that argument validation, the
allowlist, the untrusted wrapper and the proposal effects stay in our `ToolExecutor`; every cap
and typed outcome is decided by our code and ends the run through `_Stop`.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import JsonValue
from pydantic_ai import Agent, Tool
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import UsageLimits

from odyssean.agents.loop import (
    CAP_OF_BUDGET,
    MAX_OUTPUT_TOKENS,
    RUN_ID_PATTERN,
    StepAction,
    build_prompt,
    label,
    protocol_prompt,
    safe_name,
)
from odyssean.agents.runtime import (
    AgentObserver,
    AgentResult,
    AgentSpec,
    CapName,
    NoOpObserver,
    OutcomeKind,
    StepKindName,
)
from odyssean.agents.tools import ToolExecutor, ToolRegistry
from odyssean.agents.transcript import TranscriptLeakError, TranscriptWriter, hash_json
from odyssean.agents.untrusted import wrap_tool_result
from odyssean.llm.accounting import BudgetedLLM, LLMBudget
from odyssean.llm.protocol import LLMClient, LLMError
from odyssean.llm.status_hint import error_detail
from odyssean.llm.structured import StructuredOutputError, parse_structured

OPEN_SCHEMA: dict[str, JsonValue] = {"type": "object", "additionalProperties": True}


class _Stop(Exception):  # noqa: N818 - control flow carrying the typed result, not an error
    def __init__(self, result: AgentResult) -> None:
        super().__init__(result.outcome)
        self.result = result


@dataclass
class PydanticAIRuntime:
    llm: LLMClient
    registry: ToolRegistry
    transcript_dir: Path | None = None
    sensitive_values: tuple[str, ...] = ()
    observer: AgentObserver = field(default_factory=NoOpObserver)
    name: str = "pydantic-ai"

    async def run(
        self, spec: AgentSpec, task: Mapping[str, JsonValue], *, run_id: str | None = None
    ) -> AgentResult:
        rid = run_id or uuid.uuid4().hex
        if not RUN_ID_PATTERN.fullmatch(rid):
            raise ValueError("run_id must be 1 to 64 letters, digits, underscores or hyphens")
        run = _Run(self, spec, task, rid)
        self.observer.on_run_start(rid, spec)
        try:
            result = await run.drive()
        except TranscriptLeakError:
            result = run.result("error", detail="transcript_leak")
        self.observer.on_run_end(rid, result)
        return result


class _Run:
    def __init__(
        self, runtime: PydanticAIRuntime, spec: AgentSpec, task: Mapping[str, JsonValue], rid: str
    ) -> None:
        caps = spec.caps
        self.runtime, self.spec, self.task, self.run_id = runtime, spec, task, rid
        self.budget = BudgetedLLM(
            runtime.llm,
            LLMBudget(caps.max_llm_calls, caps.max_cost_usd, max_total_tokens=caps.max_tokens),
        )
        self.executor = ToolExecutor(runtime.registry, spec.allowed_tools)
        self.history: list[str] = []
        self.final: dict[str, JsonValue] | None = None
        self.steps = self.tool_calls = self.refusals = self.records = 0
        self.started = time.monotonic()
        self.writer = (
            TranscriptWriter(
                runtime.transcript_dir / f"{rid}.jsonl",
                run_id=rid,
                sensitive_values=runtime.sensitive_values,
            )
            if runtime.transcript_dir is not None
            else None
        )

    async def drive(self) -> AgentResult:
        if not self.runtime.llm.enabled:
            return self.end("agent_disabled")
        tools = [self._tool(name) for name in sorted(self.runtime.registry.names())]
        agent: Agent[None, str] = Agent(
            FunctionModel(self._model_turn, model_name=self.runtime.llm.name), tools=tools
        )
        limits = UsageLimits(request_limit=self.spec.caps.max_steps + 2)
        try:
            await asyncio.wait_for(
                agent.run("Begin.", usage_limits=limits), timeout=self.spec.caps.max_wall_seconds
            )
        except _Stop as stop:
            return stop.result
        except TimeoutError:
            return self.end("cap_reached", cap="wall_time")
        if self.final is None:
            return self.end("error", detail="no_final_answer")
        return self.end("completed", final=self.final, result=self.final)

    def _tool(self, name: str) -> Tool[None]:
        async def call(**arguments: JsonValue) -> str:
            return await self._tool_turn(name, arguments)

        return Tool.from_schema(call, name, None, OPEN_SCHEMA)

    async def _model_turn(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        caps = self.spec.caps
        if self.steps >= caps.max_steps:
            raise _Stop(self.end("cap_reached", cap="steps"))
        self.steps += 1
        prompt = build_prompt(self.spec, self.runtime.registry, self.task, self.history)
        started = time.monotonic()
        try:
            response = await asyncio.wait_for(
                self.budget.try_complete(prompt, max_output_tokens=MAX_OUTPUT_TOKENS),
                timeout=self._remaining(),
            )
        except TimeoutError:
            raise _Stop(self.end("cap_reached", cap="wall_time")) from None
        except LLMError as exc:
            raise _Stop(self.end("error", detail=error_detail(exc))) from None
        if response is None:
            cap = CAP_OF_BUDGET.get(self.budget.report().cap_reason or "")
            raise _Stop(self.end("cap_reached", cap=cap) if cap else self.end("agent_disabled"))
        self._record(
            "llm_call", model_id=self.runtime.llm.name, prompt_hash=hash_json(prompt),
            protocol_hash=protocol_prompt().sha256,
            input_tokens=response.input_tokens, output_tokens=response.output_tokens,
            cost_usd=response.cost_usd, latency_ms=int((time.monotonic() - started) * 1000),
        )  # fmt: skip
        try:
            action = parse_structured(response.text, StepAction)
        except StructuredOutputError:
            raise _Stop(
                self.end("invalid_output", detail="reply is not one tool call or final")
            ) from None
        if action.final is not None:
            self.final = action.final
            return ModelResponse(parts=[TextPart(json.dumps(action.final))])
        if self.runtime.registry.get(action.tool or "") is None:
            await self._refuse(action.tool or "", action.arguments)
        return ModelResponse(
            parts=[ToolCallPart(action.tool or "", action.arguments, uuid.uuid4().hex)]
        )

    async def _refuse(self, name: str, arguments: Mapping[str, object]) -> None:
        outcome = await self.executor.execute(name, arguments)
        self._record("tool_call", tool_name=safe_name(name), arguments=arguments)
        self.tool_calls += 1
        self._on_refusal(name, outcome.reason)

    async def _tool_turn(self, name: str, arguments: Mapping[str, object]) -> str:
        if self.tool_calls >= self.spec.caps.max_tool_calls:
            raise _Stop(self.end("cap_reached", cap="tool_calls"))
        self.tool_calls += 1
        self._record(
            "tool_call", tool_name=safe_name(name), arguments=arguments,
            safe_argument_keys=self.spec.safe_argument_keys,
        )  # fmt: skip
        try:
            outcome = await asyncio.wait_for(
                self.executor.execute(name, arguments), timeout=self._remaining()
            )
        except TimeoutError:
            raise _Stop(self.end("cap_reached", cap="wall_time")) from None
        if outcome.status == "failed":
            raise _Stop(self.end("error", detail=outcome.reason))
        self.runtime.observer.on_tool_call(
            self.run_id,
            label(name),
            "ok" if outcome.status == "ok" else "refused",
            arguments_hash=hash_json(dict(arguments)),
            result_hash=None if outcome.status != "ok" else hash_json(outcome.result),
        )
        if outcome.status == "refused":
            return self._on_refusal(name, outcome.reason)
        self._record("tool_result", tool_name=safe_name(name), result=outcome.result)
        text = f"Step {self.steps}: you called {label(name)}.\n" + wrap_tool_result(
            name, outcome.result
        )
        self.history.append(text)
        return text

    def _on_refusal(self, name: str, reason: str | None) -> str:
        self.refusals += 1
        self._record("refusal", tool_name=safe_name(name), outcome=reason)
        text = (
            f"Step {self.steps}: your call to {label(name)} was refused ({reason}). "
            "Use only listed tools with valid arguments."
        )
        self.history.append(text)
        if (
            reason in {"unknown_tool", "not_allowed"}
            or self.refusals >= self.spec.caps.max_refusals
        ):
            raise _Stop(self.end("refused_tool", detail=reason))
        return text

    def _remaining(self) -> float:
        return max(self.spec.caps.max_wall_seconds - (time.monotonic() - self.started), 0.001)

    def _record(self, kind: StepKindName, **fields: object) -> None:
        if self.writer is not None:
            self.writer.record(kind, **fields)  # type: ignore[arg-type]
        self.records += 1
        self.runtime.observer.on_step(self.run_id, self.records, kind)

    def end(
        self,
        outcome: OutcomeKind,
        *,
        cap: CapName | None = None,
        detail: str | None = None,
        final: dict[str, JsonValue] | None = None,
        result: object = None,
    ) -> AgentResult:
        self._record("final", outcome=f"{outcome}:{cap}" if cap else outcome, result=result)
        return self.result(outcome, cap=cap, detail=detail, final=final)

    def result(
        self,
        outcome: OutcomeKind,
        *,
        cap: CapName | None = None,
        detail: str | None = None,
        final: dict[str, JsonValue] | None = None,
    ) -> AgentResult:
        usage = self.budget.report()
        return AgentResult(
            run_id=self.run_id, outcome=outcome, cap=cap, final=final, detail=detail,
            steps=self.steps, llm_calls=usage.llm_calls, tool_calls=self.tool_calls,
            refusals=self.refusals, tokens=usage.input_tokens + usage.output_tokens,
            cost_usd=usage.cost_usd,
        )  # fmt: skip
