"""Which tasks make up each v0 silver stage, and how their labels become golden items (T76).

A stage combines single-label tasks: attributes asks six questions about each posting, skills one
yes/no question per (posting, candidate skill), dedup one relation per pair, normalise two
independent questions. A unit (posting or pair) enters the golden file only when every one of its
questions was decided (agreed or adjudicated); anything else is left out and counted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.metrics.golden import GoldenItem
from odyssean.metrics.labelling import LabelItem, LabellingResult
from odyssean.metrics.labelling_prompts import LabelTask
from odyssean.metrics.silver_inputs import SilverPosting
from odyssean.metrics.silver_tasks import (
    EMPLOYMENT,
    LOCATION,
    NONE,
    RELATION,
    ROLE_FAMILY,
    SALARY_MAX,
    SALARY_MIN,
    SENIORITY,
    SKILL,
    SPONSORSHIP,
    WORK_MODEL,
    pair_items,
    posting_items,
    skill_items,
)

SPONSOR_VALUE: Final = {"yes": True, "no": False, "unstated": None}
Maker = Callable[..., GoldenItem]
Labels = dict[str, dict[str, str]]  # task name -> unit id -> decided label


@dataclass(frozen=True)
class StagePlan:
    """The questions of one stage, and the raw inputs needed to rebuild the golden items."""

    tasks: dict[str, tuple[LabelTask, list[LabelItem]]]
    inputs: Mapping[str, Mapping[str, object]]
    candidates: Mapping[str, tuple[str, ...]]


def stage_plan(
    stage: str,
    *,
    postings: Sequence[SilverPosting],
    pairs: Sequence[tuple[str, dict[str, str], dict[str, str]]],
    locations: Sequence[tuple[str, dict[str, str]]],
) -> StagePlan:
    cands = {p.item_id: p.candidate_skills for p in postings}
    posts = {p.item_id: dict(p.fields) for p in postings}
    if stage == "dedup":
        inputs: dict[str, dict[str, object]] = {i: {"a": a, "b": b} for i, a, b in pairs}
        return StagePlan({"relation": (RELATION, pair_items(pairs))}, inputs, {})
    if stage == "attributes":
        tasks = (ROLE_FAMILY, SENIORITY, WORK_MODEL, SPONSORSHIP, SALARY_MIN, SALARY_MAX)
        return StagePlan(
            {t.label_key: (t, posting_items(postings)) for t in tasks}, dict(posts), {}
        )
    if stage == "skills":
        return StagePlan({"skill": (SKILL, skill_items(postings))}, dict(posts), cands)
    loc_items = [LabelItem(item_id=i, fields=f) for i, f in locations]
    return StagePlan(
        {"employment": (EMPLOYMENT, posting_items(postings)), "location": (LOCATION, loc_items)},
        {**posts, **{i: dict(f) for i, f in locations}},
        {},
    )


def _decided(results: Mapping[str, LabellingResult]) -> Labels:
    return {
        name: {o.item_id: o.label for o in r.outcomes if o.label is not None}
        for name, r in results.items()
    }


def _adjudicated(results: Mapping[str, LabellingResult]) -> dict[str, set[str]]:
    return {
        name: {o.item_id for o in r.outcomes if o.status == "adjudicated"}
        for name, r in results.items()
    }


def _salary(low: str, high: str) -> tuple[int | None, int | None] | None:
    """Annual GBP bounds from the two labels; None when they contradict each other."""
    if low == NONE and high == NONE:
        return None, None
    if NONE in (low, high) or int(low) > int(high):
        return None
    return int(low) * 1000, int(high) * 1000


def _attributes(unit: str, d: Labels) -> dict[str, object] | None:
    if any(unit not in d[k] for k in d):
        return None
    pay = _salary(d["salary_min_k"][unit], d["salary_max_k"][unit])
    if pay is None:
        return None
    return {
        "role_family": d["role_family"][unit],
        "seniority": d["seniority"][unit],
        "work_model": d["work_model"][unit],
        "offers_sponsorship": SPONSOR_VALUE[d["offers_sponsorship"][unit]],
        "salary_min_gbp_year": pay[0],
        "salary_max_gbp_year": pay[1],
    }


def assemble_stage(
    stage: str, plan: StagePlan, results: Mapping[str, LabellingResult], make: Maker
) -> tuple[list[GoldenItem], int]:
    """Golden items for the decided units, and how many units were left out."""
    decided, adj = _decided(results), _adjudicated(results)
    golden: list[GoldenItem] = []
    units = sorted(plan.inputs)
    for unit in units:
        labels = _labels_for(stage, unit, plan, decided)
        if labels is None:
            continue
        flagged = any(unit in a or any(i.startswith(f"{unit}::") for i in a) for a in adj.values())
        golden.append(make(unit, dict(plan.inputs[unit]), labels, len(golden), adj=flagged))
    return golden, len(units) - len(golden)


def _labels_for(
    stage: str, unit: str, plan: StagePlan, decided: Labels
) -> dict[str, object] | None:
    if stage == "dedup":
        label = decided["relation"].get(unit)
        if label is None:
            return None
        return {"is_duplicate": label == "duplicate", "relation": label}
    if stage == "attributes":
        return _attributes(unit, decided)
    if stage == "skills":
        answers = [decided["skill"].get(f"{unit}::{s}") for s in plan.candidates[unit]]
        if any(a is None for a in answers):
            return None
        chosen = [s for s, a in zip(plan.candidates[unit], answers, strict=True) if a == "yes"]
        return {"skills": sorted(chosen)}
    if unit in decided["location"] or unit.startswith("silver-loc-"):
        label = decided["location"].get(unit)
        return None if label is None else {"location_country": label}
    label = decided["employment"].get(unit)
    return None if label is None else {"employment_type": label}
