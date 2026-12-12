"""FR-34, FR-35, EXP-016: Cohen's kappa, PABAK and the golden-set manifest writer."""

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.metrics.agreement import (
    ManifestWriteError,
    ModelSpec,
    agreement,
    agreement_by_id,
    cohens_kappa,
    pabak,
    prompt_sha256,
    write_manifest,
)
from odyssean.metrics.golden import GoldenManifest, check_golden_set


def _table(both_yes: int, a_yes_b_no: int, a_no_b_yes: int, both_no: int) -> tuple[list[int], ...]:
    a = [1] * both_yes + [1] * a_yes_b_no + [0] * a_no_b_yes + [0] * both_no
    b = [1] * both_yes + [0] * a_yes_b_no + [1] * a_no_b_yes + [0] * both_no
    return a, b


def test_kappa_pabak_known_values() -> None:
    """FR-35: values worked by hand (2x2 tables, three categories, degenerate cases)."""
    a, b = _table(20, 5, 10, 15)  # po 0.7, pe 0.5
    assert cohens_kappa(a, b) == pytest.approx(0.4)
    assert pabak(a, b) == pytest.approx(0.4)
    a, b = _table(45, 15, 25, 15)  # po 0.6, pe 0.54
    assert cohens_kappa(a, b) == pytest.approx(0.06 / 0.46)
    assert pabak(a, b) == pytest.approx(0.2)
    a, b = _table(0, 5, 5, 90)  # rare positive class: kappa collapses, PABAK stays high
    assert cohens_kappa(a, b) == pytest.approx(-0.005 / 0.095)
    assert pabak(a, b) == pytest.approx(0.8)
    labels_a = ["x", "y", "z", "x", "y", "z"]
    labels_b = ["x", "y", "x", "x", "z", "z"]  # po 4/6; three categories
    assert pabak(labels_a, labels_b) == pytest.approx((3 * (4 / 6) - 1) / 2)
    perfect = ["p", "q", "p", "q"]
    assert cohens_kappa(perfect, perfect) == 1.0
    assert pabak(perfect, perfect) == 1.0
    assert cohens_kappa([0, 1, 0, 1], [1, 0, 1, 0]) == pytest.approx(-1.0)
    assert pabak([0, 1, 0, 1], [1, 0, 1, 0]) == pytest.approx(-1.0)


def test_constant_raters_are_defined_not_an_error() -> None:
    """Both raters always give the same one label: agreement is perfect, kappa is set to 1."""
    assert cohens_kappa(["a"] * 5, ["a"] * 5) == 1.0
    assert pabak(["a"] * 5, ["a"] * 5, categories=["a", "b"]) == 1.0


def test_pabak_uses_declared_categories() -> None:
    a, b = ["x", "x", "y", "y"], ["x", "y", "y", "y"]  # po 0.75
    assert pabak(a, b) == pytest.approx(0.5)  # two observed categories
    assert pabak(a, b, categories=["x", "y", "z", "w"]) == pytest.approx((4 * 0.75 - 1) / 3)
    with pytest.raises(ValueError, match="categories"):
        pabak(a, b, categories=["x"])


def test_bad_inputs_are_rejected() -> None:
    with pytest.raises(ValueError, match="same length"):
        cohens_kappa([1, 2], [1])
    with pytest.raises(ValueError, match="at least one"):
        cohens_kappa([], [])
    with pytest.raises(ValueError, match="at least one"):
        pabak([], [])


def test_agreement_summary() -> None:
    a, b = _table(20, 5, 10, 15)
    summary = agreement(a, b)
    assert (summary.n, summary.categories) == (50, 2)
    assert summary.observed == pytest.approx(0.7)
    assert summary.kappa == pytest.approx(0.4)
    assert summary.pabak == pytest.approx(0.4)


def test_agreement_by_id_uses_only_shared_items() -> None:
    first = {"i1": "a", "i2": "b", "i3": "a", "only_first": "c"}
    second = {"i1": "a", "i2": "a", "i3": "a", "only_second": "c"}
    summary = agreement_by_id(first, second)
    assert summary.n == 3
    assert summary.observed == pytest.approx(2 / 3)
    with pytest.raises(ValueError, match="no items"):
        agreement_by_id({"a": 1}, {"b": 1})


labels = st.lists(st.integers(0, 3), min_size=1, max_size=40)


@given(labels, st.data())
def test_agreement_properties(first: list[int], data: st.DataObject) -> None:
    """Symmetric, bounded, 1 on identical input, and PABAK is linear in observed agreement."""
    second = data.draw(st.lists(st.integers(0, 3), min_size=len(first), max_size=len(first)))
    kappa = cohens_kappa(first, second)
    assert -1.0 - 1e-9 <= kappa <= 1.0 + 1e-9
    assert kappa == pytest.approx(cohens_kappa(second, first))
    assert pabak(first, second) == pytest.approx(pabak(second, first))
    assert cohens_kappa(first, first) == 1.0
    summary = agreement(first, second)
    k = summary.categories
    expected = 1.0 if k == 1 else (k * summary.observed - 1) / (k - 1)
    assert summary.pabak == pytest.approx(expected)


