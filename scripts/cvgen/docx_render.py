"""Render a persona as a DOCX with python-docx (the same blocks as the PDF)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from docx import Document

from cvgen.layout import blocks
from odyssean.metrics.personas import PersonaSpec

FIXED_TIME = datetime(2026, 1, 1, 0, 0, 0)  # fixed, so the file is stable


def render_docx(persona: PersonaSpec, path: Path) -> Path:
    document = Document()
    for block in blocks(persona):
        if block.style == "title":
            document.add_heading(block.text, level=0)
        elif block.style == "heading":
            document.add_heading(block.text, level=1)
        elif block.style == "bullet":
            document.add_paragraph(block.text, style="List Bullet")
        else:
            paragraph = document.add_paragraph()
            paragraph.add_run(block.text).bold = block.style == "role"
    properties = document.core_properties
    properties.author = "odyssean synthetic CV generator"
    properties.title = f"Synthetic CV {persona.persona_id}"
    properties.created = properties.modified = properties.last_printed = FIXED_TIME
    document.save(str(path))
    return path
