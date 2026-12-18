"""The discovery agent's tools: `list_known_employers` and `verify_board` (read) (FR-38, T-62).

Both are `read` tools. Text that came from outside (employer names, a board's reported company
name, posting titles, failure reasons) is returned only inside the untrusted fence, never as a
plain field a model could mistake for instructions.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.agents.discovery_verify import BoardCheck, BoardVerifier
from odyssean.agents.tools import Tool, make_tool
from odyssean.agents.untrusted import wrap_untrusted
from odyssean.domain.employer import MAX_NAME_CHARS, SLUG_PATTERN

MAX_LISTED: Final = 200
DEFAULT_LISTED: Final = 50


class KnownEmployer(BaseModel):
    """An employer already in the registry (name and, if any, board)."""

    model_config = ConfigDict(frozen=True)

    name: str
    ats_vendor: str | None = None
    board_slug: str | None = None


class ListKnownArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=DEFAULT_LISTED, ge=1, le=MAX_LISTED)
    ats_vendor: str | None = Field(default=None, max_length=32)


class ListKnownOut(BaseModel):
    count: int
    total: int
    untrusted: str


class VerifyBoardArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ats_vendor: str = Field(min_length=1, max_length=32)
    board_slug: str = Field(min_length=1, max_length=100, pattern=SLUG_PATTERN)


class VerifyBoardOut(BaseModel):
    ats_vendor: str
    board_slug: str
    status: str
    postings: int
    uk_share: float
    untrusted: str


def _board(employer: KnownEmployer) -> str:
    board = f"{employer.ats_vendor}/{employer.board_slug}" if employer.ats_vendor else "no board"
    return f"{employer.name[:MAX_NAME_CHARS]} ({board})"


def _list_known(known: Sequence[KnownEmployer], args: ListKnownArgs) -> ListKnownOut:
    wanted = args.ats_vendor.lower() if args.ats_vendor else None
    pool = [e for e in known if wanted is None or e.ats_vendor == wanted]
    shown = pool[: args.limit]
    text = "; ".join(_board(e) for e in shown)
    return ListKnownOut(
        count=len(shown),
        total=len(pool),
        untrusted=wrap_untrusted(text, source="list_known_employers"),
    )


def board_check_text(check: BoardCheck) -> str:
    """The untrusted part of a check: company name as reported, titles and the reason."""
    source = {"vendor": "stated by the vendor", "slug": "board slug; the vendor states no name"}
    origin = f" ({source[check.name_source]})" if check.name_source else ""
    parts = [f"company name as reported: {check.reported_name or 'none'}{origin}"]
    if check.sample_titles:
        parts.append("sample titles: " + " | ".join(check.sample_titles))
    if check.reason:
        parts.append(f"note: {check.reason}")
    return ". ".join(parts)


def verify_output(check: BoardCheck) -> VerifyBoardOut:
    return VerifyBoardOut(
        ats_vendor=check.ats_vendor,
        board_slug=check.board_slug,
        status=check.status,
        postings=check.postings,
        uk_share=round(check.uk_share, 3),
        untrusted=wrap_untrusted(board_check_text(check), source="verify_board"),
    )


def discovery_read_tools(known: Sequence[KnownEmployer], verifier: BoardVerifier) -> list[Tool]:
    """`list_known_employers` and `verify_board`, both `read`."""

    async def verify(args: VerifyBoardArgs) -> VerifyBoardOut:
        return verify_output(await verifier.verify(args.ats_vendor, args.board_slug))

    return [
        make_tool(
            "list_known_employers",
            "List employers already in the registry, so you do not propose them again.",
            "read",
            ListKnownArgs,
            ListKnownOut,
            lambda args: _list_known(known, args),
        ),
        make_tool(
            "verify_board",
            "Sample one public ATS board (greenhouse, lever, ashby, smartrecruiters, workable, "
            "personio): status, posting count, UK share and the company name it reports.",
            "read",
            VerifyBoardArgs,
            VerifyBoardOut,
            verify,
        ),
    ]
