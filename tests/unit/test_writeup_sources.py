"""FR-60 / AC-60: the write-up states no figure without a committed source file."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WRITEUP = ROOT / "docs" / "writeup" / "where-agents-beat-rules.md"
RESULTS = ROOT / "docs" / "evals" / "RESULTS.md"
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
_IDENTIFIER = re.compile(r"\b[A-Za-z]+-\d+(?:-\d+)*\b|\bL\d+\b|\bpass\^k\b|\bpass@k\b")
_NUMBER = re.compile(r"(?<![\w.\-])\d+(?:[.,]\d+)?%?(?![\w\-])")
_FENCE = re.compile(r"```.*?```", re.S)


def _committed_links(paragraph: str, base: Path) -> list[str]:
    found = []
    for target in LINK.findall(paragraph):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        if (base / target.split("#", 1)[0]).is_file():
            found.append(target)
    return found


def uncited_numbers(text: str, base: Path) -> list[str]:
    """Numbers in a paragraph that has no link to an existing committed file."""
    problems: list[str] = []
    for paragraph in re.split(r"\n\s*\n", _FENCE.sub("", text)):
        stripped = LINK.sub(lambda m: m.group(0).split("](")[0], paragraph)
        stripped = _IDENTIFIER.sub(" ", stripped)
        stripped = re.sub(r"^\s*#+\s*\d+[.)]?\s", "", stripped, flags=re.M)
        numbers = _NUMBER.findall(stripped)
        if numbers and not _committed_links(paragraph, base):
            problems.append(f"{numbers} in: {paragraph.strip()[:60]!r}")
    return problems


def test_figures_cite_files() -> None:
    """Every number in the write-up sits in a paragraph that links a committed file."""
    problems = uncited_numbers(WRITEUP.read_text(encoding="utf-8"), WRITEUP.parent)
    assert not problems, f"numbers without a citation: {problems}"


def test_checker_flags_an_uncited_number(tmp_path: Path) -> None:
    """The checker can fail: a bare figure is reported, a cited one and an id are not."""
    (tmp_path / "r.md").write_text("x", encoding="utf-8")
    assert uncited_numbers("The score rose by 12%.", tmp_path)
    assert uncited_numbers("EXP-019 and SPEC-005 say nothing numeric.", tmp_path) == []
    assert uncited_numbers("It took 3 runs ([r](r.md)).", tmp_path) == []
    assert uncited_numbers("It took 3 runs ([r](missing.md)).", tmp_path)


def test_status_links_and_every_exp_row() -> None:
    """The status is honest, links RESULTS.md and lists every EXP the results page lists.

    With frozen results it is a partial draft, or signed off by the maintainer (L96) with the
    results still called partial while any EXP is not run.
    """
    text = WRITEUP.read_text(encoding="utf-8")
    if "Frozen results:" in RESULTS.read_text(encoding="utf-8"):
        assert "Draft, partial results" in text or (
            "Signed off by the maintainer" in text and "partial results" in text
        )
    else:
        assert "Draft, no results yet" in text
    targets = LINK.findall(text)
    assert any(t.endswith("evals/RESULTS.md") for t in targets), "write-up must link RESULTS.md"
    missing = [
        t
        for t in targets
        if not t.startswith(("http://", "https://", "#", "mailto:"))
        and not (WRITEUP.parent / t.split("#", 1)[0]).exists()
    ]
    assert not missing, f"write-up links to missing files: {missing}"
    for exp in sorted(set(re.findall(r"^## (EXP-\d+)", RESULTS.read_text("utf-8"), re.M))):
        assert exp in text, f"write-up results table lacks {exp}"


def test_no_invented_outcome_words_without_results() -> None:
    """With no result files, the write-up claims no win or loss."""
    text = WRITEUP.read_text(encoding="utf-8").lower()
    for phrase in ("outperforms", "beats the baseline", "significantly better", "we found that"):
        assert phrase not in text
