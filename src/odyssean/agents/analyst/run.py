"""Run the analyst and leave behind a draft file and a pending proposal, nothing else (FR-45).

The model's final answer is validated as an `AnalystDraft` and checked by the deterministic
checker. Only a draft that passes is written, under `<data_dir>/agents/analyst/<week>/`, and
recorded as a pending `analyst_draft` proposal for the maintainer. A draft that fails is not
written (it may carry a figure the checker could not vouch for). The draft is never merged into
or sent with the Westwatch email: this module imports no delivery or snapshot send code
(Decision 7; static test).
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import date
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from odyssean.agents.analyst.checker import CheckReport, check_draft
from odyssean.agents.analyst.draft import AnalystDraft, render_markdown
from odyssean.agents.analyst.ledger import Ledger
from odyssean.agents.analyst.source import MetricSource
from odyssean.agents.analyst.spec import analyst_spec
from odyssean.agents.analyst.tools import AnalystTools, build_analyst_registry
from odyssean.agents.loop import HandWrittenRuntime
from odyssean.agents.proposals import ProposalStore
from odyssean.agents.runtime import AgentObserver, AgentResult, NoOpObserver
from odyssean.agents.service import run_recorded
from odyssean.llm.protocol import LLMClient

DRAFT_KIND: Final = "analyst_draft"
DRAFT_ROOT: Final = Path("agents") / "analyst"
Status = Literal[
    "draft_saved", "agent_disabled", "no_data", "not_completed", "invalid_draft", "checker_rejected"
]


class AnalystOutcome(BaseModel):
    """What one analyst run produced. Only `draft_saved` has a file and a proposal."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    status: Status
    run: AgentResult | None = None
    report: CheckReport | None = None
    draft_file: str | None = None
    proposal_id: str | None = None
    detail: str | None = None


def previous_week(week: str) -> str:
    """The ISO week before `week` (both as `YYYY-Www`)."""
    year, number = week.split("-W")
    monday = date.fromisocalendar(int(year), int(number), 1)
    prior = date.fromordinal(monday.toordinal() - 7).isocalendar()
    return f"{prior.year}-W{prior.week:02d}"


def draft_dir(data_dir: Path, week: str) -> Path:
    return data_dir / DRAFT_ROOT / week


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def save_draft(
    store: ProposalStore, data_dir: Path, run_id: str, draft: AnalystDraft, report: CheckReport
) -> tuple[str, str]:
    """Write the draft (markdown and JSON) and a pending proposal; returns (file, proposal id)."""
    folder = draft_dir(data_dir, draft.week)
    markdown = render_markdown(draft)
    _write_atomic(folder / f"{run_id}.md", markdown)
    _write_atomic(
        folder / f"{run_id}.json",
        draft.model_dump_json(indent=2) + "\n",
    )
    relative = (DRAFT_ROOT / draft.week / f"{run_id}.md").as_posix()
    payload: dict[str, JsonValue] = {
        "week": draft.week,
        "draft_file": relative,
        "sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        "claims": report.claims,
        "numbers_checked": report.numbers_checked,
        "checker": "passed",
    }
    return relative, store.add(run_id, DRAFT_KIND, payload).proposal_id


def _outcome_of(result: AgentResult) -> AnalystOutcome | None:
    if result.outcome == "agent_disabled":
        return AnalystOutcome(
            status="agent_disabled", run=result, detail="no LLM is configured for this run"
        )
    if result.outcome != "completed":
        detail = f"{result.outcome}{':' + result.cap if result.cap else ''}"
        return AnalystOutcome(status="not_completed", run=result, detail=detail)
    return None


async def run_analyst(
    llm: LLMClient,
    source: MetricSource,
    store: ProposalStore,
    *,
    week: str,
    data_dir: Path,
    transcript_dir: Path | None = None,
    observer: AgentObserver | None = None,
    run_id: str | None = None,
) -> AnalystOutcome:
    """Run Agent B for `week`. Never raises for a model fault; the status says what happened."""
    if not llm.enabled:
        return AnalystOutcome(
            status="agent_disabled", detail="no LLM is configured; the analyst made no call"
        )
    if not source.cells(week):
        return AnalystOutcome(status="no_data", detail=f"no snapshot figures for {week}")
    ledger = Ledger()
    registry = build_analyst_registry(AnalystTools(source, ledger))
    runtime = HandWrittenRuntime(
        llm, registry, transcript_dir=transcript_dir, observer=observer or NoOpObserver()
    )
    rid = run_id or uuid.uuid4().hex
    task: dict[str, JsonValue] = {"week": week, "previous_week": previous_week(week)}
    result = await run_recorded(runtime, store, analyst_spec(), task, run_id=rid)
    early = _outcome_of(result)
    if early is not None:
        return early
    try:
        draft = AnalystDraft.model_validate(result.final)
    except ValidationError as exc:
        return AnalystOutcome(
            status="invalid_draft", run=result, detail=f"{exc.error_count()} errors"
        )
    if draft.week != week:
        return AnalystOutcome(
            status="invalid_draft", run=result, detail="draft is for another week"
        )
    report = check_draft(draft, ledger)
    if not report.passed:
        return AnalystOutcome(status="checker_rejected", run=result, report=report)
    relative, proposal_id = save_draft(store, data_dir, rid, draft, report)
    return AnalystOutcome(
        status="draft_saved",
        run=result,
        report=report,
        draft_file=relative,
        proposal_id=proposal_id,
    )
