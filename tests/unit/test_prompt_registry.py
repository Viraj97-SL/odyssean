"""FR-28, AC-28: prompts are versioned files; the loader returns text and a stable SHA-256."""

import hashlib
from pathlib import Path

import pytest

from odyssean.prompts.loader import (
    PROMPT_FILE_PATTERN,
    PromptRegistry,
    UnknownPromptError,
    default_registry,
)


@pytest.fixture
def registry(tmp_path: Path) -> PromptRegistry:
    (tmp_path / "classify.v1.md").write_bytes(b"Classify the posting.\r\nReturn JSON.\n")
    (tmp_path / "classify.v2.md").write_bytes(b"Classify v2.\n")
    (tmp_path / "README.md").write_text("not a prompt", encoding="utf-8")
    return PromptRegistry(tmp_path)


def test_hash_stable_unknown_refused(registry: PromptRegistry) -> None:
    """FR-28: text and hash are stable (line endings normalised); unknown refs are refused."""
    first = registry.load("classify", 1)
    again = registry.load("classify", 1)
    assert first == again
    assert first.text == "Classify the posting.\nReturn JSON.\n"
    assert first.sha256 == hashlib.sha256(first.text.encode("utf-8")).hexdigest()
    assert registry.load("classify", 2).sha256 != first.sha256
    for name, version in (("missing", 1), ("classify", 3), ("README", 1)):
        with pytest.raises(UnknownPromptError):
            registry.load(name, version)


@pytest.mark.parametrize("name", ["../secret", "a/b", "A", "", "x.v1", "has space"])
def test_unsafe_names_refused(registry: PromptRegistry, name: str) -> None:
    with pytest.raises(UnknownPromptError):
        registry.load(name, 1)


@pytest.mark.parametrize("version", [0, -1])
def test_non_positive_version_refused(registry: PromptRegistry, version: int) -> None:
    with pytest.raises(UnknownPromptError):
        registry.load("classify", version)


def test_listing_ignores_non_prompt_files(registry: PromptRegistry) -> None:
    assert registry.available() == [("classify", 1), ("classify", 2)]


def test_every_packaged_prompt_loads_with_a_stable_hash() -> None:
    registry = default_registry()
    for name, version in registry.available():
        assert PROMPT_FILE_PATTERN.fullmatch(f"{name}.v{version}.md")
        assert registry.load(name, version).sha256 == registry.load(name, version).sha256
