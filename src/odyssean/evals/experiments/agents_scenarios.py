"""EXP-023 scenarios: what both arms of each agent are given (FR-49, FR-40, FR-46).

Agent A (discovery): seven scenarios over 38 candidate companies. Three hide-and-rediscover
batches (a seeded 30% of the bundled seed registry hidden from the tool, given back as bare
names; ground truth is the hidden employer's seed board) and four batches of new companies that
are not in the seed. Agent B (analyst): the synthetic weeks of the frozen analyst set, each
target week commented against the week before. Everything is built from committed files, so the
scenarios do not depend on a local database.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from odyssean.agents.analyst.regression import WEEKS_FILE, load_cells
from odyssean.agents.analyst.run import previous_week
from odyssean.agents.analyst.source import MetricCell
from odyssean.agents.discovery_baseline import Candidate, load_candidates
from odyssean.agents.discovery_metrics import HIDE_FRACTION, hide_split
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.normalise.company import normalise_company

HIDE_SEED: Final = 20261219
BATCH_SIZE: Final = 6
HIDE_BATCHES: Final = 3
NEW_CANDIDATES_FILE: Final = "new_candidates.csv"
TARGET_WEEKS: Final = ("2026-W49", "2026-W50")
Kind = Literal["hide", "new"]


class ScenarioDataError(ValueError):
    """A scenario input is missing or inconsistent."""


@dataclass(frozen=True)
class DiscoveryScenario:
    """One discovery batch: the registry the tools know, the names to find, and any truth."""

    scenario_id: str
    kind: Kind
    known: tuple[KnownEmployer, ...]
    candidates: tuple[Candidate, ...]
    truth: dict[str, tuple[str, str]]  # normalised candidate name -> (vendor, slug); hide only


@dataclass(frozen=True)
class AnalystScenario:
    scenario_id: str
    week: str
    dataset: str
    cells: tuple[MetricCell, ...]


def name_key(name: str) -> str:
    """The comparison key of a company name; a name that will not normalise falls back to it."""
    try:
        return normalise_company(name)
    except ValueError:
        return name.casefold().strip()


def _chunks[T](items: list[T], count: int) -> list[list[T]]:
    """`items` in `count` consecutive parts whose sizes differ by at most one, larger first."""
    base, extra = divmod(len(items), count)
    parts: list[list[T]] = []
    start = 0
    for index in range(count):
        size = base + (1 if index < extra else 0)
        parts.append(items[start : start + size])
        start += size
    return parts


def _known(candidates: list[Candidate]) -> list[KnownEmployer]:
    return [
        KnownEmployer(name=c.name, ats_vendor=c.ats_vendor, board_slug=c.board_slug)
        for c in candidates
    ]


def _bare(employer: KnownEmployer) -> Candidate:
    return Candidate(name=employer.name)


def hide_scenarios(seed_csv: Path) -> list[DiscoveryScenario]:
    registry = _known(load_candidates(seed_csv))
    visible, hidden = hide_split(registry, fraction=HIDE_FRACTION, seed=HIDE_SEED)
    scenarios: list[DiscoveryScenario] = []
    for index, part in enumerate(_chunks(hidden, HIDE_BATCHES), start=1):
        truth = {
            name_key(e.name): (str(e.ats_vendor), str(e.board_slug))
            for e in part
            if e.ats_vendor and e.board_slug
        }
        scenarios.append(
            DiscoveryScenario(
                scenario_id=f"hide-{index}",
                kind="hide",
                known=tuple(visible),
                candidates=tuple(_bare(e) for e in part),
                truth=truth,
            )
        )
    return scenarios


def load_new_names(path: Path) -> list[str]:
    with path.open(encoding="utf-8", newline="") as handle:
        names = [(row.get("name") or "").strip() for row in csv.DictReader(handle)]
    return [n for n in names if n]


def new_scenarios(seed_csv: Path, new_csv: Path) -> list[DiscoveryScenario]:
    registry = _known(load_candidates(seed_csv))
    registered = {name_key(e.name) for e in registry}
    names = load_new_names(new_csv)
    keys = [name_key(n) for n in names]
    clash = sorted(set(keys) & registered)
    if clash or len(set(keys)) != len(keys):
        raise ScenarioDataError(f"new candidates must be unique and unregistered; got {clash}")
    if len(names) % BATCH_SIZE:
        raise ScenarioDataError(f"new candidates must fill batches of {BATCH_SIZE}")
    batches = [names[i : i + BATCH_SIZE] for i in range(0, len(names), BATCH_SIZE)]
    return [
        DiscoveryScenario(
            scenario_id=f"new-{index}",
            kind="new",
            known=tuple(registry),
            candidates=tuple(Candidate(name=n) for n in batch),
            truth={},
        )
        for index, batch in enumerate(batches, start=1)
    ]


def discovery_scenarios(seed_csv: Path, exp_dir: Path) -> list[DiscoveryScenario]:
    return [*hide_scenarios(seed_csv), *new_scenarios(seed_csv, exp_dir / NEW_CANDIDATES_FILE)]


def analyst_scenarios(analyst_dir: Path) -> list[AnalystScenario]:
    """Each synthetic dataset, commented for each target week (against the week before)."""
    by_dataset = load_cells(analyst_dir / WEEKS_FILE)
    scenarios: list[AnalystScenario] = []
    for dataset in sorted(by_dataset):
        cells = by_dataset[dataset]
        weeks = {c.week for c in cells}
        for week in TARGET_WEEKS:
            if week not in weeks or previous_week(week) not in weeks:
                raise ScenarioDataError(f"{dataset}: weeks {week} and its previous are required")
            scenarios.append(AnalystScenario(f"{dataset}-{week}", week, dataset, tuple(cells)))
    return scenarios


def scenarios_digest(*paths: Path) -> str:
    """One SHA-256 over the committed scenario inputs, in the order given."""
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes())
    return digest.hexdigest()
