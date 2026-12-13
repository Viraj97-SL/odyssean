"""A scanned CV: the persona text drawn onto a bitmap and saved as an image-only PDF (C09).

No text layer exists, so a text extractor finds nothing and the parser must report
`NoExtractableText` (FR-2); OCR is out of scope, so the expected parse outcome is that error.
Pillow draws the page, which keeps the file free of any font or text object.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from PIL import Image, ImageDraw, ImageFont

from cvgen.layout import Block, blocks
from odyssean.metrics.personas import PersonaSpec, ground_truth

DPI: Final = 150.0
PAGE_PX: Final = (1240, 1754)  # A4 at 150 dpi
MARGIN_PX: Final = 100
FONT_SIZES: Final = {"title": 44, "heading": 30, "role": 26}
DEFAULT_SIZE: Final = 24
FIXED_TIME: Final = time.gmtime(0)


@dataclass(frozen=True)
class ScannedFiles:
    pdf: Path
    truth: Path


def _wrap(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, width: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if current and font.getlength(trial) > width:
            lines.append(current)
            current = word
        else:
            current = trial
    return [*lines, current] if current else lines


def _draw_blocks(items: list[Block]) -> Image.Image:
    image = Image.new("L", PAGE_PX, 255)
    draw = ImageDraw.Draw(image)
    y = float(MARGIN_PX)
    width = PAGE_PX[0] - 2 * MARGIN_PX
    for block in items:
        size = FONT_SIZES.get(block.style, DEFAULT_SIZE)
        font = ImageFont.load_default(size=size)
        text = f"- {block.text}" if block.style == "bullet" else block.text
        y += size * 0.6 if block.style == "heading" else 0
        for line in _wrap(text, font, width):
            draw.text((MARGIN_PX, y), line, font=font, fill=0)
            y += size * 1.35
    return image


def _truth(persona: PersonaSpec) -> dict[str, Any]:
    data = ground_truth(persona)
    data["template"] = "scanned"
    data["expected_parse"] = "no_extractable_text"
    return data


def write_scanned(persona: PersonaSpec, out_dir: Path) -> ScannedFiles:
    """Render `<persona_id>.scanned.pdf` and its truth JSON; output is byte-stable."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{persona.persona_id}.scanned"
    pdf = out_dir / f"{stem}.pdf"
    _draw_blocks(blocks(persona)).save(
        pdf,
        "PDF",
        resolution=DPI,
        title=f"Synthetic scanned CV {persona.persona_id}",
        creationDate=FIXED_TIME,
        modDate=FIXED_TIME,
    )
    truth = out_dir / f"{stem}.truth.json"
    text = json.dumps(_truth(persona), indent=2, sort_keys=True, ensure_ascii=False)
    truth.write_text(text + "\n", encoding="utf-8", newline="\n")
    return ScannedFiles(pdf=pdf, truth=truth)
