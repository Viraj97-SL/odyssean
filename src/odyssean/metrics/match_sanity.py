"""Per-persona posting pools with relevance known by construction (FR-33, D4, C10).

For each synthetic persona (`metrics.personas`) this builds 150 postings, rendered from
`metrics.sanity.PostingSpec` so the text is made from the spec and never the other way round.
The grade (0 to 3) follows one written rule, `grade_for`, from three facts a reader can see in
the posting: the role, the seniority gap to the persona and the share of the posting's skills
the persona has. Postings are built for a target grade and the rule is checked against it, so a
mismatch fails a test instead of drifting. The pool includes UK-style distractors: adjacent
roles, seniority off by a level or more, and wrong-role postings that share keywords.

These are sanity items (`synthetic_known`). C11 grades the same postings with LLM labellers,
and the agreement of those silver labels with this truth is itself a check on the labellers.
No randomness: indices pick every variation, so the files are reproducible byte for byte.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Final

from odyssean.metrics.golden import GoldenItem, LabelQuality, Provenance, Split
from odyssean.metrics.personas import PERSONAS, PersonaSpec
from odyssean.metrics.sanity import (
    CITIES,
    COMPANIES,
    PAY,
    ROLES,
    SENIORITY,
    SKILL_POOL,
    WORK_MODELS,
    PostingSpec,
    render_jsonl,
)

POOL_SIZE: Final = 150
GRADE_COUNTS: Final = {3: 30, 2: 40, 1: 40, 0: 40}
ADJACENT_ONLY_GRADE: Final = 1
SENIORITY_ORDER: Final = tuple(key for key, _ in SENIORITY)
SENIORITY_TEMPLATES: Final = dict(SENIORITY)
WRITTEN: Final = dict(SKILL_POOL)
DISTRACTOR_ROLES: Final = (
    ("marketing", "Marketing Manager"),
    ("sales", "Sales Executive"),
    ("project", "Project Manager"),
    ("civil", "Civil Engineer"),
    ("finance", "Finance Business Partner"),
)
POOL_DIR: Final = "match/sanity"
_STRIDE: Final = 7  # coprime with 150: shuffles the file order without randomness


@dataclass(frozen=True)
class PoolPosting:
    """A posting, the grade it was built for and the construction rule that built it."""

    spec: PostingSpec
    grade: int
    rule: str


def grade_for(persona: PersonaSpec, spec: PostingSpec) -> int:
    """0 to 3 from role, seniority gap and skill overlap; integer maths, no floats."""
    gap = abs(SENIORITY_ORDER.index(spec.seniority) - SENIORITY_ORDER.index(persona.seniority))
    wanted = {canonical for canonical, _ in spec.skills}
    shared = len(wanted & set(persona.skills))
    if spec.role_key == persona.target_role_key:
        if gap == 0 and 3 * shared >= 2 * len(wanted):
            return 3
        if gap <= 1 and 3 * shared >= len(wanted):
            return 2
        return ADJACENT_ONLY_GRADE
    if spec.role_key in persona.adjacent_role_keys and 3 * shared >= len(wanted):
        return ADJACENT_ONLY_GRADE
    return 0


def _skills(labels: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((label, WRITTEN[label]) for label in labels)


def _posting(
    persona: PersonaSpec, n: int, role: tuple[str, str], level: str, labels: tuple[str, ...]
) -> PostingSpec:
    """One spec; company, city, work model, pay and sponsorship vary by the running index."""
    offset = sum(map(ord, persona.persona_id))
    return PostingSpec(
        company=COMPANIES[(n * 5 + n // 6 + offset) % len(COMPANIES)],
        role_key=role[0],
        role_name=role[1],
        seniority=level,
        title_template=SENIORITY_TEMPLATES[level],
        work_model=tuple(WORK_MODELS)[(n * 2 + n // 3 + offset) % 3],
        city=CITIES[(n * 3 + n // 4 + offset) % len(CITIES)],
        pay=PAY[(n + n // 5 + offset) % len(PAY)],
        sponsorship=(True, False, None)[(n + n // 4) % 3],
        skills=_skills(labels),
    )


def _mix(persona: PersonaSpec, i: int, have: int, want: int) -> tuple[str, ...]:
    """`have` of the persona's skills and `want - have` others, rotating with `i`."""
    other = [label for label, _ in SKILL_POOL if label not in persona.skills]
    mine = list(combinations(persona.skills, have))
    chosen = mine[i % len(mine)]
    return chosen + tuple(other[(i + k) % len(other)] for k in range(want - have))


