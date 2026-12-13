"""Held-out CV layouts, first family (EXP-009 held-out evaluation).

The parser fixes of EXP-009 were developed against `cvgen.templates` (two column, table and
sidebar). These layouts were written afterwards, for layouts that generator never draws: three
columns, a right-hand sidebar, a name banner beside a job title, a job title above the name,
mixed fonts, other date formats, a skills grid, contact details in the footer, and two columns
that continue across a page break. Personas come from `cvgen.heldout_personas`. Truth files use
the existing schema (`odyssean.metrics.personas.ground_truth`) plus `template`.
Usage: `python -m cvgen.heldout DIR` writes every persona with every layout.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    FrameBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from cvgen.heldout_personas import HELDOUT1_PERSONAS
from cvgen.layout import month_label
from odyssean.metrics.personas import PersonaSpec, ground_truth

PAGE_W, PAGE_H = A4
MARGIN: Final = 36.0
BODY_W: Final = PAGE_W - 2 * MARGIN
TEMPLATES: Final = (
    "three_column",
    "right_sidebar",
    "banner_title",
    "title_first",
    "mixed_fonts",
    "date_formats",
    "skills_grid",
    "footer_contact",
    "two_page_columns",
)
PRESENT: Final = "Present"
FILLER_BULLETS: Final = (  # extra role detail so that the two-page layout really fills two pages
    "Took part in sprint planning and the weekly review of open risks.",
    "Wrote short design notes that new colleagues use during onboarding.",
    "Sat on hiring panels and gave structured feedback on every candidate.",
    "Kept the team's runbooks and dashboards current after each release.",
    "Reviewed code from three neighbouring teams and agreed shared conventions.",
    "Ran a quarterly workshop that taught colleagues how to read model results.",
)
EN_DASH: Final = "\u2013"


@dataclass(frozen=True)
class HeldoutFiles:
    pdf: Path
    truth: Path


def style(name: str, font: str = "Helvetica", size: float = 10, **kw: Any) -> ParagraphStyle:
    kw.setdefault("leading", size * 1.3)
    return ParagraphStyle(name, fontName=font, fontSize=size, **kw)


def para(text: str, st: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text), st)


def span(role_start: str, role_end: str | None, fmt: Callable[[str], str]) -> str:
    return f"{fmt(role_start)} {EN_DASH} {fmt(role_end) if role_end else PRESENT}"


def mon(value: str) -> str:
    return month_label(value)


def slash(value: str) -> str:
    year, month = value.split("-")
    return f"{year}/{month}"


def dot(value: str) -> str:
    year, month = value.split("-")
    return f"{month}.{year}"


def contact_lines(p: PersonaSpec) -> list[str]:
    return [
        f"{p.email} | {p.phone}",
        f"{p.address}, {p.city} {p.postcode}",
        p.linkedin,
        f"National Insurance number: {p.ni_number}",
    ]


def build_doc(
    path: Path,
    persona: PersonaSpec,
    page_templates: list[PageTemplate],
    story: list[Flowable],
) -> None:
    doc = BaseDocTemplate(
        str(path),
        pagesize=A4,
        title=f"Synthetic CV {persona.persona_id}",
        author="odyssean synthetic CV generator",
        invariant=1,
    )
    doc.addPageTemplates(page_templates)
    doc.build(story)


def frame(x: float, y: float, w: float, h: float, ident: str) -> Frame:
    return Frame(x, y, w, h, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id=ident)


class Sides(Flowable):
    """One line with text at the left edge and text at the right edge (a dated header)."""

    def __init__(self, left: str, right: str, width: float, lfont: str, rfont: str, size: float):
        super().__init__()
        self.left, self.right, self.width = left, right, width
        self.lfont, self.rfont, self.size = lfont, rfont, size

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        return self.width, self.size * 1.5

    def draw(self) -> None:
        canvas = self.canv
        canvas.setFont(self.lfont, self.size)
        canvas.drawString(0, 2, self.left)
        canvas.setFont(self.rfont, self.size - 1)
        canvas.drawRightString(self.width, 2, self.right)


H1 = style("h1", "Helvetica-Bold", 12, spaceBefore=9, spaceAfter=2)
ROLE = style("role", "Helvetica-Bold", 10, spaceBefore=4)
BODY = style("body", size=10)
BULLET = style("bullet", size=10, leftIndent=11, firstLineIndent=-11)
SMALL = style("small", size=9)


def bullet(text: str, st: ParagraphStyle = BULLET) -> Paragraph:
    return para(f"• {text}", st)


def experience_flow(p: PersonaSpec) -> list[Flowable]:
    """Summary and experience as headed flowables; dates on their own line."""
    out: list[Flowable] = [para("Summary", H1), para(p.summary, BODY), para("Experience", H1)]
    for role in p.roles:
        out += [
            para(f"{role.title}, {role.employer}", ROLE),
            para(span(role.start, role.end, mon), SMALL),
        ]
        out += [bullet(b) for b in role.bullets]
    return out


def plain_body(p: PersonaSpec) -> list[Flowable]:
    return [*experience_flow(p), *education_flow(p)]


def education_flow(p: PersonaSpec) -> list[Flowable]:
    out: list[Flowable] = [para("Education", H1)]
    for e in p.education:
        out += [
            para(f"{e.degree}, {e.institution}", ROLE),
            para(f"{e.start_year} - {e.end_year}", SMALL),
        ]
    return out


def skills_flow(p: PersonaSpec) -> list[Flowable]:
    return [para("Skills", H1), *[bullet(s) for s in p.skills]]


def three_column(p: PersonaSpec, path: Path) -> None:
    """Contact and skills, experience, then summary and education, one column each."""
    gap, width = 16.0, (BODY_W - 32.0) / 3
    height = PAGE_H - 2 * MARGIN
    frames = [frame(MARGIN + i * (width + gap), MARGIN, width, height, f"c{i}") for i in range(3)]
    story: list[Flowable] = [para(p.name, style("t", "Helvetica-Bold", 15)), Spacer(1, 4)]
    story += [para(line, style("c", size=8.5, wordWrap="CJK")) for line in contact_lines(p)[:3]]
    story += [*skills_flow(p), FrameBreak()]
    story += [*experience_flow(p)[2:], FrameBreak()]
    story += [*experience_flow(p)[:2], *education_flow(p)]
    build_doc(path, p, [PageTemplate(id="three", frames=frames)], story)


def paint_right_bar(canvas: Canvas, _doc: object) -> None:
    canvas.saveState()
    canvas.setFillColor(colors.HexColor("#EEF1E8"))
    canvas.rect(PAGE_W - 190, 0, 190, PAGE_H, stroke=0, fill=1)
    canvas.restoreState()


def right_sidebar(p: PersonaSpec, path: Path) -> None:
    side_w = 190.0
    main = frame(MARGIN, MARGIN, PAGE_W - side_w - MARGIN - 24, PAGE_H - 2 * MARGIN, "main")
    side = frame(PAGE_W - side_w + 14, MARGIN, side_w - 28, PAGE_H - 2 * MARGIN, "side")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20)), Spacer(1, 4)]
    story += experience_flow(p)
    story.append(FrameBreak())
    story += [para(line, style("c", size=8.5, wordWrap="CJK")) for line in contact_lines(p)[:3]]
    story += [*skills_flow(p), *education_flow(p)]
    build_doc(path, p, [PageTemplate(id="rs", frames=[main, side], onPage=paint_right_bar)], story)


def banner_title(p: PersonaSpec, path: Path) -> None:
    def paint(canvas: Canvas, _doc: object) -> None:
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#1F3A5F"))
        canvas.rect(0, PAGE_H - 92, PAGE_W, 92, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 24)
        canvas.drawString(MARGIN, PAGE_H - 58, p.name)
        canvas.setFont("Helvetica", 13)
        canvas.drawRightString(PAGE_W - MARGIN, PAGE_H - 56, p.roles[0].title)
        canvas.restoreState()

    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 92 - MARGIN - 8, "body")
    story: list[Flowable] = [para(line, SMALL) for line in contact_lines(p)]
    story += [*plain_body(p), *skills_flow(p)]
    build_doc(path, p, [PageTemplate(id="banner", frames=[body], onPage=paint)], story)


def title_first(p: PersonaSpec, path: Path) -> None:
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.roles[0].title, style("t", "Helvetica-Bold", 22))]
    story += [para(p.name, style("n", size=12)), Spacer(1, 3)]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [*plain_body(p), *skills_flow(p)]
    build_doc(path, p, [PageTemplate(id="tf", frames=[body])], story)


def mixed_fonts(p: PersonaSpec, path: Path) -> None:
    head = style("mh", "Courier-Bold", 9, spaceBefore=12, spaceAfter=3)
    serif = style("serif", "Times-Roman", 11, leading=14)
    italic = style("ital", "Times-Italic", 12.5, leading=16)
    role = style("mr", "Times-Bold", 11.5, spaceBefore=6)
    when = style("when", "Courier", 8)
    out: list[Flowable] = [para(p.name.upper(), style("mn", "Times-BoldItalic", 26, leading=30))]
    out += [para(line, style("mc", "Courier", 8.5)) for line in contact_lines(p)]
    out += [para("SUMMARY", head), para(p.summary, italic), para("EXPERIENCE", head)]
    for r in p.roles:
        out += [para(f"{r.title}, {r.employer}", role), para(span(r.start, r.end, mon), when)]
        out += [
            bullet(b, style("mb", "Times-Roman", 10, leftIndent=11, firstLineIndent=-11))
            for b in r.bullets
        ]
    out += [para("EDUCATION", head)]
    for e in p.education:
        out += [
            para(f"{e.degree}, {e.institution}", role),
            para(f"{e.start_year} - {e.end_year}", when),
        ]
    out += [para("SKILLS", head), para(" · ".join(p.skills), serif)]
    body = frame(MARGIN + 6, MARGIN, BODY_W - 12, PAGE_H - 2 * MARGIN, "body")
    build_doc(path, p, [PageTemplate(id="mixed", frames=[body])], out)


def dated_header(left: str, right: str) -> Sides:
    return Sides(left, right, BODY_W, "Helvetica-Bold", "Helvetica", 10)


def date_formats(p: PersonaSpec, path: Path) -> None:
    index = [q.persona_id for q in HELDOUT1_PERSONAS].index(p.persona_id)
    fmt = (mon, slash, dot)[index % 3]
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [para("Summary", H1), para(p.summary, BODY), para("Experience", H1)]
    for role in p.roles:
        story.append(
            dated_header(f"{role.title}, {role.employer}", span(role.start, role.end, fmt))
        )
        story += [bullet(b) for b in role.bullets]
    story.append(para("Education", H1))
    for e in p.education:
        story.append(
            dated_header(f"{e.degree}, {e.institution}", f"{e.start_year} {EN_DASH} {e.end_year}")
        )
    story += skills_flow(p)
    build_doc(path, p, [PageTemplate(id="dates", frames=[body])], story)


def skills_grid(p: PersonaSpec, path: Path) -> None:
    index = [q.persona_id for q in HELDOUT1_PERSONAS].index(p.persona_id)
    cols = 2 if index == 1 else 3
    cells = [para(s, BODY) for s in p.skills]
    rows = [cells[i : i + cols] for i in range(0, len(cells), cols)]
    rows[-1] += [para("", BODY)] * (cols - len(rows[-1]))
    grid = Table(rows, colWidths=[BODY_W / cols] * cols)
    grid.setStyle(
        TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("PADDING", (0, 0), (-1, -1), 5)])
    )
    body = frame(MARGIN, MARGIN, BODY_W, PAGE_H - 2 * MARGIN, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(line, SMALL) for line in contact_lines(p)]
    story += [*plain_body(p), para("Skills", H1), grid]
    build_doc(path, p, [PageTemplate(id="grid", frames=[body])], story)


def footer_contact(p: PersonaSpec, path: Path) -> None:
    def paint(canvas: Canvas, _doc: object) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        lines = contact_lines(p)[:3]
        for i, line in enumerate(lines):
            canvas.drawCentredString(PAGE_W / 2, 40 - 11 * i, line)
        canvas.restoreState()

    body = frame(MARGIN, 70, BODY_W, PAGE_H - MARGIN - 70, "body")
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [para(p.roles[0].title, style("s", size=11))]
    story += [*plain_body(p), *skills_flow(p)]
    build_doc(path, p, [PageTemplate(id="footer", frames=[body], onPage=paint)], story)


def two_page_columns(p: PersonaSpec, path: Path) -> None:
    gap, width = 20.0, (BODY_W - 20.0) / 2
    height = PAGE_H - 2 * MARGIN
    frames = [
        frame(MARGIN, MARGIN, width, height, "l"),
        frame(MARGIN + width + gap, MARGIN, width, height, "r"),
    ]
    big = style("big", size=13, leading=22)
    story: list[Flowable] = [para(p.name, style("n", "Helvetica-Bold", 20))]
    story += [
        para(line, style("c", size=10, leading=15, wordWrap="CJK")) for line in contact_lines(p)[:3]
    ]
    story += [para("Summary", H1), para(p.summary, big), para("Experience", H1)]
    for role in p.roles:
        story += [
            para(
                f"{role.title}, {role.employer}",
                style("r", "Helvetica-Bold", 12, leading=18, spaceBefore=8),
            )
        ]
        story += [para(span(role.start, role.end, mon), style("d", size=10, leading=15))]
        wide = style("b", size=13, leading=22, leftIndent=12, firstLineIndent=-12)
        story += [bullet(b, wide) for b in (*role.bullets, *FILLER_BULLETS)]
    story += education_flow(p)
    story += skills_flow(p)
    templates = [PageTemplate(id="p1", frames=frames), PageTemplate(id="p2", frames=frames)]
    build_doc(path, p, templates, story)


_RENDERERS: Final[dict[str, Callable[[PersonaSpec, Path], None]]] = {
    "three_column": three_column,
    "right_sidebar": right_sidebar,
    "banner_title": banner_title,
    "title_first": title_first,
    "mixed_fonts": mixed_fonts,
    "date_formats": date_formats,
    "skills_grid": skills_grid,
    "footer_contact": footer_contact,
    "two_page_columns": two_page_columns,
}


def write_with(
    renderers: dict[str, Callable[[PersonaSpec, Path], None]],
    persona: PersonaSpec,
    template: str,
    out_dir: Path,
) -> HeldoutFiles:
    """Render one persona with one of `renderers`, plus its truth JSON, into `out_dir`."""
    if template not in renderers:
        raise ValueError(f"unknown held-out template {template!r}; choose from {sorted(renderers)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{persona.persona_id}.{template}"
    pdf = out_dir / f"{stem}.pdf"
    renderers[template](persona, pdf)
    truth = ground_truth(persona)
    truth["template"] = template
    truth["expected_parse"] = "ok"
    truth_path = out_dir / f"{stem}.truth.json"
    text = json.dumps(truth, indent=2, sort_keys=True, ensure_ascii=False)
    truth_path.write_text(text + "\n", encoding="utf-8", newline="\n")
    return HeldoutFiles(pdf, truth_path)


def write_heldout(persona: PersonaSpec, template: str, out_dir: Path) -> HeldoutFiles:
    """Render one persona with one first-family layout, plus its truth JSON, into `out_dir`."""
    return write_with(_RENDERERS, persona, template, out_dir)


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else Path("data/heldout_cvs")
    for persona in HELDOUT1_PERSONAS:
        for template in TEMPLATES:
            write_heldout(persona, template, out)
            sys.stdout.write(f"wrote {persona.persona_id} {template}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
