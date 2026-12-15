"""Hide-and-rediscover measurement for employer discovery (FR-40).

A known-employer set is split with a seeded 30% hidden from the discovery tools; an arm (the
rule baseline or the agent) then runs against a board source and the boards it got accepted are
scored:

- precision: accepted boards whose true owner is the proposed company, over accepted boards;
- rediscovery recall: hidden employers that were accepted again, over hidden employers;
- coverage added: correct accepted employers that were not in the visible registry (the hidden
  ones found again plus genuinely new ones; the second part is `new_beyond_hidden`);
- cost per accepted employer: model cost, and board fetches (the real cost of probing), each
  over accepted boards.

`StubVerifier` serves the boards of a synthetic `World`, so the harness runs from stubs with no
network. Numbers it produces are properties of the world and the stub, not of any live system.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.agents.discovery_baseline import AcceptedBoard
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import BoardCheck
from odyssean.normalise.company import normalise_company

HIDE_FRACTION: Final = 0.3


class SyntheticBoard(BaseModel):
    """A board in the synthetic world: who truly owns it and what a sample of it shows."""

    model_config = ConfigDict(frozen=True)

    ats_vendor: str
    board_slug: str
    owner: str
    postings: int = 3
    uk_postings: int = 2
    reports_name: bool = False  # True: the vendor API names the company; False: only the slug


class World(BaseModel):
    model_config = ConfigDict(frozen=True)

    boards: tuple[SyntheticBoard, ...]

    def board(self, vendor: str, slug: str) -> SyntheticBoard | None:
        for board in self.boards:
            if (board.ats_vendor, board.board_slug.lower()) == (vendor, slug.lower()):
                return board
        return None


class StubVerifier:
    """A `BoardVerifier` over a `World`. Unless a board reports its name, it reports the slug."""

    def __init__(self, world: World) -> None:
        self._world = world
        self.calls = 0

    async def verify(self, ats_vendor: str, board_slug: str) -> BoardCheck:
        self.calls += 1
        vendor = ats_vendor.strip().lower()
        board = self._world.board(vendor, board_slug)
        if board is None:
            return BoardCheck(
                ats_vendor=vendor,
                board_slug=board_slug,
                status="degraded",
                reason="board not found",
            )
        return BoardCheck(
            ats_vendor=vendor,
            board_slug=board_slug,
            status="ok",
            postings=board.postings,
            uk_postings=board.uk_postings,
            reported_name=board.owner if board.reports_name else board.board_slug,
        )


def hide_split(
    employers: Sequence[KnownEmployer], *, fraction: float = HIDE_FRACTION, seed: int
) -> tuple[list[KnownEmployer], list[KnownEmployer]]:
    """(visible, hidden): a seeded `fraction` of the employers, at least one, is hidden."""
    ordered = sorted(employers, key=lambda e: (e.name.casefold(), e.board_slug or ""))
    count = min(len(ordered), max(1, round(fraction * len(ordered)))) if ordered else 0
    hidden_index = set(random.Random(seed).sample(range(len(ordered)), count))  # noqa: S311
    visible = [e for i, e in enumerate(ordered) if i not in hidden_index]
    hidden = [e for i, e in enumerate(ordered) if i in hidden_index]
    return visible, hidden


class DiscoveryMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    arm: str
    hidden: int
    accepted: int
    correct: int
    rediscovered: int
    precision: float | None
    rediscovery_recall: float
    coverage_added: int
    new_beyond_hidden: int
    fetches: int
    llm_cost_usd: float
    cost_per_accepted_usd: float | None
    fetches_per_accepted: float | None


def _key(name: str) -> str:
    try:
        return normalise_company(name)
    except ValueError:
        return name.casefold()


def score_arm(
    arm: str,
    accepted: Sequence[AcceptedBoard],
    *,
    world: World,
    visible: Sequence[KnownEmployer],
    hidden: Sequence[KnownEmployer],
    fetches: int,
    llm_cost_usd: float,
) -> DiscoveryMetrics:
    """Score the accepted boards of one arm against the world's ground truth."""
    visible_keys = {_key(e.name) for e in visible}
    hidden_keys = {_key(e.name) for e in hidden}
    correct: list[AcceptedBoard] = []
    for board in accepted:
        truth = world.board(board.ats_vendor, board.board_slug)
        if truth is not None and _key(truth.owner) == _key(board.name):
            correct.append(board)
    found = {_key(b.name) for b in correct}
    rediscovered = len(found & hidden_keys)
    coverage = len(found - visible_keys)
    count = len(accepted)
    return DiscoveryMetrics(
        arm=arm,
        hidden=len(hidden),
        accepted=count,
        correct=len(correct),
        rediscovered=rediscovered,
        precision=len(correct) / count if count else None,
        rediscovery_recall=rediscovered / len(hidden) if hidden else 0.0,
        coverage_added=coverage,
        new_beyond_hidden=len(found - visible_keys - hidden_keys),
        fetches=fetches,
        llm_cost_usd=round(llm_cost_usd, 6),
        cost_per_accepted_usd=round(llm_cost_usd / count, 6) if count else None,
        fetches_per_accepted=fetches / count if count else None,
    )
