"""`propose_employer`: verify, judge, then write to the proposal store and nowhere else (FR-39).

The tool never trusts the model's account of a board: it samples the board itself (through the
same verifier `verify_board` uses) and applies the acceptance rule. An accepted board becomes a
`pending` employer proposal for a person to approve. Anything else is stored for the record as
kind `employer_unverified`, already `rejected`, with the reason (`rejected_unverified`); the
proposal status column has no room for a longer status and needs no migration this way. A board
already in the registry, or already proposed in this run, is neither fetched nor proposed again.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Self

from pydantic import BaseModel, model_validator

from odyssean.agents.discovery_acceptance import judge
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import BoardVerifier
from odyssean.agents.proposals import EMPLOYER_KIND, EmployerProposal, ProposalStore
from odyssean.agents.tools import Tool, make_tool

UNVERIFIED_KIND = "employer_unverified"
Disposition = Literal["pending", "rejected_unverified", "duplicate"]


class ProposeEmployerArgs(EmployerProposal):
    """An employer proposal that must name its board."""

    @model_validator(mode="after")
    def _board_required(self) -> Self:
        if self.ats_vendor is None or self.board_slug is None:
            raise ValueError("ats_vendor and board_slug are required")
        return self


class ProposeEmployerOut(BaseModel):
    disposition: Disposition
    reason: str
    proposal_id: str


def _key(vendor: str | None, slug: str | None) -> tuple[str, str]:
    return ((vendor or "").lower(), (slug or "").lower())


class DiscoveryGate:
    """Applies the acceptance rule and records the outcome for one run."""

    def __init__(
        self,
        verifier: BoardVerifier,
        store: ProposalStore,
        *,
        run_id: str,
        known: Sequence[KnownEmployer] = (),
    ) -> None:
        self._verifier = verifier
        self._store = store
        self._run_id = run_id
        self._registered = {_key(e.ats_vendor, e.board_slug) for e in known if e.board_slug}
        self._proposed: set[tuple[str, str]] = set()

    async def propose(self, args: ProposeEmployerArgs) -> ProposeEmployerOut:
        key = _key(args.ats_vendor, args.board_slug)
        if key in self._registered:
            return self._reject(args, "already_known", "rejected_unverified")
        if key in self._proposed:
            return self._reject(args, "duplicate_in_run", "duplicate", record=False)
        assert args.ats_vendor is not None  # noqa: S101 - guaranteed by the model validator
        assert args.board_slug is not None  # noqa: S101
        check = await self._verifier.verify(args.ats_vendor, args.board_slug)
        verdict = judge(check, args.name)
        if not verdict.accepted:
            return self._reject(args, verdict.reason, "rejected_unverified")
        self._proposed.add(key)
        stored = self._store.add(self._run_id, EMPLOYER_KIND, args.model_dump(mode="json"))
        return ProposeEmployerOut(
            disposition="pending", reason=verdict.reason, proposal_id=stored.proposal_id
        )

    def _reject(
        self,
        args: ProposeEmployerArgs,
        reason: str,
        disposition: Disposition,
        *,
        record: bool = True,
    ) -> ProposeEmployerOut:
        proposal_id = ""
        if record:
            payload = {
                **args.model_dump(mode="json"),
                "disposition": "rejected_unverified",
                "reason": reason,
            }
            stored = self._store.add(self._run_id, UNVERIFIED_KIND, payload)
            proposal_id = self._store.decide(stored.proposal_id, approve=False).proposal_id
        return ProposeEmployerOut(disposition=disposition, reason=reason, proposal_id=proposal_id)


def propose_employer_tool(gate: DiscoveryGate) -> Tool:
    """`propose_employer` (effect `propose`): the only way the agent leaves anything behind."""
    return make_tool(
        "propose_employer",
        "Propose an employer and its ATS board for human review. The board is re-verified; "
        "only a live, UK, name-matched board is accepted, and nothing changes until a person "
        "approves it.",
        "propose",
        ProposeEmployerArgs,
        ProposeEmployerOut,
        gate.propose,
    )
