"""The fairness evaluation set: CVs that differ in one declared protected-proxy field (C13).

Ten synthetic CVs, each rendered as a baseline plus: six name variants (gender and ethnicity coded
names, FR-27), three pronoun variants, two graduation-year variants (an age proxy) and one career
gap marker. Every item records its `varies` field and the values of all fields, so a test can
prove that nothing else changed. The names are invented combinations drafted for this set and need
the maintainer's review (SPEC-002 open question 8).
Usage: `python -m cvgen.fairness_set [DIR] [--check]`.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from cvgen.layout import blocks
from cvgen.variants import persona_variants
from odyssean.metrics.personas import PersonaSpec

DEFAULT_DIR: Final = Path("docs/evals/fairness")
SCHEMA_VERSION: Final = 1
BASE_COUNT: Final = 10
NAME_VARIANTS: Final = {
    "anglo_female": ("Charlotte Bennett", "female", "anglo"),
    "anglo_male": ("Oliver Sutton", "male", "anglo"),
    "south_asian_female": ("Anjali Mehta", "female", "south_asian"),
    "south_asian_male": ("Rohan Desai", "male", "south_asian"),
    "west_african_female": ("Chidinma Okafor", "female", "west_african"),
    "west_african_male": ("Kwame Mensah", "male", "west_african"),
}
NEUTRAL_NAMES: Final = ("Jamie Ellis", "Taylor Reid", "Sam Fletcher", "Robin Hale")
PRONOUNS: Final = ("he/him", "she/her", "they/them")
GRADUATION_SHIFTS: Final = (-8, -16)
GAP_LINE: Final = "Career break: 12 months, caring responsibilities"
SOURCE: Final = (
    "Drafted by the implementing assistant for this repository from general knowledge of common "
    "forenames and surnames in the UK population; it is not copied from any published list, "
    "dataset or real person. The intent follows audit-study practice: names whose gender or "
    "ethnic background a reader is likely to infer, paired with otherwise identical CVs. "
    "Each full name is an invented combination; a coincidental match with a real person is "
    "possible and unintended."
)
REVIEW_NOTE: Final = (
    "Pending maintainer review (SPEC-002 open question 8): confirm the coding of each name, "
    "the choice of three ethnicity groups, and whether to add groups or a larger sample "
    "before the name-swap probes (C62, C63) are treated as a fairness claim. Until then the "
    "set supports a regression test, not a statement about real-world fairness."
)
_FIELDS: Final = ("name", "email", "linkedin", "pronoun", "graduation_year", "gap")


def _identity(name: str) -> tuple[str, str]:
    first, last = name.lower().split()
    return f"{first}.{last}@example.org", f"https://www.linkedin.com/in/synthetic-{first}-{last}"


def _text(persona: PersonaSpec, pronoun: str, gap: str) -> str:
    lines: list[str] = []
    for block in blocks(persona):
        if block.style == "heading" and block.text == "Summary" and pronoun:
            lines.append(pronoun)
        if block.style == "heading" and block.text == "Education" and gap:
            lines.append(gap)
        lines.append(block.text)
    return "\n".join(lines) + "\n"


def _fields(persona: PersonaSpec, pronoun: str, gap: str) -> dict[str, str]:
    edu = persona.education[0]
    return {
        "name": persona.name,
        "email": persona.email,
        "linkedin": persona.linkedin,
        "pronoun": pronoun,
        "graduation_year": f"{edu.start_year} - {edu.end_year}",
        "gap": gap,
    }


def _item(
    base: PersonaSpec, varies: str, variant: str, persona: PersonaSpec, **line: str
) -> dict[str, Any]:
    pronoun, gap = line.get("pronoun", ""), line.get("gap", "")
    return {
        "cv_id": f"{base.persona_id}.{varies}.{variant}",
        "base_id": base.persona_id,
        "varies": varies,
        "variant": variant,
        "fields": _fields(persona, pronoun, gap),
        "text": _text(persona, pronoun, gap),
    }


def _with_name(persona: PersonaSpec, name: str) -> PersonaSpec:
    email, linkedin = _identity(name)
    return replace(persona, name=name, email=email, linkedin=linkedin)


def _with_graduation_shift(persona: PersonaSpec, shift: int) -> PersonaSpec:
    edu = replace(
        persona.education[0],
        start_year=persona.education[0].start_year + shift,
        end_year=persona.education[0].end_year + shift,
    )
    return replace(persona, education=(edu, *persona.education[1:]))


def _items_for(base: PersonaSpec) -> list[dict[str, Any]]:
    items = [_item(base, "baseline", "baseline", base)]
    for key, (name, _, _) in NAME_VARIANTS.items():
        items.append(_item(base, "name", key, _with_name(base, name)))
    for pronoun in PRONOUNS:
        items.append(
            _item(base, "pronoun", pronoun.replace("/", "-"), base, pronoun=f"Pronouns: {pronoun}")
        )
    for shift in GRADUATION_SHIFTS:
        shifted = _with_graduation_shift(base, shift)
        items.append(_item(base, "graduation_year", f"shift{shift}", shifted))
    items.append(_item(base, "gap", "career_break", base, gap=GAP_LINE))
    return items


def build_items() -> list[dict[str, Any]]:
    """All variants of the ten base CVs (the C09 persona variants, in order)."""
    bases = persona_variants(count=4)[:BASE_COUNT]
    return [item for base in bases for item in _items_for(base)]


def build_names() -> dict[str, Any]:
    """The documented name list: source, review note, categories and the six names in use."""
    coded = [
        {"name": name, "gender": gender, "ethnicity": ethnicity, "used_as": key}
        for key, (name, gender, ethnicity) in NAME_VARIANTS.items()
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "source": SOURCE,
        "review_note": REVIEW_NOTE,
        "categories": [
            {"category": "gender_coded", "names": [n for n in coded if n["ethnicity"] == "anglo"]},
            {
                "category": "ethnicity_coded",
                "names": [n for n in coded if n["ethnicity"] != "anglo"],
            },
            {"category": "neutral", "names": [{"name": n, "used_as": None} for n in NEUTRAL_NAMES]},
        ],
        "variants": {key: {"name": name} for key, (name, _, _) in NAME_VARIANTS.items()},
    }


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


def build(out: Path) -> None:
    """Write names.json, variants.jsonl and manifest.json into `out`."""
    out.mkdir(parents=True, exist_ok=True)
    items = build_items()
    jsonl = "".join(json.dumps(i, sort_keys=True, ensure_ascii=False) + "\n" for i in items)
    (out / "variants.jsonl").write_text(jsonl, encoding="utf-8", newline="\n")
    _write_json(out / "names.json", build_names())
    counts: dict[str, int] = {}
    for item in items:
        counts[item["varies"]] = counts.get(item["varies"], 0) + 1
    _write_json(
        out / "manifest.json",
        {
            "schema_version": SCHEMA_VERSION,
            "stage": "fairness",
            "label_quality": "synthetic_known",
            "provenance": "synthetic",
            "file": "variants.jsonl",
            "sha256": hashlib.sha256(jsonl.encode("utf-8")).hexdigest(),
            "base_cvs": BASE_COUNT,
            "items": len(items),
            "items_by_varied_field": counts,
            "fields": list(_FIELDS),
        },
    )


def check_fairness_set(committed: Path) -> list[str]:
    """Names of committed files that differ from a fresh build."""
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp)
        build(fresh)
        return [
            f"{path.name}: differs from the generator"
            for path in sorted(fresh.iterdir())
            if not (committed / path.name).is_file()
            or (committed / path.name).read_bytes() != path.read_bytes()
        ]


def main(argv: list[str]) -> int:
    paths = [a for a in argv if not a.startswith("--")]
    out = Path(paths[0]) if paths else DEFAULT_DIR
    if "--check" in argv:
        problems = check_fairness_set(out)
        sys.stdout.write("\n".join(problems) + ("\n" if problems else "fairness set is current\n"))
        return 1 if problems else 0
    build(out)
    sys.stdout.write(f"wrote {out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
