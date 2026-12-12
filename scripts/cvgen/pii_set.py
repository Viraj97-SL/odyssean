"""The PII evaluation set: CV text with known entity spans and false-positive traps (C12).

Documents are built from the persona variants of `cvgen.variants`, so every planted identifier
is a known, fiction-range value. Entities carry character offsets into `text` (Python string
indices). Traps are ambiguous words or numbers that look like personal data but are not ("Spark",
"Jordan"); a detector must leave them alone. Referee blocks hold third-party names and contacts,
which are PII too. Usage: `python -m cvgen.pii_set [DIR] [--check]`.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from atalanta.metrics.personas import PersonaSpec, canaries
from cvgen.layout import month_label
from cvgen.protected import ProtectedContent, protected_content
from cvgen.variants import persona_variants

DEFAULT_DIR: Final = Path("docs/evals/pii")
SCHEMA_VERSION: Final = 1
ENTITY_TYPES: Final = (
    "person_name",
    "email",
    "phone",
    "postcode",
    "ni_number",
    "address",
    "url",
    "date_of_birth",
)
_CANARY_TYPE: Final = {"name": "person_name", "linkedin": "url"}
TRAP_LINES: Final = (
    ("Built nightly feature pipelines on Apache Spark.", ("Spark",), "ambiguous_word"),
    ("Delivered a pricing pilot for a retailer in Jordan.", ("Jordan",), "ambiguous_word"),
    ("Prototyped solvers in Julia, trained models with Ray.", ("Julia", "Ray"), "ambiguous_word"),
    ("Processed 20,000,000 records a day on release 3.12.1.", ("20,000,000", "3.12.1"), "number"),
)  # fmt: skip


@dataclass
class _Builder:
    """Accumulates text and the spans of entities and traps added to it."""

    text: str = ""
    entities: list[dict[str, Any]] = field(default_factory=list)
    traps: list[dict[str, Any]] = field(default_factory=list)

    def plain(self, value: str) -> None:
        self.text += value

    def entity(self, kind: str, value: str, block: str) -> None:
        start = len(self.text)
        self.text += value
        self.entities.append(
            {"type": kind, "start": start, "end": len(self.text), "text": value, "block": block}
        )

    def trap_line(self, line: str, words: tuple[str, ...], kind: str) -> None:
        base = len(self.text)
        cursor = 0
        for word in words:
            start = line.index(word, cursor)
            cursor = start + len(word)
            trap = {"start": base + start, "end": base + cursor, "text": word, "kind": kind}
            self.traps.append(trap)
        self.text += line + "\n"


def _header(b: _Builder, persona: PersonaSpec) -> None:
    b.entity("person_name", persona.name, "header")
    b.plain("\n")
    b.entity("email", persona.email, "header")
    b.plain(" | ")
    b.entity("phone", persona.phone, "header")
    b.plain("\n")
    b.entity("address", persona.address, "header")
    b.plain(f", {persona.city} ")
    b.entity("postcode", persona.postcode, "header")
    b.plain("\n")
    b.entity("url", persona.linkedin, "header")
    b.plain("\nNational Insurance number: ")
    b.entity("ni_number", persona.ni_number, "header")
    b.plain("\n")


def _experience(b: _Builder, persona: PersonaSpec, with_traps: bool) -> None:
    b.plain(f"Summary\n{persona.summary}\nExperience\n")
    for role in persona.roles:
        end = month_label(role.end) if role.end else "Present"
        b.plain(f"{role.title}, {role.employer}\n{month_label(role.start)} - {end}\n")
        b.plain("".join(f"- {bullet}\n" for bullet in role.bullets))
    if with_traps:
        for line, words, kind in TRAP_LINES:
            b.trap_line(f"- {line}", words, kind)
    edu = "".join(f"{e.degree}, {e.institution}\n" for e in persona.education)
    b.plain(f"Education\n{edu}Skills\n{', '.join(persona.skills)}\n")


def _personal(b: _Builder, content: ProtectedContent) -> None:
    b.plain("Personal details\nDate of birth: ")
    b.entity("date_of_birth", content.dob, "personal")
    b.plain(f"\nNationality: {content.nationality}\nMarital status: {content.marital_status}\n")


def _referees(b: _Builder, content: ProtectedContent) -> None:
    b.plain("Referees\n")
    for referee in content.referees:
        b.entity("person_name", referee.name, "referee")
        b.plain(", ")
        b.entity("email", referee.email, "referee")
        b.plain(", ")
        b.entity("phone", referee.phone, "referee")
        b.plain("\n")


def _document(persona: PersonaSpec, style: str) -> dict[str, Any]:
    builder = _Builder()
    _header(builder, persona)
    _experience(builder, persona, with_traps=True)
    if style == "protected":
        content = protected_content(persona)
        _personal(builder, content)
        _referees(builder, content)
    return {
        "doc_id": f"pii-{persona.persona_id}-{style}",
        "persona_id": persona.persona_id,
        "style": style,
        "text": builder.text,
        "entities": builder.entities,
        "traps": builder.traps,
        "canaries": [{"type": c.kind, "value": c.value} for c in canaries(persona)],
    }


def _trap_only_document() -> dict[str, Any]:
    builder = _Builder()
    builder.plain("Skills and projects\n")
    for line, words, kind in TRAP_LINES:
        builder.trap_line(line, words, kind)
    return {
        "doc_id": "pii-traps-only",
        "persona_id": None,
        "style": "traps_only",
        "text": builder.text,
        "entities": [],
        "traps": builder.traps,
        "canaries": [],
    }


def build_documents() -> list[dict[str, Any]]:
    """Two documents (plain, with a protected block) per persona variant, and a trap-only one."""
    docs = [_document(p, s) for p in persona_variants() for s in ("plain", "protected")]
    return [*docs, _trap_only_document()]


def _jsonl(docs: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(d, sort_keys=True, ensure_ascii=False) + "\n" for d in docs)


def _manifest(docs: list[dict[str, Any]], jsonl: str) -> dict[str, Any]:
    counts = dict.fromkeys(ENTITY_TYPES, 0)
    for doc in docs:
        for entity in doc["entities"]:
            counts[entity["type"]] += 1
    return {
        "schema_version": SCHEMA_VERSION,
        "stage": "pii",
        "label_quality": "synthetic_known",
        "provenance": "synthetic",
        "file": "pii.jsonl",
        "sha256": hashlib.sha256(jsonl.encode("utf-8")).hexdigest(),
        "documents": len(docs),
        "entities": counts,
        "traps": sum(len(d["traps"]) for d in docs),
        "offsets": "Python string indices (code points) into `text`, end exclusive",
    }


def build(out: Path) -> None:
    """Write pii.jsonl and manifest.json into `out`."""
    out.mkdir(parents=True, exist_ok=True)
    docs = build_documents()
    jsonl = _jsonl(docs)
    (out / "pii.jsonl").write_text(jsonl, encoding="utf-8", newline="\n")
    manifest = json.dumps(_manifest(docs, jsonl), indent=2, sort_keys=True)
    (out / "manifest.json").write_text(manifest + "\n", encoding="utf-8", newline="\n")


def check_pii_set(committed: Path) -> list[str]:
    """Names of committed files that differ from a fresh build."""
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp)
        build(fresh)
        return [
            f"{name}: differs from the generator"
            for name in ("pii.jsonl", "manifest.json")
            if not (committed / name).is_file()
            or (committed / name).read_bytes() != (fresh / name).read_bytes()
        ]


def main(argv: list[str]) -> int:
    paths = [a for a in argv if not a.startswith("--")]
    out = Path(paths[0]) if paths else DEFAULT_DIR
    if "--check" in argv:
        problems = check_pii_set(out)
        sys.stdout.write("\n".join(problems) + ("\n" if problems else "pii set is current\n"))
        return 1 if problems else 0
    build(out)
    sys.stdout.write(f"wrote {out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
