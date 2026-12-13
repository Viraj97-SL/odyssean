"""EXP-009 held-out evaluation: the held-out splits are separate, hygienic and gated.

Each split under `docs/evals/<split>` is a golden-set root of its own, run through the same
harnesses as the original set with `--golden`. The parser fixes of EXP-009 were developed on
`docs/evals/cv_parse`; these splits hold layouts it never saw. The tests check that the split is
what its manifest says, that the generator reproduces it, that it carries no PII beyond fiction
canaries, that it is not mixed into the baseline split, and that its committed baselines hold.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pdfplumber
import pytest
from cvgen.heldout_set import check, families

from odyssean.metrics.cv_parse_eval import run_cv_parse_eval
from odyssean.metrics.golden import scan_directory
from odyssean.metrics.personas import mask_synthetic_canaries
from odyssean.metrics.pii_eval import run_pii_eval
from odyssean.metrics.regression import Baseline
from odyssean.pii.strip import strip_pii

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"
SPLITS = sorted(families())


def _manifest(split: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (EVALS / split / "cv_parse" / "manifest.json").read_text(encoding="utf-8")
    )
    return loaded


@pytest.mark.parametrize("split", SPLITS)
def test_split_matches_its_family(split: str) -> None:
    """Every persona is rendered with every layout, and no layout is the baseline's."""
    family = families()[split]
    manifest = _manifest(split)
    assert len(manifest["cvs"]) == len(family.personas) * len(family.templates)
    baseline_templates = {"single_column", "two_column", "table", "sidebar", "scanned"}
    assert baseline_templates.isdisjoint(manifest["templates"])
    committed = json.loads((EVALS / "cv_parse" / "manifest.json").read_text(encoding="utf-8"))
    original_personas = {c["persona_id"] for c in committed["cvs"]}
    assert original_personas.isdisjoint({c["persona_id"] for c in manifest["cvs"]})


@pytest.mark.parametrize("split", SPLITS)
def test_files_match_manifest_hashes(split: str) -> None:
    for entry in _manifest(split)["cvs"]:
        data = (EVALS / split / "cv_parse" / entry["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], entry["file"]


@pytest.mark.parametrize("split", SPLITS)
def test_generator_reproduces_truth_pii_and_manifest(split: str) -> None:
    assert check(families()[split], EVALS / split) == []


@pytest.mark.parametrize("split", SPLITS)
def test_split_is_hygienic(split: str) -> None:
    """NFR-8: the golden scan is clean, and PDF text holds no PII beyond fiction canaries."""
    assert scan_directory(EVALS / split) == []
    for entry in _manifest(split)["cvs"]:
        with pdfplumber.open(EVALS / split / "cv_parse" / entry["file"]) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        text = text.replace("-\n", "-").replace("\n-", "-")  # a narrow column wrapped a URL slug
        assert strip_pii(mask_synthetic_canaries(text)).counts == {}, entry["file"]


@pytest.mark.parametrize("split", SPLITS)
def test_committed_baselines_hold(split: str) -> None:
    """AC-34: a regression on a held-out split fails the gate like one on the baseline split."""
    root = EVALS / split
    for report, stage in ((run_cv_parse_eval(root), "cv_parse"), (run_pii_eval(root), "pii")):
        committed = Baseline.model_validate_json(
            (root / stage / "baseline.json").read_text(encoding="utf-8")
        )
        assert report.check(committed) == [], (split, stage)


@pytest.mark.parametrize("split", SPLITS)
def test_generator_draws_its_own_glyphs(split: str) -> None:
    """EXP-009 round 3: a font that lacks a glyph must not turn a layout into an artefact.

    Held-out 3 first drew an arrow Helvetica does not have, so its dates read `fi` and no parser
    could score the layout. Every PDF's own text layer must hold the persona's name, and no
    replacement character.
    """
    for entry in _manifest(split)["cvs"]:
        pdf_path = EVALS / split / "cv_parse" / entry["file"]
        truth = json.loads(pdf_path.with_suffix(".truth.json").read_text(encoding="utf-8"))
        with pdfplumber.open(pdf_path) as pdf:
            raw = "\n".join(page.extract_text() or "" for page in pdf.pages)
        text = " ".join(raw.split())
        assert "�" not in text, entry["file"]
        assert truth["identity"]["name"].casefold() in text.casefold(), entry["file"]
