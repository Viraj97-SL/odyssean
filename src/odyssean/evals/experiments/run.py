"""The experiment runner: guarded LLM client construction and one arm run (FR-15, NFR-1).

Replay is the default and builds no inner client, so it cannot reach a network. Recording real
answers goes through the live guard (`--live`, a printed estimate, `--approve-usd`) and a hard
call and cost budget. An arm that needs a recording that is not there aborts the run: a missing
recording is never a skip, because a silent skip would look like a result.
"""

from __future__ import annotations

from collections.abc import Callable

from odyssean.config.settings import LLMSettings
from odyssean.evals.manifest import RunManifest
from odyssean.evals.records import ArmOutcome, ArmRecord, make_run_id
from odyssean.llm.accounting import BudgetedLLM
from odyssean.llm.live_guard import start_live_run
from odyssean.llm.protocol import LLMClient, LLMError, LLMResponse
from odyssean.llm.recording import (
    Mode,
    RecordingClient,
    RecordingMissError,
    RecordingStore,
    SamplingValue,
)


class RunRefusedError(Exception):
    """The run was stopped before it could produce a result (for example a missing recording)."""


class _BudgetedClient:
    """`LLMClient` view of a `BudgetedLLM`: a cap hit raises instead of returning None."""

    enabled = True

    def __init__(self, budgeted: BudgetedLLM) -> None:
        self._budgeted = budgeted
        self.name = budgeted.client.name

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        response = await self._budgeted.try_complete(prompt, max_output_tokens=max_output_tokens)
        if response is None:
            raise LLMError("live run stopped at its approved call or cost cap")
        return response


def build_llm_client(
    *,
    mode: Mode,
    store: RecordingStore,
    settings: LLMSettings,
    inner_factory: Callable[[], LLMClient],
    live: bool,
    approve_usd: float | None,
    calls: int,
    input_tokens_per_call: int,
    output_tokens_per_call: int,
    echo: Callable[[str], object],
    prompt_hash: str = "",
    sampling: dict[str, SamplingValue] | None = None,
) -> RecordingClient:
    """A replay client, or a recording client behind the live guard (raises before any call)."""
    provider = settings.provider
    model = settings.model or "unset"
    if mode == "replay":
        return RecordingClient(
            store=store,
            provider=provider,
            model=model,
            prompt_hash=prompt_hash,
            sampling=sampling or {},
        )
    guarded = start_live_run(
        inner_factory(),
        settings,
        live=live,
        calls=calls,
        input_tokens_per_call=input_tokens_per_call,
        output_tokens_per_call=output_tokens_per_call,
        approval_usd=approve_usd,
        echo=echo,
    )
    return RecordingClient(
        store=store,
        provider=provider,
        model=model,
        mode="record",
        inner=_BudgetedClient(guarded),
        prompt_hash=prompt_hash,
        sampling=sampling or {},
    )


def run_arm(manifest: RunManifest, measure: Callable[[], ArmOutcome]) -> ArmRecord:
    """Run one arm and wrap its outcome with the manifest; a missing recording is a refusal."""
    try:
        outcome = measure()
    except RecordingMissError as exc:
        raise RunRefusedError(f"missing recording, nothing was run: {exc}") from exc
    return ArmRecord(run_id=make_run_id(manifest), manifest=manifest, outcome=outcome)
