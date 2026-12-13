"""NFR-8 / T80: the README and runbooks link only to files that exist, and name real commands."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from odyssean.cli import app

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
