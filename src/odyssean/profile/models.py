"""Profile models (FR-3, FR-5, FR-26; SPEC-002 section 8.1).

`CandidateProfile` is the full local record and the contract SPEC-003 reads. `ScoringView` is the
only thing a scoring stage may receive: a separate model with `extra="forbid"` that has no field
for identity, contact details, protected attributes or `user_facts`, and no raw CV quotes.
"""

from __future__ import annotations

import re
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from odyssean.domain.job import Seniority, Skill, WorkModel

SCHEMA_VERSION: Final = 1
_MONTH: Final = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

Provenance = Literal["parsed", "user_edited", "user_asserted"]
SkillMethod = Literal["alias", "bi_encoder", "llm", "user"]
SkillStrength = Literal["listed", "evidenced"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _month(value: str) -> str:
    if not _MONTH.match(value):
        raise ValueError("month must look like YYYY-MM")
    return value


Month = Annotated[str, AfterValidator(_month)]


class _Model(BaseModel):
    """Base: immutable, unknown fields rejected, every model carries its schema version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = SCHEMA_VERSION


class SourceSpan(_Model):
    """Where a parsed string came from: offsets into the normalised extracted text (FR-4)."""

    page: int | None = Field(default=None, ge=1)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    quote: str = Field(min_length=1)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be greater than start")
        return self


class ProfileSkill(_Model):
    """A skill with the evidence for it; composes the same `Skill` the jobs use (FR-13)."""

    skill: Skill
    method: SkillMethod
    confidence: float = Field(ge=0, le=1)
    evidence: list[SourceSpan] = Field(default_factory=list)
    strength: SkillStrength
    provenance: Provenance
    # Derived from the dates of the roles that mention the skill (FR-14). `last_year` is None for
    # a role still running, so a parse does not change with the calendar.
    first_year: int | None = Field(default=None, ge=1900, le=2100)
    last_year: int | None = Field(default=None, ge=1900, le=2100)


class _Dated(_Model):
    start: Month
    end: Month | None = None

    @model_validator(mode="after")
    def _not_backwards(self) -> Self:
        if self.end is not None and self.end < self.start:
            raise ValueError("end month is before start month")
        return self


class Role(_Dated):
    employer: Text
    title: Text
    description: str | None = None
    spans: list[SourceSpan] = Field(default_factory=list)
    provenance: Provenance


class Education(_Model):
    institution: Text
    degree: str | None = None
    start_year: int | None = Field(default=None, ge=1900, le=2100)
    end_year: int | None = Field(default=None, ge=1900, le=2100)
    spans: list[SourceSpan] = Field(default_factory=list)
    provenance: Provenance


class Project(_Model):
    name: Text
    description: str | None = None
    spans: list[SourceSpan] = Field(default_factory=list)
    provenance: Provenance


class Preferences(_Model):
    """Filters only: nothing here is scored."""

    locations: list[str] = Field(default_factory=list)
    work_models: list[WorkModel] = Field(default_factory=list)
    salary_floor_gbp: int | None = Field(default=None, ge=0)
    seniority_min: Seniority | None = None
    seniority_max: Seniority | None = None
    needs_sponsorship: bool | None = None
    dismissed_job_ids: list[str] = Field(default_factory=list)


class UserFacts(_Model):
    """User-entered only; never scored, never in a prompt, read by SPEC-003 alone (FR-5)."""

    right_to_work: str | None = None
    notice_period: str | None = None
    # The rest of the SPEC-003 FR-18 categories. One field per sensitive-category id, so the apply
    # mapper reads `getattr(facts, category)`. Values are the user's own words, never parsed.
    sponsorship: str | None = None
    security_clearance: str | None = None
    criminal_record: str | None = None
    disability: str | None = None
    gender: str | None = None
    ethnicity: str | None = None
    sexual_orientation: str | None = None
    religion: str | None = None
    veteran_status: str | None = None
    age: str | None = None
    salary_expectation: str | None = None
    data_processing_consent: str | None = None
    accuracy_declaration: str | None = None


class Identity(_Model):
    """Local only; never part of a `ScoringView`."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    postcode: str | None = None
    linkedin: str | None = None


class ParseReport(_Model):
    """What the parser did, with counts and warnings (FR-4)."""

    fields_extracted: int = Field(default=0, ge=0)
    unverified_dropped: int = Field(default=0, ge=0)
    protected_dropped: int = Field(default=0, ge=0)
    page_count: int | None = Field(default=None, ge=0)
    char_count: int | None = Field(default=None, ge=0)
    language: str | None = None
    warnings: list[str] = Field(default_factory=list)


class CandidateProfile(_Model):
    """The full local profile (spec 8.1)."""

    profile_id: Text
    parse_method: Text
    source_file_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    identity: Identity = Field(default_factory=Identity)
    summary: str | None = None
    roles: list[Role] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    skills: list[ProfileSkill] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    preferences: Preferences = Field(default_factory=Preferences)
    user_facts: UserFacts = Field(default_factory=UserFacts)
    parse_report: ParseReport = Field(default_factory=ParseReport)
    # Keys of parsed items the user removed ("skill:sql"); a removal leaves nothing to tag, so
    # this is what lets a re-parse notice that the profile was edited (FR-6, C29).
    user_removed: list[str] = Field(default_factory=list)


class ScoringSkill(_Model):
    """A skill as scoring sees it: no evidence quotes, which are raw CV text."""

    skill: Skill
    method: SkillMethod
    confidence: float = Field(ge=0, le=1)
    strength: SkillStrength


class RedactedRole(_Dated):
    """A role whose free text has passed redaction (FR-26)."""

    employer: Text
    title: Text
    description: str | None = None


class RedactedEducation(_Model):
    """Institution and degree only: years are an age proxy and are left out (FR-5, FR-27)."""

    institution: Text
    degree: str | None = None


class ScoringView(_Model):
    """The only input to ranking stages (FR-26); built by `profile.scoring_view` (C46)."""

    summary: str | None = None
    roles: list[RedactedRole] = Field(default_factory=list)
    skills: list[ScoringSkill] = Field(default_factory=list)
    education: list[RedactedEducation] = Field(default_factory=list)
    preferences: Preferences = Field(default_factory=Preferences)
