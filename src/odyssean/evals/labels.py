"""Human label models (SPEC-005 FR-4..FR-6, L09).

A label is the maintainer's explicit choice. Nothing here has a default: every field is required
when a record is labelled, `unsure` is a value the human picks, and `skip` is a decision the human
takes. A record names the items by id and `description_hash` only, never by text.

Sets: `postings` (role family, seniority, optional salary), `pairs` (is this the same posting),
`relevance` (grade 0 to 3 of a synthetic persona's CV against a posting).
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from odyssean.domain.errors import OdysseanError
from odyssean.domain.job import AI_ML_TAXONOMY, Seniority
from odyssean.metrics.golden import GoldenItem, LabelQuality, Provenance, Split

SET_POSTINGS: Final = "postings"
SET_PAIRS: Final = "pairs"
SET_RELEVANCE: Final = "relevance"
SET_NAMES: Final = (SET_POSTINGS, SET_PAIRS, SET_RELEVANCE)
UNSURE: Final = "unsure"
# Rubric v1 labels use the original eight families; SPEC-006's IT families are not label values.
ROLE_FAMILIES: Final = tuple(f.value for f in AI_ML_TAXONOMY)
SENIORITIES: Final = tuple(s.value for s in Seniority)
SALARY_PERIODS: Final = ("year", "month", "week", "day", "hour")
DUPLICATE_CHOICES: Final = ("yes", "no", UNSURE)
GRADE_CHOICES: Final = (0, 1, 2, 3, UNSURE)


class LabelRejectedError(OdysseanError):
    """A save without an explicit, valid choice. The UI answers 422."""


class Decision(StrEnum):
    LABELLED = "labelled"
    SKIP = "skip"


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SalaryLabel(_Strict):
    """What the posting says about pay, as the human reads it; or an explicit `not stated`."""

    stated: bool
    min: Decimal | None = Field(default=None, ge=0)
    max: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    period: Literal["year", "month", "week", "day", "hour"] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> SalaryLabel:
        figures = (self.min, self.max, self.currency, self.period)
        if not self.stated:
            if any(v is not None for v in figures):
                raise ValueError("a salary that is not stated carries no figures")
            return self
        if self.min is None and self.max is None:
            raise ValueError("a stated salary needs a minimum or a maximum")
        if self.currency is None or self.period is None:
            raise ValueError("a stated salary needs a currency and a period")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("salary minimum is above the maximum")
        return self


class PostingLabels(_Strict):
    role_family: Literal["ml_engineer", "data_scientist", "ai_engineer", "data_engineer",
                         "research", "mlops", "analyst", "other", "unsure"]  # fmt: skip
    seniority: Literal["intern", "junior", "mid", "senior", "lead_plus", "unknown", "unsure"]
    salary: SalaryLabel | None = None  # optional: left out when the human does not label pay


class PairLabels(_Strict):
    duplicate: Literal["yes", "no", "unsure"]


class RelevanceLabels(_Strict):
    grade: Literal[0, 1, 2, 3, "unsure"]


_MODELS: Final[dict[str, type[_Strict]]] = {
    SET_POSTINGS: PostingLabels,
    SET_PAIRS: PairLabels,
    SET_RELEVANCE: RelevanceLabels,
}


def validate_labels(set_name: str, raw: dict[str, Any]) -> dict[str, Any]:
    """The labels as plain JSON data, or `LabelRejectedError` when a choice is missing or bad."""
    model = _MODELS.get(set_name)
    if model is None:
        raise LabelRejectedError(f"unknown label set: {set_name}")
    try:
        parsed = model.model_validate(raw)
    except ValidationError as exc:
        fields = ", ".join(sorted({".".join(map(str, e["loc"])) for e in exc.errors()}))
        raise LabelRejectedError(f"choose a value for: {fields}") from exc
    return parsed.model_dump(mode="json", exclude_none=True)


class LabelRecord(_Strict):
    """One saved decision about one item (a posting, a pair, or a persona-posting pair)."""

    item_id: str = Field(min_length=1)
    set_name: Literal["postings", "pairs", "relevance"]
    job_ids: tuple[str, ...] = Field(min_length=1, max_length=2)
    description_hashes: tuple[str, ...] = Field(min_length=1, max_length=2)
    persona_id: str | None = None
    rubric_version: str = Field(min_length=1)
    decision: Decision
    labels: dict[str, Any] = Field(default_factory=dict)
    repeat: bool = False  # a consistency re-presentation of an earlier item (FR-7)

    @model_validator(mode="after")
    def _shape(self) -> LabelRecord:
        if len(self.job_ids) != len(self.description_hashes):
            raise ValueError("one description hash per job id")
        if self.decision is Decision.SKIP and self.labels:
            raise ValueError("a skipped item has no labels")
        if self.decision is Decision.LABELLED:
            validate_labels(self.set_name, self.labels)
        return self


def choices_for(set_name: str) -> dict[str, tuple[str | int, ...]]:
    """The allowed values per field, for display. Nothing here is a default or a suggestion."""
    if set_name == SET_POSTINGS:
        return {"role_family": (*ROLE_FAMILIES, UNSURE), "seniority": (*SENIORITIES, UNSURE)}
    if set_name == SET_PAIRS:
        return {"duplicate": DUPLICATE_CHOICES}
    if set_name == SET_RELEVANCE:
        return {"grade": GRADE_CHOICES}
    raise LabelRejectedError(f"unknown label set: {set_name}")


def to_golden_item(record: LabelRecord, split: Split) -> GoldenItem:
    """The committed form of a record: ids, hashes and labels, with `label_quality: human`."""
    input_: dict[str, Any] = {
        "job_ids": list(record.job_ids),
        "description_hashes": list(record.description_hashes),
    }
    if record.persona_id is not None:
        input_["persona_id"] = record.persona_id
    return GoldenItem(
        item_id=record.item_id,
        split=split,
        label_quality=LabelQuality.HUMAN,
        provenance=Provenance.PUBLIC,
        input=input_,
        labels={"decision": record.decision.value, **record.labels},
    )
