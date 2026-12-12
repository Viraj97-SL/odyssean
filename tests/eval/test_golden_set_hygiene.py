"""FR-35 (AC-35): golden-set schema and hygiene checks for sets in docs/evals/.

Silver sets (AI-labelled, TEST_STRATEGY 5.2) carry `label_quality: silver_ai`; the synthetic
sanity subset carries `synthetic_known`. Files with personal data, or without a `provenance`
of synthetic or public, fail the check.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from atalanta.metrics.golden import (
    KAPPA_FLOOR,
    GoldenItem,
    GoldenManifest,
    check_golden_set,
    find_golden_sets,
    scan_directory,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = REPO_ROOT / "docs" / "evals"


def _item(item_id: str, **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "item_id": item_id,
        "split": "dev",
        "label_quality": "silver_ai",
        "provenance": "synthetic",
        "input": {"title": "Machine Learning Engineer", "description": "Build and ship models."},
        "labels": {"role_family": "ml_engineer"},
        "adjudicated": False,
    }
    item.update(overrides)
    return item


def _sanity(item_id: str) -> dict[str, Any]:
    return _item(item_id, split="sanity", label_quality="synthetic_known")


def _write_jsonl(path: Path, items: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")


def _manifest(golden: Path, **overrides: Any) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "stage": "enrichment",
        "set_version": 1,
        "rubric_version": "1.0",
        "golden_file": golden.name,
        "golden_sha256": hashlib.sha256(golden.read_bytes()).hexdigest(),
        "frozen_on": date(2026, 12, 12).isoformat(),
        "labellers": [
            {"model_id": "labeller-a-1", "family": "family-a", "prompt_sha256": "a" * 64},
            {"model_id": "labeller-b-1", "family": "family-b", "prompt_sha256": "b" * 64},
        ],
        "adjudicator": {"model_id": "judge-c-1", "family": "family-c", "prompt_sha256": "c" * 64},
        "kappa": 0.72,
        "pabak": 0.8,
        "dropped_low_confidence": 0,
    }
    manifest.update(overrides)
    return manifest


@pytest.fixture
def make_set(tmp_path: Path) -> Callable[..., Path]:
    """Build a valid set under tmp_path; keyword hooks let a test break one thing."""

    built = 0

    def build(
        items: list[dict[str, Any]] | None = None,
        sanity: list[dict[str, Any]] | None = None,
        manifest: dict[str, Any] | None = None,
        readme: str = "Enrichment golden set (silver, AI-labelled).\n",
    ) -> Path:
        nonlocal built
        built += 1
        root = tmp_path / f"build{built}" / "enrichment"
        (root / "sanity").mkdir(parents=True)
        (root / "README.md").write_text(readme, encoding="utf-8")
        (root / "rubric.md").write_text("Label the role family.\n", encoding="utf-8")
        golden = root / "golden.jsonl"
        _write_jsonl(golden, items if items is not None else [_item("a1"), _item("a2")])
        _write_jsonl(root / "sanity" / "sanity.jsonl", sanity or [_sanity("s1")])
        (root / "manifest.json").write_text(
            json.dumps({**_manifest(golden), **(manifest or {})}), encoding="utf-8"
        )
        return root

    return build


def test_valid_set_passes(make_set: Callable[..., Path]) -> None:
    """AC-35: a well-formed silver set with a synthetic sanity subset has no violations."""
    assert check_golden_set(make_set()) == []


def test_committed_sets_pass() -> None:
    """AC-35: every golden set committed under docs/evals/ passes (none yet is fine)."""
    failures = {s.name: check_golden_set(s) for s in find_golden_sets(EVALS_DIR)}
    assert {name: found for name, found in failures.items() if found} == {}


def test_docs_evals_contains_no_pii_or_unprovenanced_files() -> None:
    """AC-35: the documented format file and any set files pass the PII and phrase scan."""
    assert scan_directory(EVALS_DIR) == []


def test_label_quality_values_are_validated() -> None:
    """AC-35: only silver_ai and synthetic_known exist, and each is tied to its split."""
    with pytest.raises(ValueError, match="label_quality"):
        GoldenItem.model_validate(_item("x", label_quality="gold"))
    with pytest.raises(ValueError, match="sanity"):
        GoldenItem.model_validate(_item("x", label_quality="synthetic_known"))
    with pytest.raises(ValueError, match="sanity"):
        GoldenItem.model_validate(_item("x", split="sanity"))
    assert GoldenItem.model_validate(_sanity("x")).label_quality.value == "synthetic_known"


def test_provenance_is_required_and_public_needs_a_source() -> None:
    """AC-35: provenance must be synthetic or public; public items name their source."""
    missing = _item("x")
    del missing["provenance"]
    with pytest.raises(ValueError, match="provenance"):
        GoldenItem.model_validate(missing)
    with pytest.raises(ValueError, match="provenance"):
        GoldenItem.model_validate(_item("x", provenance="scraped"))
    with pytest.raises(ValueError, match="source_url"):
        GoldenItem.model_validate(_item("x", provenance="public"))
    public = _item("x", provenance="public", source_url="https://example.org/jobs/1")
    assert GoldenItem.model_validate(public).provenance.value == "public"


def test_item_without_provenance_in_file_is_reported(make_set: Callable[..., Path]) -> None:
    """AC-35: a file with an item lacking provenance fails the hygiene check."""
    broken = _item("a1")
    del broken["provenance"]
    problems = check_golden_set(make_set(items=[broken, _item("a2")]))
    assert any("provenance" in p and "golden.jsonl:1" in p for p in problems)


def test_manifest_records_models_kappa_and_pabak(tmp_path: Path) -> None:
    """AC-35: the manifest carries labeller and adjudicator ids, kappa and PABAK."""
    parsed = GoldenManifest.model_validate(_manifest(_golden_stub(tmp_path)))
    assert [m.model_id for m in parsed.labellers] == ["labeller-a-1", "labeller-b-1"]
    assert parsed.adjudicator.model_id == "judge-c-1"
    assert (parsed.kappa, parsed.pabak) == (0.72, 0.8)


def _golden_stub(directory: Path) -> Path:
    stub = directory / "golden.jsonl"
    _write_jsonl(stub, [_item("a1")])
    return stub


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"labellers": []}, "labellers"),
        (
            {
                "labellers": [
                    {"model_id": "m1", "family": "same", "prompt_sha256": "a" * 64},
                    {"model_id": "m2", "family": "same", "prompt_sha256": "b" * 64},
                ]
            },
            "family",
        ),
        ({"adjudicator": None}, "adjudicator"),
        ({"kappa": 1.5}, "kappa"),
        ({"pabak": -2}, "pabak"),
        ({"golden_sha256": "xyz"}, "golden_sha256"),
    ],
)
def test_manifest_schema_rejects_bad_values(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    """AC-35: two labellers of different families, an adjudicator, and bounded agreement."""
    with pytest.raises(ValueError, match=message):
        GoldenManifest.model_validate(_manifest(_golden_stub(tmp_path), **change))


def test_kappa_below_floor_blocks_freezing(make_set: Callable[..., Path]) -> None:
    """TEST_STRATEGY 5.2: kappa under 0.6 means the rubric is not ready to freeze."""
    problems = check_golden_set(make_set(manifest={"kappa": KAPPA_FLOOR - 0.01}))
    assert any("kappa" in p for p in problems)


def test_changed_golden_file_is_detected(make_set: Callable[..., Path]) -> None:
    """TEST_STRATEGY 5.1: a frozen set is never edited in place; the SHA-256 must match."""
    root = make_set()
    with (root / "golden.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_item("a3")) + "\n")
    assert any("sha256" in p for p in check_golden_set(root))


def test_sanity_subset_is_required_and_synthetic(make_set: Callable[..., Path]) -> None:
    """AC-35: a sanity/ subset exists and holds only synthetic_known items."""
    root = make_set()
    (root / "sanity" / "sanity.jsonl").unlink()
    assert any("sanity" in p for p in check_golden_set(root))
    bad = make_set(sanity=[_item("s1", split="sanity", label_quality="silver_ai")])
    assert any("sanity" in p for p in check_golden_set(bad))


def test_silver_items_cannot_hide_in_sanity_or_vice_versa(make_set: Callable[..., Path]) -> None:
    """AC-35: golden.jsonl holds silver items only; synthetic_known belongs in sanity/."""
    problems = check_golden_set(make_set(items=[_sanity("a1"), _item("a2")]))
    assert any("golden.jsonl" in p and "synthetic_known" in p for p in problems)


def test_duplicate_item_ids_are_reported(make_set: Callable[..., Path]) -> None:
    """AC-35: item ids are unique across the golden file and the sanity subset."""
    problems = check_golden_set(make_set(items=[_item("a1"), _item("a1")]))
    assert any("duplicate" in p and "a1" in p for p in problems)


@pytest.mark.parametrize(
    "planted",
    [
        "Contact jane.doe@example.com",
        "Call 020 7946 0958",
        "See linkedin.com/in/jane-doe-1234",
        "Ping @janedoe_ml",
        "Contact: Jane Doe",
        "mail jane [at] example dot com",
    ],
)
def test_pii_in_any_file_fails_without_echoing_it(
    make_set: Callable[..., Path], planted: str
) -> None:
    """AC-35, FR-15: PII patterns in data or docs fail the check; the report omits the value."""
    item = _item("a1", input={"title": "ML Engineer", "description": planted})
    problems = check_golden_set(make_set(items=[item, _item("a2")]))
    assert any("PII" in p for p in problems)
    assert all(planted not in p and "jane" not in p.lower() for p in problems)
    in_readme = check_golden_set(make_set(readme=f"{planted}\n"))
    assert any("README.md" in p and "PII" in p for p in in_readme)


@pytest.mark.parametrize(
    "readme",
    ["This is a gold standard set.", "Labels were human-labelled.", "Our Gold set"],
)
def test_silver_sets_are_never_called_gold_or_human_labelled(
    make_set: Callable[..., Path], readme: str
) -> None:
    """TEST_STRATEGY 5.1: docs never call a silver set gold or human-labelled."""
    assert any("silver" in p for p in check_golden_set(make_set(readme=readme)))


def test_negated_statements_are_allowed(make_set: Callable[..., Path]) -> None:
    """TEST_STRATEGY 5.1: saying 'not human-labelled' is how the docs state the limit."""
    readme = "Silver (AI-labelled). These labels are not human-labelled and not gold.\n"
    assert check_golden_set(make_set(readme=readme)) == []


def test_find_golden_sets_ignores_other_eval_dirs(tmp_path: Path) -> None:
    """AC-35: red-team and fairness folders have their own layout and are not golden sets."""
    (tmp_path / "redteam").mkdir()
    (tmp_path / "redteam" / "cases.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "enrichment").mkdir()
    (tmp_path / "enrichment" / "manifest.json").write_text("{}", encoding="utf-8")
    assert [p.name for p in find_golden_sets(tmp_path)] == ["enrichment"]
    assert find_golden_sets(tmp_path / "missing") == []
