"""Load a prompt file by name and version, returning its text and SHA-256 (FR-28).

Line endings are normalised to LF before hashing, so a Windows checkout and a Linux one yield
the same hash. Names are restricted to `[a-z][a-z0-9_]*`, which rules out path traversal.
"""

from __future__ import annotations

import hashlib
import re
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

NAME_PATTERN: Final = re.compile(r"[a-z][a-z0-9_]*")
PROMPT_FILE_PATTERN: Final = re.compile(r"(?P<name>[a-z][a-z0-9_]*)\.v(?P<version>[1-9][0-9]*)\.md")
PACKAGE: Final = "odyssean.prompts"


class UnknownPromptError(LookupError):
    """The requested prompt name or version does not exist."""


class Prompt(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    version: int
    text: str
    sha256: str


class PromptRegistry:
    """Prompts stored as `<name>.v<N>.md` in one directory."""

    def __init__(self, root: Traversable | Path) -> None:
        self._root = root

    def available(self) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []
        for entry in self._root.iterdir():
            match = PROMPT_FILE_PATTERN.fullmatch(entry.name)
            if match and entry.is_file():
                found.append((match["name"], int(match["version"])))
        return sorted(found)

    def load(self, name: str, version: int) -> Prompt:
        if not NAME_PATTERN.fullmatch(name) or version < 1:
            raise UnknownPromptError(f"invalid prompt reference {name!r} v{version}")
        entry = self._root.joinpath(f"{name}.v{version}.md")
        if not entry.is_file():
            raise UnknownPromptError(f"no prompt {name!r} version {version}")
        text = entry.read_bytes().decode("utf-8").replace("\r\n", "\n")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return Prompt(name=name, version=version, text=text, sha256=digest)


def default_registry() -> PromptRegistry:
    """The registry over the prompt files shipped inside the package."""
    return PromptRegistry(resources.files(PACKAGE))


def load_prompt(name: str, version: int) -> Prompt:
    return default_registry().load(name, version)
