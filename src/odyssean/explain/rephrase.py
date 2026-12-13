"""Optional LLM rephrase of the structured explanation (FR-23, FR-25, FR-28, C61).

Off by default (`matching.llm_rephrase_enabled`). The structure from C58 and C59 is the source of
truth and is always kept: the model only returns new wording for items identified by id, and the
spans, ESCO IDs, statuses and filters are copied from the original, never from the model. The
reworded set is used only if it covers exactly the ids it was given, no item adds a fact
(`explain.fact_guard`), and the rebuilt explanation passes the C60 faithfulness check with
nothing dropped. Otherwise (or when the call is skipped, blocked or invalid) the structured text
is returned unchanged. Item text is derived from a posting, so it travels in a fenced block.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.job import Job
from odyssean.explain.explanation import Explanation
from odyssean.explain.fact_guard import adds_facts
from odyssean.explain.faithfulness import check_faithfulness
from odyssean.explain.gaps import Gap
from odyssean.llm.structured import StructuredOutputError, parse_structured
from odyssean.privacy.call import CallStatus, guarded_complete
from odyssean.privacy.fence import SECURITY_NOTICE, data_block
from odyssean.privacy.llm import GatedLLMClient
from odyssean.profile.models import ScoringView

MAX_TEXT_CHARS: Final = 400
MAX_ITEMS: Final = 100
MAX_OUTPUT_TOKENS: Final = 2000
SCHEMA_REASON: Final = "LLM output did not match the schema"
FACTS_REASON: Final = "rephrased text added facts that are not in the structure"
CHECK_REASON: Final = "rephrased text failed the faithfulness check"
_PROMPT: Final = (
    "Reword each item in plain, friendly English for a job seeker. Keep every fact and add "
    "none: no new skills, numbers, employers or claims. A skill that is not evidenced in the "
    "CV must never be described as missing or lacking.\n{notice}\n"
    'Answer with one JSON object and nothing else: {{"items": [{{"id": <the same id>, '
    '"text": <the reworded text>}}]}} with exactly the ids you were given.\n\n{data}\n'
)


class _Item(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)


class Rewording(BaseModel):
    """The only shape the model may answer with."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: list[_Item] = Field(max_length=MAX_ITEMS)


@dataclass(frozen=True)
class RephraseResult:
    """The explanation to show: reworded if `rephrased`, else exactly the structured input."""

    explanation: Explanation
    gaps: list[Gap]
    rephrased: bool
    status: CallStatus
    reason: str | None = None


def structured_texts(explanation: Explanation, gaps: Sequence[Gap]) -> dict[str, str]:
    """The wording of every item, keyed by id (`claim-0`, `gap-0`, `alignment-0`)."""
    texts = {f"claim-{i}": c.text for i, c in enumerate(explanation.matched_skills)}
    texts |= {f"gap-{i}": g.text for i, g in enumerate(gaps)}
    texts |= {f"alignment-{i}": a.detail for i, a in enumerate(explanation.alignment)}
    return texts


def _apply(
    explanation: Explanation, gaps: Sequence[Gap], texts: dict[str, str]
) -> tuple[Explanation, list[Gap]]:
    """Copy the structure with only the wording replaced."""
    claims = [
        c.model_copy(update={"text": texts[f"claim-{i}"]})
        for i, c in enumerate(explanation.matched_skills)
    ]
    alignment = [
        a.model_copy(update={"detail": texts[f"alignment-{i}"]})
        for i, a in enumerate(explanation.alignment)
    ]
    new_gaps = [g.model_copy(update={"text": texts[f"gap-{i}"]}) for i, g in enumerate(gaps)]
    return explanation.model_copy(update={"matched_skills": claims, "alignment": alignment}), (
        new_gaps
    )


def _fallback(
    explanation: Explanation, gaps: Sequence[Gap], status: CallStatus, reason: str | None
) -> RephraseResult:
    return RephraseResult(explanation, list(gaps), False, status, reason)


def _reworded(original: dict[str, str], answer: Rewording) -> dict[str, str] | None:
    """The new wording by id, or None unless it covers exactly the original ids once each."""
    texts = {item.id: item.text for item in answer.items}
    if len(texts) != len(answer.items) or texts.keys() != original.keys():
        return None
    return texts


async def rephrase(
    explanation: Explanation,
    gaps: Sequence[Gap],
    client: GatedLLMClient,
    *,
    job: Job,
    cv_text: str,
    view: ScoringView,
    forbidden: Sequence[str] = (),
) -> RephraseResult:
    """Reworded `explanation` and `gaps`, or the structured text if anything is off."""
    original = structured_texts(explanation, gaps)
    if not original:
        return _fallback(explanation, gaps, "skipped", "nothing to rephrase")
    prompt = _PROMPT.format(notice=SECURITY_NOTICE, data=data_block({"items": original}))
    call = await guarded_complete(client, prompt, max_output_tokens=MAX_OUTPUT_TOKENS)
    if call.text is None:
        return _fallback(explanation, gaps, call.status, call.reason)
    try:
        texts = _reworded(original, parse_structured(call.text, Rewording))
    except StructuredOutputError:
        texts = None
    if texts is None:
        return _fallback(explanation, gaps, "degraded", SCHEMA_REASON)
    if any(adds_facts(original[i], texts[i], is_gap=i.startswith("gap-")) for i in original):
        return _fallback(explanation, gaps, "degraded", FACTS_REASON)
    new_explanation, new_gaps = _apply(explanation, gaps, texts)
    checked = check_faithfulness(
        new_explanation, new_gaps, job=job, cv_text=cv_text, view=view, forbidden=forbidden
    )
    if checked.dropped:
        return _fallback(explanation, gaps, "degraded", CHECK_REASON)
    return RephraseResult(checked.explanation, checked.gaps, True, "ok")
