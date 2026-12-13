"""Per-form LLM caps (A47; FR-19, NFR-5; T-51).

`CappedLLM` wraps the answer client for ONE form. Before each call it refuses to start when the
call cap is reached or when the tokens already used plus a conservative estimate for the next call
(prompt size and the output limit) would pass the token cap. The drafter turns that refusal into
`needs_user` with reason `cost_cap`, and the flow continues with the next field, which gets the
same answer without a call. The estimate is deliberately pessimistic so the cap is not exceeded.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from odyssean.apply.answers.context import AnswerContext
from odyssean.apply.answers.draft import MAX_OUTPUT_TOKENS, AnswerLLM, draft_field_plan
from odyssean.apply.answers.verify import DEFAULT_MAX_CHARS
from odyssean.apply.models import FieldPlan, FormField
from odyssean.apply.settings import ApplyLLMSettings
from odyssean.llm.protocol import LLMResponse
from odyssean.privacy.llm import LLMCapReachedError

CHARS_PER_TOKEN: Final = 4


@dataclass(frozen=True)
class FormLLMCaps:
    max_calls: int
    max_tokens: int

    @classmethod
    def from_settings(cls, settings: ApplyLLMSettings) -> FormLLMCaps:
        return cls(settings.max_calls_per_form, settings.max_tokens_per_form)


class CappedLLM:
    """One form's view of the client: counts calls and tokens and stops at the caps."""

    def __init__(self, inner: AnswerLLM, caps: FormLLMCaps) -> None:
        self._inner = inner
        self._caps = caps
        self.calls = 0
        self.tokens = 0

    @property
    def enabled(self) -> bool:
        return self._inner.enabled

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        output_limit = MAX_OUTPUT_TOKENS if max_output_tokens is None else max_output_tokens
        estimate = len(prompt) // CHARS_PER_TOKEN + output_limit
        if self.calls >= self._caps.max_calls or self.tokens + estimate > self._caps.max_tokens:
            raise LLMCapReachedError("the per-form LLM call or token cap is reached")
        self.calls += 1  # counted before the call: a failed call still used its slot
        response = await self._inner.complete(prompt, max_output_tokens=max_output_tokens)
        self.tokens += response.input_tokens + response.output_tokens
        return response


async def draft_form(
    client: AnswerLLM,
    fields: list[FormField],
    context: AnswerContext,
    caps: FormLLMCaps,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[FieldPlan]:
    """Draft each field in order under the form's caps; one plan per field."""
    capped = CappedLLM(client, caps)
    return [await draft_field_plan(capped, f, context, max_chars=max_chars) for f in fields]
