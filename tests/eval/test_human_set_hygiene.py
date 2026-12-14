"""FR-6 (AC-6), T-58: human-labelled items are accepted only under docs/evals/human/ and never
carry posting text or a source URL; the existing silver-set hygiene is unchanged."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from odyssean.metrics.golden import (
    GoldenItem,
    LabelQuality,
    check_golden_set,
    check_human_items,
    find_golden_sets,
    scan_directory,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _human(item_id: str = "h1", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "item_id": item_id,
        "split": "dev",
        "label_quality": "human",
        "provenance": "public",
        "input": {"job_id": "job-synthetic-1", "description_hash": "a" * 64},
        "labels": {"role_family": "synthetic-value"},
    }
    item.update(overrides)
    return item


def test_human_only_under_human_dir(tmp_path: Path) -> None:
    """FR-6: `human` validates, and passes hygiene only under docs/evals/human/."""
    assert LabelQuality.HUMAN.value == "human"
    item = GoldenItem.model_validate(_human())
    inside = tmp_path / "docs" / "evals" / "human" / "postings"
    outside = tmp_path / "docs" / "evals" / "enrichment"
    assert check_human_items([item], inside) == []
    assert any("docs/evals/human" in p for p in check_human_items([item], outside))


def test_human_item_without_text_or_url() -> None:
    """FR-6: no source_url, and no posting text in the item (only ids, hashes, labels)."""
    with pytest.raises(ValidationError):
        GoldenItem.model_validate(_human(source_url="https://example.com/job/1"))
    with pytest.raises(ValidationError):
        GoldenItem.model_validate(_human(split="sanity"))
    texty = GoldenItem.model_validate(
        _human(input={"job_id": "j", "description": "A full posting text."})
    )
    inside = Path("docs") / "evals" / "human" / "postings"
    assert any("posting text" in p for p in check_human_items([texty], inside))


def test_human_in_a_silver_set_is_flagged(tmp_path: Path) -> None:
    """FR-6: a golden.jsonl under any other stage folder may not hold human items."""
    root = tmp_path / "docs" / "evals" / "enrichment"
    (root / "sanity").mkdir(parents=True)
    golden = root / "golden.jsonl"
    golden.write_text(json.dumps(_human()) + "\n", encoding="utf-8")
    ref = {"model_id": "m-a", "family": "fa", "prompt_sha256": "a" * 64}
    manifest = {
        "stage": "enrichment",
        "set_version": 1,
        "rubric_version": "1",
        "golden_file": "golden.jsonl",
        "golden_sha256": hashlib.sha256(golden.read_bytes()).hexdigest(),
        "frozen_on": "2026-12-12",
        "labellers": [ref, {**ref, "model_id": "m-b", "family": "fb"}],
        "adjudicator": {**ref, "model_id": "m-c", "family": "fc"},
        "kappa": 0.7,
        "pabak": 0.8,
        "dropped_low_confidence": 0,
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    problems = check_golden_set(root)
    assert any("human" in p and "docs/evals/human" in p for p in problems)


def test_human_dir_is_not_a_golden_set_and_may_describe_human_labels(tmp_path: Path) -> None:
    """FR-6: the human folder has its own layout; its rubric may say 'human-labelled'."""
    root = tmp_path / "docs" / "evals"
    (root / "human").mkdir(parents=True)
    (root / "human" / "manifest.json").write_text("{}", encoding="utf-8")
    (root / "human" / "rubric.md").write_text("These are human-labelled sets.\n", "utf-8")
    assert find_golden_sets(root) == []
    assert scan_directory(root) == []


def test_committed_docs_evals_still_clean() -> None:
    """AC-6: the silver-set hygiene still passes on the committed sets."""
    evals = REPO_ROOT / "docs" / "evals"
    assert scan_directory(evals) == []
    assert [s for s in find_golden_sets(evals) if check_golden_set(s)] == []
