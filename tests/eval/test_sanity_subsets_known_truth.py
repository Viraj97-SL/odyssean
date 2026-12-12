"""FR-35, TEST_STRATEGY 5.2 step 5: synthetic sanity subsets with ground truth by construction.

The committed files must equal what the generator produces (a fixed set), validate as
`synthetic_known` sanity items, hold no personal data, and have labels that can be re-derived
from the item text without the generator (so they are hand-checkable). The rule-based engine is
run on them as a cross-check of the construction, not as a gate on the engine.
"""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from atalanta.enrich.role_family import classify_role_family
from atalanta.enrich.salary import extract_salary
from atalanta.enrich.seniority import classify_seniority
from atalanta.enrich.skills import extract_skills
from atalanta.enrich.work_model import derive_work_model
from atalanta.metrics.golden import GoldenItem, LabelQuality, Provenance, Split, scan_directory
from atalanta.metrics.sanity import (
    SANITY_FILES,
    attribute_items,
    differing_files,
    generate_all,
    main,
    render_jsonl,
    write_all,
)
from atalanta.normalise.company import normalise_company

EVALS_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals"
MAX_ITEMS_PER_FILE = 30  # small enough to verify by hand
ENGINE_FLOOR = 0.9


def _load(relative: str) -> list[GoldenItem]:
    lines = (EVALS_DIR / relative).read_text(encoding="utf-8").splitlines()
    return [GoldenItem.model_validate_json(line) for line in lines]


def test_committed_sanity_files_equal_the_generator_output() -> None:
    """The set is fixed: a change to the generator must be committed with the files."""
    assert differing_files(EVALS_DIR) == []


def test_generation_is_deterministic() -> None:
    assert generate_all() == generate_all()


@pytest.mark.parametrize("relative", sorted(SANITY_FILES))
def test_items_are_synthetic_known_sanity_items(relative: str) -> None:
    items = _load(relative)
    assert 0 < len(items) <= MAX_ITEMS_PER_FILE
    assert len({i.item_id for i in items}) == len(items)
    for item in items:
        assert item.split is Split.SANITY
        assert item.label_quality is LabelQuality.SYNTHETIC_KNOWN
        assert item.provenance is Provenance.SYNTHETIC
        assert item.adjudicated is False


@pytest.mark.parametrize("stage", sorted({p.split("/")[0] for p in SANITY_FILES}))
def test_sanity_files_carry_no_personal_data(stage: str) -> None:
    """AC-35: no email, phone, profile, handle or contact name in any file of the stage folder."""
    assert scan_directory(EVALS_DIR / stage) == []


def test_render_is_canonical_json_lines() -> None:
    text = render_jsonl(attribute_items(2))
    assert text.endswith("\n")
    assert "\r" not in text
    for line in text.splitlines():
        assert json.loads(line)["split"] == "sanity"


def test_write_all_then_check_passes_and_main_reports_drift(tmp_path: Path) -> None:
    write_all(tmp_path)
    assert differing_files(tmp_path) == []
    assert main(["--check", str(tmp_path)]) == 0
    victim = tmp_path / sorted(SANITY_FILES)[0]
    victim.write_text("{}\n", encoding="utf-8")
    assert differing_files(tmp_path) == [sorted(SANITY_FILES)[0]]
    assert main(["--check", str(tmp_path)]) == 1
    assert main([str(tmp_path)]) == 0
    assert differing_files(tmp_path) == []


# --- attributes: labels re-derived from the text with independent patterns ----------------------

TITLE_LEVEL = (
    (re.compile(r"\bIntern$"), "intern"),
    (re.compile(r"^Junior\b"), "junior"),
    (re.compile(r"^Mid-level\b"), "mid"),
    (re.compile(r"^Senior\b"), "senior"),
    (re.compile(r"^Lead\b"), "lead_plus"),
)
WORK_CUES = (
    ("fully remote", "remote"),
    ("hybrid role", "hybrid"),
    ("on site in", "onsite"),
)
ROLE_WORDS = {
    "Machine Learning Engineer": "ml_engineer",
    "Data Scientist": "data_scientist",
    "AI Engineer": "ai_engineer",
    "Data Engineer": "data_engineer",
    "Research Scientist": "research",
    "MLOps Engineer": "mlops",
    "Data Analyst": "analyst",
}


