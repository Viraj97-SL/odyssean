"""NFR-2/NFR-7: pre-commit config uses real, pinned revs and the required hooks."""

from pathlib import Path
from typing import Any

import yaml

CONFIG = Path(__file__).resolve().parents[2] / ".pre-commit-config.yaml"
REQUIRED_HOOKS = {
    "ruff-check",
    "ruff-format",
    "mypy",
    "gitleaks",
    "detect-private-key",
    "check-added-large-files",
}


def _load() -> dict[str, Any]:
    loaded = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_no_placeholder_revs() -> None:
    """Every repo rev is a concrete tag or SHA, not a kit placeholder."""
    text = CONFIG.read_text(encoding="utf-8")
    assert "placeholder" not in text.lower()
    for repo in _load()["repos"]:
        if repo["repo"] == "local":
            continue
        assert repo["rev"] not in {"", "main", "master", "HEAD"}


def test_required_hooks_present() -> None:
    hooks = {hook["id"] for repo in _load()["repos"] for hook in repo["hooks"]}
    assert hooks >= REQUIRED_HOOKS
