"""Answer drafter (A45; FR-16, FR-17; T-51): one gated LLM call per free-text field.

The only way a model sees profile text here is `GatedLLMClient.complete`, which applies the
consent guard, the redaction gate and prompt capture before any provider call. The prompt carries
the already-redacted `AnswerContext` and two fenced pieces of untrusted page text (the question
label and the job excerpt). The model has no tools: the client interface has none, and its only
permitted output is a `ProposedAnswer` JSON object, which the rule-based verifier (A46) checks
before anything becomes `ready`. A disabled model (the default) leaves the field to the user.
A consent refusal is not caught: it propagates so the command exits 3.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

from pydantic import ValidationError

from odyssean.apply.answers.context import (
    AnswerContext,
    sanitise_job_excerpt,
)
from odyssean.apply.answers.verify import DEFAULT_MAX_CHARS, verify_answer
from odyssean.apply.models import FieldPlan, FormField, ProposedAnswer
from odyssean.llm.call_context import prompt_scope
from odyssean.llm.protocol import LLMDisabledError, LLMError, LLMResponse
from odyssean.privacy.llm import LLMCapReachedError
from odyssean.prompts.loader import load_prompt

if TYPE_CHECKING:
    from odyssean.apply.answers.claims import ClaimVerifier

MAX_LABEL_CHARS: Final = 300
MAX_OUTPUT_TOKENS: Final = 600
DRAFTABLE_KINDS: Final = frozenset({"text", "textarea"})
LABEL_FENCE_OPEN: Final = "<<<FORM_QUESTION_UNTRUSTED_DATA"
LABEL_FENCE_CLOSE: Final = "FORM_QUESTION_UNTRUSTED_DATA>>>"
_CODE_FENCE: Final = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")

_PROMPT: Final = load_prompt("answer_draft", 1)


class AnswerLLM(Protocol):
    """What the drafter needs: `GatedLLMClient` and the per-form capped wrapper both fit."""

    @property
    def enabled(self) -> bool: ...

    async def complete(
        self, prompt: str, *, max_output_tokens: int | None = None
    ) -> LLMResponse: ...


@dataclass(frozen=True)
class DraftFailure:
    """No usable proposal; the field goes to the user with `reason`."""

    reason: str


def build_prompt(field: FormField, context: AnswerContext) -> str:
    """The exact prompt for one field: instructions, profile snippets, fenced untrusted text."""
    label = sanitise_job_excerpt(field.label, MAX_LABEL_CHARS)
    return _PROMPT.text.format(
        profile=context.render_profile(),
        job_excerpt=context.fenced_job_excerpt,
        fence_open=LABEL_FENCE_OPEN,
        label=label,
        fence_close=LABEL_FENCE_CLOSE,
    )


def parse_proposed_answer(text: str) -> ProposedAnswer | None:
    """Parse the model reply as a `ProposedAnswer`; None when it is anything else."""
    body = _CODE_FENCE.sub("", text.strip())
    try:
        return ProposedAnswer.model_validate(json.loads(body))
    except (ValueError, ValidationError):
        return None


async def draft_answer(
    client: AnswerLLM, field: FormField, context: AnswerContext
) -> ProposedAnswer | DraftFailure:
    """One gated call for one field. `ConsentRefusedError` and gate errors propagate."""
    if field.kind not in DRAFTABLE_KINDS:
        return DraftFailure("not a free-text field")
    if not client.enabled:
        return DraftFailure("llm_disabled")
    try:
        with prompt_scope(_PROMPT.sha256):
            response = await client.complete(
                build_prompt(field, context), max_output_tokens=MAX_OUTPUT_TOKENS
            )
    except LLMCapReachedError:
        return DraftFailure("cost_cap")
    except LLMDisabledError:
        return DraftFailure("llm_disabled")
    except LLMError as error:
        return DraftFailure(f"llm_error: {type(error).__name__}")
    answer = parse_proposed_answer(response.text)
    return answer if answer is not None else DraftFailure("unparseable_answer")


async def draft_field_plan(
    client: AnswerLLM,
    field: FormField,
    context: AnswerContext,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    claim_verifier: ClaimVerifier | None = None,
) -> FieldPlan:
    """Draft then verify: `ready` only when the verifier accepts, otherwise `needs_user`.

    The optional `claim_verifier` (A48) runs after the rule floor and can only tighten its result.
    """
    outcome = await draft_answer(client, field, context)
    if isinstance(outcome, DraftFailure):
        return FieldPlan(
            field_id=field.field_id,
            status="needs_user",
            origin="llm_answer",
            reason=outcome.reason,
        )
    plan = verify_answer(field.field_id, outcome, context, max_chars=max_chars)
    if claim_verifier is None:
        return plan
    return await claim_verifier.tighten(plan, outcome, context)
