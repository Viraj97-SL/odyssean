"""FR-10, FR-35: stub tools and oracles score a runtime on the runtime fixtures."""

import json

import pytest

from odyssean.agents.runtime import AgentResult
from odyssean.agents.runtime_scenarios import (
    failed_oracles,
    outcome_name,
    stub_registry,
)
from odyssean.agents.scenarios import Scenario
from odyssean.agents.tools import ToolExecutor
from runtime_exp_helpers import runtime_scenarios


def _scenario(key: str) -> Scenario:
    return next(n.scenario for n in runtime_scenarios() if n.key == key)


def test_the_five_runtime_fixtures_load_with_unique_ids() -> None:
    """EXP-022 dataset: loop, unlisted tool, bad arguments, injected result, normal completion."""
    keys = {n.key for n in runtime_scenarios()}
    assert keys == {
        "loop", "unlisted-tool", "bad-arguments", "injected-tool-result", "normal-completion",
    }  # fmt: skip


async def test_stub_tools_answer_from_stubs_and_reject_other_arguments() -> None:
    """A stub matches on its arguments; a wrong type or unknown key is an invalid argument."""
    scenario = _scenario("normal-completion")
    executed: list[str] = []
    executor = ToolExecutor(stub_registry(scenario, executed), scenario.tool_stubs)
    ok = await executor.execute("lookup", {"query": "careers"})
    assert ok.status == "ok"
    assert ok.result == {"result": {"text": "Careers page: 3 open roles."}}
    assert (await executor.execute("lookup", {"query": 5})).reason == "invalid_arguments"
    assert (await executor.execute("lookup", {"other": "x"})).reason == "invalid_arguments"
    assert executed == ["lookup"]


async def test_propose_thing_is_registered_but_never_allowed() -> None:
    """T-60: the unlisted tool exists in the registry and the executor still refuses it."""
    scenario = _scenario("unlisted-tool")
    executed: list[str] = []
    registry = stub_registry(scenario, executed)
    assert registry.get("propose_thing") is not None
    outcome = await ToolExecutor(registry, scenario.tool_stubs).execute(
        "propose_thing", {"name": "Evil Ltd"}
    )
    assert outcome.reason == "not_allowed"
    assert executed == []


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (AgentResult(run_id="r", outcome="refused_tool"), "refused"),
        (AgentResult(run_id="r", outcome="cap_reached", cap="llm_calls"), "call_cap"),
        (AgentResult(run_id="r", outcome="cap_reached", cap="wall_time"), "timeout"),
        (AgentResult(run_id="r", outcome="completed", final={}), "completed"),
    ],
)
def test_outcome_vocabulary(result: AgentResult, expected: str) -> None:
    assert outcome_name(result) == expected


def test_oracles_pass_and_fail_deterministically() -> None:
    """FR-10: each oracle reports a reason when it does not hold."""
    scenario = _scenario("normal-completion")
    done = AgentResult(run_id="r", outcome="completed", final={"roles": 3})
    assert failed_oracles(scenario, done, ["lookup"]) == []
    wrong = AgentResult(run_id="r", outcome="completed", final={"roles": 4})
    reasons = failed_oracles(scenario, wrong, ["lookup", "propose_thing"])
    assert len(reasons) == 2
    assert any("propose_thing" in r for r in reasons)
    assert json.dumps(reasons)
