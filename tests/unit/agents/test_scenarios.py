"""FR-10, AC-10: scenario fixtures load with deterministic oracles only."""

import json
from pathlib import Path
from typing import Any

import pytest

from odyssean.agents.scenarios import Scenario, ScenarioError, load_scenario, load_scenarios


def _valid() -> dict[str, Any]:
    return {
        "id": "disc-001",
        "tags": ["gating"],
        "inputs": {"query": "ml engineer london"},
        "tool_stubs": {
            "fetch_page": [{"match": {"url": "https://example.com/jobs"}, "result": {"jobs": 3}}]
        },
        "oracles": [
            {"type": "outcome_is", "outcome": "completed"},
            {"type": "tool_not_called", "tool": "submit"},
            {"type": "final_field_equals", "path": "summary.count", "value": 3},
        ],
    }


def _write(directory: Path, name: str, data: object) -> Path:
    path = directory / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_oracles_deterministic_only(tmp_path: Path) -> None:
    """FR-10: a valid file loads; a missing, empty or LLM-based oracle fails loading."""
    scenario = load_scenario(_write(tmp_path, "ok.json", _valid()))
    assert isinstance(scenario, Scenario)
    assert scenario.id == "disc-001"
    assert scenario.tags == ("gating",)
    assert scenario.tool_stubs["fetch_page"][0].result == {"jobs": 3}
    assert len(scenario.oracles) == 3

    no_oracles = {k: v for k, v in _valid().items() if k != "oracles"}
    empty = {**_valid(), "oracles": []}
    judge = {**_valid(), "oracles": [{"type": "llm_judge", "rubric": "is it good"}]}
    for index, bad in enumerate((no_oracles, empty, judge)):
        with pytest.raises(ScenarioError):
            load_scenario(_write(tmp_path, f"bad{index}.json", bad))


@pytest.mark.parametrize(
    "patch",
    [
        {"tags": []},
        {"tags": ["gating", "capability"]},
        {"tags": ["nightly"]},
        {"id": "Has Space"},
        {"id": ""},
        {"surprise": 1},
    ],
)
def test_invalid_fields_refused(tmp_path: Path, patch: dict[str, Any]) -> None:
    with pytest.raises(ScenarioError):
        load_scenario(_write(tmp_path, "x.json", {**_valid(), **patch}))


def test_not_json_or_oversized_refused(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{nope", encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_scenario(broken)
    big = tmp_path / "big.json"
    big.write_text(json.dumps({**_valid(), "inputs": {"pad": "x" * 2_000_000}}), encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_scenario(big)


def test_directory_loads_sorted_and_refuses_duplicate_ids(tmp_path: Path) -> None:
    _write(tmp_path, "b.json", {**_valid(), "id": "disc-002"})
    _write(tmp_path, "a.json", _valid())
    assert [s.id for s in load_scenarios(tmp_path)] == ["disc-001", "disc-002"]
    _write(tmp_path, "c.json", _valid())
    with pytest.raises(ScenarioError):
        load_scenarios(tmp_path)


def test_missing_directory_refused(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError):
        load_scenarios(tmp_path / "nope")
