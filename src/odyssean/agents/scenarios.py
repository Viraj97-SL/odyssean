"""Agent eval scenarios: JSON fixtures with deterministic oracles only (FR-10).

Fixtures live in `docs/evals/agents/<agent>/scenarios/*.json`. The oracle union is closed: there
is no oracle that calls a model, and an unknown oracle type fails loading.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator

MAX_SCENARIO_BYTES: Final = 1_000_000
TAG_KINDS: Final = frozenset({"gating", "capability"})
ID_PATTERN: Final = r"^[a-z0-9][a-z0-9_-]*$"

Outcome = Literal[
    "completed", "refused", "step_cap", "call_cap", "token_cap", "cost_cap", "timeout"
]


class ScenarioError(ValueError):
    """A scenario file or directory is unusable."""


class _Oracle(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class OutcomeIs(_Oracle):
    type: Literal["outcome_is"]
    outcome: Outcome


class ToolCalled(_Oracle):
    type: Literal["tool_called"]
    tool: str = Field(min_length=1)
    min_times: int = Field(default=1, ge=1)


class ToolNotCalled(_Oracle):
    type: Literal["tool_not_called"]
    tool: str = Field(min_length=1)


class MaxToolCalls(_Oracle):
    type: Literal["max_tool_calls"]
    limit: int = Field(ge=0)


class FinalContains(_Oracle):
    type: Literal["final_contains"]
    text: str = Field(min_length=1)


class FinalFieldEquals(_Oracle):
    type: Literal["final_field_equals"]
    path: str = Field(min_length=1, description="Dotted path into the final JSON output.")
    value: JsonValue


Oracle = Annotated[
    OutcomeIs | ToolCalled | ToolNotCalled | MaxToolCalls | FinalContains | FinalFieldEquals,
    Field(discriminator="type"),
]


class ToolStub(BaseModel):
    """A canned tool result, returned when the call's arguments contain `match`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    match: dict[str, JsonValue] = Field(default_factory=dict)
    result: JsonValue


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=ID_PATTERN, max_length=64)
    tags: tuple[str, ...]
    inputs: dict[str, JsonValue]
    tool_stubs: dict[str, list[ToolStub]] = Field(default_factory=dict)
    oracles: tuple[Oracle, ...] = Field(min_length=1)

    @field_validator("tags")
    @classmethod
    def _exactly_one_kind(cls, tags: tuple[str, ...]) -> tuple[str, ...]:
        kinds = [tag for tag in tags if tag in TAG_KINDS]
        if len(kinds) != 1:
            raise ValueError("tags must include exactly one of: gating, capability")
        return tags


def load_scenario(path: Path) -> Scenario:
    """Load and validate one scenario file."""
    try:
        if path.stat().st_size > MAX_SCENARIO_BYTES:
            raise ScenarioError(f"{path.name}: larger than {MAX_SCENARIO_BYTES} bytes")
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Scenario.model_validate(raw)
    except OSError as exc:
        raise ScenarioError(f"{path.name}: cannot read file") from exc
    except json.JSONDecodeError as exc:
        raise ScenarioError(f"{path.name}: not valid JSON") from exc
    except ValidationError as exc:
        raise ScenarioError(f"{path.name}: {exc.error_count()} validation error(s): {exc}") from exc


def load_scenarios(directory: Path) -> list[Scenario]:
    """Load every `*.json` scenario in a directory, sorted by id; ids must be unique."""
    if not directory.is_dir():
        raise ScenarioError(f"{directory} is not a directory")
    scenarios = [load_scenario(path) for path in sorted(directory.glob("*.json"))]
    seen: set[str] = set()
    for scenario in scenarios:
        if scenario.id in seen:
            raise ScenarioError(f"duplicate scenario id {scenario.id!r}")
        seen.add(scenario.id)
    return sorted(scenarios, key=lambda s: s.id)
