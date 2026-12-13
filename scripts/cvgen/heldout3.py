"""Held-out CV layouts, third family (EXP-009 round 2).

Written after the round-2 parser fixes and measured once. Five layouts that neither
`cvgen.templates`, `cvgen.heldout` nor `cvgen.heldout2` draws, each with its own role-header and
date format: a Europass-style page (label column, `DD/MM/YYYY`, `Title at Employer`), an academic
CV (`Employer -- Title`, `Sep 2017 to Apr 2019`, a publications list), a compact one-page CV with
an inline skills bar (`Title @ Employer`, `2019-03` to Present with an en dash, no skills
section), a header with a photo placeholder, a two-line name and pronouns (`Employer - Title`,
full month names), and a timeline with the dates in a left rail (`Title (Employer)`, dates
wrapped over two lines). The compact layout first drew an arrow Helvetica lacks (fixed after the
first run, see EXP-009 round 3). Personas come from `cvgen.heldout3_personas`; truth files use
the existing schema.
"""

from __future__ import annotations

import calendar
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
    style,
    write_with,
)
from cvgen.heldout3_personas import HELDOUT3_PERSONAS
from cvgen.heldout_set import Family
from odyssean.metrics.personas import PersonaSpec

TEMPLATES: Final = ("europass", "academic", "compact_skills_bar", "photo_box", "timeline_rail")
PRONOUNS: Final = {
    "ho3-iona-marchetti": "she/her",
    "ho3-zoe-okonkwo-reyes": "they/them",
    "ho3-rhys-penhallow-ashdown": "he/him",
}
PUBLICATIONS: Final = (
    ("(2021)", "Learning from noisy labels in small corpora.", "Journal of Fictional Methods"),
    ("(2019)", "A cheaper way to compare ranking models.", "Proceedings of the Imaginary Workshop"),
    ("(2017)", "Notes on reproducible experiment logs.", "Specimen Review of Computing"),
)
LABEL_W: Final = 112.0
RAIL_W: Final = 92.0
HEAD = style("h3", "Helvetica-Bold", 11, spaceBefore=10, spaceAfter=3)
ROLE = style("r3", "Helvetica-Bold", 10, spaceBefore=3)


def day_slash(value: str, *, last: bool) -> str:
    year, month = value.split("-")
    return f"{'28' if last else '01'}/{month}/{year}"


def month_full(value: str) -> str:
    year, month = value.split("-")
    return f"{calendar.month_name[int(month)]} {year}"


def _surname_split(name: str) -> tuple[str, str]:
    first, _, last = name.rpartition(" ")
    return first, last


def _label_row(label: str, content: list[Flowable]) -> list[object]:
    return [para(label, style("lab", "Helvetica-Bold", 10)), content]


def europass(p: PersonaSpec, path: Path) -> None:
    """A label column on the left of every section, `DD/MM/YYYY` dates, `Title at Employer`."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)] + [Spacer(1, 8)]
    jobs: list[Flowable] = []
    for role in p.roles:
        end = day_slash(role.end, last=True) if role.end else "Present"
        jobs += [
            para(f"{day_slash(role.start, last=False)} {EN_DASH} {end}", SMALL),
            para(f"{role.title} at {role.employer}", ROLE),
            *[bullet(b) for b in role.bullets],
        ]
    study: list[Flowable] = []
    for e in p.education:
        study += [
            para(f"{e.start_year} {EN_DASH} {e.end_year}", SMALL),
            para(f"{e.degree} at {e.institution}", ROLE),
        ]
    rows = [
        _label_row("Profile", [para(p.summary, BODY)]),
        _label_row("Work experience", jobs),
        _label_row("Education and training", study),
        _label_row("Skills", [para(", ".join(p.skills), BODY)]),
    ]
    table = Table(rows, colWidths=[LABEL_W, BODY_W - LABEL_W])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    build_doc(path, p, [PageTemplate(id="europass", frames=[body])], [*story, table])


def academic(p: PersonaSpec, path: Path) -> None:
    """`Employer -- Title`, `Sep 2017 to Apr 2019`, a publications list after the experience."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Times-Bold", 19))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("Profile", HEAD), para(p.summary, BODY), para("Education", HEAD)]
    for e in p.education:
        story.append(
            para(f"{e.degree}, {e.institution} ({e.start_year}{EN_DASH}{e.end_year})", BODY)
        )
    story.append(para("Professional experience", HEAD))
    for role in p.roles:
        end = mon(role.end) if role.end else "date"
        story.append(
            Sides(
                f"{role.employer} — {role.title}",
                f"{mon(role.start)} to {end}",
                BODY_W,
                "Times-Bold",
                "Times-Roman",
                10,
            )
        )
        story += [bullet(b) for b in role.bullets]
    story.append(para("Publications", HEAD))
    initial = p.name.split()[0][0]
    surname = p.name.split()[-1]
    story += [
        para(f"{surname}, {initial}. {year}. {title} {venue}, 12(3), 45-67.", BODY)
        for year, title, venue in PUBLICATIONS
    ]
    story += [para("Skills", HEAD), para(", ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="academic", frames=[body])], story)


def compact_skills_bar(p: PersonaSpec, path: Path) -> None:
    """One dense page; the skills sit in a shaded bar under the header, in no section."""
    small = style("cs", size=8.5)
    body = frame(28, 28, BODY_W + 16, PAGE_H - 56, "body")
    bar = Table(
        [[para("Skills: " + " • ".join(p.skills), style("sb", "Helvetica-Bold", 8.5))]],
        colWidths=[BODY_W + 16],
    )
    bar.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#E8EDF2"))]))
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 16))]
    story += [para(" • ".join(contact_lines(p)[:3]), small), Spacer(1, 4), bar]
    story += [para("PROFILE", HEAD), para(p.summary, small), para("EXPERIENCE", HEAD)]
    for role in p.roles:
        end = role.end if role.end else "Present"
        story.append(
            Sides(f"{role.title} @ {role.employer}", f"{role.start} {EN_DASH} {end}",
                  BODY_W + 16, "Helvetica-Bold", "Helvetica", 9)
        )  # fmt: skip
        story += [
            bullet(b, style("cb", size=8.5, leftIndent=11, firstLineIndent=-11))
            for b in role.bullets
        ]
    story.append(para("EDUCATION", HEAD))
    for e in p.education:
        story.append(
            Sides(f"{e.degree} @ {e.institution}", f"{e.start_year} {EN_DASH} {e.end_year}",
                  BODY_W + 16, "Helvetica-Bold", "Helvetica", 9)
        )  # fmt: skip
    build_doc(path, p, [PageTemplate(id="compact", frames=[body])], story)


