"""FR-19 (AC-19), C53: weighted ESCO skill coverage and the documented fusion formula."""

import pytest
from pydantic import ValidationError

from odyssean.config.settings import MatchingSettings
from odyssean.domain.job import Skill
from odyssean.match.coverage import (
    CoverageWeights,
    coverage_score,
    fuse_scores,
    fusion_manifest,
    profile_skill_keys,
    skill_key,
)
from odyssean.profile.models import ScoringSkill, ScoringView

A, B, C, D = (f"http://data.europa.eu/esco/skill/{x}" for x in "abcd")


def test_two_thirds_essential_and_weights_in_manifest() -> None:
    """AC-19: essential {A,B,C} with profile {A,B} gives 2/3; the manifest lists the weights."""
    weights = CoverageWeights()
    result = coverage_score(essential=[A, B, C], optional=[], have={A, B}, weights=weights)
    assert result.essential_coverage == pytest.approx(2 / 3)
    assert result.score == pytest.approx(2 / 3)
    manifest = fusion_manifest(weights)
    assert manifest["weights"] == {
        "essential": weights.essential,
        "optional": weights.optional,
        "rerank": weights.rerank,
        "coverage": weights.coverage,
    }
    assert "formula" in manifest


def test_changing_a_weight_changes_the_score_reproducibly() -> None:
    """AC-19: a configured weight moves the score, and the same weights give the same score."""
    args = {"essential": [A, B], "optional": [C, D], "have": {A, C}}
    base = coverage_score(**args, weights=CoverageWeights(essential=3.0, optional=1.0))
    heavier = coverage_score(**args, weights=CoverageWeights(essential=1.0, optional=3.0))
    assert base.score == pytest.approx((3 * 0.5 + 1 * 0.5) / 4)
    assert heavier.score == pytest.approx(0.5)
    again = coverage_score(**args, weights=CoverageWeights(essential=3.0, optional=1.0))
    assert again == base


def test_weights_come_from_matching_settings() -> None:
    weights = CoverageWeights.from_settings(MatchingSettings(coverage_optional_weight=0.5))
    assert weights.optional == 0.5
    assert weights.essential == MatchingSettings().coverage_essential_weight


def test_empty_class_is_excluded_not_counted_as_zero_or_full() -> None:
    only_optional = coverage_score(
        essential=[], optional=[A, B], have={A}, weights=CoverageWeights()
    )
    assert only_optional.score == pytest.approx(0.5)
    assert only_optional.applicable
    none = coverage_score(essential=[], optional=[], have={A}, weights=CoverageWeights())
    assert not none.applicable
    assert none.score == 0.0


def test_duplicates_in_requirements_count_once() -> None:
    result = coverage_score(essential=[A, A, B], optional=[], have={A}, weights=CoverageWeights())
    assert result.essential_coverage == pytest.approx(0.5)


def test_skill_without_esco_uri_keys_on_casefolded_label() -> None:
    assert skill_key(Skill(label="Rust")) == skill_key(Skill(label=" rust "))
    assert skill_key(Skill(label="x", esco_uri=A)) == A


def test_profile_skill_keys_read_the_scoring_view_only() -> None:
    view = ScoringView(
        skills=[
            ScoringSkill(
                skill=Skill(label="PyTorch", esco_uri=A),
                method="alias",
                confidence=0.9,
                strength="evidenced",
            )
        ]
    )
    assert profile_skill_keys(view) == frozenset({A})


def test_fusion_blends_rerank_and_coverage_and_falls_back_without_coverage() -> None:
    weights = CoverageWeights(rerank=3.0, coverage=1.0)
    covered = coverage_score(essential=[A], optional=[], have={A}, weights=weights)
    assert fuse_scores(0.5, covered, weights) == pytest.approx((3 * 0.5 + 1 * 1.0) / 4)
    nothing = coverage_score(essential=[], optional=[], have=set(), weights=weights)
    assert fuse_scores(0.5, nothing, weights) == 0.5


def test_weights_validated() -> None:
    with pytest.raises(ValidationError):
        CoverageWeights(essential=-1.0)
    with pytest.raises(ValidationError):
        CoverageWeights(essential=0.0, optional=0.0)
    with pytest.raises(ValidationError):
        CoverageWeights(rerank=0.0, coverage=0.0)
