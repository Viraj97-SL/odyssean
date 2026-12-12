"""FR-13 (AC-13): CV skills and job skills go through the same mapping function."""

from atalanta.cv.skill_map import map_cv_skills, map_cv_text
from atalanta.enrich.skills import extract_skills

LISTED = ["PyTorch", "scikit-learn", "LLMs", "MLOps", "FooBarDB"]


def test_ac13_known_mapped_unknown_kept_with_null_uri() -> None:
    """AC-13: unknown 'FooBarDB' is kept as free text with esco_uri None, not discarded."""
    mapped = {p.skill.label: p for p in map_cv_skills(LISTED)}
    assert "PyTorch" in mapped
    assert mapped["PyTorch"].skill.alias == "pytorch"
    assert mapped["PyTorch"].method == "alias"
    assert mapped["PyTorch"].confidence == 1.0
    unknown = mapped["FooBarDB"]
    assert unknown.skill.esco_uri is None
    assert unknown.skill.alias is None
    assert unknown.confidence == 0.0


def test_ac13_same_canonical_id_for_cv_and_job() -> None:
    """AC-13: the job text and the CV label give the identical canonical skill."""
    job_skills = {s.label: s for s in extract_skills("Build models in PyTorch and MLOps")}
    cv_skills = {p.skill.label: p.skill for p in map_cv_skills(["PyTorch", "MLOps"])}
    assert cv_skills["PyTorch"] == job_skills["PyTorch"]
    assert cv_skills["MLOps"] == job_skills["MLOps"]


def test_aliases_collapse_to_one_canonical_skill() -> None:
    mapped = map_cv_skills(["PyTorch", "pytorch", "  PYTORCH "])
    assert [p.skill.label for p in mapped] == ["PyTorch"]


def test_blank_labels_skipped_and_order_preserved() -> None:
    mapped = map_cv_skills(["", "  ", "MLOps", "FooBarDB", "PyTorch"])
    assert [p.skill.label for p in mapped] == ["MLOps", "FooBarDB", "PyTorch"]


def test_partial_label_match_has_lower_confidence() -> None:
    (mapped,) = map_cv_skills(["PyTorch (advanced)"])
    assert mapped.skill.label == "PyTorch"
    assert 0 < mapped.confidence < 1.0


def test_default_strength_listed_and_provenance_parsed() -> None:
    (mapped,) = map_cv_skills(["PyTorch"])
    assert mapped.strength == "listed"
    assert mapped.provenance == "parsed"


def test_user_provenance_passes_through() -> None:
    (mapped,) = map_cv_skills(["PyTorch"], provenance="user_asserted", method_override="user")
    assert mapped.provenance == "user_asserted"
    assert mapped.method == "user"


def test_free_text_uses_same_extractor() -> None:
    text = "Trained models with PyTorch and shipped MLOps pipelines."
    mapped = map_cv_text(text)
    assert [p.skill for p in mapped] == extract_skills(text)
    assert all(p.confidence == 1.0 for p in mapped)


def test_overlong_label_is_truncated_not_dropped() -> None:
    (mapped,) = map_cv_skills(["x" * 500])
    assert len(mapped.skill.label) <= 100
