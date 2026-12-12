"""Seeded synthetic inputs for the v0 silver sets (T76).

The repo holds too few sanitised real postings for 200 postings and 400 pairs, so the v0 sets are
labelled synthetic text: postings are rendered from a structured spec with a seeded RNG, with more
phrasing variety, ambiguous cases and employer names that look like skills than the sanity subset
(which stays the hand-verifiable known-truth set). The spec is NOT stored as a label: the labels
of a silver set come only from the labellers. No real person, employer or contact detail appears.
Same seed, same output (`random.Random(seed)  # noqa: S311 - seeded test data, not security`).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Final

from odyssean.enrich.skills import extract_skills
from odyssean.metrics.sanity import CITIES, ROLES, SKILL_POOL

COMPANIES: Final = (
    "Northwind Traders Ltd",
    "Fabrikam Holdings Ltd",
    "Tailspin Toys Ltd",
    "Wingtip Ltd",
    "Adventure Works Ltd",
    "Litware Ltd",
    "Contoso Systems Ltd",
    "Proseware Ltd",
    "Snowflake Analytics Ltd",  # skill-like employer names exercise the leakage finding (T74)
    "Databricks Partners Ltd",
    "Spark Labs Ltd",
    "Pandas Capital Ltd",
)
LEVELS: Final = (
    ("intern", "{role} Intern"),
    ("junior", "Junior {role}"),
    ("mid", "{role}"),
    ("mid", "{role} II"),
    ("senior", "Senior {role}"),
    ("lead_plus", "Principal {role}"),
    ("lead_plus", "Lead {role}"),
)
WORK_PHRASES: Final = (
    "This is a fully remote role.",
    "Work from home, with an optional trip to our {city} office each quarter.",
    "Hybrid working: three days a week in our {city} office.",
    "We are flexible, with some office presence in {city} when it suits the team.",
    "This role is based on site in {city}.",
    "",
)
SPONSOR_PHRASES: Final = (
    "We hold a sponsor licence and can sponsor a Skilled Worker visa.",
    "Sorry, we cannot sponsor visas for this role.",
    "Applicants must already have the right to work in the UK.",
    "",
    "",
)
FILLER: Final = (
    "You will work closely with product and engineering.",
    "We value clear writing and careful testing.",
    "The team ships every week.",
    "Benefits include 28 days of holiday and a learning budget.",
)
OTHER_PLACES: Final = ("Dublin", "Cambridge, MA", "Berlin", "Austin, TX", "Remote - UK", "Leeds")
EMPLOYMENT_PHRASES: Final = (
    "This is a permanent, full-time position.",
    "This is a six-month fixed-term contract.",
    "This is a part-time role, three days a week.",
    "This is a 12-month placement.",
    "",
)
SALARY_CHOICES: Final = (None, None, (38_000, 48_000), (55_000, 70_000), (75_000, 95_000), 62_000)
EXTRA_SKILL_CANDIDATES: Final = 3


@dataclass(frozen=True)
class SilverPosting:
    """A rendered posting plus the skill candidates the labellers are asked about."""

    item_id: str
    fields: dict[str, str]
    candidate_skills: tuple[str, ...]


def _salary_text(choice: object) -> str:
    if isinstance(choice, tuple):
        return f"Salary: £{choice[0]:,} - £{choice[1]:,} a year."
    if isinstance(choice, int):
        return f"Salary: £{choice:,} per annum."
    return ""


def _render(rng: random.Random, number: int) -> dict[str, str]:
    role = rng.choice(ROLES)[1]
    template = rng.choice(LEVELS)[1]
    city = rng.choice(CITIES)
    company = rng.choice(COMPANIES)
    names = [written for _, written in rng.sample(SKILL_POOL, rng.randint(0, 4))]
    stack = f"Our stack includes {', '.join(names)}." if names else ""
    parts = [
        f"{company} is hiring a {role} in {city}.",
        rng.choice(WORK_PHRASES).format(city=city),
        stack,
        rng.choice(EMPLOYMENT_PHRASES),
        _salary_text(rng.choice(SALARY_CHOICES)),
        rng.choice(SPONSOR_PHRASES),
        rng.choice(FILLER),
    ]
    return {
        "title": template.format(role=role),
        "company": company,
        "location": city,
        "description": " ".join(p for p in parts if p),
    }


def _skill_candidates(rng: random.Random, fields: dict[str, str]) -> tuple[str, ...]:
    """Skills the rules extract, plus a few lexicon skills the posting does not mention.

    Skills outside this candidate list are never asked about, so the silver skills set measures
    precision and recall only against it (stated in the stage README).
    """
    text = f"{fields['title']}\n{fields['description']}"
    found = {s.label for s in extract_skills(text)}
    pool = sorted({canonical for canonical, _ in SKILL_POOL} - found)
    extra = rng.sample(pool, min(EXTRA_SKILL_CANDIDATES, len(pool)))
    return tuple(sorted(found | set(extra)))


def silver_postings(count: int, seed: int = 0) -> list[SilverPosting]:
    """`count` synthetic postings for the attributes, skills and normalise sets."""
    rng = random.Random(seed)  # noqa: S311 - seeded test data, not security
    out: list[SilverPosting] = []
    for number in range(1, count + 1):
        fields = _render(rng, number)
        out.append(SilverPosting(f"silver-{number:04d}", fields, _skill_candidates(rng, fields)))
    return out


def _vary(rng: random.Random, base: dict[str, str]) -> dict[str, str]:
    return {
        **base,
        "title": rng.choice((base["title"], base["title"].upper(), f"{base['title']} (UK)")),
        "description": base["description"] + rng.choice(("", " Apply now!", " Closing soon.")),
    }


def _other_city(rng: random.Random, base: dict[str, str]) -> dict[str, str]:
    city = rng.choice([c for c in CITIES if c != base["location"]])
    text = base["description"].replace(base["location"], city)
    return {**base, "location": city, "description": text}


def _other_role(rng: random.Random, base: dict[str, str]) -> dict[str, str]:
    role = rng.choice(ROLES)[1]
    return {**base, "title": rng.choice(LEVELS)[1].format(role=role)}


def pair_inputs(count: int, seed: int = 0) -> list[tuple[str, dict[str, str], dict[str, str]]]:
    """`count` posting pairs: reposts, other-city, other-role and unrelated, in equal parts."""
    rng = random.Random(seed)  # noqa: S311 - seeded test data, not security
    pairs: list[tuple[str, dict[str, str], dict[str, str]]] = []
    for number in range(1, count + 1):
        base = _render(rng, number)
        kind = number % 4
        if kind == 0:
            other = _vary(rng, base)
        elif kind == 1:
            other = _other_city(rng, base)
        elif kind == 2:
            other = _other_role(rng, base)
        else:
            other = _render(rng, number)
        pairs.append((f"silver-pair-{number:04d}", base, other))
    return pairs


def location_samples(count: int, seed: int = 0) -> list[tuple[str, dict[str, str]]]:
    """Free-text locations (UK cities, foreign places, remote wording) for the normalise set."""
    rng = random.Random(seed)  # noqa: S311 - seeded test data, not security
    places = (*CITIES, *OTHER_PLACES, "London, UK", "Remote")
    return [
        (f"silver-loc-{n:04d}", {"location": rng.choice(places), "title": _render(rng, n)["title"]})
        for n in range(1, count + 1)
    ]
