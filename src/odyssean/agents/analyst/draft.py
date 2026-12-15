"""The analyst's structured output: paragraphs of claims, each claim citing reference ids (FR-43).

The text of a claim holds every number the reader sees; `refs` name the tool-returned figures it
relies on. The checker (`checker.py`) decides whether the text is faithful to those figures.
"""

from __future__ import annotations

import re
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, field_validator

REF_PATTERN: Final = r"^[rdc]_[A-Za-z0-9]{1,16}(\.[a-z]{1,8})?$"
WEEK_PATTERN: Final = r"^\d{4}-W\d{2}$"
MAX_CLAIM_CHARS: Final = 500
MAX_CLAIMS: Final = 8
MAX_PARAGRAPHS: Final = 6
MAX_REFS: Final = 8
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class Claim(BaseModel):
    """One statement and the reference ids it relies on."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(max_length=MAX_CLAIM_CHARS)
    refs: list[str] = Field(default_factory=list, max_length=MAX_REFS)

    @field_validator("text")
    @classmethod
    def _plain_text(cls, value: str) -> str:
        text = _CONTROL.sub(" ", value).strip()
        if not text:
            raise ValueError("a claim needs text")
        return text

    @field_validator("refs")
    @classmethod
    def _well_formed_refs(cls, refs: list[str]) -> list[str]:
        for ref in refs:
            if not re.fullmatch(REF_PATTERN, ref):
                raise ValueError(f"not a reference id: {ref[:24]!r}")
        return refs


class Paragraph(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    claims: list[Claim] = Field(min_length=1, max_length=MAX_CLAIMS)


class AnalystDraft(BaseModel):
    """A commentary draft for one week. It is reviewed by a person and never sent by code."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    week: str = Field(pattern=WEEK_PATTERN)
    paragraphs: list[Paragraph] = Field(min_length=1, max_length=MAX_PARAGRAPHS)


def render_markdown(draft: AnalystDraft) -> str:
    """The draft as plain markdown, one paragraph per block, with the cited ids as a footnote."""
    blocks = [f"# Westwatch commentary draft, {draft.week}", ""]
    for paragraph in draft.paragraphs:
        blocks.append(" ".join(claim.text for claim in paragraph.claims))
        refs = sorted({ref for claim in paragraph.claims for ref in claim.refs})
        blocks.append(f"<!-- refs: {', '.join(refs)} -->" if refs else "")
        blocks.append("")
    return "\n".join(blocks).rstrip() + "\n"