def _by_reading(item: GoldenItem) -> dict[str, Any]:
    title, text = item.input["title"], item.input["description"]
    pay = re.search(r"£([\d,]+) to £([\d,]+) per year", text)
    return {
        "seniority": next(level for pattern, level in TITLE_LEVEL if pattern.search(title)),
        "work_model": next(model for cue, model in WORK_CUES if cue in text),
        "role_family": next(fam for words, fam in ROLE_WORDS.items() if words in title),
        "salary_min_gbp_year": int(pay.group(1).replace(",", "")) if pay else None,
        "salary_max_gbp_year": int(pay.group(2).replace(",", "")) if pay else None,
        "offers_sponsorship": (
            True
            if "can offer visa sponsorship" in text
            else False
            if "unable to offer visa sponsorship" in text
            else None
        ),
    }


def test_attribute_labels_can_be_read_off_the_text() -> None:
    for item in _load("attributes/sanity/attributes.jsonl"):
        assert _by_reading(item) == item.labels, item.item_id


def test_attribute_set_covers_every_value() -> None:
    labels = [i.labels for i in _load("attributes/sanity/attributes.jsonl")]
    for key, expected in (
        ("seniority", 5),
        ("work_model", 3),
        ("role_family", 7),
        ("offers_sponsorship", 3),
    ):
        counts = Counter(label[key] for label in labels)
        assert len(counts) == expected, key
        assert min(counts.values()) >= 2, (key, counts)
    assert any(label["salary_min_gbp_year"] is None for label in labels)
    assert any(label["salary_min_gbp_year"] for label in labels)


def test_skill_labels_are_the_listed_skills() -> None:
    items = _load("skills/sanity/postings.jsonl")
    assert any(i.labels["skills"] == [] for i in items), "a posting with no skills is included"
    for item in items:
        text = item.input["description"]
        listed = re.search(r"Our stack: (.+?)\.", text)
        written = re.split(r", | and ", listed.group(1)) if listed else []
        assert len(written) == len(item.labels["skills"]), item.item_id


# --- pairs ---------------------------------------------------------------------------------------


def _role(title: str) -> str:
    return next(words for words in ROLE_WORDS if words.lower() in title.lower())


def _level(title: str) -> str:
    cleaned = re.sub(r"\(.*?\)", "", title).strip()
    return next((lvl for pat, lvl in TITLE_LEVEL if pat.search(cleaned.title())), "none")


def _identity(posting: dict[str, str]) -> tuple[str, str, str, str]:
    city = posting["location"].split(",")[0].strip().lower()
    return (
        normalise_company(posting["company"]),
        _role(posting["title"]),
        _level(posting["title"]),
        city,
    )


def test_pair_labels_follow_the_construction_rule() -> None:
    """Duplicate = same employer, role, level and city; every distinct pair differs in one."""
    items = _load("dedup/sanity/pairs.jsonl")
    assert Counter(i.labels["is_duplicate"] for i in items) == {True: 12, False: 12}
    for item in items:
        a, b = _identity(item.input["a"]), _identity(item.input["b"])
        differing = sum(x != y for x, y in zip(a, b, strict=True))
        if item.labels["is_duplicate"]:
            assert differing == 0, (item.item_id, a, b)
            assert item.input["a"] != item.input["b"], "a duplicate is not a byte-identical copy"
        else:
            assert differing == 1, (item.item_id, a, b)


# --- cross-check of the rule engine (not a gate on the engine) ----------------------------------


def _accuracy(hits: int, total: int) -> float:
    return hits / total


def test_rule_engine_recovers_the_constructed_truth() -> None:
    items = _load("attributes/sanity/attributes.jsonl")
    hits = Counter[str]()
    for item in items:
        title, desc, city = item.input["title"], item.input["description"], item.input["location"]
        labels = item.labels
        hits["seniority"] += classify_seniority(title, desc).level.value == labels["seniority"]
        hits["role_family"] += (
            classify_role_family(title, desc).family.value == labels["role_family"]
        )
        wm = derive_work_model(title=title, location_raw=city, description=desc)
        hits["work_model"] += wm.work_model.value == labels["work_model"]
        pay = extract_salary(text=f"{title} {desc}")
        low = int(pay.minimum) if pay.minimum is not None else None
        hits["salary"] += low == labels["salary_min_gbp_year"]
    for name, count in hits.items():
        assert _accuracy(count, len(items)) >= ENGINE_FLOOR, (name, count, len(items))
    for item in _load("skills/sanity/postings.jsonl"):
        found = sorted(s.label for s in extract_skills(item.input["description"]))
        assert found == item.labels["skills"], item.item_id
