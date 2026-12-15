"""FR-33: the runtime protocol, typed outcomes and (later) the conformance suite."""

import pytest
from pydantic import ValidationError

from odyssean.agents.runtime import (
    CAP_NAMES,
    OUTCOME_KINDS,
    AgentResult,
    AgentSpec,
    RunCaps,
)


def _result(**overrides: object) -> AgentResult:
    base: dict[str, object] = {"run_id": "r1", "outcome": "completed", "final": {"ok": True}}
    return AgentResult.model_validate({**base, **overrides})


def test_outcomes_typed() -> None:
    """FR-33: the six outcomes exist, a cap outcome names its cap, others never do."""
    assert set(OUTCOME_KINDS) == {
        "completed",
        "cap_reached",
        "refused_tool",
        "invalid_output",
        "agent_disabled",
        "error",
    }
    assert set(CAP_NAMES) == {"steps", "llm_calls", "tool_calls", "tokens", "cost", "wall_time"}
    assert _result(outcome="cap_reached", cap="tokens", final=None).cap == "tokens"
    with pytest.raises(ValidationError):
        _result(outcome="cap_reached", final=None)  # which cap?
    with pytest.raises(ValidationError):
        _result(cap="steps")  # a cap on a completed run
    with pytest.raises(ValidationError):
        _result(outcome="exploded")
    with pytest.raises(ValidationError):
        _result(outcome="completed", final=None)  # completed needs an answer


def test_spec_and_caps_are_validated() -> None:
    """FR-33, FR-34: a spec has a name-pattern, positive caps and a frozen allowlist."""
    spec = AgentSpec(name="demo", instructions="Do it.", allowed_tools=frozenset({"a"}))
    assert spec.caps == RunCaps()
    with pytest.raises(ValidationError):
        RunCaps(max_steps=0)
    with pytest.raises(ValidationError):
        AgentSpec(name="Bad Name", instructions="x")
    with pytest.raises(ValidationError):
        spec.name = "other"  # type: ignore[misc]
