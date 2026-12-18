"""Guard for live (paid) LLM runs: flag, printed estimate, approval and caps (FR-14, NFR-1, T-65).

Order of refusals, all before any call: no `--live`, unset price, approval below the estimate.
The estimate is printed before the approval check, so a refusal shows what would be needed.
Prices come from configuration (`llm.input_usd_per_mtok`, `llm.output_usd_per_mtok`), never
from this repository.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

from odyssean.config.settings import LLMSettings
from odyssean.llm.accounting import BudgetedLLM, LLMBudget
from odyssean.llm.adapters.pricing import Pricing
from odyssean.llm.protocol import LLMClient


class LiveRunRefusedError(Exception):
    """Base class: a live run was refused before any call was made."""


class LiveNotRequestedError(LiveRunRefusedError):
    """The run was not started with `--live`."""


class PriceUnsetError(LiveRunRefusedError):
    """Both token prices are zero, so no estimate or cap would mean anything."""


class ApprovalTooLowError(LiveRunRefusedError):
    """No approval amount was given, or it is below the estimate."""


class LiveEstimate(BaseModel):
    model_config = ConfigDict(frozen=True)

    calls: int
    input_tokens_per_call: int
    output_tokens_per_call: int
    usd_per_call: float

    @property
    def total_usd(self) -> float:
        return self.calls * self.usd_per_call

    @property
    def total_tokens(self) -> int:
        return self.calls * (self.input_tokens_per_call + self.output_tokens_per_call)

    def describe(self) -> str:
        return (
            f"estimate: {self.calls} calls, {self.total_tokens} tokens "
            f"({self.input_tokens_per_call} in + {self.output_tokens_per_call} out per call), "
            f"${self.total_usd:.4f}"
        )


def estimate_live_run(
    settings: LLMSettings, *, calls: int, input_tokens_per_call: int, output_tokens_per_call: int
) -> LiveEstimate:
    """calls x tokens x configured price; refuses when no price is configured."""
    if settings.input_usd_per_mtok <= 0 and settings.output_usd_per_mtok <= 0:
        raise PriceUnsetError(
            "set llm.input_usd_per_mtok and llm.output_usd_per_mtok from the provider's page"
        )
    per_call = Pricing.from_settings(settings).cost_usd(
        input_tokens_per_call, output_tokens_per_call
    )
    return LiveEstimate(
        calls=calls,
        input_tokens_per_call=input_tokens_per_call,
        output_tokens_per_call=output_tokens_per_call,
        usd_per_call=per_call,
    )


def start_live_run(
    client: LLMClient,
    settings: LLMSettings,
    *,
    live: bool,
    calls: int,
    input_tokens_per_call: int,
    output_tokens_per_call: int,
    approval_usd: float | None,
    echo: Callable[[str], object],
) -> BudgetedLLM:
    """Return a budgeted client, or raise `LiveRunRefusedError` before any call."""
    if not live:
        raise LiveNotRequestedError("live runs need the --live flag")
    estimate = estimate_live_run(
        settings,
        calls=calls,
        input_tokens_per_call=input_tokens_per_call,
        output_tokens_per_call=output_tokens_per_call,
    )
    echo(estimate.describe())
    if approval_usd is None or approval_usd < estimate.total_usd:
        raise ApprovalTooLowError(
            f"approval must be at least ${estimate.total_usd:.4f} (pass --approve-usd)"
        )
    budget = LLMBudget(
        max_calls=calls,
        max_cost_usd=approval_usd,
        max_total_tokens=estimate.total_tokens,
        reserve_usd_per_call=estimate.usd_per_call,
    )
    return BudgetedLLM(client, budget)
