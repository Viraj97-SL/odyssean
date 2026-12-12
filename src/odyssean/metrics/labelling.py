"""Silver-labelling tool: two independent LLM labellers and a third as adjudicator (T73).

Protocol (TEST_STRATEGY 5.2, EXP-016): each labeller sees only the item and the rubric. The
adjudicator runs only when the labellers disagree, either is unsure (confidence below
`low_confidence`) or either gave no valid answer. An item the adjudicator is also unsure about is
dropped and counted, never forced. Every call goes through `BudgetedLLM`, so the run stops at the
cost or call cap; answers are cached by (model, full prompt), so a stopped run resumes without
paying twice and a changed rubric or prompt invalidates the cache by construction.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.errors import OdysseanError
from odyssean.llm.accounting import BudgetedLLM, CapReason, UsageReport
from odyssean.llm.protocol import LLMUnavailableError
from odyssean.metrics.agreement import Agreement, ModelSpec, agreement_by_id
from odyssean.metrics.golden import GoldenItem, LabelQuality, Provenance, Split
from odyssean.metrics.labelling_prompts import (
    LabelOutput,
    LabelTask,
    OutputParseError,
    adjudicator_prompt,
    labeller_prompt,
    parse_output,
    template_text,
)

LOW_CONFIDENCE: Final = 0.6
CALIBRATION_N: Final = 50  # TEST_STRATEGY 5.2 step 4
MAX_OUTPUT_TOKENS: Final = 300

Status = Literal["agreed", "adjudicated", "dropped", "pending"]


class LabellingConfigError(OdysseanError):
    """The labellers and adjudicator are not set up independently."""


class LabelItem(BaseModel):
    """One item to label; `fields` is shown to the models as untrusted data."""

    model_config = ConfigDict(frozen=True)

    item_id: str = Field(min_length=1)
    fields: dict[str, str] = Field(min_length=1)


class Participant:
    """A model taking part: who it is (for the manifest) and its budgeted client."""

    def __init__(self, spec: ModelSpec, llm: BudgetedLLM) -> None:
        if not llm.client.enabled:
            raise LLMUnavailableError(f"{spec.model_id}: the LLM client is disabled")
        self.spec = spec
        self.llm = llm


class _BudgetStopError(Exception):
    """A budget cap stopped the run; remaining items stay pending."""


class ItemOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    item_id: str
    status: Status
    label: str | None
    first: LabelOutput | None = None
    second: LabelOutput | None = None
    adjudication: LabelOutput | None = None


class ParticipantUsage(BaseModel):
    model_config = ConfigDict(frozen=True)

    model_id: str
    usage: UsageReport


class LabellingReport(BaseModel):
    """Counts and agreement of one run (everything EXP-016 and the manifest need)."""

    model_config = ConfigDict(frozen=True)

    items: int
    agreed: int
    adjudicated: int
    dropped_low_confidence: int
    pending: int
    invalid_answers: int
    agreement: Agreement | None
    calibration: Agreement | None
    cap_hit: CapReason | None
    usage: list[ParticipantUsage]


class LabellingResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcomes: list[ItemOutcome]
    report: LabellingReport


class LabelCache:
    """Append-only JSONL cache of validated answers; invalid answers are cached as null."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.corrupt_lines = 0
        self._entries: dict[str, LabelOutput | None] = {}
        if path.is_file():
            self._load(path)

    def _load(self, path: Path) -> None:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
                raw = entry["output"]
                self._entries[entry["key"]] = None if raw is None else LabelOutput(**raw)
            except (ValueError, KeyError, TypeError):
                self.corrupt_lines += 1  # a torn last write; that call is simply made again

    @staticmethod
    def key(model_id: str, prompt: str) -> str:
        return hashlib.sha256(f"{model_id}\n{prompt}".encode()).hexdigest()

    def get(self, key: str) -> tuple[bool, LabelOutput | None]:
        return key in self._entries, self._entries.get(key)

    def put(self, key: str, output: LabelOutput | None) -> None:
        self._entries[key] = output
        record = {"key": key, "output": None if output is None else output.model_dump()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")


class Labeller:
    """Runs the protocol for one task with a fixed cast of three models."""

    def __init__(
        self,
        task: LabelTask,
        first: Participant,
        second: Participant,
        adjudicator: Participant,
        cache: LabelCache,
        *,
        low_confidence: float = LOW_CONFIDENCE,
        max_output_tokens: int = MAX_OUTPUT_TOKENS,
    ) -> None:
        ids = [p.spec.model_id for p in (first, second, adjudicator)]
        if len(set(ids)) != len(ids):
            raise LabellingConfigError("labellers and adjudicator must be three different models")
        if first.spec.family == second.spec.family:
            raise LabellingConfigError("the two labellers must come from different families")
        self.task, self.cache, self.low_confidence = task, cache, low_confidence
        self.max_output_tokens = max_output_tokens
        self.first, self.second, self.adjudicator = first, second, adjudicator
        self.invalid_answers = 0

    def manifest_prompts(self) -> dict[str, str]:
        """Model id to prompt template text, as `write_manifest` hashes it."""
        return {
            p.spec.model_id: template_text(self.task, adjudicator=p is self.adjudicator)
            for p in (self.first, self.second, self.adjudicator)
        }

    async def _ask(self, who: Participant, prompt: str) -> LabelOutput | None:
        key = LabelCache.key(who.spec.model_id, prompt)
        cached, output = self.cache.get(key)
        if cached:
            return output
        response = await who.llm.try_complete(prompt, max_output_tokens=self.max_output_tokens)
        if response is None:
            raise _BudgetStopError
        try:
            output = parse_output(self.task, response.text)
        except OutputParseError:
            self.invalid_answers += 1
            output = None
        self.cache.put(key, output)
        return output

    def _needs_adjudication(self, a: LabelOutput | None, b: LabelOutput | None) -> bool:
        if a is None or b is None or a.label != b.label:
            return True
        return min(a.confidence, b.confidence) < self.low_confidence

    async def label_item(self, item: LabelItem) -> ItemOutcome:
        """Label one item; raises `_BudgetStopError` if a cap stops it before it is decided."""
        a = await self._ask(self.first, labeller_prompt(self.task, item.fields))
        b = await self._ask(self.second, labeller_prompt(self.task, item.fields))
        if a is not None and not self._needs_adjudication(a, b):
            return ItemOutcome(
                item_id=item.item_id, status="agreed", label=a.label, first=a, second=b
            )
        prompt = adjudicator_prompt(self.task, item.fields, [a, b])
        verdict = await self._ask(self.adjudicator, prompt)
        sure = verdict is not None and verdict.confidence >= self.low_confidence
        return ItemOutcome(
            item_id=item.item_id,
            status="adjudicated" if sure else "dropped",
            label=verdict.label if verdict is not None and sure else None,
            first=a,
            second=b,
            adjudication=verdict,
        )

    async def run(self, items: Sequence[LabelItem]) -> LabellingResult:
        """Label all items, stopping cleanly at a budget cap (rerun with the same cache)."""
        if len({i.item_id for i in items}) != len(items):
            raise LabellingConfigError("item ids must be unique")
        outcomes: list[ItemOutcome] = []
        stopped = False
        for item in items:
            try:
                if stopped:
                    raise _BudgetStopError
                outcomes.append(await self.label_item(item))
            except _BudgetStopError:
                stopped = True
                outcomes.append(ItemOutcome(item_id=item.item_id, status="pending", label=None))
        return LabellingResult(outcomes=outcomes, report=self._report(outcomes))

    def _report(self, outcomes: list[ItemOutcome]) -> LabellingReport:
        usage = [
            ParticipantUsage(model_id=p.spec.model_id, usage=p.llm.report())
            for p in (self.first, self.second, self.adjudicator)
        ]
        count = {s: sum(o.status == s for o in outcomes) for s in ("agreed", "adjudicated")}
        return LabellingReport(
            items=len(outcomes),
            agreed=count["agreed"],
            adjudicated=count["adjudicated"],
            dropped_low_confidence=sum(o.status == "dropped" for o in outcomes),
            pending=sum(o.status == "pending" for o in outcomes),
            invalid_answers=self.invalid_answers,
            agreement=_agreement(self.task, outcomes, None),
            calibration=_agreement(self.task, outcomes, CALIBRATION_N),
            cap_hit=next((u.usage.cap_reason for u in usage if u.usage.cap_hit), None),
            usage=usage,
        )


def _agreement(
    task: LabelTask, outcomes: list[ItemOutcome], first_n: int | None
) -> Agreement | None:
    """Labeller-vs-labeller agreement on items both answered validly (the first N if given)."""
    scope = outcomes if first_n is None else outcomes[:first_n]
    pairs: dict[str, tuple[str, str]] = {
        o.item_id: (o.first.label, o.second.label)
        for o in scope
        if o.first is not None and o.second is not None
    }
    if not pairs:
        return None
    return agreement_by_id(
        {k: v[0] for k, v in pairs.items()},
        {k: v[1] for k, v in pairs.items()},
        categories=task.labels,
    )


def to_golden_items(
    task: LabelTask,
    items: Sequence[LabelItem],
    result: LabellingResult,
    *,
    split: Split,
    provenance: Provenance,
) -> list[GoldenItem]:
    """Decided items (agreed or adjudicated) as silver golden items; the rest are left out."""
    by_id: Mapping[str, ItemOutcome] = {o.item_id: o for o in result.outcomes}
    golden: list[GoldenItem] = []
    for item in items:
        outcome = by_id[item.item_id]
        if outcome.label is None:
            continue
        golden.append(
            GoldenItem(
                item_id=item.item_id,
                split=split,
                label_quality=LabelQuality.SILVER_AI,
                provenance=provenance,
                input=dict(item.fields),
                labels={task.label_key: outcome.label},
                adjudicated=outcome.status == "adjudicated",
            )
        )
    return golden
