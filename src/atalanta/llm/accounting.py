"""Token and cost accounting with hard per-run caps (FR-47, NFR-5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from atalanta.llm.protocol import LLMClient, LLMResponse

CapReason = Literal["max_calls", "max_cost_usd"]


@dataclass(frozen=True)
class LLMBudget:
    """Hard per-run limits. Zero blocks all calls."""

    max_calls: int
    max_cost_usd: float

    def __post_init__(self) -> None:
        if self.max_calls < 0 or self.max_cost_usd < 0:
            raise ValueError("LLM budget values must be non-negative")


class UsageReport(BaseModel):
    """Run-report section for LLM use (AC-47: `llm_calls=0` by default)."""

    model_config = ConfigDict(frozen=True)

    llm_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cap_hit: bool
    cap_reason: CapReason | None


@dataclass
class BudgetedLLM:
    """Wraps a client so that calls stop at the budget and callers fall back deterministically.

    The cap is checked before each call, so a single call may overshoot the cost cap by at most
    its own cost; no further call starts once spend has reached the cap.
    """

    client: LLMClient
    budget: LLMBudget
    _calls: int = field(default=0, init=False)
    _input_tokens: int = field(default=0, init=False)
    _output_tokens: int = field(default=0, init=False)
    _cost_usd: float = field(default=0.0, init=False)
    _cap_reason: CapReason | None = field(default=None, init=False)

    def _blocked_reason(self) -> CapReason | None:
        if self._calls >= self.budget.max_calls:
            return "max_calls"
        if self._cost_usd >= self.budget.max_cost_usd:
            return "max_cost_usd"
        return None

    async def try_complete(
        self, prompt: str, *, max_output_tokens: int | None = None
    ) -> LLMResponse | None:
        """Return a completion, or None when the caller must use its deterministic path."""
        if not self.client.enabled:
            return None
        reason = self._blocked_reason()
        if reason is not None:
            self._cap_reason = self._cap_reason or reason
            return None
        response = await self.client.complete(prompt, max_output_tokens=max_output_tokens)
        self._calls += 1
        self._input_tokens += response.input_tokens
        self._output_tokens += response.output_tokens
        self._cost_usd += response.cost_usd
        return response

    def report(self) -> UsageReport:
        return UsageReport(
            llm_calls=self._calls,
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            cost_usd=self._cost_usd,
            cap_hit=self._cap_reason is not None,
            cap_reason=self._cap_reason,
        )
