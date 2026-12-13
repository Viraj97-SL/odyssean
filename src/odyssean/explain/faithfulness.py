"""Faithfulness check for explanations and gaps (FR-25, C60).

Runs before anything is shown. A claim is kept only if every span it cites resolves to the same
text in the stored job or CV text, every ESCO ID it cites exists in the matching skill set (the
job's skills for a gap; the job's and the CV view's for a matched skill), and no redacted
identifier appears in its wording. Failing claims are dropped, never repaired, and counted so the
run can report `explanation_claims_dropped`. Alignment rows and filter names are built from
structured preferences and carry no spans, so they pass through unchanged.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from pydantic import BaseModel, ConfigDict

from odyssean.domain.job import Job
from odyssean.explain.explanation import Claim, Explanation
from odyssean.explain.gaps import UNLINKED, Gap
from odyssean.profile.models import ScoringView, SourceSpan


class FaithfulnessResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    explanation: Explanation
    gaps: list[Gap]
    dropped: int


def span_resolves(span: SourceSpan | None, text: str) -> bool:
    """True when `span` is absent, or its offsets lie in `text` and its quote matches there."""
    if span is None:
        return True
    return span.end <= len(text) and text[span.start : span.end] == span.quote


def _has_identifier(wording: str, forbidden: Collection[str]) -> bool:
    folded = wording.casefold()
    return any(item and item in folded for item in forbidden)


def _claim_ok(
    claim: Claim,
    *,
    job_text: str,
    cv_text: str,
    job_uris: Collection[str],
    cv_uris: Collection[str],
    forbidden: Collection[str],
) -> bool:
    if _has_identifier(claim.text, forbidden):
        return False
    if claim.esco_uri is not None and (
        claim.esco_uri not in job_uris or claim.esco_uri not in cv_uris
    ):
        return False
    return span_resolves(claim.cv_evidence, cv_text) and span_resolves(claim.job_evidence, job_text)


def _gap_ok(
    gap: Gap, *, job_text: str, job_uris: Collection[str], forbidden: Collection[str]
) -> bool:
    if _has_identifier(gap.text, forbidden) or _has_identifier(gap.label, forbidden):
        return False
    if gap.esco_id != UNLINKED and gap.esco_id not in job_uris:
        return False
    return span_resolves(gap.job_evidence, job_text)


def check_faithfulness(
    explanation: Explanation,
    gaps: Sequence[Gap],
    *,
    job: Job,
    cv_text: str,
    view: ScoringView,
    forbidden: Sequence[str] = (),
) -> FaithfulnessResult:
    """Keep the claims and gaps that resolve; count the rest as dropped."""
    job_text = job.description_text
    job_uris = {s.esco_uri for s in job.skills if s.esco_uri}
    cv_uris = {s.skill.esco_uri for s in view.skills if s.skill.esco_uri}
    banned = [item.casefold() for item in forbidden]
    kept_claims = [
        c
        for c in explanation.matched_skills
        if _claim_ok(
            c,
            job_text=job_text,
            cv_text=cv_text,
            job_uris=job_uris,
            cv_uris=cv_uris,
            forbidden=banned,
        )
    ]
    kept_gaps = [
        g for g in gaps if _gap_ok(g, job_text=job_text, job_uris=job_uris, forbidden=banned)
    ]
    dropped = (len(explanation.matched_skills) - len(kept_claims)) + (len(gaps) - len(kept_gaps))
    return FaithfulnessResult(
        explanation=explanation.model_copy(update={"matched_skills": kept_claims}),
        gaps=kept_gaps,
        dropped=dropped,
    )
