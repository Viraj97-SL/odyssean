"""A fixed, body-free description of a failed provider call, and a short hint for the CLI.

The detail is the exception class plus the HTTP status when there is one ("LLMProviderError
status=429"). The provider's message body is never used: it can hold request details.
"""

from __future__ import annotations

import re
from typing import Final

from odyssean.llm.protocol import LLMProviderError

QUOTA_STATUS: Final = 429
OVERLOADED_STATUS: Final = 503
_AUTH_HINT: Final = "the provider refused the request or key; run `odyssean llm check`"
_HINTS: Final = {
    QUOTA_STATUS: "quota or rate limit; wait, or check the plan's billing",
    OVERLOADED_STATUS: "provider overloaded; retry later",
    400: _AUTH_HINT,
    401: _AUTH_HINT,
    403: _AUTH_HINT,
}
_STATUS = re.compile(r"\bstatus=(\d{3})\b")


def error_detail(exc: BaseException) -> str:
    """`ClassName`, plus ` status=NNN` for a provider error that carries a status code."""
    name = type(exc).__name__
    if isinstance(exc, LLMProviderError) and exc.status_code is not None:
        return f"{name} status={exc.status_code}"
    return name


def hint_for_detail(detail: str | None) -> str | None:
    """The fixed hint for a detail produced by `error_detail`, or None."""
    match = _STATUS.search(detail or "")
    return _HINTS.get(int(match.group(1))) if match else None
