"""Run discovery as the rule baseline or as the agent, on the same verifier and gate (FR-49).

Both arms write only proposals, through `DiscoveryGate`, under their own run id. What they
accepted is read back from the proposal store, so a score reflects what a person would be asked
to review. The agent arm uses the hand-written runtime with whatever `LLMClient` it is given
(a scripted stub in tests and replays).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, JsonValue

from odyssean.agents.discovery_agent import discovery_registry, discovery_spec
from odyssean.agents.discovery_baseline import AcceptedBoard, Candidate, run_baseline
from odyssean.agents.discovery_propose import DiscoveryGate
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import BoardVerifier, CountingVerifier
from odyssean.agents.loop import HandWrittenRuntime
from odyssean.agents.proposals import EMPLOYER_KIND, ProposalStore
from odyssean.agents.runtime import AgentResult, AgentSpec
from odyssean.agents.service import run_recorded
from odyssean.agents.tools import Tool
from odyssean.llm.protocol import LLMClient

BASELINE_RUNTIME = "rule-baseline"


class ArmOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    accepted: tuple[AcceptedBoard, ...]
    fetches: int
    llm_cost_usd: float = 0.0
    result: AgentResult | None = None


def accepted_boards(store: ProposalStore, run_id: str) -> tuple[AcceptedBoard, ...]:
    """The employer proposals of one run, as accepted boards."""
    return tuple(
        AcceptedBoard(
            name=str(p.payload["name"]),
            ats_vendor=str(p.payload["ats_vendor"]),
            board_slug=str(p.payload["board_slug"]),
        )
        for p in store.list_proposals()
        if p.run_id == run_id and p.kind == EMPLOYER_KIND
    )


async def run_baseline_arm(
    *,
    verifier: BoardVerifier,
    store: ProposalStore,
    candidates: Sequence[Candidate],
    known: Sequence[KnownEmployer],
    run_id: str,
) -> ArmOutcome:
    counting = CountingVerifier(verifier)
    store.begin_run(run_id, agent="discovery", runtime=BASELINE_RUNTIME)
    gate = DiscoveryGate(counting, store, run_id=run_id, known=known)
    report = await run_baseline(candidates, counting, gate, known=known)
    store.finish_run(
        AgentResult.model_validate(
            {"run_id": run_id, "outcome": "completed", "final": {"baseline": True}}
        )
    )
    return ArmOutcome(accepted=accepted_boards(store, run_id), fetches=report.fetches)


async def run_agent_arm(
    *,
    llm: LLMClient,
    verifier: BoardVerifier,
    store: ProposalStore,
    candidates: Sequence[Candidate],
    known: Sequence[KnownEmployer],
    run_id: str,
    spec: AgentSpec | None = None,
    extra_tools: Sequence[Tool] = (),
    transcript_dir: Path | None = None,
) -> ArmOutcome:
    counting = CountingVerifier(verifier)
    gate = DiscoveryGate(counting, store, run_id=run_id, known=known)
    registry = discovery_registry(known, counting, gate, extra=extra_tools)
    runtime = HandWrittenRuntime(llm, registry, transcript_dir=transcript_dir)
    task: dict[str, JsonValue] = {
        "goal": "find new UK employers",
        "seed_candidates": [c.name for c in candidates],
    }
    result = await run_recorded(runtime, store, spec or discovery_spec(), task, run_id=run_id)
    return ArmOutcome(
        accepted=accepted_boards(store, run_id),
        fetches=counting.fetches,
        llm_cost_usd=result.cost_usd,
        result=result,
    )