def _level_off(persona: PersonaSpec, i: int, gap: int) -> str:
    """A seniority `gap` levels from the persona's, alternating direction when both exist."""
    centre = SENIORITY_ORDER.index(persona.seniority)
    options = [x for x in (centre + gap, centre - gap) if 0 <= x < len(SENIORITY_ORDER)]
    return SENIORITY_ORDER[options[i % len(options)]]


Role = tuple[str, str]
Plan = tuple[str, int, int, Callable[[int], tuple[Role, str, tuple[str, ...]]]]


def _plans(persona: PersonaSpec) -> tuple[Plan, ...]:
    """(rule, grade, count, builder) for each kind of posting; counts sum to POOL_SIZE."""
    names = dict(ROLES)
    target: Role = (persona.target_role_key, names[persona.target_role_key])
    near = [(k, names[k]) for k in persona.adjacent_role_keys]
    skip = {persona.target_role_key, *persona.adjacent_role_keys}
    far = [(k, v) for k, v in ROLES if k not in skip] + list(DISTRACTOR_ROLES)
    level = persona.seniority
    return (
        ("target_role_exact", 3, 30, lambda i: (target, level, _mix(persona, i, 3, 3))),
        ("target_role_one_level_off", 2, 20,
         lambda i: (target, _level_off(persona, i, 1), _mix(persona, i, 2, 3))),
        ("target_role_thin_skills", 2, 20, lambda i: (target, level, _mix(persona, i, 1, 3))),
        ("adjacent_role", 1, 20, lambda i: (near[i % len(near)], level, _mix(persona, i, 2, 3))),
        ("target_role_far_seniority", 1, 20,
         lambda i: (target, _level_off(persona, i, 2), _mix(persona, i, 3, 3))),
        ("wrong_role_no_skills", 0, 20,
         lambda i: (far[i % len(far)], level, _mix(persona, i, 0, 3))),
        ("wrong_role_keyword_only", 0, 20,
         lambda i: (far[(i + 3) % len(far)], level, _mix(persona, i, 1, 3))),
    )  # fmt: skip


def pool_specs(persona: PersonaSpec) -> list[PoolPosting]:
    """All 150 postings for a persona, in construction order (grouped by rule)."""
    postings: list[PoolPosting] = []
    for rule, grade, count, build in _plans(persona):
        for i in range(count):
            role, level, labels = build(i)
            spec = _posting(persona, len(postings), role, level, labels)
            postings.append(PoolPosting(spec, grade, rule))
    return postings


def pool_items(persona: PersonaSpec) -> list[GoldenItem]:
    """The persona's 150 sanity items, in a fixed shuffled order."""
    postings = pool_specs(persona)
    ordered = [postings[(k * _STRIDE) % POOL_SIZE] for k in range(POOL_SIZE)]
    items: list[GoldenItem] = []
    for number, posting in enumerate(ordered, start=1):
        posting_id = f"{persona.persona_id}-p{number:03d}"
        inputs = {"persona_id": persona.persona_id, "posting_id": posting_id}
        inputs.update(posting.spec.as_input())
        labels = {"grade": posting.grade, "construction": posting.rule}
        items.append(
            GoldenItem(
                item_id=posting_id,
                split=Split.SANITY,
                label_quality=LabelQuality.SYNTHETIC_KNOWN,
                provenance=Provenance.SYNTHETIC,
                input=inputs,
                labels=labels,
            )
        )
    return items


def render_pool(items: list[GoldenItem]) -> str:
    return render_jsonl(items)


def generate_all() -> dict[str, str]:
    """Relative path (under `docs/evals`) to file text for every persona."""
    return {f"{POOL_DIR}/{p.persona_id}.jsonl": render_pool(pool_items(p)) for p in PERSONAS}


def write_all(root: Path) -> list[Path]:
    written: list[Path] = []
    for relative, text in generate_all().items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    return written


def differing_files(root: Path) -> list[str]:
    """Pool files under `root` that are missing or differ from what the generator produces."""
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
