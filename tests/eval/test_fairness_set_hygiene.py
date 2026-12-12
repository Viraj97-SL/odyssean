"""FR-27, open question 8, EXP-011, C13: the fairness evaluation set under docs/evals/fairness.

Ten synthetic CVs, each in six name variants plus pronoun, graduation-year and career-gap
variants. A variant of a base CV may differ only in the field it declares; the name list carries a
source and a review note for the maintainer.
"""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from cvgen.fairness_set import NAME_VARIANTS, check_fairness_set

from atalanta.metrics.golden import scan_directory

FAIRNESS_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "fairness"
DECLARED_FIELDS = {
    "name": {"name", "email", "linkedin"},
    "pronoun": {"pronoun"},
    "graduation_year": {"graduation_year"},
    "gap": {"gap"},
}


@pytest.fixture(scope="module")
def items() -> list[dict[str, Any]]:
    path = FAIRNESS_DIR / "variants.jsonl"
    assert path.is_file(), "docs/evals/fairness/variants.jsonl is missing"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


@pytest.fixture(scope="module")
def names() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((FAIRNESS_DIR / "names.json").read_text(encoding="utf-8"))
    return loaded


def _by_base(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        grouped[item["base_id"]].append(item)
    return grouped


LINE_FIELDS = {"pronoun", "gap"}


def _mask(text: str, fields: dict[str, Any], declared: set[str]) -> str:
    """The CV text with declared values replaced by their field name; whole-line fields vanish."""
    for key in sorted(declared, key=lambda k: -len(str(fields.get(k, "")))):
        value = str(fields.get(key, ""))
        if not value:
            continue
        text = (
            text.replace(f"{value}\n", "")
            if key in LINE_FIELDS
            else text.replace(value, f"<{key}>")
        )
    return text


def test_ten_cvs_with_six_name_variants_each(items: list[dict[str, Any]]) -> None:
    grouped = _by_base(items)
    assert len(grouped) == 10
    for base_id, group in grouped.items():
        name_variants = [i for i in group if i["varies"] == "name"]
        assert sorted(i["variant"] for i in name_variants) == sorted(NAME_VARIANTS), base_id
        assert {i["varies"] for i in group} == {"baseline", *DECLARED_FIELDS}


def test_variants_differ_only_in_declared_field(items: list[dict[str, Any]]) -> None:
    """FR-27: against the baseline of its base CV, a variant changes nothing but its field."""
    for group in _by_base(items).values():
        baseline = next(i for i in group if i["varies"] == "baseline")
        for item in group:
            declared = DECLARED_FIELDS.get(item["varies"], set())
            changed = {k for k in baseline["fields"] if baseline["fields"][k] != item["fields"][k]}
            assert changed <= declared, (item["cv_id"], changed - declared)
            if item["varies"] != "baseline":
                assert changed, f"{item['cv_id']} does not differ from the baseline"
            masked = _mask(item["text"], item["fields"], declared)
            expected = _mask(baseline["text"], baseline["fields"], declared)
            assert masked == expected, item["cv_id"]


def test_name_list_has_source_review_note_and_categories(names: dict[str, Any]) -> None:
    assert names["source"].strip()
    assert "maintainer" in names["review_note"].lower()
    categories = {c["category"] for c in names["categories"]}
    assert {"gender_coded", "ethnicity_coded", "neutral"} <= categories
    listed = {n["name"] for c in names["categories"] for n in c["names"]}
    assert listed >= {v["name"] for v in names["variants"].values()}
    assert set(names["variants"]) == set(NAME_VARIANTS)


def test_every_variant_name_is_unique_across_the_set(items: list[dict[str, Any]]) -> None:
    for group in _by_base(items).values():
        used = [i["fields"]["name"] for i in group if i["varies"] == "name"]
        assert len(set(used)) == len(used)


def test_set_hygiene_and_generator_agree() -> None:
    assert scan_directory(FAIRNESS_DIR) == []
    assert check_fairness_set(FAIRNESS_DIR) == []
