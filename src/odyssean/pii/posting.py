"""PII strip for a whole `RawPosting` (FR-15): strip A and strip B before the first write.

`company_name` is never modified. Names found in contact fields of the payload are removed
from the title, description and location as well, with the company name protected.
"""

from __future__ import annotations

from dataclasses import dataclass

from odyssean.domain.raw import RawPosting
from odyssean.pii.names import strip_names, strip_payload
from odyssean.pii.strip import strip_pii

_TEXT_FIELDS = ("title", "description", "location_raw")


@dataclass(frozen=True)
class PostingStripResult:
    """The stripped posting and how many items of each category were removed."""

    posting: RawPosting
    counts: dict[str, int]


def strip_raw_posting(posting: RawPosting) -> PostingStripResult:
    """Return a copy of `posting` with personal data removed; counts only, never values."""
    protected = [posting.company_name] if posting.company_name else []
    cleaned_payload = strip_payload(posting.payload, protected)
    counts = dict(cleaned_payload.counts)
    updates: dict[str, object] = {"payload": cleaned_payload.payload}
    for field in _TEXT_FIELDS:
        value = getattr(posting, field)
        if not value:
            continue
        stripped = strip_pii(value)
        named = strip_names(stripped.text, cleaned_payload.names, protected)
        updates[field] = named.text
        for source in (stripped.counts, named.counts):
            for category, amount in source.items():
                counts[category] = counts.get(category, 0) + amount
    return PostingStripResult(posting=posting.model_copy(update=updates), counts=counts)
