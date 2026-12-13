"""Held-out CV layouts, fourth family (EXP-009 round 3).

Written after the round-3 parser fixes and measured once. Five layouts that no earlier generator
draws, each with its own section vocabulary, role-header shape and date format: a US-style
resume (an Objective section, the employer on one line and the title with its dates below), a
creative two-tone CV (a coloured band, `Title / Employer`, `now`, a non-standard heading for the
skills), a graduate CV (education first, internships dated `Jun - Sep 2023`), a contractor CV
(many short contracts, each with its length in brackets), and a LaTeX moderncv-like CV (a date
column beside each entry, a label column in the skills block). Personas come from
`cvgen.heldout4_personas`; truth files use the existing schema. Only glyphs the PDF base fonts
draw are used (`tests/eval/test_heldout_sets.py` checks the extracted text for replacement
characters, the defect that spoiled one layout of held-out 3).
"""

from __future__ import annotations

import calendar
from collections.abc import Callable
from pathlib import Path
from typing import Final

from reportlab.lib import colors
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, PageTemplate, Spacer, Table, TableStyle

from cvgen.heldout import (
    BODY,
    BODY_W,
    EN_DASH,
    MARGIN,
    PAGE_H,
    PAGE_W,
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
from cvgen.heldout4_personas import HELDOUT4_PERSONAS
from cvgen.heldout_set import Family
from odyssean.metrics.personas import PersonaSpec, RoleSpec

TEMPLATES: Final = (
    "us_resume",
    "designer_two_tone",
    "graduate_education_first",
    "contractor_contracts",
    "moderncv_like",
)
PII_STYLES: Final = (
    "plain_header",
    "caps_name",
    "honorific",
    "contact_first",
    "title_suffix",
    "name_label",
)
TEAL: Final = colors.HexColor("#0F4C5C")
CORAL: Final = colors.HexColor("#E36414")
CREAM: Final = colors.HexColor("#FFF4E6")
CV_BLUE: Final = colors.HexColor("#3873A9")
DATE_COL: Final = 96.0
HEAD = style("h4", "Helvetica-Bold", 11, spaceBefore=10, spaceAfter=3)
ROLE = style("r4", "Helvetica-Bold", 10, spaceBefore=3)


def month_full(value: str) -> str:
    year, month = value.split("-")
    return f"{calendar.month_name[int(month)]} {year}"


def _months_between(role: RoleSpec) -> int:
    end = role.end or "2025-01"
    (sy, sm), (ey, em) = (map(int, role.start.split("-")), map(int, end.split("-")))
    return (ey - sy) * 12 + (em - sm) + 1


def _sides(
    left: str, right: str, width: float = BODY_W, left_font: str = "Helvetica-Bold"
) -> Sides:
    return Sides(left, right, width, left_font, "Helvetica", 10)


def us_resume(p: PersonaSpec, path: Path) -> None:
    """Centred header, an Objective, employer above and title with dates below, full months."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    mid = style("mid", size=9, alignment=1)
    caps = style("hc", "Helvetica-Bold", 11, spaceBefore=11, spaceAfter=3)
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 22, alignment=1))]
    story += [para(line, mid) for line in contact_lines(p)]
    story += [para("OBJECTIVE", caps), para(p.summary, BODY), para("PROFESSIONAL EXPERIENCE", caps)]
    for role in p.roles:
        end = month_full(role.end) if role.end else "Present"
        story += [
            para(role.employer, ROLE),
            _sides(
                role.title,
                f"{month_full(role.start)} {EN_DASH} {end}",
                left_font="Helvetica-Oblique",
            ),
            *[bullet(b) for b in role.bullets],
        ]
    story.append(para("EDUCATION", caps))
    for e in p.education:
        story += [
            _sides(e.institution, f"{e.start_year} {EN_DASH} {e.end_year}"),
            para(e.degree, style("deg", "Helvetica-Oblique", 10)),
        ]
    story += [para("TECHNICAL SKILLS", caps), para(", ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="us", frames=[body])], story)


def _paint_designer(p: PersonaSpec) -> Callable[[Canvas, object], None]:
    def paint(c: Canvas, _doc: object) -> None:
        c.saveState()
        c.setFillColor(CREAM)
        c.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)
        c.setFillColor(TEAL)
        c.rect(0, PAGE_H - 128, PAGE_W, 128, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 28)
        c.drawString(MARGIN, PAGE_H - 62, p.name)
        c.setFillColor(CORAL)
        c.setFont("Helvetica", 14)
        c.drawString(MARGIN, PAGE_H - 84, p.roles[0].title)
        c.setFillColor(colors.white)
        c.setFont("Helvetica", 8.5)
        for i, line in enumerate(contact_lines(p)[:3]):
            c.drawString(MARGIN, PAGE_H - 102 - 10 * i, line)
        c.restoreState()

    return paint


def designer_two_tone(p: PersonaSpec, path: Path) -> None:
    """Teal band over cream, coral dates, `Title / Employer`, `now`, a `Toolbox` heading."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 128 - MARGIN - 6, "body")
    head = style("hd", "Helvetica-Bold", 12, spaceBefore=12, spaceAfter=3, textColor=CORAL)
    story: list[Flowable] = [
        para("About me", head),
        para(p.summary, BODY),
        para("Experience", head),
    ]
    for role in p.roles:
        end = mon(role.end) if role.end else "now"
        story += [
            Sides(f"{role.title} / {role.employer}", f"{mon(role.start)} {EN_DASH} {end}",
                  BODY_W, "Helvetica-Bold", "Helvetica-Bold", 10),
            *[bullet(b) for b in role.bullets],
        ]  # fmt: skip
    story.append(para("Education", head))
    for e in p.education:
        story.append(
            Sides(f"{e.degree} / {e.institution}", f"{e.start_year} {EN_DASH} {e.end_year}",
                  BODY_W, "Helvetica-Bold", "Helvetica", 10)
        )  # fmt: skip
    story += [para("Toolbox", head), para(" · ".join(p.skills), BODY)]
    templates = [PageTemplate(id="designer", frames=[body], onPage=_paint_designer(p))]
    build_doc(path, p, templates, story)


def _range_text(role: RoleSpec) -> str:
    """`Jun - Sep 2023` when both ends fall in one year, else `Jun 2022 - Sep 2023`."""
    if role.end and role.start[:4] == role.end[:4]:
        return f"{mon(role.start)[:3]} {EN_DASH} {mon(role.end)}"
    end = mon(role.end) if role.end else "Present"
    return f"{mon(role.start)} {EN_DASH} {end}"


def graduate_education_first(p: PersonaSpec, path: Path) -> None:
    """Education first, a modules line, internships dated `Jun - Sep 2023`, then projects."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 22))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("Profile", HEAD), para(p.summary, BODY), para("Education", HEAD)]
    for e in p.education:
        story += [
            _sides(e.institution, f"{e.start_year} {EN_DASH} {e.end_year}"),
            para(e.degree, style("gd", "Helvetica-Oblique", 10)),
        ]
    story += [
        para("Relevant modules: Machine Learning, Statistical Inference, Databases.", SMALL),
        para("Experience", HEAD),
    ]
    for role in p.roles:
        story += [_sides(f"{role.employer}, {role.title}", _range_text(role))]
        story += [bullet(b) for b in role.bullets]
    story += [
        para("Projects", HEAD),
        para("Final-year dissertation: forecasting weekly demand with gradient boosting.", BODY),
        para("Open-source contribution: documentation fixes for a plotting library.", BODY),
        para("Skills", HEAD),
        para(", ".join(p.skills), BODY),
    ]
    build_doc(path, p, [PageTemplate(id="grad", frames=[body])], story)


def contractor_contracts(p: PersonaSpec, path: Path) -> None:
    """Many short contracts, each `Title, Employer (N month contract)` with its dates at right."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    small = style("cb", size=9, leftIndent=11, firstLineIndent=-11)
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("Profile", HEAD), para(p.summary, BODY), para("Career History", HEAD)]
    for role in p.roles:
        length = f"{_months_between(role)} month contract" if role.end else "ongoing contract"
        story += [
            Sides(f"{role.title}, {role.employer} ({length})", _range_text(role),
                  BODY_W, "Helvetica-Bold", "Helvetica", 9.5),
            *[bullet(b, small) for b in role.bullets],
            Spacer(1, 2),
        ]  # fmt: skip
    story.append(para("Education", HEAD))
    for e in p.education:
        story.append(
            _sides(f"{e.degree}, {e.institution}", f"{e.start_year} {EN_DASH} {e.end_year}")
        )
    story += [para("Skills", HEAD), para(", ".join(p.skills), BODY)]
    build_doc(path, p, [PageTemplate(id="contractor", frames=[body])], story)


