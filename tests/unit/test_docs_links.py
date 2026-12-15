"""NFR-8 / T80: the README and runbooks link only to files that exist, and name real commands."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from odyssean.cli import app
from odyssean.cli.app import OdysseanGroup

ROOT = Path(__file__).resolve().parents[2]
DOCS = [
    ROOT / "README.md",
    ROOT / "docs" / "M6_GATE.md",
    *sorted((ROOT / "docs" / "runbooks").glob("*.md")),
]
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_relative_links_resolve(doc: Path) -> None:
    missing = []
    for target in LINK.findall(doc.read_text(encoding="utf-8")):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        path = target.split("#", 1)[0]
        if path and not (doc.parent / path).exists():
            missing.append(target)
    assert not missing, f"{doc.name} links to missing files: {missing}"


def test_readme_commands_exist() -> None:
    """Every `odyssean <command>` the README shows is a registered command or group."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    names = {c.name or c.callback.__name__ for c in app.registered_commands if c.callback}
    names |= {g.name for g in app.registered_groups if g.name}
    names |= {entry.name for entry in OdysseanGroup.entries}  # lazy commands and groups
    used = set(re.findall(r"odyssean (?:run --weekly|([a-z]+))", text))
    used.discard("")
    assert used
    assert used <= names, f"README names unknown commands: {used - names}"


def test_adr_0005_links_resolve() -> None:
    """A64: ADR-0005 links only to files that exist (EXP-017, ADR-0001)."""
    adr = ROOT / "docs" / "adr" / "0005-apply-orchestration.md"
    targets = [t for t in LINK.findall(adr.read_text(encoding="utf-8")) if "://" not in t]
    assert targets, "ADR-0005 should link to EXP-017"
    missing = [t for t in targets if not (adr.parent / t.split("#", 1)[0]).exists()]
    assert not missing, f"ADR-0005 links to missing files: {missing}"


def _readme_section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"README has no '## {heading}' section"
    return match.group(1)


def test_readme_diagram_and_links() -> None:
    """FR-58 / AC-58: the README diagram separates the pipeline, AI layer, agents and defaults."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    architecture = _readme_section(text, "Architecture")
    diagrams = re.findall(r"```mermaid\n(.*?)```", architecture, re.S)
    assert diagrams, "the Architecture section has no mermaid block"
    joined = "\n".join(diagrams).lower()
    for needle in (
        "ingest",
        "normalise",
        "dedup",
        "lifecycle",
        "enrich",
        "snapshot",
        "judge",
        "agent a",
        "agent b",
        "proposal",
        "human approval",
        "mcp",
        "llm_call",
        "grafana",
        "eval harness",
        "ci gate",
    ):
        assert needle in joined, f"the diagram does not mention {needle!r}"
    assert "default" in architecture.lower()
    assert "off by default" in architecture.lower()

    evaluated = _readme_section(text, "Evaluated AI layer")
    targets = LINK.findall(evaluated)
    for required in ("SPEC-005", "EXP-019", "RESULTS.md"):
        assert any(required in t for t in targets), f"'Evaluated AI layer' must link {required}"

    missing = [
        t
        for t in LINK.findall(architecture + evaluated)
        if not t.startswith(("http://", "https://", "#", "mailto:"))
        and not (ROOT / t.split("#", 1)[0]).exists()
    ]
    assert not missing, f"README sections link to missing files: {missing}"
