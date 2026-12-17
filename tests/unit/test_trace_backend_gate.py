"""FR-30, T-67 (AC-30): a written backend comparison exists and no trace backend package is added.

The comparison is a draft until its licence claims are checked from the licence files; this test
only guards that the document exists, covers the three candidates, labels what is unchecked, and
that `pyproject.toml` has no trace backend dependency before ADR-0013 is Accepted.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPARISON = ROOT / "docs" / "plans" / "notes" / "trace-backend-comparison.md"
BACKEND_PACKAGES = ("arize-phoenix", "phoenix", "langfuse", "openinference", "tempo", "grafana")
REQUIRED_TOPICS = ("Self-host", "Footprint", "Retention", "GenAI", "Licence")


def _dependency_names(pyproject: dict[str, object]) -> set[str]:
    project = pyproject["project"]
    assert isinstance(project, dict)
    specs: list[str] = list(project.get("dependencies", []))
    extras: dict[str, list[str]] = project.get("optional-dependencies", {})
    for group in extras.values():
        specs += group
    groups = pyproject.get("dependency-groups", {})
    assert isinstance(groups, dict)
    for members in groups.values():
        specs += [s for s in members if isinstance(s, str)]
    return {re.split(r"[\s<>=!~\[;]", s, maxsplit=1)[0].lower() for s in specs}


def test_comparison_exists_no_backend_dependency() -> None:
    """FR-30: the comparison covers Phoenix, Langfuse and Tempo and marks unchecked claims;
    no backend package is a dependency."""
    text = COMPARISON.read_text(encoding="utf-8")
    for candidate in ("Phoenix", "Langfuse", "Tempo"):
        assert candidate in text
    for topic in REQUIRED_TOPICS:
        assert topic in text
    assert "to verify (not checked)" in text.lower()
    assert "PROVISIONAL" in text

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    names = _dependency_names(pyproject)
    assert not [n for n in names if any(b in n for b in BACKEND_PACKAGES)]
