"""Map vendor employment-type and salary-period strings onto our enums (FR-1)."""

from __future__ import annotations

from typing import Final

from atalanta.domain.job import EmploymentType, SalaryPeriod

_EMPLOYMENT: Final[tuple[tuple[str, EmploymentType], ...]] = (
    ("intern", EmploymentType.INTERNSHIP),
    ("part", EmploymentType.PART_TIME),
    ("contract", EmploymentType.CONTRACT),
    ("temp", EmploymentType.CONTRACT),
    ("freelance", EmploymentType.CONTRACT),
    ("full", EmploymentType.FULL_TIME),
    ("permanent", EmploymentType.FULL_TIME),
)
_PERIOD: Final[tuple[tuple[str, SalaryPeriod], ...]] = (
    ("year", SalaryPeriod.YEAR),
    ("annum", SalaryPeriod.YEAR),
    ("annual", SalaryPeriod.YEAR),
    ("month", SalaryPeriod.MONTH),
    ("day", SalaryPeriod.DAY),
    ("hour", SalaryPeriod.HOUR),
)


def parse_employment_type(raw: str | None) -> EmploymentType:
    """First matching keyword wins; unknown or missing values are `unknown`."""
    text = (raw or "").casefold()
    return next((kind for key, kind in _EMPLOYMENT if key in text), EmploymentType.UNKNOWN)


def parse_salary_period(raw: str | None) -> SalaryPeriod:
    """Period of the posted salary; `unknown` when absent or unrecognised."""
    text = (raw or "").casefold()
    return next((period for key, period in _PERIOD if key in text), SalaryPeriod.UNKNOWN)
