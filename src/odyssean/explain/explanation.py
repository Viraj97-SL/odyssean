"""Structured explanation of one match (FR-23, C58).

Built only from structured data: the redacted `ScoringView`, the `Job`, and evidence spans. It
lists the skills the CV and the posting share (ESCO URI or label key, label, a span in the CV
and a span in the posting) and how the posting lines up with the user's filters on seniority,
location, work model and salary. No model is involved; an LLM may later rephrase these fixed
facts (C61) but this structure is always kept. Spans point into the stored texts so the
faithfulness check (C60) can resolve every one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.job import Job, Seniority, WorkModel
from odyssean.match.coverage import profile_skill_keys, skill_key
from odyssean.match.filters import SENIORITY_ORDER
from odyssean.profile.models import CandidateProfile, Preferences, ScoringView, SourceSpan

Dimension = Literal["seniority", "location", "work_model", "salary"]
AlignmentStatus = Literal["aligned", "not_aligned", "unknown"]
_WORD_EDGE: Final = r"[\w+#]"


class Claim(BaseModel):
    """One checkable statement with the spans that support it (spec 8.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    esco_uri: str | None = None
    cv_evidence: SourceSpan | None = None
    job_evidence: SourceSpan | None = None


class Alignment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dimension: Dimension
    status: AlignmentStatus
    detail: str


class Explanation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    matched_skills: list[Claim] = Field(default_factory=list)
    alignment: list[Alignment] = Field(default_factory=list)
    applied_filters: list[str] = Field(default_factory=list)


def find_span(text: str, term: str) -> SourceSpan | None:
    """The first whole-word, case-insensitive occurrence of `term` in `text`, as a span."""
    if not term.strip():
        return None
    pattern = re.compile(rf"(?<!{_WORD_EDGE}){re.escape(term)}(?!{_WORD_EDGE})", re.IGNORECASE)
    found = pattern.search(text)
    if found is None:
        return None
    return SourceSpan(start=found.start(), end=found.end(), quote=found.group(0))


def cv_spans_from_profile(profile: CandidateProfile) -> dict[str, SourceSpan]:
    """The first evidence span of each profile skill by key (none: left out)."""
    spans: dict[str, SourceSpan] = {}
    for item in profile.skills:
        if item.evidence:
            spans.setdefault(skill_key(item.skill), item.evidence[0])
    return spans


def posting_span(posting: Job, label: str, alias: str | None) -> SourceSpan | None:
    """Where the posting text mentions the skill: its alias first, then its label."""
    for term in (alias, label):
        if term and (span := find_span(posting.description_text, term)):
            return span
    return None


def _matched_skills(
    view: ScoringView, posting: Job, cv_spans: Mapping[str, SourceSpan]
) -> list[Claim]:
    have = profile_skill_keys(view)
    seen: set[str] = set()
    claims: list[Claim] = []
    for skill in posting.skills:
        key = skill_key(skill)
        if key not in have or key in seen:
            continue
        seen.add(key)
        claims.append(
            Claim(
                text=f"{skill.label} is in your CV and in the posting",
                esco_uri=skill.esco_uri,
                cv_evidence=cv_spans.get(key),
                job_evidence=posting_span(posting, skill.label, skill.alias),
            )
        )
    return claims


def _rank(seniority: Seniority) -> int | None:
    return SENIORITY_ORDER.index(seniority) if seniority in SENIORITY_ORDER else None


def _seniority(prefs: Preferences, posting: Job) -> Alignment:
    rank = _rank(posting.seniority)
    low, high = prefs.seniority_min, prefs.seniority_max
    if low is None and high is None:
        return Alignment(dimension="seniority", status="unknown", detail="no seniority preference")
    if rank is None:
        return Alignment(
            dimension="seniority", status="unknown", detail="posting seniority unknown"
        )
    lo = _rank(low) if low else None
    hi = _rank(high) if high else None
    inside = (lo is None or rank >= lo) and (hi is None or rank <= hi)
    wanted = f"{low.value if low else 'any'} to {high.value if high else 'any'}"
    return Alignment(
        dimension="seniority",
        status="aligned" if inside else "not_aligned",
        detail=f"posting is {posting.seniority.value}; you asked for {wanted}",
    )


def _location(prefs: Preferences, posting: Job) -> Alignment:
    if posting.work_model is WorkModel.REMOTE:
        return Alignment(dimension="location", status="aligned", detail="posting is remote")
    if not prefs.locations:
        return Alignment(dimension="location", status="unknown", detail="no location preference")
    place = " ".join(p for p in (posting.city, posting.region, posting.location_raw) if p)
    inside = any(wanted.casefold() in place.casefold() for wanted in prefs.locations)
    return Alignment(
        dimension="location",
        status="aligned" if inside else "not_aligned",
        detail=f"posting location is {posting.location_raw}; you asked for "
        + ", ".join(prefs.locations),
    )


def _work_model(prefs: Preferences, posting: Job) -> Alignment:
    if not prefs.work_models:
        return Alignment(
            dimension="work_model", status="unknown", detail="no work-model preference"
        )
    if posting.work_model is WorkModel.UNKNOWN:
        return Alignment(dimension="work_model", status="unknown", detail="work model not stated")
    inside = posting.work_model in prefs.work_models
    return Alignment(
        dimension="work_model",
        status="aligned" if inside else "not_aligned",
        detail=f"posting is {posting.work_model.value}; you asked for "
        + ", ".join(m.value for m in prefs.work_models),
    )


def _salary(prefs: Preferences, posting: Job) -> Alignment:
    floor = prefs.salary_floor_gbp
    top: Decimal | None = posting.salary_annual_gbp_max or posting.salary_annual_gbp_min
    if floor is None:
        return Alignment(dimension="salary", status="unknown", detail="no salary floor set")
    if top is None:
        return Alignment(dimension="salary", status="unknown", detail="posting states no salary")
    return Alignment(
        dimension="salary",
        status="aligned" if top >= floor else "not_aligned",
        detail=f"posting pays up to {top:.0f} GBP a year; your floor is {floor}",
    )


def build_explanation(
    view: ScoringView,
    posting: Job,
    *,
    cv_spans: Mapping[str, SourceSpan] | None = None,
    applied_filters: Sequence[str] = (),
) -> Explanation:
    """Deterministic explanation of why `posting` matches the redacted `view`."""
    prefs = view.preferences
    return Explanation(
        matched_skills=_matched_skills(view, posting, cv_spans or {}),
        alignment=[
            _seniority(prefs, posting),
            _location(prefs, posting),
            _work_model(prefs, posting),
            _salary(prefs, posting),
        ],
        applied_filters=list(applied_filters),
    )
