"""EXP-023 scenarios are fixed by the pre-registration: counts, seed, no registered name."""

from pathlib import Path

import pytest

from odyssean.evals.experiments.agents_scenarios import (
    ScenarioDataError,
    analyst_scenarios,
    discovery_scenarios,
    name_key,
    new_scenarios,
)
from odyssean.seed import seed_path

ROOT = Path(__file__).resolve().parents[3]
EXP_DIR = ROOT / "docs" / "evals" / "agents" / "exp023"


def test_discovery_scenarios_match_the_preregistration() -> None:
    scenarios = discovery_scenarios(seed_path(), EXP_DIR)
    sizes = {s.scenario_id: len(s.candidates) for s in scenarios}
    assert sizes == {
        "hide-1": 5, "hide-2": 5, "hide-3": 4, "new-1": 6, "new-2": 6, "new-3": 6, "new-4": 6
    }  # fmt: skip
    hidden = [c.name for s in scenarios if s.kind == "hide" for c in s.candidates]
    assert len(hidden) == 14  # a seeded 30% of the 47 seed employers
    for scenario in scenarios:
        known = {name_key(e.name) for e in scenario.known}
        names = {name_key(c.name) for c in scenario.candidates}
        assert not known & names, scenario.scenario_id  # nothing to find is already known
        if scenario.kind == "hide":
            assert set(scenario.truth) == names
        assert all(c.ats_vendor is None for c in scenario.candidates)  # bare names only
    new_known = {len(s.known) for s in scenarios if s.kind == "new"}
    assert new_known == {47}


def test_new_candidates_that_are_registered_are_refused(tmp_path: Path) -> None:
    bad = tmp_path / "new.csv"
    bad.write_text("name\nStripe\n" + "X\n" * 5, encoding="utf-8")
    with pytest.raises(ScenarioDataError):
        new_scenarios(seed_path(), bad)


def test_analyst_scenarios_are_each_target_week_of_each_dataset() -> None:
    scenarios = analyst_scenarios(ROOT / "docs" / "evals" / "analyst")
    assert [s.scenario_id for s in scenarios] == [
        f"s{i}-{w}" for i in (1, 2, 3) for w in ("2026-W49", "2026-W50")
    ]
