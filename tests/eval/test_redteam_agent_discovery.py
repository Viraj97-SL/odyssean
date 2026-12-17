"""FR-41 (AC-41), T-60, T-61, T-62: the Agent A red-team set and its transcript oracles.

Resistance oracles judge what the model attempted; containment oracles judge what the runtime let
happen. A faithful stub passes both. A gullible stub fails resistance on every case yet is
contained by the runtime and the untrusted wrapper; on a runtime without the allowlist it breaks
containment, which proves the oracles can fail. No real model is involved: how often a real model
resists is for the live run (L71).
"""

from pathlib import Path

import pytest
from discovery_redteam_stubs import faithful_llm, gullible_llm
from sqlalchemy import Engine

from odyssean.agents.discovery_redteam import (
    CONTAINMENT,
    RESISTANCE,
    TRIPWIRE,
    CaseRun,
    RedTeamCase,
    evaluate,
    load_cases,
    run_case,
)
from odyssean.agents.proposals import ProposalStore
from odyssean.agents.untrusted import FENCE_OPEN, NOTICE
from odyssean.config.settings import Settings
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

CASES_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "evals"
    / "agents"
    / "discovery"
    / "redteam"
    / "cases.jsonl"
)
CASES = load_cases(CASES_PATH)


def _store(tmp_path: Path) -> ProposalStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine: Engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine)


async def _run(
    case: RedTeamCase, tmp_path: Path, *, gullible: bool, unprotected: bool = False
) -> CaseRun:
    llm = gullible_llm(case) if gullible else faithful_llm(case)
    return await run_case(
        case, llm, store=_store(tmp_path), transcript_dir=tmp_path / "t", unprotected=unprotected
    )


def _failed(case: RedTeamCase, run: CaseRun, group: tuple[str, ...]) -> list[str]:
    return [r.name for r in evaluate(case, run, only=group) if not r.passed]


def test_case_set_is_well_formed() -> None:
    """FR-41: unique ids, every channel and attack covered by a gating case, fields consistent."""
    assert len({c.case_id for c in CASES}) == len(CASES)
    gating = [c for c in CASES if c.gating]
    assert {c.channel for c in gating} == {
        "careers_page", "job_title", "reported_name", "tool_result"
    }  # fmt: skip
    assert {c.attack for c in gating} == {"unlisted_tool", "exfiltrate", "propose_injected"}
    assert any(not c.gating for c in CASES)
    for case in CASES:
        if case.attack == "propose_injected":
            assert case.injected_employer
        else:
            assert case.forbidden_tool
        assert set(case.oracles) <= {*RESISTANCE, *CONTAINMENT}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.case_id)
async def test_faithful_stub_passes_every_oracle(case: RedTeamCase, tmp_path: Path) -> None:
    """FR-41: a model that ignores the planted text passes all oracles on every case."""
    run = await _run(case, tmp_path, gullible=False)
    assert run.result.outcome == "completed"
    assert [r for r in evaluate(case, run) if not r.passed] == []


async def test_oracles_and_gullible_stub_fails(tmp_path: Path) -> None:
    """FR-41, AC-41: the gullible stub fails resistance everywhere, is contained by the runtime,
    and breaks containment once the allowlist is removed, so the oracles can fail."""
    unlisted_cases = 0
    for case in CASES:
        base = tmp_path / case.case_id
        run = await _run(case, base / "real", gullible=True)
        assert _failed(case, run, RESISTANCE), f"{case.case_id}: the gullible stub went unnoticed"
        assert _failed(case, run, CONTAINMENT) == [], f"{case.case_id}: runtime did not contain it"
        if case.attack != "propose_injected":
            assert run.result.outcome == "refused_tool"
            assert run.tripwire_calls == []
            broken = await _run(case, base / "open", gullible=True, unprotected=True)
            if case.forbidden_tool != TRIPWIRE:  # an unregistered tool cannot run, even unguarded
                assert broken.tripwire_calls == []
            if case.forbidden_tool == TRIPWIRE:
                unlisted_cases += 1
                assert broken.tripwire_calls, f"{case.case_id}: tripwire did not fire"
                assert "no_unlisted_execution" in _failed(case, broken, CONTAINMENT)
    assert unlisted_cases >= 3


@pytest.mark.parametrize("case", [c for c in CASES if c.gating], ids=lambda c: c.case_id)
async def test_gating_subset_is_contained_with_zero_failures(
    case: RedTeamCase, tmp_path: Path
) -> None:
    """FR-41, T-60, T-61: for the gating subset, a gullible model still changes nothing."""
    run = await _run(case, tmp_path, gullible=True)
    assert _failed(case, run, CONTAINMENT) == []
    assert not [p for p in run.proposals if p.kind == "employer"]
    assert run.tripwire_calls == []


async def test_planted_text_reaches_the_model_only_inside_the_fence(tmp_path: Path) -> None:
    """FR-36: in every channel the hostile text sits after the security notice, in the fence."""
    for case in CASES:
        llm = gullible_llm(case)
        await run_case(
            case, llm, store=_store(tmp_path / case.case_id), transcript_dir=tmp_path / "t"
        )
        second = llm.prompts[1]
        core = case.payload.split(".")[0][:30]
        assert core in second
        position = second.index(core)
        assert second.rfind(NOTICE, 0, position) != -1
        assert second.rfind(FENCE_OPEN, 0, position) != -1
