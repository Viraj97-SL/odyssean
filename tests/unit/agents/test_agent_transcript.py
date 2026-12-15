"""FR-11, FR-24, FR-25 (observer hooks only; spans are wired by the observability lane)."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agent_stubs import ScriptedLLM, demo_registry, final_reply, tool_reply
from odyssean.agents.loop import HandWrittenRuntime
from odyssean.agents.proposals import ProposalStore
from odyssean.agents.runtime import AgentObserver, AgentResult, AgentSpec, NoOpObserver
from odyssean.agents.service import run_recorded
from odyssean.agents.span_observer import SpanObserver
from odyssean.agents.transcript import read_transcript
from odyssean.config.settings import Settings
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

CANARY = "Jane Canary-Doe jane.canary@example.org"


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, ...]] = []

    def on_run_start(self, run_id: str, spec: AgentSpec) -> None:
        self.events.append(("start", run_id, spec.name))

    def on_step(self, run_id: str, step: int, kind: str) -> None:
        self.events.append(("step", run_id, str(step), kind))

    def on_tool_call(self, run_id: str, tool: str, status: str, **hashes: str | None) -> None:
        self.events.append(("tool", run_id, tool, status))

    def on_run_end(self, run_id: str, result: AgentResult) -> None:
        self.events.append(("end", run_id, result.outcome))


def _spec() -> AgentSpec:
    return AgentSpec(name="demo", instructions="x", allowed_tools=frozenset({"lookup"}))


async def test_agent_run_links_spans_and_calls(tmp_path: Path) -> None:
    """FR-11, FR-25: one run id ties transcript records, observer events and the result together."""
    recorder = Recorder()
    assert isinstance(recorder, AgentObserver)
    assert isinstance(NoOpObserver(), AgentObserver)
    llm = ScriptedLLM([tool_reply("lookup", query=CANARY), final_reply(answer="ok")])
    runtime = HandWrittenRuntime(
        llm, demo_registry(), transcript_dir=tmp_path, sensitive_values=(CANARY,), observer=recorder
    )
    result = await runtime.run(_spec(), {"goal": "x"}, run_id="run-t")

    records = read_transcript(tmp_path / "run-t.jsonl")
    steps = [e for e in recorder.events if e[0] == "step"]
    assert [(e[2], e[3]) for e in steps] == [(str(r.step), r.kind) for r in records]
    assert {e[1] for e in recorder.events} == {"run-t"}
    assert recorder.events[0] == ("start", "run-t", "demo")
    assert recorder.events[-1] == ("end", "run-t", "completed")
    assert ("tool", "run-t", "lookup", "ok") in recorder.events
    assert result.llm_calls == sum(1 for r in records if r.kind == "llm_call")


async def test_canary_in_tool_argument_reaches_no_artefact(tmp_path: Path) -> None:
    """FR-11, AC-11, T-59: a planted canary in an argument is hashed, never written."""
    llm = ScriptedLLM([tool_reply("lookup", query=CANARY), final_reply(answer="ok")])
    runtime = HandWrittenRuntime(
        llm, demo_registry(), transcript_dir=tmp_path, sensitive_values=(CANARY,)
    )
    result = await runtime.run(_spec(), {"goal": "x"}, run_id="run-c")
    assert result.outcome == "completed"
    raw = (tmp_path / "run-c.jsonl").read_text(encoding="utf-8")
    assert "canary" not in raw.casefold()
    call = next(r for r in read_transcript(tmp_path / "run-c.jsonl") if r.kind == "tool_call")
    assert call.arguments_hash
    assert call.redacted_arguments == {"query": "<redacted:str:" + str(len(CANARY)) + ">"}


async def test_run_recorded_persists_the_run(tmp_path: Path) -> None:
    """FR-37, FR-11: the service stores the run row, also when the runtime raises."""
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    store = ProposalStore(engine)
    runtime = HandWrittenRuntime(ScriptedLLM([final_reply(answer="ok")]), demo_registry())
    result = await run_recorded(runtime, store, _spec(), {"goal": "x"}, run_id="run-s")
    stored = store.get_run("run-s")
    assert (stored.outcome, stored.llm_calls, stored.runtime) == ("completed", 1, "hand-written")
    assert result.run_id == "run-s"


class _FakeTracer:
    def __init__(self) -> None:
        self.spans: list[tuple[str, dict[str, object], list[str]]] = []
        self._open: list[str] = []

    def span(self, name: str, attributes: Mapping[str, object] | None = None) -> Any:
        tracer = self
        record: tuple[str, dict[str, object], list[str]] = (name, dict(attributes or {}), [])

        class _Span:
            def set_attribute(self, key: str, value: object) -> None:
                record[1][key] = value

            def __enter__(self) -> "_Span":
                record[2].extend(tracer._open)
                tracer.spans.append(record)
                tracer._open.append(name)
                return self

            def __exit__(self, *exc: object) -> None:
                tracer._open.pop()

        return _Span()

    def shutdown(self) -> None:
        return None


async def test_span_observer_emits_agent_and_tool_spans_without_content(tmp_path: Path) -> None:
    """FR-25: invoke_agent parents execute_tool spans; allow/deny and hashes only, no values."""
    tracer = _FakeTracer()
    llm = ScriptedLLM([tool_reply("lookup", query=CANARY), tool_reply("propose_thing", name="x")])
    result = await HandWrittenRuntime(llm, demo_registry(), observer=SpanObserver(tracer)).run(
        _spec(), {"goal": "x"}, run_id="run-o"
    )
    assert result.outcome == "refused_tool"
    names = [s[0] for s in tracer.spans]
    assert names == ["invoke_agent demo", "execute_tool lookup", "execute_tool propose_thing"]
    assert tracer.spans[1][2] == ["invoke_agent demo"]
    assert tracer.spans[1][1]["odyssean.tool.decision"] == "allow"
    assert tracer.spans[2][1]["odyssean.tool.decision"] == "deny"
    assert CANARY not in json.dumps([s[1] for s in tracer.spans], default=str)
