"""`metrics apply-map`: replay saved localhost mock ATS forms against the field mapper (FR-29).

Every form is a hand-written fixture with a `.truth.json` that says, per field, what the correct
fill is by construction. The replay needs no browser: the mapper only sees what the DOM snapshot
would give it (label, name, control kind), which the truth file carries. Two arms are reported
separately (EXP-013): `deterministic` (the rule library alone) and `deterministic_plus_llm`
(fields the rules leave unmapped and the FR-18 gate allows go to an injected answerer, which is
also a stand-in for the real drafter). With no answerer the second arm is `not_run`.

Fields in the user-fact categories (A32: notice period, salary, right to work, sponsorship) count
as decided by the sensitive path, which plans them from approved user facts.

Definitions, over the fields of one ATS (deterministic arm; the answer-expected fields are the
user's or the LLM's job, so the rules are scored as "no key" on them):
- accuracy: the decision (profile key, `file:<role>` or none) equals the truth;
- unmapped rate: truth has a key and the rules found none;
- wrong-fill rate: a decision was made and it differs from the truth (over all fields);
- required-field coverage: required fields the arm would fill correctly with a profile value
  present, over required fields that have a profile, file (and, in the LLM arm, answer) truth.
Read-back mismatches need a browser; without one the rate is reported as not measured.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from odyssean.apply.mapping.rules import FieldEvidence, map_fields
from odyssean.apply.mapping.sensitive import classify_sensitive, llm_allowed
from odyssean.apply.models import FieldKind, FormField
from odyssean.metrics.apply_profile import synthetic_apply_profile
from odyssean.metrics.apply_truth import TruthField, TruthForm, load_truth
from odyssean.metrics.functions import bootstrap_ci, rounded

ATS_PACKS: Final = ("greenhouse", "lever", "ashby")
MIN_SNAPSHOTS: Final = 20
ANSWER: Final = "answer"
_KIND_BY_CONTROL: Final[dict[str, FieldKind]] = {
    "text": "text",
    "email": "email",
    "tel": "tel",
    "url": "url",
    "number": "text",
    "date": "date",
    "textarea": "textarea",
    "select": "select",
    "radio": "radio",
    "checkbox": "checkbox",
    "checkbox_group": "checkbox",
    "file": "file",
}
# The user-fact categories (A32) fill these profile keys from approved user facts, not by rule.
_SENSITIVE_KEYS: Final = {
    "notice_period": "notice_period",
    "salary_expectation": "salary_expectation",
    "right_to_work": "right_to_work_uk",
    "sponsorship": "requires_sponsorship",
}
AnswerProvider = Callable[[FormField], str | None]
"""An answerer for the LLM arm: a proposed answer, or None to abstain."""


class ApplyMapError(RuntimeError):
    """The forms directory is missing or too small to measure anything."""


@dataclass(frozen=True)
class Case:
    """One field of one form: the truth and what each arm decided."""

    ats: str
    form_id: str
    required: bool
    truth_kind: str
    truth_key: str | None
    has_value: bool
    rule_key: str | None
    llm_answered: bool


class Metric(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: float | None
    ci95: tuple[float, float] | None = None
    n: int = 0


class AtsMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    forms: int
    fields: int
    accuracy: Metric
    unmapped_rate: Metric
    wrong_fill_rate: Metric
    required_field_coverage: Metric
    read_back_mismatch_rate: Metric | None = None  # needs the browser arm; None = not measured


class ArmReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["measured", "not_run"]
    reason: str | None = None
    overall: AtsMetrics | None = None
    per_ats: dict[str, AtsMetrics] = {}


class ApplyMapReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    seed: int
    snapshots: int
    forms: dict[str, int]
    arms: dict[str, ArmReport]


Decision = Callable[[Case], str | None]
Truth = Callable[[Case], str | None]


def _det_decision(case: Case) -> str | None:
    return case.rule_key


def _llm_decision(case: Case) -> str | None:
    return case.rule_key or (ANSWER if case.llm_answered else None)


def _det_truth(case: Case) -> str | None:
    return case.truth_key


def _llm_truth(case: Case) -> str | None:
    return ANSWER if case.truth_kind == ANSWER else case.truth_key


def _has_fill(case: Case, truth: Truth) -> bool:
    return truth(case) is not None and (truth(case) == ANSWER or case.has_value)


def _rate(
    cases: Sequence[Case], hit: Callable[[Case], bool], base: Callable[[Case], bool], seed: int
) -> Metric:
    """`hit` over the cases where `base` holds, with a seeded bootstrap interval."""
    pool = [c for c in cases if base(c)]

    def statistic(indices: list[int]) -> float | None:
        chosen = [pool[i] for i in indices]
        return sum(hit(c) for c in chosen) / len(chosen) if chosen else None

    value = sum(hit(c) for c in pool) / len(pool) if pool else None
    interval = bootstrap_ci(len(pool), statistic, seed)
    return Metric(
        value=rounded(value),
        ci95=None if interval is None else (round(interval[0], 4), round(interval[1], 4)),
        n=len(pool),
    )


def _metrics(cases: Sequence[Case], decide: Decision, truth: Truth, seed: int) -> AtsMetrics:
    def always(_: Case) -> bool:
        return True

    def correct(c: Case) -> bool:
        return decide(c) == truth(c)

    def needs_fill(c: Case) -> bool:
        return c.required and truth(c) is not None

    return AtsMetrics(
        forms=len({(c.ats, c.form_id) for c in cases}),
        fields=len(cases),
        accuracy=_rate(cases, correct, always, seed),
        unmapped_rate=_rate(
            cases, lambda c: decide(c) is None, lambda c: truth(c) is not None, seed
        ),
        wrong_fill_rate=_rate(cases, lambda c: decide(c) not in (None, truth(c)), always, seed),
        required_field_coverage=_rate(
            cases, lambda c: correct(c) and _has_fill(c, truth), needs_fill, seed
        ),
    )


def _arm(cases: Sequence[Case], decide: Decision, truth: Truth, seed: int) -> ArmReport:
    by_ats: dict[str, list[Case]] = defaultdict(list)
    for case in cases:
        by_ats[case.ats].append(case)
    per_ats = {ats: _metrics(by_ats[ats], decide, truth, seed) for ats in sorted(by_ats)}
    return ArmReport(
        status="measured", overall=_metrics(cases, decide, truth, seed), per_ats=per_ats
    )


def _form_files(root: Path) -> list[Path]:
    files = sorted(p for pack in ATS_PACKS for p in (root / pack).glob("*.truth.json"))
    if len(files) < MIN_SNAPSHOTS:
        raise ApplyMapError(
            f"{len(files)} mock form snapshots under {root}; at least {MIN_SNAPSHOTS} are needed"
        )
    return files


def _form_field(field: TruthField) -> FormField:
    kind = _KIND_BY_CONTROL.get(field.control, "other")
    return FormField(field_id=field.name, label=field.label, kind=kind, required=field.required)


def _expected_key(field: TruthField) -> str | None:
    expected = field.expected
    if expected.kind == "file":
        return f"file:{expected.role}"
    return expected.key if expected.kind == "profile" else None


def _cases_of(form: TruthForm, values: set[str], answerer: AnswerProvider | None) -> list[Case]:
    evidence = [
        FieldEvidence(field_id=f.name, label=f.label, name=f.name, kind=_form_field(f).kind)
        for f in form.fields
    ]
    mapped = map_fields(evidence)
    cases: list[Case] = []
    for field in form.fields:
        key = mapped[field.name].key or _SENSITIVE_KEYS.get(
            classify_sensitive(_form_field(field)) or ""
        )
        asked = key is None and answerer is not None and llm_allowed(_form_field(field))
        truth_key = _expected_key(field)
        cases.append(
            Case(
                ats=form.ats,
                form_id=form.form_id,
                required=field.required,
                truth_kind=ANSWER if field.expected.kind == "answer" else field.expected.kind,
                truth_key=truth_key,
                has_value=truth_key is not None
                and (truth_key.startswith("file:") or truth_key in values),
                rule_key=key,
                llm_answered=bool(asked and answerer and answerer(_form_field(field))),
            )
        )
    return cases


def run_apply_map(
    forms_dir: Path, *, seed: int = 0, answerer: AnswerProvider | None = None
) -> ApplyMapReport:
    """Replay every Greenhouse, Lever and Ashby snapshot under `forms_dir` (seeded, repeatable)."""
    values = set(synthetic_apply_profile())
    forms = [load_truth(p) for p in _form_files(forms_dir)]
    cases = [c for form in forms for c in _cases_of(form, values, answerer)]
    counts: dict[str, int] = defaultdict(int)
    for form in forms:
        counts[form.ats] += 1
    arms = {"deterministic": _arm(cases, _det_decision, _det_truth, seed)}
    if answerer is None:
        arms["deterministic_plus_llm"] = ArmReport(
            status="not_run", reason="no answerer configured (EXP-013 supplies one)"
        )
    else:
        arms["deterministic_plus_llm"] = _arm(cases, _llm_decision, _llm_truth, seed)
    return ApplyMapReport(seed=seed, snapshots=len(forms), forms=dict(counts), arms=arms)
