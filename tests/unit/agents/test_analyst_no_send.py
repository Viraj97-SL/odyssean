"""FR-45, FR-44, T-61, T-63: the analyst only drafts. No agent module can reach delivery or the
snapshot send path, and its output is a draft file plus a pending proposal."""

import ast
from pathlib import Path

import odyssean.agents

FORBIDDEN_PREFIXES = (
    "odyssean.delivery",
    "odyssean.snapshot.send",
    "odyssean.snapshot.publish",
    "odyssean.cli",
    "odyssean.pipeline.report",
    "odyssean.apply",
    "odyssean.services",
    "odyssean.storage.tables",
    "odyssean.storage.runs",
    "odyssean.storage.employers",
    "smtplib",
)


def _imported_names(source: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_no_delivery_import_draft_only() -> None:
    """FR-45 / AC-46: no module under odyssean.agents (any depth) imports delivery or send."""
    root = Path(odyssean.agents.__file__).parent
    sources = sorted(root.rglob("*.py"))
    assert any(p.parent.name == "analyst" for p in sources), "the analyst package is not scanned"
    for source in sources:
        for name in _imported_names(source):
            assert not name.startswith(FORBIDDEN_PREFIXES), f"{source.name} imports {name}"
