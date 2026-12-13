"""Keep CV and profile content out of logs (NFR-2, NFR-4, T-20, C39).

`guard_profile_in_logs` registers a profile's identity and user facts with the logging
redaction filter, so a careless log line or exception message about the CV is masked.
`find_leaks` is the matching check used by tests and manifest scans.
"""

from __future__ import annotations

from collections.abc import Iterable

from odyssean.config.logging import register_sensitive_values
from odyssean.profile.models import CandidateProfile


def profile_sensitive_values(profile: CandidateProfile) -> frozenset[str]:
    """Every non-empty identity field and user fact of `profile`, plus the comma-separated
    parts of each (an address line is often logged without its city)."""
    dumps = (
        profile.identity.model_dump(exclude={"schema_version"}),
        profile.user_facts.model_dump(exclude={"schema_version"}),
    )
    values: set[str] = set()
    for dump in dumps:
        for value in dump.values():
            if isinstance(value, str) and value.strip():
                values.add(value.strip())
                values.update(part.strip() for part in value.split(",") if part.strip())
    return frozenset(values)


def guard_profile_in_logs(profile: CandidateProfile) -> None:
    """Mask this profile's identifying values in every log line from now on."""
    register_sensitive_values(profile_sensitive_values(profile))


def find_leaks(text: str, values: Iterable[str]) -> list[str]:
    """The values that appear in `text`, ignoring case and whitespace runs, sorted."""
    haystack = " ".join(text.split()).casefold()
    return sorted(v for v in values if " ".join(v.split()).casefold() in haystack)
