"""Synthetic sanity subsets with ground truth known by construction (FR-35, D4, T70).

Every stage set carries a small fixed `sanity/` subset (TEST_STRATEGY 5.2 step 5). Each item
here is generated from a structured spec, and the label is the spec itself, so it can be checked
by reading the item: the text is rendered from the spec, never the other way round. Three
generators cover the stages that need them before any silver labelling exists:

- `attribute_items` (stage 5b): seniority, work model, role family, pay and sponsorship;
- `skill_items` (stage 5a): postings with a known list of skills (canonical lexicon labels);
- `pair_items` (stage 4): posting pairs that are, or are not, the same job.

No randomness: specs are enumerated with fixed strides, so the committed files are reproducible
byte for byte (`python -m atalanta.metrics.sanity --check` compares them). The files carry no
personal data: companies are invented ("Northwind Traders"-style names) and no person appears.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from atalanta.metrics.golden import GoldenItem, LabelQuality, Provenance, Split

ROLES: Final = (
    ("ml_engineer", "Machine Learning Engineer"),
    ("data_scientist", "Data Scientist"),
    ("ai_engineer", "AI Engineer"),
    ("data_engineer", "Data Engineer"),
    ("research", "Research Scientist"),
    ("mlops", "MLOps Engineer"),
    ("analyst", "Data Analyst"),
)
SENIORITY: Final = (
    ("intern", "{role} Intern"),
    ("junior", "Junior {role}"),
    ("mid", "Mid-level {role}"),
    ("senior", "Senior {role}"),
    ("lead_plus", "Lead {role}"),
)
WORK_MODELS: Final = {
    "remote": "This is a fully remote role open to candidates anywhere in the UK.",
    "hybrid": "This is a hybrid role with two days a week in our {city} office.",
    "onsite": "This role is office-based, on site in {city}, five days a week.",
}
SPONSORSHIP: Final = {
    True: "We are a licensed sponsor and can offer visa sponsorship for this role.",
    False: "Unfortunately we are unable to offer visa sponsorship for this role.",
    None: "",
}
PAY: Final = (None, (45_000, 55_000), (60_000, 75_000), (80_000, 100_000))
CITIES: Final = ("London", "Manchester", "Edinburgh", "Bristol")
COMPANIES: Final = (  # no skill words in the names: a company name must not look like a skill
    "Northwind Traders Ltd",
    "Fabrikam Holdings Ltd",
    "Tailspin Toys Ltd",
    "Wingtip Ltd",
    "Adventure Works Ltd",
    "Litware Ltd",
)
SKILL_POOL: Final = (  # (canonical lexicon label, the way a posting writes it)
    ("Python", "Python"),
    ("PyTorch", "PyTorch"),
    ("TensorFlow", "TensorFlow"),
    ("SQL", "SQL"),
    ("Apache Spark", "Apache Spark"),
    ("pandas", "pandas"),
    ("scikit-learn", "scikit-learn"),
    ("XGBoost", "XGBoost"),
    ("LangChain", "LangChain"),
    ("Retrieval-augmented generation", "RAG"),
    ("NumPy", "NumPy"),
    ("OpenCV", "OpenCV"),
)
SANITY_FILES: Final = {
    "attributes/sanity/attributes.jsonl": "attribute_items",
    "skills/sanity/postings.jsonl": "skill_items",
    "dedup/sanity/pairs.jsonl": "pair_items",
}
SANITY_DOC: Final = (
    "Synthetic sanity subset, regenerated and checked by `python -m atalanta.metrics.sanity`. "
    "Ground truth is known by construction (the text is rendered from a structured spec), so "
    "every label can be checked by reading its item."
)


@dataclass(frozen=True)
class PostingSpec:
    """Everything a rendered posting says, as data."""

    company: str
    role_key: str
    role_name: str
    seniority: str
    title_template: str
    work_model: str
    city: str
    pay: tuple[int, int] | None
    sponsorship: bool | None
    skills: tuple[tuple[str, str], ...]

    @property
    def title(self) -> str:
        return self.title_template.format(role=self.role_name)

    def description(self) -> str:
        parts = [f"{self.company} is hiring in {self.city}."]
        parts.append(WORK_MODELS[self.work_model].format(city=self.city))
        if self.skills:
            names = [written for _, written in self.skills]
            parts.append(
                f"Our stack: {', '.join(names[:-1])} and {names[-1]}."
                if len(names) > 1
                else f"Our stack: {names[0]}."
            )
        if self.pay is not None:
            parts.append(f"Salary: £{self.pay[0]:,} to £{self.pay[1]:,} per year.")
        if SPONSORSHIP[self.sponsorship]:
            parts.append(SPONSORSHIP[self.sponsorship])
        return " ".join(parts)

    def as_input(self) -> dict[str, str]:
        return {
            "title": self.title,
            "company": self.company,
            "location": self.city,
            "description": self.description(),
        }


def _spec(i: int, *, skills: int = 3) -> PostingSpec:
    role_key, role_name = ROLES[i % len(ROLES)]
    level, template = SENIORITY[(i * 3 + i // 5) % len(SENIORITY)]
    start = (i * 5) % len(SKILL_POOL)
    pool = tuple(SKILL_POOL[(start + k) % len(SKILL_POOL)] for k in range(skills))
    return PostingSpec(
        company=COMPANIES[i % len(COMPANIES)],
        role_key=role_key,
        role_name=role_name,
        seniority=level,
        title_template=template,
        work_model=tuple(WORK_MODELS)[(i * 2 + i // 3) % 3],
        city=CITIES[(i * 3) % len(CITIES)],
        pay=PAY[i % len(PAY)],
        sponsorship=(True, False, None)[(i + i // 4) % 3],
        skills=pool,
    )


def _item(item_id: str, inputs: dict[str, Any], labels: dict[str, Any]) -> GoldenItem:
    return GoldenItem(
        item_id=item_id,
        split=Split.SANITY,
        label_quality=LabelQuality.SYNTHETIC_KNOWN,
        provenance=Provenance.SYNTHETIC,
        input=inputs,
        labels=labels,
    )


def attribute_items(count: int = 28) -> list[GoldenItem]:
    """Stage 5b: seniority, work model, role family, annual pay and sponsorship."""
    items: list[GoldenItem] = []
    for i in range(count):
        spec = _spec(i)
        labels = {
            "role_family": spec.role_key,
            "seniority": spec.seniority,
            "work_model": spec.work_model,
            "salary_min_gbp_year": spec.pay[0] if spec.pay else None,
            "salary_max_gbp_year": spec.pay[1] if spec.pay else None,
            "offers_sponsorship": spec.sponsorship,
        }
        items.append(_item(f"attributes-sanity-{i + 1:03d}", spec.as_input(), labels))
    return items


def skill_items(count: int = 20) -> list[GoldenItem]:
    """Stage 5a: a posting and the exact canonical skill labels it names (none is allowed)."""
    items: list[GoldenItem] = []
    for i in range(count):
        spec = _spec(i, skills=0 if i % 10 == 9 else 2 + i % 3)
        labels = {"skills": sorted(canonical for canonical, _ in spec.skills)}
        items.append(_item(f"skills-sanity-{i + 1:03d}", spec.as_input(), labels))
    return items


Variant = Callable[[PostingSpec], dict[str, str]]


def _reposted(spec: PostingSpec) -> dict[str, str]:
    base = spec.as_input()
    return {
        **base,
        "title": f"  {base['title'].upper()} ",
        "description": base["description"] + "  Apply now!",
    }


def _suffix_changed(spec: PostingSpec) -> dict[str, str]:
    base = spec.as_input()
    return {**base, "company": base["company"].removesuffix(" Ltd") + " Limited"}


def _cross_board(spec: PostingSpec) -> dict[str, str]:
    base = spec.as_input()
    return {**base, "location": f"{spec.city}, UK", "title": f"{base['title']} ({spec.city})"}


def _other_city(spec: PostingSpec) -> dict[str, str]:
    city = CITIES[(CITIES.index(spec.city) + 1) % len(CITIES)]
    return {
        **spec.as_input(),
        "location": city,
        "description": spec.description().replace(spec.city, city),
    }


def _other_role(spec: PostingSpec) -> dict[str, str]:
    other = ROLES[(next(i for i, r in enumerate(ROLES) if r[0] == spec.role_key) + 1) % len(ROLES)][
        1
    ]
    return {**spec.as_input(), "title": spec.title_template.format(role=other)}


def _other_company(spec: PostingSpec) -> dict[str, str]:
    other = COMPANIES[(COMPANIES.index(spec.company) + 1) % len(COMPANIES)]
    return {
        **spec.as_input(),
        "company": other,
        "description": spec.description().replace(spec.company, other),
    }


DUPLICATE_RULES: Final[dict[str, Variant]] = {
    "same_job_reposted": _reposted,
    "same_job_company_suffix_changed": _suffix_changed,
    "same_job_cross_board": _cross_board,
}
DISTINCT_RULES: Final[dict[str, Variant]] = {
    "same_role_other_city": _other_city,
    "same_company_other_role": _other_role,
    "same_role_other_company": _other_company,
}


def pair_items(per_rule: int = 4) -> list[GoldenItem]:
    """Stage 4: duplicate means same employer, same role and same place; anything else is not."""
    items: list[GoldenItem] = []
    for is_duplicate, rules in ((True, DUPLICATE_RULES), (False, DISTINCT_RULES)):
        for rule, variant in rules.items():
            for k in range(per_rule):
                spec = _spec(len(items) * 2 + k)
                number = len(items) + 1
                items.append(
                    _item(
                        f"dedup-sanity-{number:03d}",
                        {"a": spec.as_input(), "b": variant(spec)},
                        {"is_duplicate": is_duplicate, "construction": rule},
                    )
                )
    return items


def render_jsonl(items: list[GoldenItem]) -> str:
    """Canonical text of a set: one sorted-key JSON object per line, LF endings."""
    lines = (
        json.dumps(i.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) for i in items
    )
    return "\n".join(lines) + "\n"


def generate_all() -> dict[str, str]:
    """Relative path (under `docs/evals`) to file text, for every sanity file."""
    generators = {name: globals()[name] for name in set(SANITY_FILES.values())}
    return {path: render_jsonl(generators[name]()) for path, name in SANITY_FILES.items()}


def write_all(root: Path) -> list[Path]:
    """Write every sanity file under `root`; returns the paths written."""
    written: list[Path] = []
    for relative, text in generate_all().items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    return written


def differing_files(root: Path) -> list[str]:
    """Sanity files under `root` that are missing or differ from what the generator produces."""
    return [
        relative
        for relative, text in generate_all().items()
        if not (root / relative).is_file() or (root / relative).read_bytes() != text.encode("utf-8")
    ]


def main(argv: list[str]) -> int:
    """`--check` reports drift (exit 1), else rewrites the files; root defaults to docs/evals."""
    root = Path(next((a for a in argv if not a.startswith("-")), "docs/evals"))
    if "--check" in argv:
        drift = differing_files(root)
        for relative in drift:
            sys.stderr.write(f"{relative}: differs from the generator\n")
        return 1 if drift else 0
    for path in write_all(root):
        sys.stdout.write(f"wrote {path}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
