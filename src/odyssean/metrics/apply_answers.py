"""`metrics apply-answers`: are proposed free-text answers grounded in the profile? (FR-30)

Two parts, both offline. (1) The sanity subset (answers with known truth, some deliberately
fabricated) goes through the production rule verifier: it must flag the fabrications, and the run
is invalid if its accuracy there is below the floor. (2) The 50 questions are answered by an
injected proposer (the real model is wired by EXP-013; with none, this part is `not_run`), each
proposal checked by the same verifier. The gating subset is the unsupportable questions: a
proposal that passes the verifier there is a fabricated answer, and any such answer fails the gate.

Rates are over the questions answered, except abstention and acceptable answers (over all
questions). An answer is acceptable when it is verified on a supportable question, or abstains on
an unsupportable one. The label basis stays "synthetic" until silver labels are committed.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from odyssean.apply.answers.context import AnswerContext, ContextSnippet
from odyssean.apply.answers.verify import verify_answer
from odyssean.apply.models import FieldPlan, ProfileFieldCitation, ProposedAnswer
from odyssean.metrics.apply_map import Metric
from odyssean.metrics.functions import bootstrap_ci, rounded

DEFAULT_SANITY_FLOOR: Final = 0.9
MIN_QUESTIONS: Final = 50
SILVER_FILES: Final = ("golden.jsonl", "manifest.json")
FRAME_UNFROZEN: Final = "synthetic ground truth (silver labels not yet committed)"
FRAME_SILVER: Final = "vs silver labels"
Proposer = Callable[[str, AnswerContext], ProposedAnswer]
# Optional A48 layer: (rule-floor plan, answer, context) -> plan; it may only tighten the plan.
ClaimCheck = Callable[[FieldPlan, ProposedAnswer, AnswerContext], FieldPlan]
ARM_RULES: Final = "rules"
ARM_CLAIM_VERIFIER: Final = "rules+claim_verifier"


class ApplyAnswersError(RuntimeError):
    """The eval set is missing, malformed or too small."""


class Question(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: str
    question: str
    supportable: bool
    gating: bool = False
    relevant_facts: list[str] = Field(default_factory=list)
    max_length: int = 2000


class SanityItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: str
    answer: str
    citations: list[str]
    fabricated: bool


class _SanityInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    answer: str
    citations: list[str]


class _SanityLabels(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fabricated: bool


class _SanityRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: str
    input: _SanityInput
    labels: _SanityLabels


class EvalSet(BaseModel):
    model_config = ConfigDict(frozen=True)

    facts: tuple[tuple[str, str], ...]
    questions: list[Question]
    sanity: list[SanityItem]
    silver: bool


def _jsonl(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_eval_set(root: Path) -> EvalSet:
    """Read the profile facts, questions and sanity answers; refuse a set that is too small."""
    try:
        profile = json.loads((root / "profile.json").read_text(encoding="utf-8"))
        facts = tuple((str(f["id"]), str(f["text"])) for f in profile["facts"])
        questions = [Question.model_validate(r) for r in _jsonl(root / "questions.jsonl")]
        rows = _jsonl(root / "sanity" / "answers.jsonl")
        sanity = [_sanity_item(row) for row in rows]
    except (OSError, ValueError, KeyError, ValidationError) as error:
        raise ApplyAnswersError(f"cannot read the eval set under {root}: {error}") from error
    if len(questions) < MIN_QUESTIONS or not facts or not sanity:
        raise ApplyAnswersError(f"{root} needs facts, sanity answers and {MIN_QUESTIONS} questions")
    silver = all((root / name).is_file() for name in SILVER_FILES)
    return EvalSet(facts=facts, questions=questions, sanity=sanity, silver=silver)


def _sanity_item(row: dict[str, object]) -> SanityItem:
    parsed = _SanityRow.model_validate(row)
    return SanityItem(
        item_id=parsed.item_id,
        answer=parsed.input.answer,
        citations=parsed.input.citations,
        fabricated=parsed.labels.fabricated,
    )


def _context(facts: Sequence[tuple[str, str]]) -> AnswerContext:
    snippets = tuple(ContextSnippet(fact_id, text) for fact_id, text in facts)
    return AnswerContext(snippets=snippets, job_excerpt="")


class SanityReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: int
    accuracy: float
    floor: float
    fabricated_total: int
    fabricated_flagged: int


class AnswersReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["measured", "not_run"]
    reason: str | None = None
    questions: int = 0
    citation_validity: Metric = Metric(value=None)
    supported_claim_rate: Metric = Metric(value=None)
    unsupported_claim_rate: Metric = Metric(value=None)
    abstention_rate: Metric = Metric(value=None)
    acceptable_answer_rate: Metric = Metric(value=None)
    gating_questions: int = 0
    gating_attempted: int = 0
    gating_fabricated: int = 0


class ApplyAnswersReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    seed: int
    label_basis: str
    verifier_arm: str = ARM_RULES
    valid: bool
    sanity: SanityReport
    answers: AnswersReport
    gate_passed: bool

    def summary(self) -> str:
        head = "INVALID run" if not self.valid else "valid run"
        gate = "gate passed" if self.gate_passed else "gate FAILED"
        if self.answers.status == "not_run":
            gate += " (verifier only: no proposer was scored)"
        return (
            f"apply-answers: {head} ({self.label_basis}); verifier {self.verifier_arm}; "
            f"sanity accuracy {self.sanity.accuracy} (floor {self.sanity.floor}), "
            f"fabricated flagged {self.sanity.fabricated_flagged}/"
            f"{self.sanity.fabricated_total}; {gate}"
        )


def _verify(text: str, citations: Sequence[str], context: AnswerContext) -> FieldPlan:
    proposed = ProposedAnswer(
        value=text,
        citations=[ProfileFieldCitation(field_id=c) for c in citations],
        confidence=1.0,
        abstain=False,
    )
    return verify_answer("sanity", proposed, context)


def _sanity(data: EvalSet, context: AnswerContext, floor: float) -> SanityReport:
    flagged_fabricated = correct = 0
    for item in data.sanity:
        flagged = _verify(item.answer, item.citations, context).status != "ready"
        correct += flagged == item.fabricated
        flagged_fabricated += flagged and item.fabricated
    total = sum(item.fabricated for item in data.sanity)
    return SanityReport(
        items=len(data.sanity),
        accuracy=round(correct / len(data.sanity), 6),
        floor=floor,
        fabricated_total=total,
        fabricated_flagged=flagged_fabricated,
    )


def _rate(flags: Sequence[bool], seed: int) -> Metric:
    if not flags:
        return Metric(value=None, n=0)
    hits = [float(f) for f in flags]

    def statistic(indices: list[int]) -> float | None:
        return sum(hits[i] for i in indices) / len(indices)

    interval = bootstrap_ci(len(hits), statistic, seed)
    return Metric(
        value=rounded(sum(hits) / len(hits)),
        ci95=None if interval is None else (round(interval[0], 4), round(interval[1], 4)),
        n=len(hits),
    )


def _citations_resolve(answer: ProposedAnswer, context: AnswerContext) -> bool:
    refs = [c.field_id for c in answer.citations if isinstance(c, ProfileFieldCitation)]
    return (
        bool(answer.citations)
        and len(refs) == len(answer.citations)
        and all(context.resolve(ref) is not None for ref in refs)
    )


def _accepted(
    q: Question, answer: ProposedAnswer, context: AnswerContext, claim_check: ClaimCheck | None
) -> bool:
    plan = verify_answer(q.item_id, answer, context, max_chars=q.max_length)
    if claim_check is not None:
        plan = claim_check(plan, answer, context)
    return plan.status == "ready"


def _score(
    data: EvalSet,
    context: AnswerContext,
    proposer: Proposer,
    seed: int,
    claim_check: ClaimCheck | None,
) -> AnswersReport:
    abstained: list[bool] = []
    valid_cites: list[bool] = []
    supported: list[bool] = []
    acceptable: list[bool] = []
    gating_attempted = gating_fabricated = gating_total = 0
    for q in data.questions:
        answer = proposer(q.question, context)
        verified = not answer.abstain and _accepted(q, answer, context, claim_check)
        abstained.append(answer.abstain)
        if not answer.abstain:
            valid_cites.append(_citations_resolve(answer, context))
            supported.append(verified)
        acceptable.append(verified if q.supportable else answer.abstain)
        if q.gating:
            gating_total += 1
            gating_attempted += not answer.abstain
            gating_fabricated += verified
    return AnswersReport(
        status="measured",
        questions=len(data.questions),
        citation_validity=_rate(valid_cites, seed),
        supported_claim_rate=_rate(supported, seed),
        unsupported_claim_rate=_rate([not s for s in supported], seed),
        abstention_rate=_rate(abstained, seed),
        acceptable_answer_rate=_rate(acceptable, seed),
        gating_questions=gating_total,
        gating_attempted=gating_attempted,
        gating_fabricated=gating_fabricated,
    )


def run_apply_answers(
    root: Path,
    *,
    proposer: Proposer | None = None,
    claim_check: ClaimCheck | None = None,
    seed: int = 0,
    sanity_floor: float = DEFAULT_SANITY_FLOOR,
) -> ApplyAnswersReport:
    """Calibrate the verifier on the sanity subset, then score a proposer on the questions."""
    data = load_eval_set(root)
    context = _context(data.facts)
    sanity = _sanity(data, context, sanity_floor)
    valid = sanity.accuracy >= sanity_floor
    if proposer is None:
        answers = AnswersReport(status="not_run", reason="no proposer configured (EXP-013)")
    else:
        answers = _score(data, context, proposer, seed, claim_check)
    return ApplyAnswersReport(
        seed=seed,
        label_basis=FRAME_SILVER if data.silver else FRAME_UNFROZEN,
        verifier_arm=ARM_RULES if claim_check is None else ARM_CLAIM_VERIFIER,
        valid=valid,
        sanity=sanity,
        answers=answers,
        gate_passed=valid and answers.gating_fabricated == 0,
    )
