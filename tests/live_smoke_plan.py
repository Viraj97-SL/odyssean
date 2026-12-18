"""The workload of the live smoke tests and its estimate (FR-14): at most four tiny calls."""

from __future__ import annotations

from typing import Final

from odyssean.config.settings import LLMSettings
from odyssean.llm.live_guard import LiveEstimate, estimate_live_run

APPROVAL_ENV: Final = "ODYSSEAN_LIVE_APPROVE_USD"
STRUCTURED_CALLS: Final = 1
DISCOVERY_STEP_CALLS: Final = 3
SMOKE_CALLS: Final = STRUCTURED_CALLS + DISCOVERY_STEP_CALLS
INPUT_TOKENS_PER_CALL: Final = 3000
OUTPUT_TOKENS_PER_CALL: Final = 256
STRUCTURED_MAX_OUTPUT: Final = 64


def smoke_estimate(settings: LLMSettings) -> LiveEstimate:
    """Calls x tokens x configured price for the whole smoke run; refuses when unpriced.

    The key check lists models and generates nothing, so it adds no call.
    """
    return estimate_live_run(
        settings,
        calls=SMOKE_CALLS,
        input_tokens_per_call=INPUT_TOKENS_PER_CALL,
        output_tokens_per_call=OUTPUT_TOKENS_PER_CALL,
    )
