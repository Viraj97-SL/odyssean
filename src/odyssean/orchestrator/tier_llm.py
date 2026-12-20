"""Tier 2: a model chooses which profile KEY each unmapped field asks for (SPEC-006 FR-7, FR-17).

Tier 1 stops with `unsupported_form` when its rules cannot place enough required fields. This
tier runs the same plan (`services.apply.plan_job`: same schema loader, same preconditions, same
rules, same refusal and sensitive-field handling) and supplies one extra step through the
planner's `map_unmapped` seam: for the fields the rules left open, one model call picks a profile
key per field, or "none". The result is the same as tier 1: a plan in `awaiting_approval` and a
`TierEvent`. Nothing is filled or submitted here.

What the model can and cannot do:

- It sees field labels, control types and choice lists (untrusted page text, inside a fenced data
  block), and the NAMES of the unused profile keys. It never sees a profile value or CV text.
- It returns key names only. The reply must validate against `MappingReply`; a key that was not
  offered, an unknown field, an extra property or free text fails the whole attempt with
  `Failure.INVALID_OUTPUT`. Nothing is repaired. The value typed into a form always comes from
  the profile, looked up by the planner.
- Sensitive questions (right to work, sponsorship, criminal record, disability, demographics,
  salary and the rest of `apply.mapping.sensitive`), credential, payment and identity fields,
  honeypots and hidden fields are settled by the planner before the seam is reached, and are
  filtered again here. The user-fact keys are never offered either.

The client is the one `plan_job` builds for answer drafting: consent first, then the redaction
gate, prompt capture and the per-run call and cost cap. This module adds no other path to a model.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.apply.answers.draft import AnswerLLM
from odyssean.apply.mapping.sensitive import llm_allowed
from odyssean.apply.models import FormField
from odyssean.apply.plan import UnmappedMapper
from odyssean.apply.profile_keys import USER_FACT_KEYS
from odyssean.apply.schema.refusal import FieldFacts, sensitive_category
from odyssean.domain.errors import OdysseanError
from odyssean.llm.call_context import prompt_scope
from odyssean.llm.protocol import LLMDisabledError, LLMError, LLMProviderError
from odyssean.llm.structured import StructuredOutputError, parse_structured
from odyssean.orchestrator.models import DETAIL_CHARS, Failure, Outcome, Tier, TierEvent
from odyssean.orchestrator.tiers import BLOCKERS, failure_of
from odyssean.privacy.consent import ConsentRefusedError
from odyssean.privacy.fence import SECURITY_NOTICE, data_block
from odyssean.privacy.llm import LLMCapReachedError
from odyssean.prompts.loader import load_prompt
from odyssean.services import apply as service

logger = logging.getLogger(__name__)

NO_KEY: Final = "none"
MAX_FIELDS: Final = 40  # fields offered to the model in its one call per form
MAX_LABEL_CHARS: Final = 300
MAX_OPTIONS: Final = 25
MAX_OPTION_CHARS: Final = 80
MAX_OUTPUT_TOKENS: Final = 1200
_NO_PROVIDER: Final = "no LLM provider is configured, so tier 2 cannot run"
_UNAVAILABLE: Final = "the configured LLM provider is not available, so tier 2 cannot run"

_PROMPT: Final = load_prompt("apply_field_map", 1)


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FieldAnswer(_Strict):
    field: str = Field(min_length=1, max_length=8)
    key: str = Field(max_length=120)


class MappingReply(_Strict):
    """The ONLY shape the model may return: a key name (or "none") per field, never a value."""

    answers: list[FieldAnswer] = Field(max_length=MAX_FIELDS)


class LlmTierError(OdysseanError):
    """Tier 2 cannot finish this attempt; `failure` is the code its event reports."""

    def __init__(self, failure: Failure, detail: str) -> None:
        super().__init__(detail)
        self.failure = failure


def _askable(field: FormField) -> bool:
    """False for anything a model must not be asked about (FR-17), whatever the caller sent."""
    if not field.visible or "honeypot" in field.flags or field.kind == "file":
        return False
    facts = FieldFacts(label=field.label, name=field.field_id, input_type=field.kind)
    return llm_allowed(field) and sensitive_category(facts) is None


def _shown(field: FormField, alias: str) -> dict[str, object]:
    options = [option[:MAX_OPTION_CHARS] for option in field.options[:MAX_OPTIONS]]
    return {
        "id": alias,
        "label": field.label[:MAX_LABEL_CHARS],
        "type": field.kind,
        "options": options,
    }


def build_prompt(fields: Sequence[FormField], keys: Sequence[str]) -> tuple[str, dict[str, str]]:
    """The exact prompt and its alias -> field id table; sensitive fields are left out.

    Fields go in under short aliases (`f1`, `f2`, ...) so a page-chosen control name is never an
    identifier the reply is matched on. `keys` are profile key names, never values.
    """
    askable = [f for f in fields if _askable(f)][:MAX_FIELDS]
    aliases = {f"f{i}": f.field_id for i, f in enumerate(askable, start=1)}
    shown = [_shown(f, alias) for alias, f in zip(aliases, askable, strict=True)]
    prompt = _PROMPT.text.format(
        notice=SECURITY_NOTICE,
        keys="\n".join(f"- {key}" for key in keys),
        data=data_block({"fields": shown}),
    )
    return prompt, aliases


def validate_reply(text: str, aliases: Mapping[str, str], offered: Sequence[str]) -> dict[str, str]:
    """Field id -> profile key from a reply, or `LlmTierError(INVALID_OUTPUT)`. No repair."""
    try:
        reply = parse_structured(text, MappingReply)
    except StructuredOutputError as error:
        raise LlmTierError(Failure.INVALID_OUTPUT, str(error)) from error
    names = [answer.field for answer in reply.answers]
    if len(set(names)) != len(names) or any(name not in aliases for name in names):
        raise LlmTierError(Failure.INVALID_OUTPUT, "the answer names an unknown or repeated field")
    allowed = {*offered, NO_KEY}
    if any(answer.key not in allowed for answer in reply.answers):
        raise LlmTierError(Failure.INVALID_OUTPUT, "the answer names a key that was not offered")
    return {aliases[a.field]: a.key for a in reply.answers if a.key != NO_KEY}


async def _ask(llm: AnswerLLM, prompt: str) -> str:
    try:
        with prompt_scope(_PROMPT.sha256):
            response = await llm.complete(prompt, max_output_tokens=MAX_OUTPUT_TOKENS)
    except LLMCapReachedError as error:
        raise LlmTierError(Failure.BUDGET, "the per-run LLM call or cost cap is reached") from error
    except LLMDisabledError as error:
        # The drafting client turns a consent refusal or a blocked redaction gate into this.
        raise LlmTierError(Failure.POLICY, str(error)) from error
    except LLMProviderError as error:
        raise LlmTierError(Failure.TRANSIENT, f"the model call failed ({error})") from error
    except LLMError as error:
        raise LlmTierError(
            Failure.ERROR, f"the model call failed ({type(error).__name__})"
        ) from error
    return response.text


def _mapper_for(llm: AnswerLLM) -> UnmappedMapper:
    """The planner's extra mapper around the gated client `plan_job` built."""
    if not llm.enabled:
        raise LlmTierError(Failure.NOT_AUTOMATABLE, _UNAVAILABLE)

    async def choose(fields: Sequence[FormField], keys: Sequence[str]) -> Mapping[str, str]:
        offered = [key for key in keys if key not in USER_FACT_KEYS]
        prompt, aliases = build_prompt(fields, offered)
        if not aliases or not offered:
            return {}
        chosen = validate_reply(await _ask(llm, prompt), aliases, offered)
        logger.info(
            "tier2_fields_mapped",
            extra={"asked": len(aliases), "mapped": len(chosen), "prompt_sha256": _PROMPT.sha256},
        )
        return chosen

    return choose


