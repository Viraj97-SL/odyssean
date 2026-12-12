"""FR-33, D4, C10: per-persona posting pools whose relevance is known by construction.

Each grade can be re-derived from the posting text and the persona alone (title, skills named),
without the generator, so the labels are hand-checkable. These are sanity items, not silver
labels: C11 grades the same postings with LLM labellers and compares against this truth.
"""

import json
import re
from collections import Counter
from pathlib import Path

from atalanta.metrics.golden import GoldenItem, LabelQuality, Provenance, Split, scan_directory
from atalanta.metrics.match_sanity import (
    ADJACENT_ONLY_GRADE,
    GRADE_COUNTS,
    POOL_SIZE,
    SENIORITY_ORDER,
    differing_files,
    generate_all,
    grade_for,
    pool_items,
    pool_specs,
    render_pool,
)
from atalanta.metrics.personas import PERSONAS, PersonaSpec
from atalanta.metrics.sanity import ROLES, SENIORITY, SKILL_POOL

EVALS_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals"
WRITTEN_TO_CANONICAL = {written: canonical for canonical, written in SKILL_POOL}
STACK = re.compile(r"Our stack: (.+?)\.(?: |$)")


def _load(persona: PersonaSpec) -> list[GoldenItem]:
    path = EVALS_DIR / "match" / "sanity" / f"{persona.persona_id}.jsonl"
    return [GoldenItem.model_validate_json(line) for line in path.read_text("utf-8").splitlines()]


def _skills_in_text(description: str) -> set[str]:
    found = STACK.search(description)
    if not found:
        return set()
    names = re.split(r", | and ", found.group(1))
    return {WRITTEN_TO_CANONICAL[name] for name in names}


def _role_and_seniority(title: str, role_names: dict[str, str]) -> tuple[str, str]:
    for level, template in SENIORITY:
        for key, name in role_names.items():
            if title == template.format(role=name):
                return key, level
    raise AssertionError(f"title not built from a known role: {title}")


def _grade_from_text(persona: PersonaSpec, item: GoldenItem, role_names: dict[str, str]) -> int:
    """Re-derive the grade from what a reader sees: the title and the stack sentence."""
    role, level = _role_and_seniority(item.input["title"], role_names)
    skills = _skills_in_text(item.input["description"])
    gap = abs(SENIORITY_ORDER.index(level) - SENIORITY_ORDER.index(persona.seniority))
    shared = len(skills & set(persona.skills))
    if role == persona.target_role_key:
        if gap == 0 and 3 * shared >= 2 * len(skills):
            return 3
        if gap <= 1 and 3 * shared >= len(skills):
            return 2
        return ADJACENT_ONLY_GRADE
    if role in persona.adjacent_role_keys and 3 * shared >= len(skills):
        return ADJACENT_ONLY_GRADE
    return 0


def _role_names(persona: PersonaSpec) -> dict[str, str]:
    names = dict(ROLES)
    for posting in pool_specs(persona):
        names[posting.spec.role_key] = posting.spec.role_name
    return names


def test_committed_pool_files_equal_the_generator_output() -> None:
    """The set is fixed: a change to the generator must be committed with the files."""
    assert differing_files(EVALS_DIR) == []


def test_generation_is_deterministic() -> None:
    assert generate_all() == generate_all()


def test_each_persona_has_a_full_pool_with_the_planned_grades() -> None:
    """FR-33: 150 postings per persona (three personas) across grades 0 to 3."""
    assert len(PERSONAS) == 3
    for persona in PERSONAS:
        items = pool_items(persona)
        assert len(items) == POOL_SIZE == 150
        assert dict(Counter(i.labels["grade"] for i in items)) == GRADE_COUNTS
        assert len({i.item_id for i in items}) == POOL_SIZE


def test_labels_rederive_from_the_text_alone() -> None:
    """Known by construction: grade follows from title and stack, not from generator state."""
    for persona in PERSONAS:
        names = _role_names(persona)
        for item in _load(persona):
            assert item.labels["grade"] == _grade_from_text(persona, item, names), item.item_id


def test_generator_grade_function_agrees_with_construction() -> None:
    for persona in PERSONAS:
        for posting in pool_specs(persona):
            assert grade_for(persona, posting.spec) == posting.grade, posting.rule


def test_committed_items_are_synthetic_sanity_items() -> None:
    for persona in PERSONAS:
        items = _load(persona)
        assert items == pool_items(persona)
        for item in items:
            assert item.split is Split.SANITY
            assert item.label_quality is LabelQuality.SYNTHETIC_KNOWN
            assert item.provenance is Provenance.SYNTHETIC
            assert item.input["persona_id"] == persona.persona_id


def test_pool_has_near_misses_and_keyword_only_distractors() -> None:
    """Hard cases exist: adjacent roles, seniority gaps and skill matches with the wrong role."""
    for persona in PERSONAS:
        rules = Counter(p.rule for p in pool_specs(persona))
        assert {
            "target_role_exact",
            "target_role_one_level_off",
            "target_role_thin_skills",
            "adjacent_role",
            "target_role_far_seniority",
            "wrong_role_no_skills",
            "wrong_role_keyword_only",
        } <= set(rules)


def test_postings_are_distinct_and_uk_style() -> None:
    for persona in PERSONAS:
        items = pool_items(persona)
        keys = {(i.input["title"], i.input["company"], i.input["description"]) for i in items}
        assert len(keys) == POOL_SIZE
        assert all(i.input["location"] for i in pool_items(persona))


def test_no_personal_data_in_pool_files() -> None:
    assert scan_directory(EVALS_DIR / "match") == []


def test_render_is_canonical_json_lines() -> None:
    text = render_pool(pool_items(PERSONAS[0]))
    assert text.endswith("\n")
    assert "\r" not in text
    assert all(json.loads(line) for line in text.splitlines())
