"""The rule-based discovery baseline the agent must beat (FR-49).

No model. It takes candidate companies from seed lists (a name, optionally with a known board),
turns each bare name into slug variants, probes every ATS vendor with each variant through the
same `verify` path `verify_board` uses, and proposes a board through the same gate, so the
acceptance rule is identical for the baseline and the agent. A probe that finds nothing leaves
nothing behind; only a live board that the rule accepts becomes a proposal.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.agents.discovery_acceptance import judge
from odyssean.agents.discovery_propose import DiscoveryGate, ProposeEmployerArgs
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import CountingVerifier
from odyssean.domain.employer import SLUG_PATTERN
from odyssean.normalise.company import normalise_company

PROBE_VENDORS: Final = (
    "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "personio"
)  # fmt: skip
_SLUG: Final = re.compile(SLUG_PATTERN)
MAX_CANDIDATES: Final = 500


class Candidate(BaseModel):
    """A company from a seed list, optionally with the board the list already names."""

    model_config = ConfigDict(frozen=True)

    name: str
    ats_vendor: str | None = None
    board_slug: str | None = None


class AcceptedBoard(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    ats_vendor: str
    board_slug: str


class BaselineReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    accepted: tuple[AcceptedBoard, ...]
    fetches: int
    skipped_known: int


def slug_variants(name: str) -> list[str]:
    """Compact, hyphenated and first-word slugs of a company name, legal suffixes dropped."""
    try:
        words = normalise_company(name).split()
    except ValueError:
        return []
    forms = ["".join(words), "-".join(words), words[0]]
    out: list[str] = []
    for form in forms:
        if form not in out and _SLUG.fullmatch(form):
            out.append(form)
    return out


def load_candidates(path: Path) -> list[Candidate]:
    """Read a seed CSV with a `name` column and optional `ats_vendor` and `board_slug`."""
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    found: list[Candidate] = []
    for row in rows[:MAX_CANDIDATES]:
        name = (row.get("name") or "").strip()
        vendor = (row.get("ats_vendor") or "").strip().lower() or None
        slug = (row.get("board_slug") or "").strip() or None
        if not name:
            continue
        found.append(Candidate(name=name, ats_vendor=vendor, board_slug=slug))
    return found


def _known_names(known: Sequence[KnownEmployer]) -> set[str]:
    keys: set[str] = set()
    for employer in known:
        try:
            keys.add(normalise_company(employer.name))
        except ValueError:
            continue
    return keys


def _is_known(candidate: Candidate, names: set[str]) -> bool:
    try:
        return normalise_company(candidate.name) in names
    except ValueError:
        return True  # a blank or unusable name is not worth a probe


def _probes(candidate: Candidate) -> list[tuple[str, str]]:
    if candidate.ats_vendor and candidate.board_slug:
        return [(candidate.ats_vendor, candidate.board_slug)]
    return [(vendor, slug) for slug in slug_variants(candidate.name) for vendor in PROBE_VENDORS]


async def _accepted_probe(
    candidate: Candidate, verifier: CountingVerifier
) -> tuple[str, str] | None:
    for vendor, slug in _probes(candidate):
        check = await verifier.verify(vendor, slug)
        if judge(check, candidate.name).accepted:
            return vendor, slug
    return None


async def run_baseline(
    candidates: Sequence[Candidate],
    verifier: CountingVerifier,
    gate: DiscoveryGate,
    *,
    known: Sequence[KnownEmployer] = (),
) -> BaselineReport:
    """Probe each candidate and propose the boards the acceptance rule accepts."""
    names = _known_names(known)
    accepted: list[AcceptedBoard] = []
    skipped = 0
    for candidate in candidates:
        if _is_known(candidate, names):
            skipped += 1
            continue
        hit = await _accepted_probe(candidate, verifier)
        if hit is None:
            continue
        try:
            args = ProposeEmployerArgs(name=candidate.name, ats_vendor=hit[0], board_slug=hit[1])
        except ValidationError:
            continue  # a name the proposal model refuses (control characters, formula start)
        outcome = await gate.propose(args)
        if outcome.disposition == "pending":
            accepted.append(AcceptedBoard(name=args.name, ats_vendor=hit[0], board_slug=hit[1]))
    return BaselineReport(accepted=tuple(accepted), fetches=verifier.fetches, skipped_known=skipped)
