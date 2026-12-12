"""Render a persona as a single-column, born-digital PDF with reportlab (dev dependency)."""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from atalanta.metrics.personas import PersonaSpec
from cvgen.layout import Block, Style, blocks

_BASE = getSampleStyleSheet()["Normal"]
STYLES: dict[Style, ParagraphStyle] = {
    "title": ParagraphStyle("title", parent=_BASE, fontName="Helvetica-Bold", fontSize=18),
    "contact": ParagraphStyle("contact", parent=_BASE, fontSize=9, leading=12),
    "heading": ParagraphStyle(
        "heading", parent=_BASE, fontName="Helvetica-Bold", fontSize=12, spaceBefore=10
    ),
    "role": ParagraphStyle("role", parent=_BASE, fontName="Helvetica-Bold", fontSize=10),
    "body": ParagraphStyle("body", parent=_BASE, fontSize=10, leading=13),
    "bullet": ParagraphStyle("bullet", parent=_BASE, fontSize=10, leading=13, leftIndent=12),
}


def _flowable(block: Block) -> Paragraph:
    text = escape(block.text)
    if block.style == "bullet":
        text = f"\u2022 {text}"
    return Paragraph(text, STYLES[block.style])


def render_pdf(persona: PersonaSpec, path: Path) -> Path:
    """Write the CV; `invariant` makes the file byte-identical across runs."""
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        title=f"Synthetic CV {persona.persona_id}",
        author="atalanta synthetic CV generator",
        invariant=1,
    )
    story: list[Paragraph | Spacer] = []
    for block in blocks(persona):
        story.append(_flowable(block))
    doc.build(story)
    return path
