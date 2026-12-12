"""Layout-hostile CV templates: two-column, table and sidebar PDFs (FR-34, C08).

They reuse the persona text of `cvgen.layout` and add the protected-attribute block of
`cvgen.protected`. Plain top-to-bottom extraction scrambles them on purpose, so parsers and the
layout heuristic (C19) have something to be tested against. The truth file adds the template name,
the protected content and, for column layouts, the x coordinate of the column boundary so that a
test can crop and read each column. Usage: python -m cvgen.templates DIR.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    FrameBreak,
    PageTemplate,
    Paragraph,
    Table,
    TableStyle,
)

from atalanta.metrics.personas import PERSONAS, PersonaSpec, ground_truth
from cvgen.layout import Block, blocks, month_label
from cvgen.pdf import STYLES, _flowable
from cvgen.protected import ProtectedContent, protected_content

PAGE_W, PAGE_H = A4
MARGIN: Final = 1.5 * cm
SIDEBAR_W: Final = 190.0
TEMPLATES: Final = ("two_column", "table", "sidebar")


@dataclass(frozen=True)
class TemplateFiles:
    pdf: Path
    truth: Path


def _split(persona: PersonaSpec) -> tuple[list[Block], dict[str, list[Block]]]:
    """Header blocks (name and contacts) and the body blocks under each heading."""
    header: list[Block] = []
    body: dict[str, list[Block]] = {}
    current: list[Block] = header
    for block in blocks(persona):
        if block.style == "heading":
            current = body.setdefault(block.text, [])
        else:
            current.append(block)
    return header, body


def _flow(items: list[Block]) -> list[Flowable]:
    return [_flowable(b) for b in items]


def _heading(text: str) -> Paragraph:
    return Paragraph(text, STYLES["heading"])


def _personal(content: ProtectedContent) -> list[Flowable]:
    rows = [
        ("Date of birth", content.dob),
        ("Marital status", content.marital_status),
        ("Nationality", content.nationality),
    ]
    return [_heading("Personal details"), *[_flowable(Block("body", f"{k}: {v}")) for k, v in rows]]


def _referees(content: ProtectedContent) -> list[Flowable]:
    out: list[Flowable] = [_heading("Referees")]
    for ref in content.referees:
        out.append(_flowable(Block("body", f"{ref.name}, {ref.email}, {ref.phone}")))
    return out


def _doc(path: Path, persona: PersonaSpec, templates: list[PageTemplate]) -> BaseDocTemplate:
    doc = BaseDocTemplate(
        str(path),
        pagesize=A4,
        title=f"Synthetic CV {persona.persona_id}",
        author="atalanta synthetic CV generator",
        invariant=1,
    )
    doc.addPageTemplates(templates)
    return doc


def _two_column(persona: PersonaSpec, path: Path) -> float:
    header, body = _split(persona)
    content = protected_content(persona)
    boundary = float(PAGE_W) / 2
    gutter, height = 6.0, PAGE_H - 2 * MARGIN
    frames = [
        Frame(MARGIN, MARGIN, boundary - MARGIN - gutter, height, id="left"),
        Frame(boundary + gutter, MARGIN, boundary - MARGIN - gutter, height, id="right"),
    ]
    story: list[Flowable] = _flow(header)
    for name in ("Skills", "Education"):
        story += [_heading(name), *_flow(body[name])]
    story += [*_personal(content), FrameBreak()]
    for name in ("Summary", "Experience"):
        story += [_heading(name), *_flow(body[name])]
    story += _referees(content)
    _doc(path, persona, [PageTemplate(id="two", frames=frames)]).build(story)
    return boundary


def _table_rows(persona: PersonaSpec) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for role in persona.roles:
        end = month_label(role.end) if role.end else "Present"
        text: list[Flowable] = [_flowable(Block("role", f"{role.title}, {role.employer}"))]
        text += _flow([Block("bullet", b) for b in role.bullets])
        rows.append([Paragraph(f"{month_label(role.start)} - {end}", STYLES["body"]), text])
    return rows


def _table(persona: PersonaSpec, path: Path) -> None:
    header, body = _split(persona)
    content = protected_content(persona)
    grid = TableStyle(
        [("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey)]
    )
    width = PAGE_W - 2 * MARGIN
    story: list[Flowable] = [*_flow(header), _heading("Summary"), *_flow(body["Summary"])]
    story += [_heading("Experience"), Table(_table_rows(persona), [90, width - 90], style=grid)]
    edu = [
        [Paragraph(f"{e.start_year} - {e.end_year}", STYLES["body"]),
         Paragraph(f"{e.degree}, {e.institution}", STYLES["body"])]
        for e in persona.education
    ]  # fmt: skip
    story += [_heading("Education"), Table(edu, [90, width - 90], style=grid)]
    story += [_heading("Skills"), *_flow(body["Skills"])]
    pairs = [
        [Paragraph(k, STYLES["body"]), Paragraph(v, STYLES["body"])]
        for k, v in (("Date of birth", content.dob), ("Marital status", content.marital_status),
                     ("Nationality", content.nationality))
    ]  # fmt: skip
    story += [_heading("Personal details"), Table(pairs, [120, width - 120], style=grid)]
    story += _referees(content)
    frame = Frame(MARGIN, MARGIN, width, PAGE_H - 2 * MARGIN, id="main")
    _doc(path, persona, [PageTemplate(id="table", frames=[frame])]).build(story)


def _paint_sidebar(canvas: Canvas, _doc: object) -> None:
    canvas.saveState()
    canvas.setFillColor(colors.HexColor("#E8EAF0"))
    canvas.rect(0, 0, SIDEBAR_W, PAGE_H, stroke=0, fill=1)
    canvas.setStrokeColor(colors.grey)
    canvas.setFillColor(colors.black)
    canvas.rect(35, PAGE_H - 150, 120, 120, stroke=1, fill=0)
    canvas.setFont("Helvetica", 11)
    canvas.drawCentredString(95, PAGE_H - 95, "PHOTO")
    canvas.restoreState()


def _sidebar(persona: PersonaSpec, path: Path) -> float:
    header, body = _split(persona)
    content = protected_content(persona)
    side = Frame(15, MARGIN, SIDEBAR_W - 30, PAGE_H - 150 - MARGIN - 10, id="side")
    main = Frame(
        SIDEBAR_W + 20, MARGIN, PAGE_W - SIDEBAR_W - 20 - MARGIN, PAGE_H - 2 * MARGIN, id="main"
    )
    story: list[Flowable] = _flow(header[1:])  # contact lines in the sidebar
    story += [_heading("Skills"), *_flow(body["Skills"]), *_personal(content), FrameBreak()]
    story += _flow(header[:1])
    for name in ("Summary", "Experience", "Education"):
        story += [_heading(name), *_flow(body[name])]
    story += _referees(content)
    template = PageTemplate(id="side", frames=[side, main], onPage=_paint_sidebar)
    _doc(path, persona, [template]).build(story)
    return SIDEBAR_W


def _truth(persona: PersonaSpec, template: str, boundary: float | None) -> dict[str, Any]:
    data = ground_truth(persona)
    data["template"] = template
    protected = protected_content(persona).as_truth()
    if template != "sidebar":  # only the sidebar template draws a photo box
        del protected["photo_placeholder"]
    data["protected"] = protected
    if boundary is not None:
        data["column_boundary_x"] = boundary
    return data


_RENDERERS: Final[dict[str, Callable[[PersonaSpec, Path], float | None]]] = {
    "two_column": _two_column,
    "table": lambda persona, path: _table(persona, path),
    "sidebar": _sidebar,
}


def write_template(persona: PersonaSpec, template: str, out_dir: Path) -> TemplateFiles:
    """Render one persona with one template, plus its truth JSON, into `out_dir`."""
    if template not in _RENDERERS:
        raise ValueError(f"unknown template {template!r}; choose from {TEMPLATES}")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{persona.persona_id}.{template}"
    pdf = out_dir / f"{stem}.pdf"
    boundary = _RENDERERS[template](persona, pdf)
    truth = out_dir / f"{stem}.truth.json"
    text = json.dumps(_truth(persona, template, boundary), indent=2, sort_keys=True)
    truth.write_text(text + "\n", encoding="utf-8", newline="\n")
    return TemplateFiles(pdf=pdf, truth=truth)


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else Path("data/synthetic_cvs")
    for persona in PERSONAS:
        for template in TEMPLATES:
            write_template(persona, template, out)
            sys.stdout.write(f"wrote {persona.persona_id} {template}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
