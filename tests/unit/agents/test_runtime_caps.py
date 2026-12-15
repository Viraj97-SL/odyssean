"""FR-34, T-65: every cap ends a run with a typed outcome and a partial transcript."""

from pathlib import Path

import pytest

from agent_stubs import ScriptedLLM, demo_registry, final_reply, tool_reply
from odyssean.agents.loop import HandWrittenRuntime
from odyssean.agents.runtime import AgentSpec, RunCaps
from odyssean.agents.transcript import read_transcript
from odyssean.llm.null import NullLLM
from odyssean.llm.protocol import LLMProviderError, LLMResponse


class _FailingLLM:
    name = "failing"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        raise LLMProviderError("boom with sk-secret")


LOOP = tool_reply("lookup", query="again")


def _spec(**caps: float) -> AgentSpec:
    return AgentSpec(
        name="demo",
        instructions="Look things up.",
        allowed_tools=frozenset({"lookup"}),
        caps=RunCaps(**caps),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("caps", "llm_kwargs", "cap"),
    [
        ({"max_steps": 3, "max_tool_calls": 99}, {}, "steps"),
        ({"max_llm_calls": 2, "max_steps": 99, "max_tool_calls": 99}, {}, "llm_calls"),
        ({"max_tool_calls": 2, "max_steps": 99}, {}, "tool_calls"),
        ({"max_tokens": 50, "max_steps": 99, "max_tool_calls": 99}, {"tokens": 20}, "tokens"),
        ({"max_cost_usd": 0.0025, "max_steps": 99, "max_tool_calls": 99}, {"cost": 0.002}, "cost"),
        ({"max_wall_seconds": 0.05, "max_steps": 99}, {"delay": 1.0}, "wall_time"),
    ],
)
async def test_every_cap_ends_run_typed(
    tmp_path: Path, caps: dict[str, float], llm_kwargs: dict[str, float], cap: str
) -> None:
    """FR-34: a looping scenario ends at each cap with `cap_reached`, its name and a transcript."""
    runtime = HandWrittenRuntime(
        ScriptedLLM([LOOP], **llm_kwargs), demo_registry(), transcript_dir=tmp_path
    )
    result = await runtime.run(_spec(**caps), {"goal": "loop"}, run_id="run-cap")
    assert (result.outcome, result.cap) == ("cap_reached", cap)
    records = read_transcript(tmp_path / "run-cap.jsonl")
    assert records, "a partial transcript exists"
    assert records[-1].kind == "final"
    assert records[-1].outcome == f"cap_reached:{cap}"
    assert [r.step for r in records] == list(range(1, len(records) + 1))


async def test_completed_run_and_disabled_llm(tmp_path: Path) -> None:
    """FR-34, FR-50: a normal run completes; a disabled client ends as `agent_disabled`."""
    done = HandWrittenRuntime(
        ScriptedLLM([tool_reply("lookup", query="x"), final_reply(answer="ok")]),
        demo_registry(),
        transcript_dir=tmp_path,
    )
    result = await done.run(_spec(), {"goal": "x"})
    assert (result.outcome, result.final) == ("completed", {"answer": "ok"})
    assert (result.llm_calls, result.tool_calls, result.steps) == (2, 1, 2)
    off = await HandWrittenRuntime(NullLLM(), demo_registry()).run(_spec(), {"goal": "x"})
    assert (off.outcome, off.llm_calls) == ("agent_disabled", 0)


async def test_invalid_model_output_and_llm_error() -> None:
    """FR-34: free text is `invalid_output` (nothing repaired); a provider failure is `error`."""
    failing = await HandWrittenRuntime(_FailingLLM(), demo_registry()).run(_spec(), {"goal": "x"})
    assert (failing.outcome, failing.detail) == ("error", "LLMProviderError")
    free = await HandWrittenRuntime(ScriptedLLM(["I will just answer."]), demo_registry()).run(
        _spec(), {"goal": "x"}
    )
    assert free.outcome == "invalid_output"
    both = await HandWrittenRuntime(
        ScriptedLLM(['{"tool": "lookup", "final": {}}']), demo_registry()
    ).run(_spec(), {"goal": "x"})
    assert both.outcome == "invalid_output"


async def test_unlisted_tool_ends_refused_and_bad_arguments_are_bounded(tmp_path: Path) -> None:
    """FR-35: an unlisted tool ends the run; repeated bad arguments end it at max_refusals."""
    unlisted = await HandWrittenRuntime(
        ScriptedLLM([tool_reply("propose_thing", name="x")]),
        demo_registry(),
        transcript_dir=tmp_path,
    ).run(_spec(), {"goal": "x"}, run_id="unlisted")
    assert unlisted.outcome == "refused_tool"
    kinds = [r.kind for r in read_transcript(tmp_path / "unlisted.jsonl")]
    assert "refusal" in kinds
    bad = await HandWrittenRuntime(
        ScriptedLLM([tool_reply("lookup", query=5)]), demo_registry()
    ).run(_spec(max_steps=9), {"goal": "x"})
    assert (bad.outcome, bad.refusals) == ("refused_tool", 2)