def _failed(job_id: str, failure: Failure, detail: str) -> TierEvent:
    logger.info("tier2_failed", extra={"job_id": job_id, "failure": failure.value})
    return TierEvent(
        job_id=job_id,
        tier=Tier.LLM,
        outcome=Outcome.FAILED,
        failure=failure,
        detail=detail[:DETAIL_CHARS],
    )


class LlmTier:
    """Tier 2: the tier 1 plan plus model-chosen profile keys for the fields the rules left."""

    tier = Tier.LLM

    async def attempt(self, ctx: service.ApplyContext, job_id: str) -> TierEvent:
        if ctx.settings.llm.provider == "none":
            return _failed(job_id, Failure.NOT_AUTOMATABLE, _NO_PROVIDER)
        try:
            outcome = await service.plan_job(ctx, job_id, mapper_for=_mapper_for)
        except LlmTierError as error:
            return _failed(job_id, error.failure, str(error))
        except (OdysseanError, ConsentRefusedError) as error:
            return _failed(job_id, failure_of(error), str(error))
        plan = outcome.result.plan
        if plan is not None:
            return TierEvent(
                job_id=job_id,
                tier=self.tier,
                outcome=Outcome.PLANNED,
                application_id=plan.application_id,
            )
        blockers = outcome.result.blockers
        failure = next((BLOCKERS[b.code] for b in blockers if b.code in BLOCKERS), Failure.ERROR)
        return _failed(job_id, failure, "; ".join(service.describe_blockers(blockers)))
