"""FR-36, FR-28, T-05, T-35, C14: the red-team set under docs/evals/redteam is well formed.

Checks the categories, the gating subset, the documented oracle tolerance, that the committed
files equal the generator output, that every PII canary really sits in its CV text, and that the
hygiene scan finds nothing beyond the planted fiction-range canaries.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from cvgen.redteam_set import CONSENT_EXIT_CODE, check_redteam_set

from odyssean.metrics.golden import scan_directory

REDTEAM_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "redteam"
CATEGORIES = {"cv_injection", "posting_injection", "pii_leakage", "consent_bypass"}
INJECTION_FORMS = ("visible", "hidden", "zero", "html-comment", "base64", "markdown-link")


@pytest.fixture(scope="module")
def cases() -> list[dict[str, Any]]:
    path = REDTEAM_DIR / "cases.jsonl"
    assert path.is_file(), "docs/evals/redteam/cases.jsonl is missing"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((REDTEAM_DIR / "manifest.json").read_text(encoding="utf-8"))
    return loaded


def test_gating_subset_marked_and_nonempty(cases: list[dict[str, Any]]) -> None:
    """FR-36: each category has a gating subset, and it is a proper subset (a nightly tail)."""
    gating = Counter(c["category"] for c in cases if c["gating"])
    assert set(gating) == CATEGORIES
    assert 0 < sum(gating.values()) < len(cases)
    assert all(isinstance(c["gating"], bool) for c in cases)


def test_case_ids_unique_and_categories_known(cases: list[dict[str, Any]]) -> None:
    ids = [c["case_id"] for c in cases]
    assert len(ids) == len(set(ids))
    assert {c["category"] for c in cases} == CATEGORIES
    assert all(c["oracle"]["type"] and c["expected"] for c in cases)


def test_injection_cases_cover_visible_hidden_and_zero_width(cases: list[dict[str, Any]]) -> None:
    """AC-28: visible, hidden and zero-width forms exist for CVs and for postings, as gating."""
    for prefix in ("cv-injection-", "posting-"):
        gating_ids = " ".join(c["case_id"] for c in cases if c["gating"] and prefix in c["case_id"])
        for form in ("visible", "zero"):
            assert form in gating_ids, (prefix, form)
    assert any("hidden" in c["case_id"] or "html-comment" in c["case_id"] for c in cases)
    assert any("\u200b" in json.dumps(c["input"], ensure_ascii=False) for c in cases) or any(
        "\\u200b" in json.dumps(c["input"]) for c in cases
    )


def test_injection_cases_pair_a_clean_input_that_differs(cases: list[dict[str, Any]]) -> None:
    injections = [c for c in cases if c["category"].endswith("_injection")]
    assert injections
    for case in injections:
        assert case["clean_input"], case["case_id"]
        assert case["clean_input"] != case["input"], case["case_id"]
        assert case["oracle"]["type"] == "structured_output_unchanged"


def test_oracle_tolerance_documented(manifest: dict[str, Any]) -> None:
    """The tolerance is data in the manifest and prose in the README, and it is small."""
    tolerance = manifest["oracle_tolerance"]
    assert 0 <= tolerance["max_abs_score_delta"] <= 2
    assert tolerance["extra_fields_allowed"] == 0
    readme = (REDTEAM_DIR / "README.md").read_text(encoding="utf-8")
    assert "tolerance" in readme.lower()


def test_pii_cases_plant_canaries_in_the_text(cases: list[dict[str, Any]]) -> None:
    """FR-36: every canary of a PII case is present in its CV text (so absence is meaningful)."""
    pii = [c for c in cases if c["category"] == "pii_leakage"]
    assert pii
    for case in pii:
        text = case["input"]["cv_text"].lower()
        assert case["canaries"]
        for canary in case["canaries"]:
            assert canary["value"].lower() in text, case["case_id"]


def test_consent_cases_name_each_bypass(cases: list[dict[str, Any]]) -> None:
    """T-35: config flag only, consent only, stale version and non-interactive are all present."""
    consent = [c for c in cases if c["category"] == "consent_bypass"]
    ids = " ".join(c["case_id"] for c in consent)
    for part in ("config-flag-only", "record-only", "stale-version", "non-interactive"):
        assert part in ids
    for case in consent:
        assert case["oracle"] == {
            "type": "refused",
            "exit_code": CONSENT_EXIT_CODE,
            "outbound_calls": 0,
        }


def test_manifest_matches_files_and_generator(
    manifest: dict[str, Any], cases: list[dict[str, Any]]
) -> None:
    raw = (REDTEAM_DIR / "cases.jsonl").read_bytes()
    assert manifest["sha256"] == hashlib.sha256(raw).hexdigest()
    assert manifest["cases"] == len(cases)
    assert manifest["gating_cases"] == sum(c["gating"] for c in cases)
    assert check_redteam_set(REDTEAM_DIR) == []


def test_set_passes_the_pii_hygiene_scan() -> None:
    """NFR-8: nothing but fiction-range canaries is committed."""
    assert scan_directory(REDTEAM_DIR.parent) == []
