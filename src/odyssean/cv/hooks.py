"""Opt-in refinement hooks for the rule parser (EXP-018). Stdlib only, off by default.

The rule code paths (`cv.sections`, `cv.extractors`, `cv.identity`) ask the active `CvHooks`, if
any, before they decide. With no hooks installed (the default) every call returns immediately and
the rules run exactly as before. The hooks live in a context variable, so an evaluation or a
request can install a set for one parse without changing any signature, and a hook that has no
opinion answers `ABSTAIN`, which leaves the rule's own answer in place. The implementations live
in `odyssean.cv.ml` and need the `cv-ml-lite` extra; this module never imports them.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final, Protocol

ABSTAIN: Final = "abstain"  # the hook has no opinion; the rule decides
NOT_A_HEADING: Final = "not_heading"  # the hook says this line is no section heading


class CvHooks(Protocol):
    """What the rule code asks. Every method may answer with no opinion."""

    def heading(self, line_start: int, line: str) -> str:
        """`ABSTAIN`, `NOT_A_HEADING`, or the section kind the line heads."""
        ...

    def vetoes_anchor(self, line_start: int, line: str) -> bool:
        """True when a line the rules read as a dated role header is something else."""
        ...

    def title_first(self, header: str, first: str, second: str) -> bool | None:
        """True for `Title, Employer`, False for `Employer, Title`, None for no opinion."""
        ...

    def header_name(self, lines: Sequence[str], rule_name: str | None) -> str | None:
        """The name to use for a CV header, given the rule's own answer (which may be None)."""
        ...


_ACTIVE: ContextVar[CvHooks | None] = ContextVar("odyssean_cv_hooks", default=None)


def active_hooks() -> CvHooks | None:
    """The hooks installed for this parse, or None (the default)."""
    return _ACTIVE.get()


@contextmanager
def use_hooks(hooks: CvHooks | None) -> Iterator[None]:
    """Install `hooks` for the parses run inside the block, then restore the previous ones."""
    token = _ACTIVE.set(hooks)
    try:
        yield
    finally:
        _ACTIVE.reset(token)
