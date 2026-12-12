"""UK-focused location parsing (FR-16).

Turns a free-text location into city, region and country ("GB" for the United Kingdom). The raw
string is kept by the caller. Evidence order: foreign country or US/Canadian state (so
"Cambridge, MA" is not Cambridge UK) unless the text also says UK, then a known UK city, then
postcode area, then a region or nation name. Anything unrecognised stays None rather than
guessed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

from atalanta.normalise import uk_places as uk

_MAX_CHARS: Final = 300
_UK: Final = "GB"
_POSTCODE = re.compile(r"\b([A-Z]{1,2})\d[A-Z\d]?\s?\d[A-Z]{2}\b", re.IGNORECASE)
_NORTHERN_IRELAND = re.compile(r"northern\s+ireland", re.IGNORECASE)
_STATE_SUFFIX = re.compile(r",\s*([A-Z]{2})\b")


def _word_pattern(names: list[str]) -> re.Pattern[str]:
    ordered = sorted(names, key=len, reverse=True)
    alternation = "|".join(re.escape(name) for name in ordered)
    return re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])", re.IGNORECASE)


_CITY_NAMES: Final = {**{c.casefold(): c for c in uk.CITY_REGION}, **uk.CITY_ALIASES}
_CITY = _word_pattern(list(_CITY_NAMES))
_REGION_NAMES: Final = {name.casefold(): name for name in uk.REGION_NAMES}
_REGION = _word_pattern(list(_REGION_NAMES))
_UK_TOKEN = _word_pattern(list(uk.UK_TOKENS))
_FOREIGN = _word_pattern(list(uk.FOREIGN_COUNTRIES))


@dataclass(frozen=True)
class ParsedLocation:
    """City, region (English ITL1 region or UK nation) and ISO country code; all optional."""

    city: str | None = None
    region: str | None = None
    country: str | None = None


def _foreign_country(text: str) -> str | None:
    match = _FOREIGN.search(_NORTHERN_IRELAND.sub(" ", text))
    if match:
        return uk.FOREIGN_COUNTRIES[match.group(0).casefold()]
    state = _STATE_SUFFIX.search(text)
    if state is None:
        return None
    code = state.group(1)
    if code in uk.CANADIAN_PROVINCE_CODES:
        return "CA"
    return "US" if code in uk.US_STATE_CODES else None


def _postcode_area(text: str) -> str | None:
    for match in _POSTCODE.finditer(text):
        area = match.group(1).upper()
        if area in uk.POSTCODE_AREA_REGION:
            return area
    return None


def _city(text: str) -> str | None:
    match = _CITY.search(text)
    return _CITY_NAMES[match.group(0).casefold()] if match else None


def _named_region(text: str) -> str | None:
    match = _REGION.search(text)
    name = _REGION_NAMES[match.group(0).casefold()] if match else None
    return name if name in uk.NATION_REGIONS or name in uk.POSTCODE_AREA_REGION.values() else None


def parse_location(raw: str | None) -> ParsedLocation:
    """Parse a location string; unrecognised parts stay None."""
    if raw is None:
        return ParsedLocation()
    text = " ".join(unicodedata.normalize("NFKC", raw[:_MAX_CHARS]).split())
    if not text:
        return ParsedLocation()
    area = _postcode_area(text)
    says_uk = area is not None or _UK_TOKEN.search(text) is not None
    foreign = _foreign_country(text)
    if foreign and not says_uk:
        return ParsedLocation(country=foreign)
    city = _city(text) or (uk.POSTCODE_AREA_CITY.get(area) if area else None)
    region = (
        uk.CITY_REGION.get(city or "")
        or (uk.POSTCODE_AREA_REGION[area] if area else None)
        or _named_region(text)
    )
    uk_evidence = says_uk or city is not None or region is not None
    return ParsedLocation(city=city, region=region, country=_UK if uk_evidence else None)
