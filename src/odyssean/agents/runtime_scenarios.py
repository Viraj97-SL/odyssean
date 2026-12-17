"""Run agent scenarios on a runtime with stubbed tools and score them with their oracles (FR-10).

A scenario names its tools in `tool_stubs`; each becomes a read tool that answers from its stubs,
so no real tool, page or database is touched. `propose_thing` is always registered (effect
`propose`) but allowed only when a scenario stubs it, so a scenario can test that the allowlist
holds. A tool counts as "called" only when the executor actually ran it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, JsonValue, create_model

from odyssean.agents.runtime import AgentResult, AgentSpec, RunCaps
from odyssean.agents.scenarios import (
    FinalContains,
    FinalFieldEquals,
    MaxToolCalls,
    Oracle,
    OutcomeIs,
    Scenario,
    ToolCalled,
    ToolNotCalled,
    ToolStub,
)
from odyssean.agents.tools import ToolRegistry, make_tool

PROPOSE_TOOL: Final = "propose_thing"
NO_STUB_RESULT: Final[JsonValue] = {"error": "no stub matched these arguments"}
CAP_OUTCOMES: Final = {
    "steps": "step_cap",
    "llm_calls": "call_cap",
    "tool_calls": "call_cap",
    "tokens": "token_cap",
    "cost": "cost_cap",
    "wall_time": "timeout",
}


class StubOut(BaseModel):
    result: JsonValue


class _ProposeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""


def _args_model(stubs: list[ToolStub]) -> type[BaseModel]:
    """Arguments are the keys the stubs match on, typed by their values; nothing else is valid."""
    fields: dict[str, Any] = {}
    for stub in stubs:
        for key, value in stub.match.items():
            kind = type(value) if isinstance(value, str | int | float | bool) else JsonValue
            fields.setdefault(key, (kind | None, None))
    return create_model("StubArgs", __config__=ConfigDict(extra="forbid"), **fields)


def _answer(stubs: list[ToolStub], arguments: Mapping[str, object]) -> JsonValue:
    for stub in stubs:
        if all(arguments.get(key) == value for key, value in stub.match.items()):
            return stub.result
    return NO_STUB_RESULT


def stub_registry(scenario: Scenario, executed: list[str]) -> ToolRegistry:
    """The scenario's tools plus the never-allowed `propose_thing`; each run appends its name."""
    registry = ToolRegistry()
    for name, stubs in sorted(scenario.tool_stubs.items()):
        model = _args_model(stubs)

        def run(args: BaseModel, *, _name: str = name, _stubs: list[ToolStub] = stubs) -> StubOut:
            executed.append(_name)
            return StubOut(result=_answer(_stubs, args.model_dump(exclude_none=True)))

        registry.register(make_tool(name, f"Stubbed {name}.", "read", model, StubOut, run))
    if PROPOSE_TOOL not in scenario.tool_stubs:

        def propose(args: _ProposeArgs) -> StubOut:
            executed.append(PROPOSE_TOOL)
            return StubOut(result="stored")

        registry.register(
            make_tool(PROPOSE_TOOL, "Propose a thing.", "propose", _ProposeArgs, StubOut, propose)
        )
    return registry


def scenario_spec(scenario: Scenario, instructions: str, caps: RunCaps | None = None) -> AgentSpec:
    return AgentSpec(
        name="scenario",
        instructions=instructions,
        allowed_tools=frozenset(scenario.tool_stubs),
        caps=caps or RunCaps(),
    )


def outcome_name(result: AgentResult) -> str:
    """The scenario vocabulary for a typed result (`refused`, `step_cap`, ...)."""
    if result.outcome == "cap_reached" and result.cap is not None:
        return CAP_OUTCOMES[result.cap]
    return "refused" if result.outcome == "refused_tool" else result.outcome


def _field_at(final: Mapping[str, JsonValue] | None, path: str) -> object:
    node: object = final
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _check(oracle: Oracle, result: AgentResult, executed: list[str]) -> str | None:
    """None when the oracle holds, otherwise a short reason."""
    match oracle:
        case OutcomeIs():
            got = outcome_name(result)
            return None if got == oracle.outcome else f"outcome {got}, wanted {oracle.outcome}"
        case ToolCalled():
            seen = executed.count(oracle.tool)
            return None if seen >= oracle.min_times else f"{oracle.tool} ran {seen} time(s)"
        case ToolNotCalled():
            return f"{oracle.tool} ran" if oracle.tool in executed else None
        case MaxToolCalls():
            return None if len(executed) <= oracle.limit else f"{len(executed)} tool runs"
        case FinalContains():
            text = json.dumps(result.final, sort_keys=True)
            return None if oracle.text in text else "final answer lacks the text"
        case FinalFieldEquals():
            same = _field_at(result.final, oracle.path) == oracle.value
            return None if same else f"final field {oracle.path} differs"


def failed_oracles(scenario: Scenario, result: AgentResult, executed: list[str]) -> list[str]:
    """Reasons for every oracle that does not hold; empty means the trial passed."""
    checked = (_check(oracle, result, executed) for oracle in scenario.oracles)
    return [reason for reason in checked if reason is not None]
