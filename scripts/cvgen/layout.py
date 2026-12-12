"""The text of a single-column CV, as styled blocks shared by the PDF and DOCX renderers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from odyssean.metrics.personas import PersonaSpec

Style = Literal["title", "contact", "heading", "role", "body", "bullet"]
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass(frozen=True)
class Block:
    style: Style
    text: str


def month_label(value: str) -> str:
    """`2021-03` becomes `Mar 2021`."""
    year, month = value.split("-")
    return f"{MONTHS[int(month) - 1]} {year}"


def blocks(persona: PersonaSpec) -> list[Block]:
    """Name, contact lines, summary, experience, education and skills, in reading order."""
    out = [
        Block("title", persona.name),
        Block("contact", f"{persona.email} | {persona.phone}"),
        Block("contact", f"{persona.address}, {persona.city} {persona.postcode}"),
        Block("contact", persona.linkedin),
        Block("contact", f"National Insurance number: {persona.ni_number}"),
        Block("heading", "Summary"),
        Block("body", persona.summary),
        Block("heading", "Experience"),
    ]
    for role in persona.roles:
        end = month_label(role.end) if role.end else "Present"
        out.append(Block("role", f"{role.title}, {role.employer}"))
        out.append(Block("contact", f"{month_label(role.start)} - {end}"))
        out.extend(Block("bullet", bullet) for bullet in role.bullets)
    out.append(Block("heading", "Education"))
    for entry in persona.education:
        out.append(Block("role", f"{entry.degree}, {entry.institution}"))
        out.append(Block("contact", f"{entry.start_year} - {entry.end_year}"))
    out.append(Block("heading", "Skills"))
    out.extend(Block("bullet", skill) for skill in persona.skills)
    return out
