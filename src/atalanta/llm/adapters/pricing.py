"""Token pricing used for the per-run cost cap (NFR-5)."""

from __future__ import annotations

from dataclasses import dataclass

from atalanta.config.settings import LLMSettings

TOKENS_PER_MTOK = 1_000_000


@dataclass(frozen=True)
class Pricing:
    """USD per million tokens. Zero means unpriced, so only the call cap limits use."""

    input_usd_per_mtok: float = 0.0
    output_usd_per_mtok: float = 0.0

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.input_usd_per_mtok + output_tokens * self.output_usd_per_mtok
        ) / TOKENS_PER_MTOK

    @classmethod
    def from_settings(cls, settings: LLMSettings) -> Pricing:
        return cls(settings.input_usd_per_mtok, settings.output_usd_per_mtok)
