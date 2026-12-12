"""Employer registry entry (FR-8): what ATS connectors read to know which boards to fetch.

Only a company and its public board slug are stored (no personal data). The slug ends up in
request URLs, so it is validated here, once, to a conservative character set.
"""

from __future__ import annotations

import hashlib
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from atalanta.normalise.company import normalise_company

ATS_VENDORS: Final = frozenset(
    {"greenhouse", "lever", "ashby", "smartrecruiters", "workable", "personio"}
)
SLUG_PATTERN: Final = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
COMPANIES_HOUSE_PATTERN: Final = r"^[A-Z0-9]{8}$"
MAX_NAME_CHARS: Final = 200
_ID_HEX_CHARS: Final = 16


def make_employer_id(name: str, ats_vendor: str | None, board_slug: str | None) -> str:
    """Stable id: the board when there is one (case-insensitive), else the normalised name."""
    if ats_vendor and board_slug:
        key = f"board:{ats_vendor.lower()}:{board_slug.lower()}"
    else:
        key = f"name:{normalise_company(name)}"
    return "e_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:_ID_HEX_CHARS]


class Employer(BaseModel):
    """A company and, where known, its public job board."""

    model_config = ConfigDict(frozen=True)

    employer_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS)
    ats_vendor: str | None = None
    board_slug: str | None = Field(default=None, pattern=SLUG_PATTERN)
    companies_house_number: str | None = Field(default=None, pattern=COMPANIES_HOUSE_PATTERN)
    active: bool = True

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped

    @field_validator("ats_vendor")
    @classmethod
    def _known_vendor(cls, value: str | None) -> str | None:
        if value is None:
            return None
        vendor = value.strip().lower()
        if vendor not in ATS_VENDORS:
            raise ValueError(f"unknown ATS vendor {value!r}; expected one of {sorted(ATS_VENDORS)}")
        return vendor

    @model_validator(mode="after")
    def _vendor_and_slug_together(self) -> Self:
        if (self.ats_vendor is None) != (self.board_slug is None):
            raise ValueError("ats_vendor and board_slug must be given together")
        return self
