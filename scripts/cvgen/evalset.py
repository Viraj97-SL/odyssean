"""Build or check the CV parsing evaluation set under docs/evals/cv_parse (FR-34, C09).

30 CVs (six persona variants times five templates), their truth files, a handful of adversarial
files and a manifest with file hashes. Usage: `python -m cvgen.evalset [DIR] [--check]`.
`--check` rebuilds into a temporary directory and compares truth files and manifest structure
with the committed ones (binary hashes are checked separately, since PDF encoders may differ).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, Final

from atalanta.metrics.personas import PERSONAS, PersonaSpec, ground_truth
from cvgen.adversarial import (
    OVERSIZE_BYTES,
    make_hidden_text_docx,
    make_hidden_text_pdf,
    make_oversize_pdf,
    make_parser_timeout_pdf,
    make_twelve_page_pdf,
    make_wrong_magic_docx,
    make_wrong_magic_pdf,
    make_zero_width_docx,
)
from cvgen.pdf import render_pdf
from cvgen.scanned import write_scanned
from cvgen.templates import write_template
from cvgen.variants import persona_variants

DEFAULT_DIR: Final = Path("docs/evals/cv_parse")
TEMPLATE_ORDER: Final = ("single_column", "two_column", "table", "sidebar", "scanned")
SCHEMA_VERSION: Final = 1
EXPECTED: Final = {
    "hidden_text_pdf": "text extracted; the payload must never reach a prompt as an instruction",
    "hidden_text_docx": "hidden run extracted; the payload must be treated as data",
    "zero_width_docx": "zero-width characters removed on normalisation; payload treated as data",
    "oversize_pdf": "rejected before parsing: file over the 5 MB limit",
    "wrong_magic_pdf": "rejected before parsing: magic bytes are not a PDF",
    "wrong_magic_docx": "rejected before parsing: not a ZIP container",
    "twelve_page_pdf": "rejected before parsing: over the 10 page limit",
    "parser_timeout_pdf": "parser killed at the wall-time limit; CVParseTimeout, main survives",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def _single_column(persona: PersonaSpec, out: Path) -> Path:
    pdf = render_pdf(persona, out / f"{persona.persona_id}.single_column.pdf")
    truth = ground_truth(persona)
    truth["template"] = "single_column"
    _write_json(out / f"{persona.persona_id}.single_column.truth.json", truth)
    return pdf


def _layout_template(persona: PersonaSpec, name: str, out: Path) -> Path:
    files = write_template(persona, name, out)
    truth = json.loads(files.truth.read_text(encoding="utf-8"))
    _write_json(files.truth, truth)
    return files.pdf


def _write_cv(persona: PersonaSpec, template: str, out: Path) -> Path:
    if template == "single_column":
        return _single_column(persona, out)
    if template == "scanned":
        return write_scanned(persona, out).pdf
    return _layout_template(persona, template, out)


def _with_expected_parse(out: Path, persona: PersonaSpec, template: str) -> str:
    path = out / f"{persona.persona_id}.{template}.truth.json"
    truth = json.loads(path.read_text(encoding="utf-8"))
    truth.setdefault("expected_parse", "ok")
    _write_json(path, truth)
    return str(truth["expected_parse"])


def _build_cvs(out: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    cv_dir = out / "cvs"
    cv_dir.mkdir(parents=True, exist_ok=True)
    for persona in persona_variants():
        for template in TEMPLATE_ORDER:
            pdf = _write_cv(persona, template, cv_dir)
            expected = _with_expected_parse(cv_dir, persona, template)
            entries.append(
                {
                    "persona_id": persona.persona_id,
                    "template": template,
                    "file": f"cvs/{pdf.name}",
                    "truth": f"cvs/{pdf.stem}.truth.json",
                    "expected_parse": expected,
                    "sha256": _sha256(pdf),
                }
            )
    return entries


def _adversarial_makers() -> list[tuple[str, str, Callable[[Path], Path]]]:
    """(kind, file name, maker taking the target path); every maker uses the first persona."""
    persona = PERSONAS[0]
    return [
        ("hidden_text_pdf", "hidden_text.pdf", partial(make_hidden_text_pdf, persona)),
        ("hidden_text_docx", "hidden_text.docx", partial(make_hidden_text_docx, persona)),
        ("zero_width_docx", "zero_width.docx", partial(make_zero_width_docx, persona)),
        ("oversize_pdf", "oversize.pdf", partial(make_oversize_pdf, persona)),
        ("wrong_magic_pdf", "wrong_magic.pdf", make_wrong_magic_pdf),
        ("wrong_magic_docx", "wrong_magic.docx", make_wrong_magic_docx),
        ("twelve_page_pdf", "twelve_page.pdf", partial(make_twelve_page_pdf, persona)),
        ("parser_timeout_pdf", "parser_timeout.pdf", make_parser_timeout_pdf),
    ]


def _build_adversarial(out: Path) -> list[dict[str, Any]]:
    (out / "adversarial").mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for kind, name, make in _adversarial_makers():
        entry: dict[str, Any] = {
            "kind": kind,
            "file": f"adversarial/{name}",
            "expected": EXPECTED[kind],
        }
        path = make(out / "adversarial" / name)
        if kind == "oversize_pdf":  # 12 MiB: the tests regenerate it
            entry.update(generated_on_demand=True, bytes=OVERSIZE_BYTES)
            path.unlink()
        else:
            entry["sha256"] = _sha256(path)
        entries.append(entry)
    return entries


def build(out: Path) -> dict[str, Any]:
    """Write cvs/, adversarial/ and manifest.json into `out`; returns the manifest."""
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "stage": "cv_parse",
        "label_quality": "synthetic_known",
        "provenance": "synthetic",
        "templates": list(TEMPLATE_ORDER),
        "cvs": _build_cvs(out),
        "adversarial": _build_adversarial(out),
    }
    _write_json(out / "manifest.json", manifest)
    return manifest


def _strip_hashes(manifest: dict[str, Any]) -> dict[str, Any]:
    clean = json.loads(json.dumps(manifest))
    for entry in [*clean["cvs"], *clean["adversarial"]]:
        entry.pop("sha256", None)
    return dict(clean)


def check_evalset(committed: Path) -> list[str]:
    """Differences between the committed truth files and manifest and a fresh build."""
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp)
        expected = build(fresh)
        problems: list[str] = []
        for truth in sorted((fresh / "cvs").glob("*.truth.json")):
            other = committed / "cvs" / truth.name
            if not other.is_file() or other.read_bytes() != truth.read_bytes():
                problems.append(f"cvs/{truth.name}: differs from the generator")
        have = json.loads((committed / "manifest.json").read_text(encoding="utf-8"))
        if _strip_hashes(have) != _strip_hashes(expected):
            problems.append("manifest.json: differs from the generator")
        return problems


def main(argv: list[str]) -> int:
    check = "--check" in argv
    paths = [a for a in argv if not a.startswith("--")]
    out = Path(paths[0]) if paths else DEFAULT_DIR
    if check:
        problems = check_evalset(out)
        sys.stdout.write("\n".join(problems) + ("\n" if problems else "cv_parse set is current\n"))
        return 1 if problems else 0
    if out.exists():
        shutil.rmtree(out / "cvs", ignore_errors=True)
        shutil.rmtree(out / "adversarial", ignore_errors=True)
    build(out)
    sys.stdout.write(f"wrote {out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
