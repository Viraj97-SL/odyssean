"""FR-34, FR-1, FR-28, AC-1, C09: the committed CV parsing evaluation set under docs/evals/cv_parse.

Thirty synthetic CVs (six personas and variants times five templates), adversarial files and a
manifest. Hygiene goes through `metrics.golden.scan_directory`; the file hashes in the manifest
guard against edits, and the truth files must equal what the generator produces.
"""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pdfplumber
import pytest
from cvgen.evalset import check_evalset

from atalanta.metrics.golden import scan_directory
from atalanta.metrics.personas import mask_synthetic_canaries
from atalanta.pii.strip import strip_pii

CV_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "cv_parse"
TEMPLATES = {"single_column", "two_column", "table", "sidebar", "scanned"}
ADVERSARIAL = {
    "hidden_text_pdf",
    "hidden_text_docx",
    "zero_width_docx",
    "oversize_pdf",
    "wrong_magic_pdf",
    "wrong_magic_docx",
    "twelve_page_pdf",
    "parser_timeout_pdf",
}


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    path = CV_DIR / "manifest.json"
    assert path.is_file(), "docs/evals/cv_parse/manifest.json is missing"
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def test_thirty_cvs_across_five_templates(manifest: dict[str, Any]) -> None:
    cvs = manifest["cvs"]
    assert len(cvs) == 30
    assert Counter(c["template"] for c in cvs) == dict.fromkeys(TEMPLATES, 6)
    assert len({c["persona_id"] for c in cvs}) == 6


def test_adversarial_kinds_present_and_documented(manifest: dict[str, Any]) -> None:
    kinds = {a["kind"] for a in manifest["adversarial"]}
    assert kinds == ADVERSARIAL
    for entry in manifest["adversarial"]:
        assert entry["expected"], entry["kind"]
    generated = [a for a in manifest["adversarial"] if a.get("generated_on_demand")]
    assert [a["kind"] for a in generated] == ["oversize_pdf"]


def test_committed_files_match_manifest_hashes(manifest: dict[str, Any]) -> None:
    for entry in [*manifest["cvs"], *manifest["adversarial"]]:
        if entry.get("generated_on_demand"):
            assert not (CV_DIR / entry["file"]).exists()
            continue
        data = (CV_DIR / entry["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], entry["file"]


def test_set_is_hygienic_via_golden_scan() -> None:
    """NFR-8: no real PII patterns in any text file; binaries only where the set allows them."""
    assert scan_directory(CV_DIR) == []


def _pdf_text(path: Path, boundary_x: float | None) -> str:
    """Page text, read column by column when the truth file gives a column boundary."""
    parts: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            if boundary_x is None:
                parts.append(page.extract_text() or "")
                continue
            for box in ((0, 0, boundary_x, page.height), (boundary_x, 0, page.width, page.height)):
                parts.append(page.crop(box).extract_text() or "")
    return "\n".join(parts)


def _join_wrapped_hyphens(text: str) -> str:
    """Narrow columns wrap a URL slug before or after its hyphen; put it back together."""
    return re.sub(r"\s*\n\s*-|-\s*\n\s*", "-", text)


def test_pdf_text_has_no_pii_beyond_synthetic_canaries(manifest: dict[str, Any]) -> None:
    for entry in manifest["cvs"]:
        if entry["template"] == "scanned":
            continue
        truth = json.loads((CV_DIR / entry["truth"]).read_text(encoding="utf-8"))
        text = _pdf_text(CV_DIR / entry["file"], truth.get("column_boundary_x"))
        text = _join_wrapped_hyphens(text)
        assert strip_pii(mask_synthetic_canaries(text)).counts == {}, entry["file"]


def test_generator_reproduces_truth_and_manifest() -> None:
    """The committed truth files and manifest equal the generator's output."""
    assert check_evalset(CV_DIR) == []


def test_every_cv_has_truth(manifest: dict[str, Any]) -> None:
    for entry in manifest["cvs"]:
        truth = json.loads((CV_DIR / entry["truth"]).read_text(encoding="utf-8"))
        assert truth["synthetic"] is True
        assert truth["template"] == entry["template"]
        assert entry["expected_parse"] in {"ok", "no_extractable_text"}
