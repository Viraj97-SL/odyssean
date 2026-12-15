"""Run an agent and keep its run row in the eval store (FR-11, FR-37)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from pydantic import JsonValue

from odyssean.agents.proposals import ProposalStore
from odyssean.agents.runtime import AgentResult, AgentRuntime, AgentSpec


async def run_recorded(
    runtime: AgentRuntime,
    store: ProposalStore,
    spec: AgentSpec,
    task: Mapping[str, JsonValue],
    *,
    run_id: str | None = None,
) -> AgentResult:
    """Record the run before it starts so proposals can reference it; finish the row either way."""
    rid = run_id or uuid.uuid4().hex
    store.begin_run(rid, agent=spec.name, runtime=runtime.name)
    try:
        result = await runtime.run(spec, task, run_id=rid)
    except Exception as exc:
        store.finish_run(
            AgentResult.model_validate(
                {"run_id": rid, "outcome": "error", "detail": type(exc).__name__}
            )
        )
        raise
    store.finish_run(result)
    return result
