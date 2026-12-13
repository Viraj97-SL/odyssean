"""Skill-coverage score and fusion with the reranker score (FR-19, AC-19, C53).

Coverage is the share of a posting's skills the profile evidences, keyed by ESCO URI (a skill
with no URI falls back to its case-folded label so unlinked skills still count). Essential and
optional skills are scored separately and combined by configurable weights; a class with no
skills is left out of the average rather than counted as zero or full. The final score blends
the (0 to 1) reranker score and coverage with the fusion weights. `fusion_manifest` returns the
formula and every weight for the run manifest. Pure, deterministic, no model needed.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from odyssean.config.settings import MatchingSettings
from odyssean.domain.job import Job, Skill
from odyssean.profile.models import ScoringView
from odyssean.profile.scoring_view import scoring_stage

FORMULA: Final = (
    "coverage = (essential*E + optional*O) / (E + O) over the non-empty classes; "
    "final = (rerank*R + coverage*C) / (R + C), or rerank alone when the posting has no skills"
)


class CoverageWeights(BaseModel):
    """Class weights (E, O) and fusion weights (R, C); each pair must not both be zero."""

    model_config = ConfigDict(frozen=True)

    essential: float = Field(default=2.0, ge=0)
    optional: float = Field(default=1.0, ge=0)
    rerank: float = Field(default=0.7, ge=0)
    coverage: float = Field(default=0.3, ge=0)

    @model_validator(mode="after")
    def _pairs_not_zero(self) -> Self:
        if self.essential + self.optional == 0:
            raise ValueError("essential and optional weights cannot both be zero")
        if self.rerank + self.coverage == 0:
            raise ValueError("rerank and coverage weights cannot both be zero")
        return self

    @classmethod
    def from_settings(cls, settings: MatchingSettings) -> CoverageWeights:
        return cls(
            essential=settings.coverage_essential_weight,
            optional=settings.coverage_optional_weight,
            rerank=settings.fusion_rerank_weight,
            coverage=settings.fusion_coverage_weight,
        )


@dataclass(frozen=True)
class SkillCoverage:
    """Coverage fractions; `applicable` is false when the posting lists no skills."""

    essential_coverage: float
    optional_coverage: float
    score: float
    applicable: bool
    essential_total: int
    optional_total: int


def skill_key(skill: Skill) -> str:
    """ESCO URI when linked, otherwise the case-folded label."""
    return skill.esco_uri or f"label:{skill.label.strip().casefold()}"


@scoring_stage
def profile_skill_keys(view: ScoringView) -> frozenset[str]:
    """Keys of the skills the redacted view evidences or lists."""
    return frozenset(skill_key(item.skill) for item in view.skills)


def requirements_from_job(posting: Job) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(essential, optional) keys of a posting.

    The job schema does not mark skills as essential or optional yet, so every posting skill is
    treated as essential until enrichment records the distinction.
    """
    return tuple(skill_key(skill) for skill in posting.skills), ()


def _fraction(required: Iterable[str], have: Collection[str]) -> tuple[float, int]:
    unique = set(required)
    if not unique:
        return 0.0, 0
    return len(unique & set(have)) / len(unique), len(unique)


def coverage_score(
    *,
    essential: Iterable[str],
    optional: Iterable[str],
    have: Collection[str],
    weights: CoverageWeights,
) -> SkillCoverage:
    """Weighted coverage of the required skills by the profile's skills."""
    e_frac, e_total = _fraction(essential, have)
    o_frac, o_total = _fraction(optional, have)
    parts = [
        (w, f)
        for w, f, n in ((weights.essential, e_frac, e_total), (weights.optional, o_frac, o_total))
        if n
    ]
    weight_sum = sum(w for w, _ in parts)
    if not parts or weight_sum == 0:
        return SkillCoverage(e_frac, o_frac, 0.0, bool(parts), e_total, o_total)
    score = sum(w * f for w, f in parts) / weight_sum
    return SkillCoverage(e_frac, o_frac, score, True, e_total, o_total)


def fuse_scores(rerank_score: float, coverage: SkillCoverage, weights: CoverageWeights) -> float:
    """Blend the reranker score (0 to 1) with coverage; rerank alone when coverage is n/a."""
    if not coverage.applicable:
        return rerank_score
    total = weights.rerank + weights.coverage
    return (weights.rerank * rerank_score + weights.coverage * coverage.score) / total


def fusion_manifest(weights: CoverageWeights) -> dict[str, Any]:
    """The formula and weights as written to the run manifest (FR-19)."""
    return {
        "formula": FORMULA,
        "weights": {
            "essential": weights.essential,
            "optional": weights.optional,
            "rerank": weights.rerank,
            "coverage": weights.coverage,
        },
    }
