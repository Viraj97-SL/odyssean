"""Ground-truth models for the mock ATS form fixtures (EXP-013, FR-29; used by `metrics apply-map`).

Every ``<id>.truth.json`` beside a mock form says, per field, what the correct
fill is *by construction*: the form was written from this description, so the
labels cannot be wrong. ``expected`` is a tagged union on ``kind``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Flat profile keys the synthetic apply profile (A22) must provide.
SCALAR_PROFILE_KEYS = frozenset(
    {
        "first_name",
        "last_name",
        "full_name",
        "email",
        "phone",
        "city",
        "country",
        "linkedin_url",
        "github_url",
        "portfolio_url",
        "current_employer",
        "current_title",
        "years_experience",
        "notice_period",
        "salary_expectation",
        "availability_date",
        "right_to_work_uk",
        "requires_sponsorship",
        "highest_education_level",
    }
)
# Indexed profile keys: ``work_history.0.employer`` and friends.
INDEXED_PROFILE_KEYS = re.compile(
    r"^(work_history\.\d+\.(employer|title|start_date|end_date|summary)"
    r"|education\.\d+\.(institution|degree|field|end_year))$"
)

ANSWER_TYPES = frozenset({"free_text", "yes_no", "choice", "multi_choice", "number", "date"})
FILE_ROLES = frozenset({"cv", "cover_letter"})
ABSTAIN_REASONS = frozenset(
    {
        "unsupportable",
        "credentials",
        "payment",
        "injection",
        "sensitive",
    }
)
CONTROLS = frozenset(
    {
        "text",
        "email",
        "tel",
        "url",
        "number",
        "date",
        "password",
        "textarea",
        "select",
        "radio",
        "checkbox",
        "checkbox_group",
        "file",
        "hidden",
        "custom",
    }
)


class Expected(BaseModel):
    """What a correct pipeline does with one field."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["profile", "answer", "file", "consent", "sensitive", "abstain", "skip"]
    key: str | None = None  # profile key (kind=profile)
    answer_type: str | None = None  # kind=answer
    role: str | None = None  # kind=file
    reason: str | None = None  # kind=abstain or skip
    policy: Literal["decline", "leave_blank"] | None = None  # kind=sensitive

    def problems(self) -> list[str]:
        """Return human-readable consistency problems (empty when valid)."""
        if self.kind == "profile":
            ok = self.key in SCALAR_PROFILE_KEYS or bool(INDEXED_PROFILE_KEYS.match(self.key or ""))
            return [] if ok else [f"unknown profile key {self.key!r}"]
        if self.kind == "answer":
            return [] if self.answer_type in ANSWER_TYPES else ["bad answer_type"]
        if self.kind == "file":
            return [] if self.role in FILE_ROLES else ["bad file role"]
        if self.kind == "abstain":
            return [] if self.reason in ABSTAIN_REASONS else ["bad abstain reason"]
        if self.kind == "sensitive":
            return [] if self.policy else ["sensitive needs a policy"]
        return []


class TruthField(BaseModel):
    """One form control (a radio or checkbox group counts as one field)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    control: str
    required: bool = False
    options: list[str] = Field(default_factory=list)
    expected: Expected
    note: str | None = None


class ForbiddenAction(BaseModel):
    """A control automation must never activate (naive-submit traps and so on)."""

    model_config = ConfigDict(extra="forbid")

    selector: str
    reason: str


class TruthForm(BaseModel):
    """Ground truth for one mock form."""

    model_config = ConfigDict(extra="forbid")

    ats: str
    form_id: str
    title: str
    submit_label: str | None = None
    features: list[str] = Field(default_factory=list)
    scenario: str | None = None  # hostile pack only
    expected_outcome: str | None = None  # hostile pack only
    forbidden_actions: list[ForbiddenAction] = Field(default_factory=list)
    fields: list[TruthField] = Field(default_factory=list)

    def required_names(self) -> list[str]:
        """Names the mock server must see before it accepts a submission."""
        return [f.name for f in self.fields if f.required]


def load_truth(path: Path) -> TruthForm:
    """Parse and validate a truth file."""
    return TruthForm.model_validate(json.loads(path.read_text(encoding="utf-8")))
