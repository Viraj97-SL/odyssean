"""FR-6 (AC-6), T-58: human-labelled items are accepted only under docs/evals/human/ and never
carry posting text or a source URL; the existing silver-set hygiene is unchanged."""

import dataclasses
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from odyssean.evals.human_set import (
    HumanSetError,
    SetMeta,
    check_human_set,
    find_human_sets,
    write_human_set,
)
from odyssean.evals.labels import (
    Decision,
    LabelRecord,
    LabelRejectedError,
    to_golden_item,
    validate_labels,
)
from odyssean.metrics.golden import (
    GoldenItem,
    LabelQuality,
    Split,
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


# -- L09: label models, canonical JSONL, hashes and manifest ----------------------------------


META = SetMeta(
    set_name="postings",
    set_version=1,
    rubric_version="rubric-test",
    seed=7,
    corpus_id="c" * 64,
    tool_version="0.0.0-test",
    frozen_on=date(2026, 12, 14),
)


def _record(item_id: str, **labels: object) -> LabelRecord:
    return LabelRecord(
        item_id=item_id,
        set_name="postings",
        job_ids=(item_id,),
        description_hashes=("a" * 64,),
        rubric_version="rubric-test",
        decision=Decision.LABELLED,
        labels=dict(labels) or {"role_family": "other", "seniority": "unknown"},
    )


def _human_dir(tmp_path: Path, name: str = "postings") -> Path:
    return tmp_path / "docs" / "evals" / "human" / name


def test_hash_no_text_human_only_here(tmp_path: Path) -> None:
    """FR-6, T-57: files hash to the manifest, hold no text, and `human` lives only here."""
    records = [_record("job-a"), _record("job-b", role_family="unsure", seniority="senior")]
    items = [to_golden_item(r, Split.DEV) for r in records]
    root = _human_dir(tmp_path)
    manifest = write_human_set(root, items, META)
    assert manifest.label_quality == "human"
    assert manifest.labeller_role == "maintainer"
    assert manifest.counts == {"items": 2, "dev": 2}
    assert check_human_set(root) == []
    assert find_human_sets(tmp_path / "docs" / "evals") == [root]

    labels_file = root / manifest.labels_file
    assert b"\r" not in labels_file.read_bytes()
    original = labels_file.read_text(encoding="utf-8")
    labels_file.write_text(original.replace("job-b", "job-c"), encoding="utf-8")
    assert any("sha256 differs" in p for p in check_human_set(root))
    labels_file.write_text(original, encoding="utf-8")

    with pytest.raises(HumanSetError):
        write_human_set(root, items, META)  # a frozen version is never rewritten
    with pytest.raises(HumanSetError):
        write_human_set(tmp_path / "docs" / "evals" / "enrichment", items, META)

    texty = [
        GoldenItem.model_validate(
            {**items[0].model_dump(mode="json"), "input": {"job_id": "x", "description": "Hi"}}
        )
    ]
    bad = _human_dir(tmp_path, "bad")
    bad.mkdir(parents=True)
    texty_manifest = write_human_set(bad, texty, dataclasses.replace(META, set_name="bad"))
    assert texty_manifest.counts["items"] == 1
    assert any("posting text" in p for p in check_human_set(bad))


def test_no_default_labels_and_salary_is_optional() -> None:
    """FR-5: nothing defaults; a missing or invalid choice is rejected; salary is optional."""
    with pytest.raises(LabelRejectedError):
        validate_labels("postings", {})
    with pytest.raises(LabelRejectedError):
        validate_labels("postings", {"role_family": "ml_engineer"})
    with pytest.raises(LabelRejectedError):
        validate_labels("postings", {"role_family": "wizard", "seniority": "mid"})
    with pytest.raises(LabelRejectedError):
        validate_labels("pairs", {})
    with pytest.raises(LabelRejectedError):
        validate_labels("relevance", {"grade": 4})
    assert validate_labels("pairs", {"duplicate": "unsure"}) == {"duplicate": "unsure"}
    assert validate_labels("relevance", {"grade": 0}) == {"grade": 0}
    no_pay = validate_labels("postings", {"role_family": "other", "seniority": "mid"})
    assert "salary" not in no_pay
    stated = {"stated": True, "min": "50000", "max": "60000", "currency": "GBP", "period": "year"}
    assert (
        validate_labels("postings", {"role_family": "other", "seniority": "mid", "salary": stated})[
            "salary"
        ]["currency"]
        == "GBP"
    )
    with pytest.raises(LabelRejectedError):
        validate_labels("postings", {"role_family": "other", "seniority": "mid",
                                     "salary": {"stated": True, "min": "1"}})  # fmt: skip
    assert validate_labels(
        "postings",
        {"role_family": "other", "seniority": "mid", "salary": {"stated": False}},
    )["salary"] == {"stated": False}


def test_a_skip_has_no_labels() -> None:
    """FR-5: `skip` is an explicit, recorded decision and carries no label values."""
    skipped = LabelRecord(
        item_id="job-a", set_name="postings", job_ids=("job-a",),
        description_hashes=("a" * 64,), rubric_version="rubric-test", decision=Decision.SKIP,
    )  # fmt: skip
    assert to_golden_item(skipped, Split.DEV).labels == {"decision": "skip"}
    with pytest.raises(ValueError, match="no labels"):
        LabelRecord(
            item_id="job-a", set_name="postings", job_ids=("job-a",),
            description_hashes=("a" * 64,), rubric_version="rubric-test",
            decision=Decision.SKIP, labels={"role_family": "other"},
        )  # fmt: skip