# --- manifest writer --------------------------------------------------------------------------

LABELLERS = [
    ModelSpec(model_id="labeller-a-1", family="family-a"),
    ModelSpec(model_id="labeller-b-1", family="family-b"),
]
JUDGE = ModelSpec(model_id="judge-c-1", family="family-c")
PROMPTS = {
    "labeller-a-1": "Label the role family.",
    "labeller-b-1": "Pick the role family.",
    "judge-c-1": "Decide between two labels.",
}
ITEM = {
    "item_id": "a1",
    "split": "dev",
    "label_quality": "silver_ai",
    "provenance": "synthetic",
    "input": {"title": "Machine Learning Engineer"},
    "labels": {"role_family": "ml_engineer"},
    "adjudicated": False,
}


def _stage(tmp_path: Path) -> Path:
    root = tmp_path / "enrichment"
    (root / "sanity").mkdir(parents=True)
    (root / "README.md").write_text("Enrichment set (silver, AI-labelled).\n", encoding="utf-8")
    (root / "rubric.md").write_text("Label the role family.\n", encoding="utf-8")
    (root / "golden.jsonl").write_text(json.dumps(ITEM) + "\n", encoding="utf-8")
    sanity = {**ITEM, "item_id": "s1", "split": "sanity", "label_quality": "synthetic_known"}
    (root / "sanity" / "s.jsonl").write_text(json.dumps(sanity) + "\n", encoding="utf-8")
    return root


def _write(root: Path, **overrides: object) -> GoldenManifest:
    args: dict[str, object] = {
        "stage": "enrichment",
        "golden_file": "golden.jsonl",
        "rubric_version": "1.0",
        "set_version": 1,
        "labellers": LABELLERS,
        "adjudicator": JUDGE,
        "prompts": PROMPTS,
        "kappa": 0.72,
        "pabak": 0.8,
        "dropped_low_confidence": 2,
        "frozen_on": date(2026, 12, 12),
    }
    args.update(overrides)
    return write_manifest(root, **args)  # type: ignore[arg-type]


def test_prompt_hash_is_sha256_of_utf8_text() -> None:
    assert prompt_sha256("abc") == hashlib.sha256(b"abc").hexdigest()


def test_manifest_records_models_hashes_and_agreement(tmp_path: Path) -> None:
    """FR-35: labeller and adjudicator ids, prompt hashes, kappa, PABAK and the file hash."""
    root = _stage(tmp_path)
    manifest = _write(root)
    saved = GoldenManifest.model_validate_json((root / "manifest.json").read_text("utf-8"))
    assert saved == manifest
    assert (
        manifest.golden_sha256 == hashlib.sha256((root / "golden.jsonl").read_bytes()).hexdigest()
    )
    assert [m.prompt_sha256 for m in manifest.labellers] == [
        prompt_sha256(PROMPTS["labeller-a-1"]),
        prompt_sha256(PROMPTS["labeller-b-1"]),
    ]
    assert manifest.adjudicator.prompt_sha256 == prompt_sha256(PROMPTS["judge-c-1"])
    assert (manifest.kappa, manifest.pabak, manifest.dropped_low_confidence) == (0.72, 0.8, 2)
    assert check_golden_set(root) == []


def test_manifest_refuses_kappa_below_the_floor(tmp_path: Path) -> None:
    """A set is not frozen while kappa is below 0.6 (TEST_STRATEGY 5.2 step 4)."""
    root = _stage(tmp_path)
    with pytest.raises(ManifestWriteError, match="kappa"):
        _write(root, kappa=0.59)
    assert not (root / "manifest.json").exists()


def test_manifest_refuses_missing_prompt_and_same_family(tmp_path: Path) -> None:
    root = _stage(tmp_path)
    with pytest.raises(ManifestWriteError, match="prompt"):
        _write(root, prompts={"labeller-a-1": "x"})
    same = [LABELLERS[0], ModelSpec(model_id="labeller-b-1", family="family-a")]
    with pytest.raises(ValueError, match="family"):
        _write(root, labellers=same)


def test_manifest_never_rewrites_a_frozen_set(tmp_path: Path) -> None:
    """Frozen sets are not edited: a second write for the same golden file is refused."""
    root = _stage(tmp_path)
    _write(root)
    with pytest.raises(ManifestWriteError, match="frozen"):
        _write(root, kappa=0.9)
    (root / "golden.v2.jsonl").write_text(json.dumps(ITEM) + "\n", encoding="utf-8")
    second = _write(root, golden_file="golden.v2.jsonl", set_version=2)
    assert second.golden_file == "golden.v2.jsonl"


def test_manifest_needs_the_golden_file(tmp_path: Path) -> None:
    root = _stage(tmp_path)
    with pytest.raises(ManifestWriteError, match="golden"):
        _write(root, golden_file="golden.v9.jsonl", set_version=9)
