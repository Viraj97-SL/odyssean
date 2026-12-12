"""Write a persona's PDF, DOCX and ground-truth JSON (C07). Usage: python -m cvgen.generate DIR."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from cvgen.docx_render import render_docx
from cvgen.pdf import render_pdf
from odyssean.metrics.personas import PERSONAS, PersonaSpec, ground_truth


@dataclass(frozen=True)
class PersonaFiles:
    pdf: Path
    docx: Path
    truth: Path


def write_persona(persona: PersonaSpec, out_dir: Path) -> PersonaFiles:
    """Render all three files for one persona into `out_dir` (created if missing)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    truth = out_dir / f"{persona.persona_id}.truth.json"
    text = json.dumps(ground_truth(persona), indent=2, sort_keys=True, ensure_ascii=False)
    truth.write_text(text + "\n", encoding="utf-8", newline="\n")
    return PersonaFiles(
        pdf=render_pdf(persona, out_dir / f"{persona.persona_id}.pdf"),
        docx=render_docx(persona, out_dir / f"{persona.persona_id}.docx"),
        truth=truth,
    )


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else Path("data/synthetic_cvs")
    for persona in PERSONAS:
        write_persona(persona, out)
        sys.stdout.write(f"wrote {persona.persona_id}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
