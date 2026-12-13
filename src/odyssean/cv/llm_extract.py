"""Optional LLM field proposer for parsing (FR-3, FR-28, C40; threats T-05, T-33).

Off by default (`cv.llm_extraction_enabled`). The model is shown the redacted, fenced CV text and
may propose roles, education and skills, each with a verbatim `quote`. A proposal becomes a
field only if (1) the quote is found in the normalised CV text, which gives it a real
`SourceSpan`, (2) the years and skill label it asserts occur in that quote, (3) it passes the
span verifier (C27), which also checks employer, title, institution and degree against the
quote, and (4) nothing it says reads as an instruction to a model. Everything else is dropped
and counted in `ParseReport.unverified_dropped`; the model can add fields the rules missed but
cannot invent one. If the call is refused, fails or answers off-schema, the deterministic
profile is returned unchanged with a `skipped` or `degraded` status.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.cv.offsets import NormalisedText, normalise
from odyssean.cv.protected import drop_protected
from odyssean.cv.skill_map import key_of, map_cv_skills
from odyssean.cv.verify import verify_profile
from odyssean.llm.structured import StructuredOutputError, parse_structured
from odyssean.privacy.call import CallStatus, guarded_complete
from odyssean.privacy.fence import SECURITY_NOTICE, data_block
from odyssean.privacy.injection import detect_injection
from odyssean.privacy.llm import GatedLLMClient
from odyssean.profile.models import (
    CandidateProfile,
    Education,
    Month,
    ProfileSkill,
    Role,
    SourceSpan,
)

MAX_ITEMS: Final = 40
MAX_QUOTE_CHARS: Final = 500
MAX_OUTPUT_TOKENS: Final = 3000
MASKED_LINE: Final = "[line removed: it read as an instruction to a model]"
SCHEMA_REASON: Final = "LLM output did not match the schema"
_DROPPED: Final = "{count} LLM-proposed field(s) were not found in the CV text and were dropped"
_PROMPT: Final = (
    "You extract fields from a CV. List the roles, education entries and skills that the CV text "
    "states explicitly. Every item needs a quote: an exact, contiguous excerpt copied from the "
    "CV text that states it. Do not infer, complete or invent anything. Dates are YYYY-MM and "
    "their years must appear in the quote.\n{notice}\n"
    'Answer with one JSON object and nothing else: {{"roles": [{{"employer", "title", "start", '
    '"end" (or null), "quote"}}], "education": [{{"institution", "degree" (or null), "quote"}}], '
    '"skills": [{{"label", "quote"}}]}}.\n\n{data}\n'
)


class _Quoted(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    quote: str = Field(min_length=1, max_length=MAX_QUOTE_CHARS)


class ProposedRole(_Quoted):
    employer: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    start: Month
    end: Month | None = None


class ProposedEducation(_Quoted):
    institution: str = Field(min_length=1, max_length=200)
    degree: str | None = Field(default=None, max_length=200)


class ProposedSkill(_Quoted):
    label: str = Field(min_length=1, max_length=100)


class Proposal(BaseModel):
    """The only shape the model may answer with."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    roles: list[ProposedRole] = Field(default_factory=list, max_length=MAX_ITEMS)
    education: list[ProposedEducation] = Field(default_factory=list, max_length=MAX_ITEMS)
    skills: list[ProposedSkill] = Field(default_factory=list, max_length=MAX_ITEMS)


@dataclass(frozen=True)
class ExtractionOutcome:
    """The profile (unchanged unless `status` is ok) and why a stage was not ok."""

    profile: CandidateProfile
    status: CallStatus
    reason: str | None = None


@dataclass(frozen=True)
class _Source:
    """The normalised CV text plus the ranges that read as instructions to a model."""

    norm: NormalisedText
    blocked: tuple[range, ...]

    def locate(self, quote: str) -> SourceSpan | None:
        """A span for `quote` at its first occurrence, or None if absent or in a blocked range."""
        wanted = normalise(quote).text
        start = self.norm.text.find(wanted) if wanted else -1
        if start < 0 or detect_injection(wanted):
            return None
        end = start + len(wanted)
        if any(start < r.stop and r.start < end for r in self.blocked):
            return None
        return SourceSpan(start=start, end=end, quote=wanted)


