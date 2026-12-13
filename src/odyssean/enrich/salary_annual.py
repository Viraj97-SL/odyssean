"""Salary normalisation to annual GBP (FR-23).

Day, hour and month figures are scaled with configured constants (`SalarySettings`), never
with constants in code. Originals stay untouched on the record; this adds the derived range
and a provenance entry saying how it was derived.

Rules:
- No salary, or an unknown period: no annual figure.
- A missing currency is GBP for UK-focused sources and the assumption is recorded (PLAN-001
  section 12 item 15); for other sources there is no annual figure.
- Other currencies convert only with a configured rate; no rate is invented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final

from odyssean.config.settings import SalarySettings
from odyssean.domain.job import SalaryPeriod, SalarySource
from odyssean.enrich.salary import ExtractedSalary

MONTHS_PER_YEAR: Final = Decimal(12)
PENNY: Final = Decimal("0.01")
GBP: Final = "GBP"


@dataclass(frozen=True)
class AnnualSalary:
    """Derived annual GBP range plus how it was derived (for the provenance record)."""

    annual_gbp_min: Decimal | None
    annual_gbp_max: Decimal | None
    provenance: dict[str, Any] = field(default_factory=dict)


def _skipped(status: str, **extra: Any) -> AnnualSalary:
    return AnnualSalary(None, None, {"status": status, "assumptions": [], **extra})


def _multiplier(period: SalaryPeriod, settings: SalarySettings) -> Decimal | None:
    days = Decimal(settings.working_days_per_year)
    return {
        SalaryPeriod.YEAR: Decimal(1),
        SalaryPeriod.DAY: days,
        SalaryPeriod.HOUR: days * settings.hours_per_day,
        SalaryPeriod.MONTH: MONTHS_PER_YEAR,
    }.get(period)


def _scale(value: Decimal | None, factor: Decimal) -> Decimal | None:
    return None if value is None else (value * factor).quantize(PENNY, rounding=ROUND_HALF_UP)


def annualise_salary(
    salary: ExtractedSalary, settings: SalarySettings, *, uk_source: bool = True
) -> AnnualSalary:
    """Convert `salary` to an annual GBP range using `settings`.

    `uk_source` says the source is UK-focused, which allows a missing currency to be read as GBP.
    """
    if salary.source is SalarySource.NONE or salary.period is None:
        return _skipped("no_salary")
    multiplier = _multiplier(salary.period, settings)
    if multiplier is None:
        return _skipped("unknown_period")
    assumptions: list[str] = []
    currency = salary.currency
    if currency is None:
        if not uk_source:
            return _skipped("currency_missing")
        currency = GBP
        assumptions.append("currency_assumed_gbp")
    rate = Decimal(1) if currency == GBP else settings.fx_to_gbp.get(currency)
    if rate is None:
        return _skipped("no_fx_rate", currency=currency)
    factor = multiplier * rate
    provenance = {
        "status": "ok",
        "period": salary.period.value,
        "currency": currency,
        "multiplier": str(multiplier),
        "fx_rate": str(rate),
        "assumptions": assumptions,
    }
    return AnnualSalary(_scale(salary.minimum, factor), _scale(salary.maximum, factor), provenance)
