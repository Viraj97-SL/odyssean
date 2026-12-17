"""The hash of the prompt file behind the call in flight (FR-29).

The `LLMClient` protocol has no place for it, so a stage that renders a prompt file opens a
`prompt_scope` around its call and the recorder reads the hash from here. Only a SHA-256 is
carried, never text.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

NO_PROMPT_HASH: Final = ""
_PROMPT_HASH: ContextVar[str] = ContextVar("odyssean_prompt_hash", default=NO_PROMPT_HASH)


@contextmanager
def prompt_scope(sha256: str) -> Iterator[None]:
    """Mark calls made inside the block as using the prompt file with this hash."""
    token = _PROMPT_HASH.set(sha256)
    try:
        yield
    finally:
        _PROMPT_HASH.reset(token)


def current_prompt_hash() -> str:
    """The hash set by the innermost `prompt_scope`, or the empty string."""
    return _PROMPT_HASH.get()