def _source(clean: str) -> tuple[_Source, str]:
    """The source for `clean` and the text to show the model, with instruction lines masked."""
    norm = normalise(clean)
    blocked: list[range] = []
    shown: list[str] = []
    position = 0
    for line in clean.split("\n"):
        end = position + len(line)
        if detect_injection(line):
            blocked.append(range(norm.to_normalised(position), norm.to_normalised(end)))
            line = MASKED_LINE
        shown.append(line)
        position = end + 1
    return _Source(norm, tuple(blocked)), normalise("\n".join(shown)).text


def _clean(*values: str | None) -> bool:
    return not any(v and detect_injection(v) for v in values)


def _role(item: ProposedRole, source: _Source) -> Role | None:
    span = source.locate(item.quote)
    years = [item.start[:4], *([item.end[:4]] if item.end else [])]
    if (
        span is None
        or not _clean(item.employer, item.title)
        or not all(y in span.quote for y in years)
    ):
        return None
    return Role(
        start=item.start,
        end=item.end,
        employer=item.employer,
        title=item.title,
        spans=[span],
        provenance="parsed",
    )


def _education(item: ProposedEducation, source: _Source) -> Education | None:
    span = source.locate(item.quote)
    if span is None or not _clean(item.institution, item.degree):
        return None
    return Education(
        institution=item.institution, degree=item.degree, spans=[span], provenance="parsed"
    )


def _skill(item: ProposedSkill, source: _Source) -> ProfileSkill | None:
    span = source.locate(item.quote)
    if span is None or not _clean(item.label):
        return None
    if normalise(item.label).text.casefold() not in span.quote.casefold():
        return None
    mapped = map_cv_skills([item.label], method_override="llm")
    return mapped[0].model_copy(update={"evidence": [span]}) if mapped else None


def _merge(profile: CandidateProfile, proposal: Proposal, source: _Source) -> CandidateProfile:
    roles = [(item, _role(item, source)) for item in proposal.roles]
    education = [(item, _education(item, source)) for item in proposal.education]
    skills = [(item, _skill(item, source)) for item in proposal.skills]
    unbuilt = sum(built is None for _, built in [*roles, *education, *skills])
    have_roles = {(r.employer.casefold(), r.title.casefold()) for r in profile.roles}
    have_education = {e.institution.casefold() for e in profile.education}
    have_skills = {key_of(s.skill) for s in profile.skills}
    new_roles = [
        r for _, r in roles if r and (r.employer.casefold(), r.title.casefold()) not in have_roles
    ]
    new_education = [
        e for _, e in education if e and e.institution.casefold() not in have_education
    ]
    new_skills = [s for _, s in skills if s and key_of(s.skill) not in have_skills]
    merged = profile.model_copy(
        update={
            "roles": [*profile.roles, *new_roles],
            "education": [*profile.education, *new_education],
            "skills": [*profile.skills, *new_skills],
        }
    )
    checked = verify_profile(merged, source.norm)
    if not unbuilt:
        return checked
    report = checked.parse_report
    update = {
        "unverified_dropped": report.unverified_dropped + unbuilt,
        "warnings": [*report.warnings, _DROPPED.format(count=unbuilt)],
    }
    return checked.model_copy(update={"parse_report": report.model_copy(update=update)})


def build_prompt(basis_text: str) -> str:
    """The proposer prompt: instructions outside, the CV text inside one fenced block."""
    return _PROMPT.format(notice=SECURITY_NOTICE, data=data_block({"cv_text": basis_text}))


async def propose_fields(
    profile: CandidateProfile, text: str, client: GatedLLMClient
) -> ExtractionOutcome:
    """`profile` plus the fields the model proposed and the verifier confirmed in `text`."""
    source, shown = _source(drop_protected(text).text)
    call = await guarded_complete(client, build_prompt(shown), max_output_tokens=MAX_OUTPUT_TOKENS)
    if call.text is None:
        return ExtractionOutcome(profile, call.status, call.reason)
    try:
        proposal = parse_structured(call.text, Proposal)
    except StructuredOutputError:
        return ExtractionOutcome(profile, "degraded", SCHEMA_REASON)
    return ExtractionOutcome(_merge(profile, proposal, source), "ok")
