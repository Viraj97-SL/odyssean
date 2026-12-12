"""The user's enable/disable choices for sources, kept in `<data_dir>/sources.json`.

The registry holds this state in memory; the file makes `sources enable` outlive the process.
A file that cannot be read is an error, not an empty state: silently forgetting a disabled
source could start fetching from it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.domain.errors import ConfigurationError

STATE_FILENAME: Final = "sources.json"


class SourceChoices(BaseModel):
    """Source ids the user enabled (opt-in) and disabled (default-on)."""

    model_config = ConfigDict(frozen=True)

    enabled: frozenset[str] = frozenset()
    disabled: frozenset[str] = frozenset()

    def with_enabled(self, source_id: str) -> SourceChoices:
        return SourceChoices(
            enabled=self.enabled | {source_id}, disabled=self.disabled - {source_id}
        )

    def with_disabled(self, source_id: str) -> SourceChoices:
        return SourceChoices(
            enabled=self.enabled - {source_id}, disabled=self.disabled | {source_id}
        )


def state_path(data_dir: Path) -> Path:
    return data_dir / STATE_FILENAME


def load_choices(data_dir: Path) -> SourceChoices:
    """The saved choices; an absent file means the defaults."""
    path = state_path(data_dir)
    if not path.exists():
        return SourceChoices()
    try:
        return SourceChoices.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ValidationError) as exc:
        raise ConfigurationError(f"cannot read {path}: fix or delete it ({exc})") from exc


def save_choices(data_dir: Path, choices: SourceChoices) -> None:
    """Write atomically so an interrupted write never leaves a half file."""
    path = state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"enabled": sorted(choices.enabled), "disabled": sorted(choices.disabled)}
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)