class _PhotoBox(Flowable):
    """A framed placeholder where a photograph would go."""

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        return 80, 100

    def draw(self) -> None:
        self.canv.setStrokeColor(colors.grey)
        self.canv.rect(0, 0, 80, 100, stroke=1, fill=0)
        self.canv.setFont("Helvetica", 8)
        self.canv.drawCentredString(40, 48, "PHOTO")


def photo_box(p: PersonaSpec, path: Path) -> None:
    """A photo placeholder, a two-line name with pronouns, full month names, `Employer - Title`."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    first, last = _surname_split(p.name)
    lines: list[Flowable] = [
        para(first, style("f", "Helvetica", 16)),
        para(f"{last} ({PRONOUNS[p.persona_id]})", style("l", "Helvetica-Bold", 22)),
        *[para(line, SMALL) for line in contact_lines(p)],
    ]
    head = Table([[lines, _PhotoBox()]], colWidths=[BODY_W - 96, 96])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story: list[Flowable] = [head, para("Summary", HEAD), para(p.summary, BODY)]
    story.append(para("Experience", HEAD))
    for role in p.roles:
        end = month_full(role.end) if role.end else "Present"
        story += [
            para(f"{role.employer} - {role.title}", ROLE),
            para(f"{month_full(role.start)} {EN_DASH} {end}", SMALL),
            *[bullet(b) for b in role.bullets],
        ]
    story.append(para("Education", HEAD))
    for e in p.education:
        story += [
            para(f"{e.institution} - {e.degree}", ROLE),
            para(f"{e.start_year} {EN_DASH} {e.end_year}", SMALL),
        ]
    story += [para("Skills", HEAD), para(" / ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="photo", frames=[body])], story)


def _rail_row(left: list[str], right: list[Flowable]) -> list[object]:
    return [[para(text, SMALL) for text in left], right]


def timeline_rail(p: PersonaSpec, path: Path) -> None:
    """Dates wrapped over two lines in a left rail with a vertical rule; `Title (Employer)`."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("Summary", HEAD), para(p.summary, BODY), para("Experience", HEAD)]
    jobs = []
    for role in p.roles:
        end = mon(role.end) if role.end else "Present"
        jobs.append(
            _rail_row(
                [f"{mon(role.start)} {EN_DASH}", end],
                [para(f"{role.title} ({role.employer})", ROLE), *[bullet(b) for b in role.bullets]],
            )
        )
    study = [
        _rail_row(
            [f"{e.start_year} {EN_DASH}", str(e.end_year)],
            [para(f"{e.degree} ({e.institution})", ROLE)],
        )
        for e in p.education
    ]
    rail = TableStyle(
        [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEAFTER", (0, 0), (0, -1), 1.2, colors.grey)]
    )
    for rows, heading in ((jobs, None), (study, "Education")):
        if heading:
            story.append(para(heading, HEAD))
        table = Table(rows, colWidths=[RAIL_W, BODY_W - RAIL_W])
        table.setStyle(rail)
        story.append(table)
    story += [para("Skills", HEAD), para(", ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="rail", frames=[body])], story)


_RENDERERS: Final[dict[str, Callable[[PersonaSpec, Path], None]]] = {
    "europass": europass,
    "academic": academic,
    "compact_skills_bar": compact_skills_bar,
    "photo_box": photo_box,
    "timeline_rail": timeline_rail,
}


def _write(persona: PersonaSpec, template: str, out: Path) -> Path:
    return write_with(_RENDERERS, persona, template, out).pdf


PII_STYLES: Final = (
    "plain_header",
    "two_line_pronouns",
    "surname_first",
    "pronoun_own_line",
    "title_suffix",
)
FAMILY: Final = Family("heldout3", HELDOUT3_PERSONAS, TEMPLATES, _write, PII_STYLES)