def _cv_row(left: str, right: list[Flowable]) -> Table:
    """One moderncv entry: a right-aligned date column beside the entry."""
    date = style("cvd", size=9, alignment=2)
    table = Table([[para(left, date), right]], colWidths=[DATE_COL, BODY_W - DATE_COL - 8])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return table


def _cv_heading(title: str) -> Table:
    head = style("cvh", "Helvetica-Bold", 11, textColor=CV_BLUE)
    table = Table([[para(title, head)]], colWidths=[BODY_W])
    table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.8, CV_BLUE)]))
    return table


def moderncv_like(p: PersonaSpec, path: Path) -> None:
    """Date column beside each entry, rules under the headings, a label column for skills."""
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    big = style("cvn", "Helvetica-Bold", 26, textColor=CV_BLUE)
    story: list[Flowable] = [para(p.name, big)]
    story += [para(p.roles[0].title, style("cvt", "Helvetica-Oblique", 13))]
    story += [
        para(f"{p.address}, {p.city} {p.postcode}", SMALL),
        para(f"mobile {p.phone}", SMALL),
        para(f"email {p.email}", SMALL),
        para(p.linkedin, SMALL),
        para(f"National Insurance number: {p.ni_number}", SMALL),
        Spacer(1, 6),
        _cv_heading("Summary"),
        para(p.summary, BODY),
        Spacer(1, 4),
        _cv_heading("Experience"),
    ]
    for role in p.roles:
        end = mon(role.end) if role.end else "present"
        entry: list[Flowable] = [
            para(role.title, ROLE),
            para(f"{role.employer}, {p.city}", style("cve", "Helvetica-Oblique", 9.5)),
            *[bullet(b) for b in role.bullets],
        ]
        story += [_cv_row(f"{mon(role.start)} {EN_DASH} {end}", entry), Spacer(1, 4)]
    story.append(_cv_heading("Education"))
    for e in p.education:
        entry = [para(e.degree, ROLE), para(e.institution, style("cvi", "Helvetica-Oblique", 9.5))]
        story += [_cv_row(f"{e.start_year} {EN_DASH} {e.end_year}", entry), Spacer(1, 3)]
    story += [
        _cv_heading("Skills"),
        _cv_row("Languages and tools", [para(", ".join(p.skills), BODY)]),
    ]
    build_doc(path, p, [PageTemplate(id="moderncv", frames=[body])], story)


_RENDERERS: Final[dict[str, Callable[[PersonaSpec, Path], None]]] = {
    "us_resume": us_resume,
    "designer_two_tone": designer_two_tone,
    "graduate_education_first": graduate_education_first,
    "contractor_contracts": contractor_contracts,
    "moderncv_like": moderncv_like,
}


def _write(persona: PersonaSpec, template: str, out: Path) -> Path:
    return write_with(_RENDERERS, persona, template, out).pdf


FAMILY: Final = Family("heldout4", HELDOUT4_PERSONAS, TEMPLATES, _write, PII_STYLES)
