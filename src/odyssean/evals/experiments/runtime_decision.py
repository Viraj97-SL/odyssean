"""The pre-registered EXP-022 decision rule, applied to both arms' stored metrics.

Arm B replaces arm A as the default only if all four hold: B passes every conformance check; B's
mean pass^3 beats A's by at least 0.05 and B is higher by at least 0.05 on at least as many
scenarios as it is lower on; B's code size is at most 10% above A's; B adds at most 5 packages.
Scenario clause as computed: B is up by 0.05 or more on at least as many scenarios as it is
down on at all (any drop below A, however small).
The licence part of the last condition ("verified") is a maintainer check and is reported as
pending, never assumed. Otherwise arm A stays; a behavioural tie goes to the smaller, lighter arm.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from odyssean.evals.records import ArmRecord

ARM_A: Final = "hand-written"
ARM_B: Final = "pydantic-ai"
MIN_GAIN: Final = 0.05
MAX_SIZE_RATIO: Final = 1.10
MAX_ADDED_PACKAGES: Final = 5
PASS_POW_3: Final = "pass_pow_3"  # noqa: S105 - a metric name, not a credential


def keys_digest(keys: frozenset[str]) -> str:
    """sha256 over the sorted recording keys an arm used."""
    return hashlib.sha256("\n".join(sorted(keys)).encode("utf-8")).hexdigest()


def recordings_note(by_arm: Mapping[str, frozenset[str]]) -> str:
    """What the arms shared, computed from the recording keys each one actually used."""
    if not by_arm:
        return "no recordings were used"
    if len(by_arm) == 1:
        ((arm, keys),) = by_arm.items()
        return f"{arm} used {len(keys)} recordings"
    a, b = by_arm.get(ARM_A, frozenset()), by_arm.get(ARM_B, frozenset())
    if a == b:
        return (
            f"both arms replayed the same {len(a)} recordings: identical model output, "
            "as pre-registered"
        )
    shared = len(a & b)
    if shared == 0:
        return (
            f"each arm used its own recordings ({len(a)} and {len(b)}); "
            "the arms did not see identical model output"
        )
    return (
        f"the arms shared {shared} of their recordings ({len(a)} and {len(b)}); "
        "model output was only partly identical"
    )


@dataclass(frozen=True)
class RuntimeVerdict:
    complete: bool
    replaces_default: bool
    default: str
    conditions: dict[str, bool]
    behaviour_tie: bool
    notes: tuple[str, ...]


def _metrics(record: ArmRecord) -> dict[str, float]:
    return {m.name: m.value for m in record.outcome.metrics if m.value is not None}


def _per_scenario(metrics: dict[str, float]) -> dict[str, float]:
    prefix = f"{PASS_POW_3}."
    return {k.removeprefix(prefix): v for k, v in metrics.items() if k.startswith(prefix)}


def _scenario_tally(a: dict[str, float], b: dict[str, float]) -> tuple[int, int, int]:
    """(scenarios compared, scenarios B is up 0.05 or more on, scenarios B is down on at all)."""
    pa, pb = _per_scenario(a), _per_scenario(b)
    diffs = [pb[k] - pa[k] for k in sorted(set(pa) & set(pb))]
    return len(diffs), sum(1 for d in diffs if d >= MIN_GAIN), sum(1 for d in diffs if d < 0)


def _conditions(
    a: dict[str, float], b: dict[str, float], conformance_total: float
) -> dict[str, bool]:
    compared, wins, losses = _scenario_tally(a, b)
    return {
        "b_passes_full_conformance": b.get("conformance_passed", 0.0) == conformance_total,
        "b_mean_pass_pow_3_higher_by_0.05": compared > 0
        and b[PASS_POW_3] - a[PASS_POW_3] >= MIN_GAIN,
        "b_wins_at_least_as_many_scenarios_as_it_loses": compared > 0 and wins >= losses,
        "b_code_size_within_10_percent": b["code_lines"] <= a["code_lines"] * MAX_SIZE_RATIO,
        "b_adds_at_most_5_packages": b["added_packages"] <= MAX_ADDED_PACKAGES,
    }


def _conformance_total(record: ArmRecord) -> float:
    return float(next(m.n for m in record.outcome.metrics if m.name == "conformance_passed"))


def decide(
    records: list[ArmRecord], recordings: Mapping[str, frozenset[str]] | None = None
) -> RuntimeVerdict:
    """The verdict from both arms' records; incomplete (arm A stays) when an arm is missing."""
    ok = {r.manifest.arm: r for r in records if r.outcome.status == "ok"}
    by_arm = {arm: _metrics(r) for arm, r in ok.items()}
    if ARM_A not in by_arm or ARM_B not in by_arm:
        missing = [arm for arm in (ARM_A, ARM_B) if arm not in by_arm]
        return RuntimeVerdict(
            False, False, ARM_A, {}, False, (f"no result yet for: {', '.join(missing)}",)
        )
    a, b = by_arm[ARM_A], by_arm[ARM_B]
    conditions = _conditions(a, b, _conformance_total(ok[ARM_B]))
    _, wins, losses = _scenario_tally(a, b)
    tie = abs(b[PASS_POW_3] - a[PASS_POW_3]) < MIN_GAIN
    replaces = all(conditions.values())
    notes = [
        "licences of the added packages need the maintainer's check (rule: Apache-2.0)",
        f"scenario clause as computed: pydantic-ai is up by 0.05 or more on {wins} scenario(s) "
        f"and down at all on {losses}; it needs at least as many up as down",
    ]
    if recordings:
        notes.append(recordings_note(recordings))
    if tie:
        notes.append("behaviour is a tie: the smaller and lighter arm wins")
    default = ARM_B if replaces else ARM_A
    return RuntimeVerdict(True, replaces, default, conditions, tie, tuple(notes))
