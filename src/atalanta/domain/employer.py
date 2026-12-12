"""Employer registry entry (FR-8): what ATS connectors read to know which boards to fetch."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Employer(BaseModel):
    """A company and, where known, its public job board. Company and slug only: no personal data."""

    model_config = ConfigDict(frozen=True)

    employer_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1)
    ats_vendor: str | None = None
    board_slug: str | None = None
    companies_house_number: str | None = None
    active: bool = True
