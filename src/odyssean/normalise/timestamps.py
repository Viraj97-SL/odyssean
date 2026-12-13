"""Timestamp normalisation (FR-16): every accepted form becomes an aware UTC datetime.

Naive values are taken to be UTC (sources rarely say otherwise). Unparsable values give None;
the caller decides whether that rejects the record (FR-2).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Final

_MS_THRESHOLD: Final = 100_000_000_000  # epoch values at or above this are milliseconds
_COMPACT_DATE_DIGITS: Final = 8
_EPOCH_DIGITS: Final = range(9, 14)
_MIN_YEAR, _MAX_YEAR = 1971, 2100


def _in_range(moment: datetime) -> datetime | None:
    return moment if _MIN_YEAR <= moment.year <= _MAX_YEAR else None


def _as_utc(moment: datetime) -> datetime | None:
    aware = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    return _in_range(aware)


def _from_epoch(number: float) -> datetime | None:
    try:
        seconds = number / 1000 if abs(number) >= _MS_THRESHOLD else number
        return _in_range(datetime.fromtimestamp(seconds, UTC))
    except (OverflowError, OSError, ValueError):
        return None


def _from_text(text: str) -> datetime | None:
    if text.isdigit():
        if len(text) in _EPOCH_DIGITS:
            return _from_epoch(int(text))
        if len(text) != _COMPACT_DATE_DIGITS:
            return None
    try:
        return _as_utc(datetime.fromisoformat(text))
    except ValueError:
        pass
    try:
        return _as_utc(parsedate_to_datetime(text))
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def parse_timestamp(value: object) -> datetime | None:
    """Convert a datetime, epoch number or date string to UTC, or None if unusable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, int | float):
        return None if isinstance(value, float) and math.isnan(value) else _from_epoch(value)
    if isinstance(value, str) and value.strip():
        return _from_text(value.strip())
    return None
