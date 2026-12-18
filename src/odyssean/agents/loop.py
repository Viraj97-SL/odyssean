"""The hand-written agent loop on the `LLMClient` protocol (FR-34, FR-35, FR-36, FR-11).

Each step sends one prompt; the model answers with one JSON object, a tool call or a final
answer. Every cap ends the run with a typed outcome, never a retry loop. Tools run only through
the executor (allowlist, schemas), results reach the model wrapped as untrusted data, and every
step is appended to the transcript as it happens, so a cap or crash leaves a partial transcript.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from odyssean.agents.runtime import (
    AgentObserver,
    AgentResult,
    AgentSpec,
    CapName,
    NoOpObserver,
    OutcomeKind,
    StepKindName,
)
from odyssean.agents.tools import ToolExecutor, ToolOutcome, ToolRegistry
from odyssean.agents.transcript import (
    TOOL_NAME_PATTERN,
    TranscriptLeakError,
    TranscriptWriter,
    hash_json,
)
from odyssean.agents.untrusted import wrap_tool_result, wrap_untrusted
from odyssean.llm.accounting import BudgetedLLM, LLMBudget
from odyssean.llm.protocol import LLMClient, LLMError, LLMResponse
from odyssean.llm.status_hint import error_detail
from odyssean.llm.structured import StructuredOutputError, parse_structured
from odyssean.prompts.loader import Prompt, load_prompt

MAX_OUTPUT_TOKENS: Final = 1024
RUN_ID_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")
CAP_OF_BUDGET: Final[dict[str, CapName]] = {
    "max_calls": "llm_calls",
    "max_cost_usd": "cost",
    "max_tokens": "tokens",
}
PROTOCOL_PROMPT: Final = "agent_protocol"
PROTOCOL_VERSION: Final = 1


def protocol_prompt() -> Prompt:
    """The versioned reply protocol every step prompt carries (FR-28); its hash is recorded."""
    return load_prompt(PROTOCOL_PROMPT, PROTOCOL_VERSION)


class StepAction(BaseModel):
    """One model reply: a tool call or a final answer, never both."""

    model_config = ConfigDict(extra="forbid")

    tool: str | None = None
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    final: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.tool is None) == (self.final is None):
            raise ValueError("exactly one of tool and final is required")
        if self.final is not None and self.arguments:
            raise ValueError("arguments belong to a tool call")
        return self


@dataclass
class HandWrittenRuntime:
    """The default runtime. `transcript_dir` gets one `<run_id>.jsonl` per run when set."""

    llm: LLMClient
    registry: ToolRegistry
    transcript_dir: Path | None = None
    sensitive_values: tuple[str, ...] = ()
    observer: AgentObserver = field(default_factory=NoOpObserver)
    name: str = "hand-written"

    async def run(
        self, spec: AgentSpec, task: Mapping[str, JsonValue], *, run_id: str | None = None
    ) -> AgentResult:
        rid = run_id or uuid.uuid4().hex
        if not RUN_ID_PATTERN.fullmatch(rid):
            raise ValueError("run_id must be 1 to 64 letters, digits, underscores or hyphens")
        return await _Run(self, spec, task, rid).execute()


@dataclass
class _Run:
    runtime: HandWrittenRuntime
    spec: AgentSpec
    task: Mapping[str, JsonValue]
    run_id: str
    history: list[str] = field(default_factory=list)
    steps: int = 0
    tool_calls: int = 0
    refusals: int = 0
    records: int = 0
    started: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        caps = self.spec.caps
        self.budget = BudgetedLLM(
            self.runtime.llm,
            LLMBudget(
                max_calls=caps.max_llm_calls,
                max_cost_usd=caps.max_cost_usd,
                max_total_tokens=caps.max_tokens,
            ),
        )
        self.executor = ToolExecutor(self.runtime.registry, self.spec.allowed_tools)
        self.writer: TranscriptWriter | None = None
        if self.runtime.transcript_dir is not None:
            self.writer = TranscriptWriter(
                self.runtime.transcript_dir / f"{self.run_id}.jsonl",
                run_id=self.run_id,
                sensitive_values=self.runtime.sensitive_values,
            )

    async def execute(self) -> AgentResult:
        observer = self.runtime.observer
        observer.on_run_start(self.run_id, self.spec)
        try:
            result = await self._loop()
        except TranscriptLeakError:
            result = self._result("error", detail="transcript_leak")
        observer.on_run_end(self.run_id, result)
        return result

    async def _loop(self) -> AgentResult:
        if not self.runtime.llm.enabled:
            return self._end("agent_disabled")
        while True:
            if self.steps >= self.spec.caps.max_steps:
                return self._end("cap_reached", cap="steps")
            self.steps += 1
            reply = await self._model_turn()
            if isinstance(reply, AgentResult):
                return reply
            if reply.final is not None:
                return self._end("completed", final=reply.final, result=reply.final)
            ended = await self._tool_turn(reply)
            if ended is not None:
                return ended

    async def _model_turn(self) -> StepAction | AgentResult:
        prompt = self._prompt()
        started = time.monotonic()
        try:
            response = await asyncio.wait_for(
                self.budget.try_complete(prompt, max_output_tokens=MAX_OUTPUT_TOKENS),
                timeout=self._remaining(),
            )
        except TimeoutError:
            return self._end("cap_reached", cap="wall_time")
        except LLMError as exc:
            return self._end("error", detail=error_detail(exc))
        if response is None:
            cap = CAP_OF_BUDGET.get(self.budget.report().cap_reason or "")
            return self._end("cap_reached", cap=cap) if cap else self._end("agent_disabled")
        self._record_llm(response, prompt, started)
        try:
            return parse_structured(response.text, StepAction)
        except StructuredOutputError:
            return self._end("invalid_output", detail="reply is not one tool call or final")

    async def _tool_turn(self, action: StepAction) -> AgentResult | None:
        name = action.tool or ""
        if self.tool_calls >= self.spec.caps.max_tool_calls:
            return self._end("cap_reached", cap="tool_calls")
        self.tool_calls += 1
        self._record(
            "tool_call",
            tool_name=safe_name(name),
            arguments=action.arguments,
            safe_argument_keys=self.spec.safe_argument_keys,
        )
        try:
            outcome = await asyncio.wait_for(
                self.executor.execute(name, action.arguments), timeout=self._remaining()
            )
        except TimeoutError:
            return self._end("cap_reached", cap="wall_time")
        if outcome.status == "failed":
            return self._end("error", detail=outcome.reason)
        self.runtime.observer.on_tool_call(
            self.run_id,
            label(name),
            "ok" if outcome.status == "ok" else "refused",
            arguments_hash=hash_json(dict(action.arguments)),
            result_hash=None if outcome.status != "ok" else hash_json(outcome.result),
        )
        if outcome.status == "refused":
            return self._on_refusal(name, outcome)
        self._record("tool_result", tool_name=safe_name(name), result=outcome.result)
        self.history.append(
            f"Step {self.steps}: you called {label(name)}.\n"
            + wrap_tool_result(name, outcome.result)
        )
        return None

    def _on_refusal(self, name: str, outcome: ToolOutcome) -> AgentResult | None:
        self.refusals += 1
        self._record("refusal", tool_name=safe_name(name), outcome=outcome.reason)
        self.history.append(
            f"Step {self.steps}: your call to {label(name)} was refused ({outcome.reason}). "
            "Use only listed tools with valid arguments."
        )
        fatal = outcome.reason in {"unknown_tool", "not_allowed"}
        if fatal or self.refusals >= self.spec.caps.max_refusals:
            return self._end("refused_tool", detail=outcome.reason)
        return None

    def _prompt(self) -> str:
        return build_prompt(self.spec, self.runtime.registry, self.task, self.history)

    def _remaining(self) -> float:
        return max(self.spec.caps.max_wall_seconds - (time.monotonic() - self.started), 0.001)

    def _record(self, kind: StepKindName, **fields: object) -> None:
        if self.writer is not None:
            self.writer.record(kind, **fields)  # type: ignore[arg-type]
        self.records += 1
        self.runtime.observer.on_step(self.run_id, self.records, kind)

    def _record_llm(self, response: LLMResponse, prompt: str, started: float) -> None:
        self._record(
            "llm_call",
            model_id=self.runtime.llm.name,
            prompt_hash=hash_json(prompt),
            protocol_hash=protocol_prompt().sha256,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            cost_usd=response.cost_usd,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    def _end(
        self,
        outcome: OutcomeKind,
        *,
        cap: CapName | None = None,
        detail: str | None = None,
        final: dict[str, JsonValue] | None = None,
        result: object = None,
    ) -> AgentResult:
        label = f"{outcome}:{cap}" if cap else outcome
        self._record("final", outcome=label, result=result)
        return self._result(outcome, cap=cap, detail=detail, final=final)

    def _result(
        self,
        outcome: OutcomeKind,
        *,
        cap: CapName | None = None,
        detail: str | None = None,
        final: dict[str, JsonValue] | None = None,
    ) -> AgentResult:
        usage = self.budget.report()
        return AgentResult(
            run_id=self.run_id,
            outcome=outcome,
            cap=cap,
            final=final,
            detail=detail,
            steps=self.steps,
            llm_calls=usage.llm_calls,
            tool_calls=self.tool_calls,
            refusals=self.refusals,
            tokens=usage.input_tokens + usage.output_tokens,
            cost_usd=usage.cost_usd,
        )


def build_prompt(
    spec: AgentSpec, registry: ToolRegistry, task: Mapping[str, JsonValue], history: list[str]
) -> str:
    """The one prompt of a step: instructions, protocol, tools, wrapped task, wrapped history."""
    tools = json.dumps(registry.describe(spec.allowed_tools), sort_keys=True)
    wrapped = wrap_untrusted(json.dumps(dict(task), sort_keys=True), source="task")
    parts = [
        spec.instructions,
        protocol_prompt().text.rstrip("\n"),
        f"Tools (JSON): {tools}",
        f"Task:\n{wrapped}",
    ]
    return "\n\n".join([*parts, *history, "Your next JSON reply:"])


def safe_name(name: str) -> str | None:
    return name if TOOL_NAME_PATTERN.fullmatch(name) else None


def label(name: str) -> str:
    return name if TOOL_NAME_PATTERN.fullmatch(name) else "an unknown tool"
