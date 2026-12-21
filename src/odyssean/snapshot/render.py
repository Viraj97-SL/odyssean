"""Email HTML and text, and the LinkedIn post, for one snapshot (FR-41, T65).

The words come from `summary.build_sections`; the non-commercial statement, methodology and
attribution come from `SnapshotNotes` and are rendered as given, never reworded. HTML is rendered
with jinja2 autoescape on. The LinkedIn text drops optional sections, lowest priority first, to
fit the configured character limit; the fixed parts (headline, method, statement, attribution)
are never dropped, and if they alone are too long the build fails rather than truncate them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from jinja2 import Environment, PackageLoader, StrictUndefined

from odyssean.delivery.models import Attachment, OutgoingEmail
from odyssean.domain.errors import OdysseanError
from odyssean.snapshot.attribution import BRAND, SnapshotNotes, brand_line, weekly_title
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.summary import (
    COMPACT_LINES,
    Section,
    build_sections,
    headline,
    withheld_titles,
)

LINKEDIN_FILENAME: Final = "linkedin.txt"
_ENV_ARGS: Final = {
    "loader": PackageLoader("odyssean.snapshot", "templates"),
    "undefined": StrictUndefined,
    "trim_blocks": True,
    "lstrip_blocks": True,
    "keep_trailing_newline": True,
}
_HTML_ENV: Final = Environment(autoescape=True, **_ENV_ARGS)  # type: ignore[arg-type]
_TEXT_ENV: Final = Environment(autoescape=False, **_ENV_ARGS)  # type: ignore[arg-type]  # noqa: S701


class LinkedInTooLongError(OdysseanError):
    """The fixed parts of the LinkedIn text alone exceed the configured limit (exit code 3)."""

    exit_code = 3


@dataclass(frozen=True)
class RenderedSnapshot:
    subject: str
    html: str
    text: str
    linkedin: str


def subject_line(data: SnapshotData) -> str:
    return f"{BRAND}: {weekly_title(data.role_scope)}, {data.week}"


def _context(data: SnapshotData, notes: SnapshotNotes) -> dict[str, object]:
    return {
        "subject": subject_line(data),
        "brand_line": brand_line(data.role_scope),
        "headline": headline(data),
        "sections": build_sections(data),
        "withheld": withheld_titles(data),
        "methodology": notes.methodology.text,
        "noncommercial": notes.noncommercial_statement,
        "sources_footer": notes.footer(),
    }


def render_linkedin(data: SnapshotData, notes: SnapshotNotes, limit: int) -> str:
    """The post text; optional sections are added in priority order while they fit."""
    tail = [notes.methodology.text]
    if notes.noncommercial_statement:
        tail.append(notes.noncommercial_statement)
    tail.append(notes.footer())
    head = [brand_line(data.role_scope), headline(data)]

    def join(sections: Sequence[Section]) -> str:
        blocks = [*head]
        blocks += [f"{s.title}\n" + "\n".join(f"- {line}" for line in s.lines) for s in sections]
        return "\n\n".join([*blocks, *tail]) + "\n"

    chosen: list[Section] = []
    if len(join(chosen)) > limit:
        raise LinkedInTooLongError(
            f"the fixed LinkedIn text is {len(join(chosen))} characters, over the limit of {limit}"
        )
    for section in build_sections(data, COMPACT_LINES):
        if len(join([*chosen, section])) <= limit:
            chosen.append(section)
    return join(chosen)


def render_snapshot(
    data: SnapshotData, notes: SnapshotNotes, linkedin_limit: int
) -> RenderedSnapshot:
    context = _context(data, notes)
    return RenderedSnapshot(
        subject=subject_line(data),
        html=_HTML_ENV.get_template("email.html.j2").render(context),
        text=_TEXT_ENV.get_template("email.txt.j2").render(context),
        linkedin=render_linkedin(data, notes, linkedin_limit),
    )


def build_email(
    rendered: RenderedSnapshot, png_by_name: Mapping[str, bytes], recipients: Sequence[str]
) -> OutgoingEmail:
    """The `OutgoingEmail` for delivery (T67): bodies plus the PNG charts as attachments."""
    return OutgoingEmail(
        subject=rendered.subject,
        html=rendered.html,
        text=rendered.text,
        attachments=[Attachment(filename=n, content=c) for n, c in sorted(png_by_name.items())],
        recipients=list(recipients),
    )
