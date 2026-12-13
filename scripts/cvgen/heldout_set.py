"""Build or check a held-out split under docs/evals/<split> (EXP-009 held-out evaluation).

A split is a golden-set root of its own: `cv_parse/cvs` holds the PDFs and truth files, and
`pii/pii.jsonl` holds text documents with known entity spans, so the existing harnesses run on it
unchanged with `--golden docs/evals/<split>`. It is never merged into `docs/evals/cv_parse`.
Usage: `python -m cvgen.heldout_set SPLIT [DIR] [--check]`.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from cvgen import heldout
from cvgen.heldout_personas import HELDOUT1_PERSONAS
from cvgen.pii_set import _Builder, _experience, _trap_only_document
from odyssean.metrics.personas import PersonaSpec, canaries

SCHEMA_VERSION: Final = 1
DOCS_ROOT: Final = Path("docs/evals")


@dataclass(frozen=True)
class Family:
    """A held-out layout family: its personas, layouts and the header shapes of its PII text."""

    name: str
    personas: tuple[PersonaSpec, ...]
    templates: tuple[str, ...]
    write: Callable[[PersonaSpec, str, Path], Any]
    pii_styles: tuple[str, ...]


def _contacts(b: _Builder, p: PersonaSpec) -> None:
    b.entity("email", p.email, "header")
    b.plain(" | ")
    b.entity("phone", p.phone, "header")
    b.plain("\n")
    b.entity("address", p.address, "header")
    b.plain(f", {p.city} ")
    b.entity("postcode", p.postcode, "header")
    b.plain("\n")
    b.entity("url", p.linkedin, "header")
    b.plain("\nNational Insurance number: ")
    b.entity("ni_number", p.ni_number, "header")
    b.plain("\n")


def _name(b: _Builder, p: PersonaSpec, *, caps: bool = False) -> None:
    b.entity("person_name", p.name.upper() if caps else p.name, "header")


def _title_first(b: _Builder, p: PersonaSpec) -> None:
    b.plain(f"{p.roles[0].title}\n")
    _name(b, p)
    b.plain("\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _banner(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain(f" {p.roles[0].title}\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _footer(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain(f"\n{p.roles[0].title}\n")
    _experience(b, p, with_traps=True)
    _contacts(b, p)


def _sidebar_last(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain("\n")
    _experience(b, p, with_traps=True)
    b.plain("\n")
    _contacts(b, p)


def _caps(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p, caps=True)
    b.plain("\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _honorific(b: _Builder, p: PersonaSpec) -> None:
    b.plain("Dr ")
    _name(b, p)
    b.plain(", MSc\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _labelled(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain("\nEmail: ")
    b.entity("email", p.email, "header")
    b.plain(" | Tel: ")
    b.entity("phone", p.phone, "header")
    b.plain("\nAddress: ")
    b.entity("address", p.address, "header")
    b.plain(f", {p.city} ")
    b.entity("postcode", p.postcode, "header")
    b.plain("\nLinkedIn: ")
    b.entity("url", p.linkedin, "header")
    b.plain("\n")
    _experience(b, p, with_traps=True)


def _contact_first(b: _Builder, p: PersonaSpec) -> None:
    b.entity("email", p.email, "header")
    b.plain(" | ")
    b.entity("phone", p.phone, "header")
    b.plain("\n")
    b.entity("address", p.address, "header")
    b.plain(f", {p.city} ")
    b.entity("postcode", p.postcode, "header")
    b.plain("\n")
    _name(b, p)
    b.plain("\n")
    _experience(b, p, with_traps=True)


def _two_line_name(b: _Builder, p: PersonaSpec) -> None:
    first, last = p.name.split()
    b.entity("person_name", first, "header")
    b.plain("\n")
    b.entity("person_name", last, "header")
    b.plain("\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _parenthetical(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain(" (she/her)\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _plain_header(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain("\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _two_line_pronouns(b: _Builder, p: PersonaSpec) -> None:
    first, _, last = p.name.rpartition(" ")
    b.entity("person_name", first, "header")
    b.plain("\n")
    b.entity("person_name", last, "header")
    b.plain(" (they/them)\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _surname_first(b: _Builder, p: PersonaSpec) -> None:
    first, _, last = p.name.rpartition(" ")
    b.entity("person_name", last, "header")
    b.plain(", ")
    b.entity("person_name", first, "header")
    b.plain("\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _pronoun_own_line(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain("\nshe/her\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _title_suffix(b: _Builder, p: PersonaSpec) -> None:
    _name(b, p)
    b.plain(f" | {p.roles[0].title}\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


def _name_label(b: _Builder, p: PersonaSpec) -> None:
    b.plain("Name: ")
    _name(b, p)
    b.plain("\n")
    _contacts(b, p)
    _experience(b, p, with_traps=True)


PII_STYLE_BUILDERS: Final[dict[str, Callable[[_Builder, PersonaSpec], None]]] = {
    "title_first": _title_first,
    "banner_title": _banner,
    "footer_contact": _footer,
    "sidebar_last": _sidebar_last,
    "caps_name": _caps,
    "honorific": _honorific,
    "labelled_contacts": _labelled,
    "contact_first": _contact_first,
    "two_line_name": _two_line_name,
    "name_with_parenthetical": _parenthetical,
    "plain_header": _plain_header,
    "two_line_pronouns": _two_line_pronouns,
    "surname_first": _surname_first,
    "pronoun_own_line": _pronoun_own_line,
    "title_suffix": _title_suffix,
    "name_label": _name_label,
}


def pii_document(persona: PersonaSpec, style: str) -> dict[str, Any]:
    builder = _Builder()
    PII_STYLE_BUILDERS[style](builder, persona)
    return {
        "doc_id": f"pii-{persona.persona_id}-{style}",
        "persona_id": persona.persona_id,
        "style": style,
        "text": builder.text,
        "entities": builder.entities,
        "traps": builder.traps,
        "canaries": [{"type": c.kind, "value": c.value} for c in canaries(persona)],
    }


def _heldout1_write(persona: PersonaSpec, template: str, out: Path) -> Path:
    return heldout.write_heldout(persona, template, out).pdf


def families() -> dict[str, Family]:
    found = {
        "heldout1": Family(
            "heldout1",
            HELDOUT1_PERSONAS,
            heldout.TEMPLATES,
            _heldout1_write,
            (
                "title_first",
                "banner_title",
                "footer_contact",
                "sidebar_last",
                "caps_name",
                "honorific",
            ),
        )
    }
    try:
        from cvgen import heldout2, heldout3, heldout4  # written after the fixes (see EXP-009)
    except ImportError:
        return found
    return {
        **found,
        "heldout2": heldout2.FAMILY,
        "heldout3": heldout3.FAMILY,
        "heldout4": heldout4.FAMILY,
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def _build_cvs(family: Family, out: Path) -> list[dict[str, Any]]:
    cvs = out / "cv_parse" / "cvs"
    cvs.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for persona in family.personas:
        for template in family.templates:
            pdf = family.write(persona, template, cvs)
            entries.append(
                {
                    "persona_id": persona.persona_id,
                    "template": template,
                    "file": f"cvs/{pdf.name}",
                    "truth": f"cvs/{pdf.stem}.truth.json",
                    "expected_parse": "ok",
                    "sha256": _sha256(pdf),
                }
            )
    return entries


def _build_pii(family: Family, out: Path) -> dict[str, Any]:
    docs = [pii_document(p, s) for p in family.personas for s in family.pii_styles]
    docs.append(_trap_only_document())
    jsonl = "".join(json.dumps(d, sort_keys=True, ensure_ascii=False) + "\n" for d in docs)
    folder = out / "pii"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pii.jsonl").write_text(jsonl, encoding="utf-8", newline="\n")
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "stage": "pii",
        "split": family.name,
        "label_quality": "synthetic_known",
        "provenance": "synthetic",
        "file": "pii.jsonl",
        "sha256": hashlib.sha256(jsonl.encode("utf-8")).hexdigest(),
        "documents": len(docs),
        "traps": sum(len(d["traps"]) for d in docs),
        "offsets": "Python string indices (code points) into `text`, end exclusive",
    }
    _write_json(folder / "manifest.json", manifest)
    return manifest


def build(family: Family, out: Path) -> dict[str, Any]:
    """Write cv_parse/ and pii/ for `family` into `out`; returns the cv_parse manifest."""
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "stage": "cv_parse",
        "split": family.name,
        "label_quality": "synthetic_known",
        "provenance": "synthetic",
        "templates": list(family.templates),
        "cvs": _build_cvs(family, out),
    }
    _write_json(out / "cv_parse" / "manifest.json", manifest)
    _build_pii(family, out)
    return manifest


def _strip_hashes(manifest: dict[str, Any]) -> dict[str, Any]:
    clean = json.loads(json.dumps(manifest))
    for entry in clean["cvs"]:
        entry.pop("sha256", None)
    return dict(clean)


def check(family: Family, committed: Path) -> list[str]:
    """Differences between the committed truth, PII and manifest files and a fresh build."""
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp)
        expected = build(family, fresh)
        problems = [
            f"{rel}: differs from the generator"
            for rel in (
                *(p.relative_to(fresh).as_posix() for p in sorted(fresh.rglob("*.truth.json"))),
                "pii/pii.jsonl",
                "pii/manifest.json",
            )
            if not (committed / rel).is_file()
            or (committed / rel).read_bytes() != (fresh / rel).read_bytes()
        ]
        have = json.loads((committed / "cv_parse" / "manifest.json").read_text(encoding="utf-8"))
        if _strip_hashes(have) != _strip_hashes(expected):
            problems.append("cv_parse/manifest.json: differs from the generator")
        return problems


def main(argv: list[str]) -> int:
    paths = [a for a in argv if not a.startswith("--")]
    registry = families()
    if not paths or paths[0] not in registry:
        sys.stderr.write(
            f"usage: heldout_set SPLIT [DIR] [--check]; splits: {', '.join(registry)}\n"
        )
        return 2
    family = registry[paths[0]]
    out = Path(paths[1]) if len(paths) > 1 else DOCS_ROOT / family.name
    if "--check" in argv:
        problems = check(family, out)
        sys.stdout.write(
            "\n".join(problems) + ("\n" if problems else f"{family.name} is current\n")
        )
        return 1 if problems else 0
    build(family, out)
    sys.stdout.write(f"wrote {out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
