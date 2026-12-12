"""C72: ADR links resolve and the UI-stack ADR keeps its required shape (FR-30..FR-32, 8.5)."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = REPO_ROOT / "docs" / "adr"
LINK = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")


def _links(path: Path) -> list[str]:
    return [m for m in LINK.findall(path.read_text(encoding="utf-8")) if "://" not in m]


def _adr(number: str) -> Path:
    matches = sorted(ADR_DIR.glob(f"{number}-*.md"))
    assert len(matches) == 1, f"expected exactly one ADR-{number}, found {matches}"
    return matches[0]


@pytest.mark.parametrize("number", ["0004", "0007"])
def test_adr_links_resolve(number: str) -> None:
    """Every relative link in the ADR points at a file that exists."""
    adr = _adr(number)
    links = _links(adr)
    assert links, "an ADR should link its spec and plan"
    missing = [link for link in links if not (adr.parent / link).resolve().exists()]
    assert missing == []


def test_adr_0004_links_resolve() -> None:
    """C72: ADR-0004 links the spec, plan and threat model, and each target exists."""
    adr = _adr("0004")
    targets = {Path(link).name for link in _links(adr)}
    assert {"SPEC-002-cv-and-matching.md", "PLAN-002.md", "THREAT_MODEL.md"} <= targets
    for link in _links(adr):
        assert (adr.parent / link).resolve().exists(), link


def test_adr_0004_is_proposed_with_three_options() -> None:
    """C72: written as Proposed (maintainer decides) with options A, B and C and a decision."""
    text = _adr("0004").read_text(encoding="utf-8")
    assert re.search(r"^- Status: Proposed", text, re.MULTILINE)
    for heading in ("### Option A", "### Option B", "### Option C", "## Decision"):
        assert heading in text
