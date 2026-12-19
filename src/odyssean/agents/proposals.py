"""Proposals: the only thing an agent can leave behind (FR-37, T-61).

A `propose` tool stores a validated proposal with status `pending` in the eval store. A human
approves or rejects it. Approving an employer proposal writes a CSV that `odyssean employers
import` accepts; nothing here opens or writes the jobs database (a static test guards the
imports of this package).
"""

from __future__ import annotations

import csv
import hashlib
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator
from sqlalchemy import Engine, insert, select, update

from odyssean.agents.runtime import AgentResult
from odyssean.agents.tools import Tool, make_tool
from odyssean.domain.employer import ATS_VENDORS, MAX_NAME_CHARS, SLUG_PATTERN
from odyssean.storage.eval_tables import agent_run, proposal

Status = Literal["pending", "approved", "rejected"]
EMPLOYER_KIND: Final = "employer"
CSV_HEADER: Final = ("name", "ats_vendor", "board_slug", "companies_house_number", "active")
_FORMULA_START: Final = ("=", "+", "-", "@")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")
DETAIL_CHARS: Final = 120


class ProposalError(ValueError):
    """A proposal is missing, already decided, or not exportable."""


class EmployerProposal(BaseModel):
    """A proposed employer. Validated like the registry's own CSV rows, plus formula safety."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS)
    ats_vendor: str | None = None
    board_slug: str | None = Field(default=None, pattern=SLUG_PATTERN)

    @field_validator("name")
    @classmethod
    def _plain_name(cls, value: str) -> str:
        name = value.strip()
        if not name or _CONTROL.search(name):
            raise ValueError("name must be non-blank text without control characters")
        if name.startswith(_FORMULA_START):
            raise ValueError("name must not start with a spreadsheet formula character")
        return name

    @field_validator("ats_vendor")
    @classmethod
    def _known_vendor(cls, value: str | None) -> str | None:
        if value is None:
            return None
        vendor = value.strip().lower()
        if vendor not in ATS_VENDORS:
            raise ValueError(f"ats_vendor must be one of {sorted(ATS_VENDORS)}")
        return vendor

    @model_validator(mode="after")
    def _board_together(self) -> Self:
        if (self.ats_vendor is None) != (self.board_slug is None):
            raise ValueError("ats_vendor and board_slug must be given together")
        return self


class ProposalReceipt(BaseModel):
    proposal_id: str
    status: Status


class StoredProposal(BaseModel):
    model_config = ConfigDict(frozen=True)

    proposal_id: str
    run_id: str
    kind: str
    payload: dict[str, JsonValue]
    status: Status
    created_at: datetime
    decided_at: datetime | None


class StoredRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    agent: str
    runtime: str
    outcome: str
    cap: str | None
    steps: int
    llm_calls: int
    tool_calls: int
    tokens: int
    cost_usd: float


class ProposalStore:
    """Agent runs and proposals in the eval store."""

    def __init__(self, engine: Engine, *, deterministic_ids: bool = False) -> None:
        """`deterministic_ids` derives each id from the run id and its order within the run.

        Proposal ids reach the model in tool results, so a replayed run only finds its recorded
        answers if the ids repeat; evaluation runs set it, normal use keeps random ids.
        """
        self.engine = engine
        self._deterministic = deterministic_ids
        self._issued: dict[str, int] = {}

    def _new_id(self, run_id: str) -> str:
        if not self._deterministic:
            return f"p_{uuid.uuid4().hex[:16]}"
        count = self._issued.get(run_id, 0)
        self._issued[run_id] = count + 1
        return "p_" + hashlib.sha256(f"{run_id}:{count}".encode()).hexdigest()[:16]

    def begin_run(self, run_id: str, *, agent: str, runtime: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(agent_run).values(
                    run_id=run_id, agent=agent, runtime=runtime, outcome="running",
                    steps=0, llm_calls=0, tool_calls=0, tokens=0, cost_usd=0.0,
                    created_at=datetime.now(UTC),
                )
            )  # fmt: skip

    def finish_completed(self, run_id: str, final: dict[str, JsonValue]) -> None:
        """Close `run_id` as completed (for runs a report replays rather than an agent drives)."""
        self.finish_run(AgentResult(run_id=run_id, outcome="completed", final=final))

    def finish_run(self, result: AgentResult) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(agent_run)
                .where(agent_run.c.run_id == result.run_id)
                .values(
                    outcome=result.outcome, cap=result.cap,
                    detail=(result.detail or "")[:DETAIL_CHARS] or None,
                    steps=result.steps, llm_calls=result.llm_calls,
                    tool_calls=result.tool_calls, tokens=result.tokens,
                    cost_usd=result.cost_usd, finished_at=datetime.now(UTC),
                )
            )  # fmt: skip

    def get_run(self, run_id: str) -> StoredRun:
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(agent_run).where(agent_run.c.run_id == run_id))
                .mappings()
                .first()
            )
        if row is None:
            raise ProposalError(f"no agent run {run_id!r}")
        return StoredRun(**{k: row[k] for k in StoredRun.model_fields})

    def add(self, run_id: str, kind: str, payload: dict[str, JsonValue]) -> StoredProposal:
        proposal_id = self._new_id(run_id)
        with self.engine.begin() as conn:
            conn.execute(
                insert(proposal).values(
                    proposal_id=proposal_id, run_id=run_id, kind=kind, payload=payload,
                    status="pending", created_at=datetime.now(UTC),
                )
            )  # fmt: skip
        return self.get(proposal_id)

    def get(self, proposal_id: str) -> StoredProposal:
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(proposal).where(proposal.c.proposal_id == proposal_id))
                .mappings()
                .first()
            )
        if row is None:
            raise ProposalError(f"no proposal {proposal_id!r}")
        return StoredProposal(**row)

    def list_proposals(self, *, status: Status | None = None) -> list[StoredProposal]:
        query = select(proposal).order_by(proposal.c.created_at, proposal.c.proposal_id)
        if status is not None:
            query = query.where(proposal.c.status == status)
        with self.engine.connect() as conn:
            return [StoredProposal(**row) for row in conn.execute(query).mappings()]

    def decide(self, proposal_id: str, *, approve: bool) -> StoredProposal:
        """Approve or reject a pending proposal, once. Only the status changes."""
        status: Status = "approved" if approve else "rejected"
        with self.engine.begin() as conn:
            changed = conn.execute(
                update(proposal)
                .where(proposal.c.proposal_id == proposal_id, proposal.c.status == "pending")
                .values(status=status, decided_at=datetime.now(UTC))
            ).rowcount
        if changed != 1:
            current = self.get(proposal_id)  # raises when it does not exist
            raise ProposalError(f"proposal {proposal_id} is already {current.status}")
        return self.get(proposal_id)


def make_proposal_tool[P: BaseModel](
    store: ProposalStore,
    *,
    run_id: str,
    kind: str,
    model: type[P],
    name: str | None = None,
) -> Tool:
    """A `propose` tool: validates the payload with `model` and stores it as pending."""

    def propose(args: P) -> ProposalReceipt:
        stored = store.add(run_id, kind, args.model_dump(mode="json"))
        return ProposalReceipt(proposal_id=stored.proposal_id, status=stored.status)

    return make_tool(
        name or f"propose_{kind}",
        f"Propose a {kind} for human review. Nothing changes until a person approves it.",
        "propose",
        model,
        ProposalReceipt,
        propose,
    )


def export_employer_csv(stored: StoredProposal, path: Path) -> Path:
    """Write an approved employer proposal as a CSV for `odyssean employers import`."""
    if stored.kind != EMPLOYER_KIND or stored.status != "approved":
        raise ProposalError("only an approved employer proposal can be exported")
    employer = EmployerProposal.model_validate(stored.payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADER)
        writer.writerow(
            [employer.name, employer.ats_vendor or "", employer.board_slug or "", "", "true"]
        )
    return path
