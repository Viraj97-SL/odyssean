"""Report models of the baseline harness (FR-34, T74/T75).

A report has no timestamps and no machine paths, so two runs with the same pinned inputs differ
only in the metrics flagged `volatile` (wall-clock timings). `status == "no_data"` means the
metric's labelled input does not exist yet; it carries a reason and no value, never a zero.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

REPORT_SCHEMA_VERSION: Final = 1
SILVER_STATEMENT: Final = (
    "All labelled sets are silver (AI-labelled): results are vs silver labels, which share the "
    "biases of the models that made them. The synthetic sanity subsets have ground truth known "
    "by construction and are reported separately."
)

DatasetKind = Literal["silver", "sanity", "replay", "canary", "none"]
Detail = dict[str, float | int | str | bool | None]


class MetricResult(BaseModel):
    """One metric on one dataset (or `no_data` with the reason)."""

    model_config = ConfigDict(frozen=True)

    id: str
    stage: int
    name: str
    unit: str
    value: float | None
    ci95: tuple[float, float] | None = None
    n: int = 0
    dataset: str | None = None  # snapshot id of the data it was measured on
    dataset_kind: DatasetKind = "none"
    status: Literal["measured", "no_data"] = "measured"
    reason: str | None = None
    volatile: bool = False  # wall-clock timing: excluded from the report fingerprint
    detail: Detail = Field(default_factory=dict)


class DatasetInfo(BaseModel):
    """A pinned input: its name, kind, snapshot id and size."""

    model_config = ConfigDict(frozen=True)

    name: str
    kind: DatasetKind
    stage: str
    snapshot_id: str
    items: int


class Pinned(BaseModel):
    """Everything needed to rerun the report (FR-34: snapshot id, seed, config hash, command)."""

    model_config = ConfigDict(frozen=True)

    seed: int
    config_hash: str
    command: str
    code_version: str
    enrichment_version: str
    datasets: list[DatasetInfo]


class AgreementRow(BaseModel):
    """Labelling agreement recorded in a frozen set's manifest."""

    model_config = ConfigDict(frozen=True)

    stage: str
    set_version: int
    kappa: float
    pabak: float
    dropped_low_confidence: int
    labellers: list[str]
    adjudicator: str


class LabellerAccuracy(BaseModel):
    """One labeller's accuracy on one task of the synthetic sanity subset (known truth)."""

    model_config = ConfigDict(frozen=True)

    task: str
    labeller: str
    items: int
    answered: int
    correct: int
    accuracy: float  # correct / items; an unanswered item counts as wrong


class BaselineReport(BaseModel):
    """The baseline report (`baseline.json`)."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = REPORT_SCHEMA_VERSION
    title: str = "Atalanta baseline metrics (vs silver labels)"
    pinned: Pinned
    metrics: list[MetricResult]
    agreement: list[AgreementRow]
    sanity_accuracy: list[LabellerAccuracy]
    notes: list[str]
