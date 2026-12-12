"""Recruitment-agency flag (FR-20).

A posting whose normalised company is on the alias list gets `is_agency=true`, so the same role
posted by an agency and by the hiring company is visible as a likely duplicate. Nothing merges
across companies: every merge rule in this package works within one `company_norm`.
Entries are normalised company keys (see `normalise_company`); a test enforces that.
"""

from __future__ import annotations

from typing import Final

AGENCY_ALIASES: Final = frozenset(
    {
        "hays", "michael page", "page personnel", "robert half", "robert walters", "adecco",
        "randstad", "manpower", "kelly services", "harvey nash", "computer futures", "huxley",
        "experis", "harnham", "hamilton barnes", "jefferson frank", "understanding recruitment",
        "nigel frank", "xcede", "client server", "venturi", "oliver bernard", "hunter bond",
        "tenth revolution group", "mason frank", "stott and may", "pontoon", "la fosse",
        "burns sheehan", "reed specialist recruitment",
    }
)  # fmt: skip
# Deliberately absent: generic names that collide with real employers ("reed", "salt").


def is_agency(company_norm: str) -> bool:
    """True when the normalised company name is a listed recruitment agency."""
    return company_norm in AGENCY_ALIASES
