"""Held-out CV layouts, second family (EXP-009 held-out evaluation).

Written after the parser fixes that followed the first held-out split, and never used to tune
anything: its score is the generalisation number. Four layouts that neither `cvgen.templates`
nor `cvgen.heldout` draws: a timeline (a date column beside each entry), grouped skills under
capitalised headings, a centred header with labelled contact details and `Employer | Title`
entries with `MM/YYYY` dates, and section headings in bordered bars. Personas come from
`cvgen.heldout_personas.HELDOUT2_PERSONAS`; truth files use the existing schema.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from reportlab.lib import colors
from reportlab.platypus import Flowable, PageTemplate, Spacer, Table, TableStyle

from cvgen.heldout import (
    BODY,
    BODY_W,
    EN_DASH,
    MARGIN,
    PAGE_H,
    SMALL,
    Sides,
    build_doc,
    bullet,
    contact_lines,
    frame,
    mon,
    para,
    span,
    style,
    write_with,
)
from cvgen.heldout_personas import HELDOUT2_PERSONAS
from cvgen.heldout_set import Family
from odyssean.metrics.personas import PersonaSpec

TEMPLATES: Final = ("timeline_dates", "category_skills", "centered_header", "boxed_headings")
DATE_COL_W: Final = 104.0
GROUPS: Final = (  # which listed skills a persona's "Languages" or "Tools" line holds
    ("Languages", ("Python", "SQL", "R", "Scala", "Java")),
    ("Cloud and data", ("AWS", "Azure", "Snowflake", "Apache Spark", "Databricks", "dbt")),
)
HEAD = style("h2", "Helvetica-Bold", 11, spaceBefore=10, spaceAfter=3)


def month_slash(value: str) -> str:
    year, month = value.split("-")
    return f"{month}/{year}"


def _dated_row(left: str, right: list[Flowable]) -> Flowable:
    """A date column beside the entry text, with no ruling."""
    table = Table([[para(left, SMALL), right]], colWidths=[DATE_COL_W, BODY_W - DATE_COL_W])
    table.hAlign = "LEFT"
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return table


def timeline_dates(p: PersonaSpec, path: Path) -> None:
    """Each entry has its dates in a left-hand column and its text beside it (no ruling)."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("Profile", HEAD), para(p.summary, BODY), para("Work history", HEAD)]
    for role in p.roles:
        dates = span(role.start, role.end, mon)
        text: list[Flowable] = [
            para(f"{role.title}, {role.employer}", style("r", "Helvetica-Bold", 10))
        ]
        text += [bullet(b) for b in role.bullets]
        story += [_dated_row(dates, text), Spacer(1, 5)]
    story.append(para("Education", HEAD))
    for e in p.education:
        story.append(
            _dated_row(
                f"{e.start_year} {EN_DASH} {e.end_year}",
                [para(f"{e.degree}, {e.institution}", BODY)],
            )
        )
    story += [para("Skills", HEAD), para(", ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="timeline", frames=[body])], story)


def category_skills(p: PersonaSpec, path: Path) -> None:
    """Capitalised headings, skills grouped under labels (`Languages: Python, SQL`)."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    caps = style("hc", "Helvetica-Bold", 11, spaceBefore=12, spaceAfter=3)
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("PROFILE", caps), para(p.summary, BODY), para("WORK HISTORY", caps)]
    for role in p.roles:
        story += [
            para(f"{role.title}, {role.employer}", style("r", "Helvetica-Bold", 10, spaceBefore=5))
        ]
        story += [para(span(role.start, role.end, mon), SMALL)]
        story += [bullet(b) for b in role.bullets]
    story.append(para("EDUCATION", caps))
    for e in p.education:
        story += [
            para(f"{e.degree}, {e.institution}", BODY),
            para(f"{e.start_year} - {e.end_year}", SMALL),
        ]
    story.append(para("KEY SKILLS", caps))
    story += [
        para(f"{label}: {', '.join(s for s in p.skills if s in members)}", BODY)
        for label, members in GROUPS
        if any(s in members for s in p.skills)
    ]
    others = [s for s in p.skills if not any(s in members for _, members in GROUPS)]
    if others:
        story.append(para(f"Other: {', '.join(others)}", BODY))
    build_doc(path, p, [PageTemplate(id="cat", frames=[body])], story)


def centered_header(p: PersonaSpec, path: Path) -> None:
    """Centred name, labelled contact line, `Employer | Title` entries, `MM/YYYY` dates."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    mid = style("mid", size=9, alignment=1)
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 22, alignment=1))]
    story += [
        para(f"Email: {p.email} | Tel: {p.phone}", mid),
        para(f"Address: {p.address}, {p.city} {p.postcode}", mid),
        para(f"LinkedIn: {p.linkedin}", mid),
    ]
    story += [para("Summary", HEAD), para(p.summary, BODY), para("Experience", HEAD)]
    for role in p.roles:
        story.append(
            Sides(
                f"{role.employer} | {role.title}",
                span(role.start, role.end, month_slash),
                BODY_W,
                "Helvetica-Bold",
                "Helvetica",
                10,
            )
        )
        story += [bullet(b) for b in role.bullets]
    story.append(para("Education", HEAD))
    for e in p.education:
        story.append(
            Sides(
                f"{e.institution} | {e.degree}",
                f"{e.start_year} {EN_DASH} {e.end_year}",
                BODY_W,
                "Helvetica-Bold",
                "Helvetica",
                10,
            )
        )
    story += [para("Skills", HEAD), para(" | ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="centre", frames=[body])], story)


class _Bar(Flowable):
    """A section heading in a bordered, shaded bar."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        return BODY_W, 22

    def draw(self) -> None:
        canvas = self.canv
        canvas.setFillColor(colors.HexColor("#E6ECF2"))
        canvas.setStrokeColor(colors.HexColor("#5B7389"))
        canvas.rect(0, 0, BODY_W, 18, stroke=1, fill=1)
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica-Bold", 11)
        canvas.drawString(6, 5, self.text)


def boxed_headings(p: PersonaSpec, path: Path) -> None:
    """Every section heading sits in a bordered bar; the body is plain single column."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [
        Spacer(1, 6),
        _Bar("Summary"),
        para(p.summary, BODY),
        Spacer(1, 6),
        _Bar("Experience"),
    ]
    for role in p.roles:
        story += [
            para(f"{role.title}, {role.employer}", style("r", "Helvetica-Bold", 10, spaceBefore=5))
        ]
        story += [para(span(role.start, role.end, mon), SMALL)]
        story += [bullet(b) for b in role.bullets]
    story += [Spacer(1, 6), _Bar("Education")]
    for e in p.education:
        story += [
            para(f"{e.degree}, {e.institution}", BODY),
            para(f"{e.start_year} - {e.end_year}", SMALL),
        ]
    story += [Spacer(1, 6), _Bar("Skills")]
    story += [bullet(s) for s in p.skills]
    build_doc(path, p, [PageTemplate(id="boxed", frames=[body])], story)


_RENDERERS: Final[dict[str, Callable[[PersonaSpec, Path], None]]] = {
    "timeline_dates": timeline_dates,
    "category_skills": category_skills,
    "centered_header": centered_header,
    "boxed_headings": boxed_headings,
}


def _write(persona: PersonaSpec, template: str, out: Path) -> Path:
    return write_with(_RENDERERS, persona, template, out).pdf


FAMILY: Final = Family(
    "heldout2",
    HELDOUT2_PERSONAS,
    TEMPLATES,
    _write,
    ("labelled_contacts", "contact_first", "two_line_name", "name_with_parenthetical"),
)
