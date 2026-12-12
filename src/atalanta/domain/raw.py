"""`RawPosting`: what a connector yields before normalisation (FR-3).

Fields are deliberately loose: raw data is untrusted, and the normaliser (not this model)
rejects bad records with a reason (FR-2).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class RawPosting(BaseModel):
    """One posting as fetched, with structured vendor fields preserved (AC-6)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str = Field(min_length=1)
    source_job_id: str = Field(min_length=1)
    fetched_at: AwareDatetime
    run_id: str | None = None
    source_url: str | None = None
    apply_url: str | None = None
    title: str | None = None
    company_name: str | None = None
    location_raw: str | None = None
    description: str | None = None  # HTML or plain text as served
    posted_at_raw: str | datetime | None = None
    employment_type_raw: str | None = None
    workplace_type_raw: str | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    salary_period_raw: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
