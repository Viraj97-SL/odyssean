"""Salary extraction (FR-23): structured vendor fields first, text patterns second.

Originals are kept as found (currency, period and amounts); conversion to annual GBP is the
next step (T51) and uses configured constants. Postings without pay give `salary_source=none`.

Text rules, tuned on UK postings and the v0.x salary parser:
- An amount counts only with a currency marker, a "k" suffix, or a pay-period cue, and must be
  plausible for its period (a bare "3 days per month" is not a salary).
- Bonus, allowance and similar amounts are skipped.
- Single figures become min = max; "up to X" is max only; "from X" and "X+" are min only.
- With no period cue, a figure of 5,000 or more is annual and anything smaller is dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from atalanta.domain.job import SalaryPeriod, SalarySource

MAX_SCAN_CHARS: Final = 20_000
MAX_CANDIDATES: Final = 200
MIN_ANNUAL: Final = Decimal(5_000)  # below this an uncued figure is not a salary
_PLAUSIBLE: Final[dict[SalaryPeriod, tuple[Decimal, Decimal]]] = {
    SalaryPeriod.HOUR: (Decimal(5), Decimal(500)),
    SalaryPeriod.DAY: (Decimal(50), Decimal(3_000)),
    SalaryPeriod.MONTH: (Decimal(500), Decimal(100_000)),
    SalaryPeriod.YEAR: (MIN_ANNUAL, Decimal(5_000_000)),
}
_CURRENCIES: Final = {
    "£": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP", "€": "EUR", "eur": "EUR",
    "$": "USD", "usd": "USD", "cad": "CAD", "aud": "AUD", "chf": "CHF",
}  # fmt: skip
_CUE_BEFORE: Final = 25
_CUE_AFTER: Final = 40

_DASHES = "-\u2013\u2014"
_CUR = r"(?:£|€|\$|GBP|EUR|USD|CAD|AUD|CHF|pounds?)"
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_CANDIDATE = re.compile(
    rf"(?P<c1>{_CUR})?\s?(?P<n1>{_NUM})(?P<k1>\s?k\b)?"
    rf"(?:\s{{0,2}}(?:[{_DASHES}]|to|and)\s{{0,2}}(?P<c2>{_CUR})?\s?(?P<n2>{_NUM})(?P<k2>\s?k\b)?)?"
    r"(?P<plus>\+)?",
    re.IGNORECASE,
)
_CUES: Final[tuple[tuple[SalaryPeriod, re.Pattern[str]], ...]] = tuple(
    (period, re.compile(pattern, re.IGNORECASE))
    for period, pattern in (
        (
            SalaryPeriod.DAY,
            r"per\s*day|day\s*rate|per\s*diem|/\s*day\b|\bp/?d\b|\bdaily\b|a\s+day\b",
        ),
        (SalaryPeriod.HOUR, r"per\s*hour|hourly|/\s*h(?:ou)?r\b|/\s*h\b|\bp/?h\b|an\s+hour\b"),
        (
            SalaryPeriod.YEAR,
            r"per\s*annum|per\s*year|\bp\.?a\.?(?!\w)|annual(?:ly)?|/\s*(?:year|yr|annum)\b"
            r"|a\s+year\b|yearly|\bapa\b",
        ),
        (SalaryPeriod.MONTH, r"per\s*month|monthly|\bpcm\b|/\s*month\b|a\s+month\b"),
    )
)
_NOT_PAY_AFTER = re.compile(
    r"^\s*(?:(?!plus\b|and\b|with\b|inc\b)[\w-]+\s+)?"
    r"(?:bonus|allowance|budget|relocation|referral|stipend|voucher|discount|contribution)\b",
    re.IGNORECASE,
)
_NOT_PAY_BEFORE = re.compile(
    r"(?:bonus|allowance|budget|relocation|referral|stipend)\b[^\d£€$]{0,15}$", re.IGNORECASE
)
_UP_TO = re.compile(r"(?:up\s+to|maximum(?:\s+of)?|max\.?)\s*$", re.IGNORECASE)
_FROM = re.compile(
    r"(?:from|starting\s+(?:at|from)|minimum(?:\s+of)?|at\s+least)\s*$", re.IGNORECASE
)
_RAW_PERIODS: Final = (
    (SalaryPeriod.YEAR, re.compile(r"year|annum|annual|\byr\b|\bpa\b", re.IGNORECASE)),
    (SalaryPeriod.DAY, re.compile(r"day|daily|diem", re.IGNORECASE)),
    (SalaryPeriod.HOUR, re.compile(r"hour|\bhr\b", re.IGNORECASE)),
    (SalaryPeriod.MONTH, re.compile(r"month", re.IGNORECASE)),
)


@dataclass(frozen=True)
class ExtractedSalary:
    """Salary as found. `period` is None only when there is no salary at all."""

    minimum: Decimal | None
    maximum: Decimal | None
    currency: str | None
    period: SalaryPeriod | None
    source: SalarySource


NO_SALARY: Final = ExtractedSalary(None, None, None, None, SalarySource.NONE)


def _currency(code: str | None) -> str | None:
    if code is None:
        return None
    key = code.strip().casefold()
    return _CURRENCIES.get(key) or (key.upper() if re.fullmatch(r"[a-z]{3}", key) else None)


def _cue_period(window: str) -> SalaryPeriod | None:
    """The period whose cue appears first in `window`."""
    found = [(m.start(), period) for period, pattern in _CUES if (m := pattern.search(window))]
    return min(found, key=lambda item: item[0])[1] if found else None


def _raw_period(value: str | None) -> SalaryPeriod | None:
    if not value:
        return None
    for period, pattern in _RAW_PERIODS:
        if pattern.search(value):
            return period
    return None


def _amount(number: str, has_k: bool) -> Decimal:
    value = Decimal(number.replace(",", ""))
    return value * 1000 if has_k else value


def _bounds(match: re.Match[str], before: str) -> tuple[Decimal | None, Decimal | None]:
    low = Decimal(match["n1"].replace(",", ""))
    k1, k2 = match["k1"] is not None, match["k2"] is not None
    if match["n2"] is None:
        value = _amount(match["n1"], k1)
        if _UP_TO.search(before):
            return None, value
        if match["plus"] or _FROM.search(before):
            return value, None
        return value, value
    high = _amount(match["n2"], k2)
    low = low * 1000 if k1 or (k2 and low < 1000) else low
    return (low, high) if low <= high else (high, low)


def _plausible(value: Decimal | None, period: SalaryPeriod) -> bool:
    lower, upper = _PLAUSIBLE[period]
    return value is None or lower <= value <= upper


def _candidate(text: str, match: re.Match[str]) -> ExtractedSalary | None:
    before, after = text[: match.start()], text[match.end() :]
    if _NOT_PAY_AFTER.search(after) or _NOT_PAY_BEFORE.search(before):
        return None
    currency = _currency(match["c1"] or match["c2"])
    has_k = match["k1"] is not None or match["k2"] is not None
    window = text[max(0, match.start() - _CUE_BEFORE) : match.end() + _CUE_AFTER]
    period = _cue_period(window)
    if currency is None and not has_k and period is None:
        return None
    low, high = _bounds(match, before)
    period = period or SalaryPeriod.YEAR
    if not (_plausible(low, period) and _plausible(high, period)):
        return None
    return ExtractedSalary(low, high, currency, period, SalarySource.TEXT)


def _from_text(text: str) -> ExtractedSalary:
    scanned = text[:MAX_SCAN_CHARS]
    for index, match in enumerate(_CANDIDATE.finditer(scanned)):
        if index >= MAX_CANDIDATES:
            break
        found = _candidate(scanned, match)
        if found is not None:
            return found
    return NO_SALARY


def _from_structured(
    low: Decimal | None,
    high: Decimal | None,
    currency: str | None,
    period_raw: str | None,
    text: str,
) -> ExtractedSalary | None:
    low = low if low is not None and low > 0 else None
    high = high if high is not None and high > 0 else None
    if low is None and high is None:
        return None
    if low is not None and high is not None and low > high:
        low, high = high, low
    period = _raw_period(period_raw) or _cue_period(text[:MAX_SCAN_CHARS])
    if period is None and max(v for v in (low, high) if v is not None) >= MIN_ANNUAL:
        period = SalaryPeriod.YEAR
    return ExtractedSalary(
        low, high, _currency(currency), period or SalaryPeriod.UNKNOWN, SalarySource.STRUCTURED
    )


def extract_salary(
    *,
    salary_min: Decimal | None = None,
    salary_max: Decimal | None = None,
    currency: str | None = None,
    period_raw: str | None = None,
    text: str | None = None,
) -> ExtractedSalary:
    """Extract pay from structured fields, else from text (title plus description)."""
    body = text or ""
    structured = _from_structured(salary_min, salary_max, currency, period_raw, body)
    return structured or _from_text(body)
