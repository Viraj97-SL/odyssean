"""The agent runtime protocol: spec, result, typed outcomes, observer (FR-33, FR-34, FR-11).

Every runtime implementation (the hand-written loop, a framework adapter) takes an `AgentSpec`
and a task and returns an `AgentResult`. Caps, the tool allowlist, the untrusted wrapper and the
proposal store live outside any implementation, so another arm can be removed without touching
agents or tools (FR-33).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal, Protocol, Self, get_args, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

OutcomeKind = Literal[
    "completed", "cap_reached", "refused_tool", "invalid_output", "agent_disabled", "error"
]
CapName = Literal["steps", "llm_calls", "tool_calls", "tokens", "cost", "wall_time"]
StepKindName = Literal["llm_call", "tool_call", "tool_result", "refusal", "final"]

OUTCOME_KINDS: Final = get_args(OutcomeKind)
CAP_NAMES: Final = get_args(CapName)
NAME_PATTERN: Final = r"^[a-z][a-z0-9_]{0,40}$"


class RunCaps(BaseModel):
    """Hard bounds on one run (FR-34). Defaults are small on purpose."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_steps: int = Field(default=12, ge=1)
    max_llm_calls: int = Field(default=8, ge=1)
    max_tool_calls: int = Field(default=10, ge=1)
    max_tokens: int = Field(default=40_000, ge=1)
    max_cost_usd: float = Field(default=0.25, ge=0)
    max_wall_seconds: float = Field(default=60.0, gt=0)
    max_refusals: int = Field(default=2, ge=1)


class AgentSpec(BaseModel):
    """What an agent is: its instructions, its tool allowlist and its caps."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=NAME_PATTERN)
    instructions: str = Field(min_length=1)
    allowed_tools: frozenset[str] = frozenset()
    caps: RunCaps = RunCaps()
    safe_argument_keys: frozenset[str] = frozenset()


class AgentResult(BaseModel):
    """The typed end of a run. A cap outcome names the cap; only `completed` has an answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    outcome: OutcomeKind
    cap: CapName | None = None
    final: dict[str, JsonValue] | None = None
    detail: str | None = None
    steps: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    refusals: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.outcome == "cap_reached") != (self.cap is not None):
            raise ValueError("a cap is named exactly when the outcome is cap_reached")
        if (self.outcome == "completed") != (self.final is not None):
            raise ValueError("only a completed run carries a final answer")
        return self


@runtime_checkable
class AgentObserver(Protocol):
    """Hooks for tracing. The runtime calls them; none may change the run (no spans live here)."""

    def on_run_start(self, run_id: str, spec: AgentSpec) -> None: ...

    def on_step(self, run_id: str, step: int, kind: StepKindName) -> None: ...

    def on_tool_call(
        self,
        run_id: str,
        tool: str,
        status: Literal["ok", "refused"],
        *,
        arguments_hash: str | None = None,
        result_hash: str | None = None,
    ) -> None: ...

    def on_run_end(self, run_id: str, result: AgentResult) -> None: ...


class NoOpObserver:
    """The default observer: does nothing."""

    def on_run_start(self, run_id: str, spec: AgentSpec) -> None:
        return None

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
        return None

    def on_run_end(self, run_id: str, result: AgentResult) -> None:
        return None


@runtime_checkable
class AgentRuntime(Protocol):
    """One implementation of the agent loop. Dependencies are given at construction."""

    name: str

    async def run(
        self, spec: AgentSpec, task: Mapping[str, JsonValue], *, run_id: str | None = None
    ) -> AgentResult: ...
