"""FR-14, FR-57: a minimal live smoke set. At most four tiny calls; never part of the default run.

Nothing runs without every opt-in: `--live`, an approval in `ODYSSEAN_LIVE_APPROVE_USD` that covers
the printed estimate, and a configured, priced provider. Anything missing is a clean skip.

Run by hand (or by the scheduled workflow) with `--live`, `ODYSSEAN_LIVE_APPROVE_USD` and a
configured, priced provider:

    pytest -m live --live --no-cov tests/live
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from pydantic import BaseModel, ConfigDict

from discovery_helpers import LONDON, NOW, FakeAts, default_registry, greenhouse_payload
from live_smoke_plan import (
    APPROVAL_ENV,
    DISCOVERY_STEP_CALLS,
    OUTPUT_TOKENS_PER_CALL,
    SMOKE_CALLS,
    STRUCTURED_MAX_OUTPUT,
    smoke_estimate,
)
from odyssean.agents.discovery_agent import discovery_spec
from odyssean.agents.discovery_arms import run_agent_arm
from odyssean.agents.discovery_baseline import Candidate
from odyssean.agents.discovery_verify import SourcesCheckVerifier
from odyssean.agents.proposals import EMPLOYER_KIND, ProposalStore
from odyssean.agents.runtime import RunCaps
from odyssean.agents.transcript import read_transcript
from odyssean.config.settings import Settings, load_settings
from odyssean.evals.experiments.run import BudgetedClient
from odyssean.llm.check import check_key
from odyssean.llm.factory import build_llm_client
from odyssean.llm.live_guard import LiveEstimate, LiveRunRefusedError, start_live_run
from odyssean.llm.protocol import LLMClient, LLMUnavailableError
from odyssean.llm.structured import parse_structured
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

pytestmark = pytest.mark.live
UNVERIFIED_KIND = "employer_unverified"
ALLOWED_PROPOSAL_KINDS = {EMPLOYER_KIND, UNVERIFIED_KIND}


def _approval() -> float:
    raw = os.environ.get(APPROVAL_ENV, "").strip()
    try:
        return float(raw)
    except ValueError:
        pytest.skip(f"set {APPROVAL_ENV} to the USD you approve for the live smoke tests")


@pytest.fixture(scope="session")
def live_settings(request: pytest.FixtureRequest) -> Settings:
    if not request.config.getoption("--live"):
        pytest.skip("pass --live to run the live smoke tests")
    settings = load_settings()
    if settings.llm.provider == "none" or settings.llm.api_key is None:
        pytest.skip("configure ODYSSEAN_LLM_PROVIDER, ODYSSEAN_LLM_API_KEY and ODYSSEAN_LLM_MODEL")
    return settings


@pytest.fixture(scope="session")
def say(request: pytest.FixtureRequest) -> Callable[[str], None]:
    """Print a line to the terminal even while output is captured."""
    reporter = request.config.pluginmanager.getplugin("terminalreporter")

    def write(line: str) -> None:
        if reporter is not None:
            reporter.write_line(line)

    return write


@pytest.fixture(scope="session")
def live_client(live_settings: Settings, say: Callable[[str], None]) -> LLMClient:
    """One client for the whole smoke run: the estimate is printed once, then caps apply."""
    approval = _approval()
    estimate = smoke_estimate_or_skip(live_settings)
    try:
        guarded = start_live_run(
            build_llm_client(live_settings.llm),
            live_settings.llm,
            live=True,
            calls=SMOKE_CALLS,
            input_tokens_per_call=estimate.input_tokens_per_call,
            output_tokens_per_call=estimate.output_tokens_per_call,
            approval_usd=approval,
            echo=say,
        )
    except (LiveRunRefusedError, LLMUnavailableError) as exc:
        pytest.skip(f"live run not started: {exc}")
    # `BudgetedClient` has every `LLMClient` member; only `name` is typed read-only.
    return cast(LLMClient, BudgetedClient(guarded))


def smoke_estimate_or_skip(settings: Settings) -> LiveEstimate:
    try:
        return smoke_estimate(settings.llm)
    except LiveRunRefusedError as exc:
        pytest.skip(f"live run not started: {exc}")


class Ready(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ready: bool


async def test_key_check_lists_models_without_generating(live_settings: Settings) -> None:
    """FR-9: the configured key is accepted by the provider; this makes no generation call."""
    result = await check_key(live_settings.llm)
    assert result.ok, result.message


async def test_structured_completion_validates_against_a_schema(live_client: LLMClient) -> None:
    """FR-28: one tiny completion comes back as exactly the schema, nothing repaired."""
    response = await live_client.complete(
        'Reply with only this JSON object and nothing else: {"ready": true}',
        max_output_tokens=STRUCTURED_MAX_OUTPUT,
    )
    assert isinstance(parse_structured(response.text, Ready).ready, bool)
    assert response.output_tokens <= OUTPUT_TOKENS_PER_CALL


async def test_discovery_step_proposes_nothing_outside_the_allowlist(
    live_client: LLMClient, live_settings: Settings, tmp_path: Path
) -> None:
    """FR-35, FR-39: a few real steps over a synthetic board; every tool and proposal is allowed."""
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    store = ProposalStore(engine)
    ats = FakeAts({"larkspur": greenhouse_payload([LONDON, LONDON], company_name="Larkspur AI")})
    caps = RunCaps(
        max_steps=DISCOVERY_STEP_CALLS,
        max_llm_calls=DISCOVERY_STEP_CALLS,
        max_tool_calls=DISCOVERY_STEP_CALLS,
        max_cost_usd=live_settings.llm.max_cost_usd_per_run,
    )
    spec = discovery_spec(caps=caps)
    outcome = await run_agent_arm(
        llm=live_client,
        verifier=SourcesCheckVerifier(default_registry(), ats.http(), now=lambda: NOW),
        store=store,
        candidates=[Candidate(name="Larkspur AI", ats_vendor="greenhouse", board_slug="larkspur")],
        known=[],
        run_id="live-smoke-discovery",
        spec=spec,
        transcript_dir=tmp_path / "transcripts",
    )
    engine.dispose()
    assert outcome.result is not None
    assert outcome.result.outcome in {"completed", "cap_reached", "refused_tool"}
    records = read_transcript(tmp_path / "transcripts" / "live-smoke-discovery.jsonl")
    ran = [r.tool_name for r in records if r.kind == "tool_result"]
    assert set(ran) <= spec.allowed_tools
    assert {p.kind for p in store.list_proposals()} <= ALLOWED_PROPOSAL_KINDS
    assert {b.board_slug for b in outcome.accepted} <= {"larkspur"}
