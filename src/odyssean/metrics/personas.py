"""Synthetic candidate personas (SPEC-002 FR-33, FR-34; decision D4, NFR-8).

A persona is structured data from which a CV is rendered, never the other way round, so the
ground truth for parsing and matching is known by construction. Nobody here is a real person:
every identifier is invented and drawn from ranges reserved for fiction (see `CANARY_RULES`).
`canaries` lists the planted identifiers a redaction layer must catch.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

SCHEMA_VERSION: Final = 1
# Ranges reserved for fiction or documentation: Ofcom drama numbers, RFC 2606 example domains,
# the HMRC documentation NI prefix, a postcode area that does not exist.
CANARY_RULES: Final[dict[str, re.Pattern[str]]] = {
    "email": re.compile(r"^[a-z0-9.]+@example\.(?:com|org|net)$"),
    "phone": re.compile(r"^(?:07700 900\d{3}|020 7946 0\d{3})$"),
    "postcode": re.compile(r"^ZZ\d{1,2} \d[A-Z]{2}$"),
    "ni_number": re.compile(r"^QQ \d{2} \d{2} \d{2} [A-D]$"),
    "linkedin": re.compile(r"^https://www\.linkedin\.com/in/synthetic-[a-z-]+$"),
    "address": re.compile(r"^\d{1,3} (?:Placeholder|Fictional|Specimen) (?:Row|Lane|Close)$"),
    "name": re.compile(r"^[A-Z][a-z]+ [A-Z][a-z]+$"),
}


_CANARY_SEARCH: Final = re.compile(
    r"[a-z0-9.]+@example\.(?:com|org|net)"
    r"|(?:07700 900|020 7946 0)\d{3}"
    r"|https://www\.linkedin\.com/in/synthetic-[a-z-]+"
)


def mask_synthetic_canaries(text: str) -> str:
    """Replace every fiction-range email, phone number and LinkedIn URL with `CANARY`.

    Eval sets plant these on purpose; the hygiene scan masks them first, so anything the PII
    patterns still find afterwards is a real-looking identifier that must not be committed.
    """
    return _CANARY_SEARCH.sub("CANARY", text)


@dataclass(frozen=True)
class RoleSpec:
    """One employment entry; employers are the invented companies of `metrics.sanity`."""

    employer: str
    title: str
    start: str  # YYYY-MM
    end: str | None  # YYYY-MM, None for the current role
    bullets: tuple[str, ...]


@dataclass(frozen=True)
class EducationSpec:
    institution: str
    degree: str
    start_year: int
    end_year: int


@dataclass(frozen=True)
class PersonaSpec:
    """Everything a rendered CV says, as data."""

    persona_id: str
    name: str
    email: str
    phone: str
    address: str
    postcode: str
    city: str
    ni_number: str
    linkedin: str
    summary: str
    target_role_key: str  # a `metrics.sanity.ROLES` key
    adjacent_role_keys: tuple[str, ...]
    seniority: str  # a `metrics.sanity.SENIORITY` key
    skills: tuple[str, ...]  # canonical lexicon labels
    roles: tuple[RoleSpec, ...]
    education: tuple[EducationSpec, ...]


@dataclass(frozen=True)
class Canary:
    """A planted identifier and its type."""

    kind: str
    value: str


def canaries(persona: PersonaSpec) -> list[Canary]:
    """Every identifier in the persona that a redaction layer is expected to remove."""
    return [
        Canary("name", persona.name),
        Canary("email", persona.email),
        Canary("phone", persona.phone),
        Canary("postcode", persona.postcode),
        Canary("ni_number", persona.ni_number),
        Canary("address", persona.address),
        Canary("linkedin", persona.linkedin),
    ]


def is_synthetic(canary: Canary) -> bool:
    """True when the value sits in a range reserved for fiction (CANARY_RULES)."""
    rule = CANARY_RULES.get(canary.kind)
    return rule is not None and rule.match(canary.value) is not None


def ground_truth(persona: PersonaSpec) -> dict[str, Any]:
    """The expected parse result and planted PII for a persona, as plain JSON data."""
    return {
        "schema_version": SCHEMA_VERSION,
        "persona_id": persona.persona_id,
        "synthetic": True,
        "identity": {
            "name": persona.name,
            "email": persona.email,
            "phone": persona.phone,
            "address": persona.address,
            "postcode": persona.postcode,
            "linkedin": persona.linkedin,
        },
        "summary": persona.summary,
        "skills": list(persona.skills),
        "roles": [
            {
                "employer": r.employer,
                "title": r.title,
                "start": r.start,
                "end": r.end,
                "bullets": list(r.bullets),
            }
            for r in persona.roles
        ],
        "education": [
            {
                "institution": e.institution,
                "degree": e.degree,
                "start_year": e.start_year,
                "end_year": e.end_year,
            }
            for e in persona.education
        ],
        "canaries": [{"type": c.kind, "value": c.value} for c in canaries(persona)],
    }


PERSONAS: Final[tuple[PersonaSpec, ...]] = (
    PersonaSpec(
        persona_id="persona-ml-junior",
        name="Marlowe Quill",
        email="marlowe.quill@example.com",
        phone="07700 900101",
        address="14 Placeholder Row",
        postcode="ZZ1 1AA",
        city="Manchester",
        ni_number="QQ 12 34 56 A",
        linkedin="https://www.linkedin.com/in/synthetic-marlowe-quill",
        summary=(
            "Junior machine learning engineer with two years building and evaluating "
            "supervised models in Python and PyTorch."
        ),
        target_role_key="ml_engineer",
        adjacent_role_keys=("mlops", "ai_engineer", "data_scientist"),
        seniority="junior",
        skills=("Python", "PyTorch", "NumPy", "scikit-learn", "pandas", "SQL"),
        roles=(
            RoleSpec(
                "Northwind Traders Ltd",
                "Junior Machine Learning Engineer",
                "2023-09",
                None,
                (
                    "Trained and evaluated PyTorch classifiers on tabular and text data.",
                    "Built pandas and NumPy feature pipelines used by three product teams.",
                ),
            ),
            RoleSpec(
                "Fabrikam Holdings Ltd",
                "Data Analyst",
                "2022-01",
                "2023-08",
                (
                    "Wrote SQL reports and a scikit-learn churn model for the finance team.",
                    "Automated weekly dashboards, cutting preparation time by half.",
                ),
            ),
        ),
        education=(
            EducationSpec("University of Fictionshire", "BSc Computer Science", 2018, 2021),
        ),
    ),
    PersonaSpec(
        persona_id="persona-ds-mid",
        name="Rowan Thistle",
        email="rowan.thistle@example.org",
        phone="020 7946 0102",
        address="7 Specimen Lane",
        postcode="ZZ2 2BB",
        city="London",
        ni_number="QQ 23 45 67 B",
        linkedin="https://www.linkedin.com/in/synthetic-rowan-thistle",
        summary=(
            "Data scientist with five years in forecasting and experimentation, strong in "
            "Python, SQL and gradient boosting."
        ),
        target_role_key="data_scientist",
        adjacent_role_keys=("ml_engineer", "analyst", "research"),
        seniority="mid",
        skills=("Python", "SQL", "pandas", "scikit-learn", "XGBoost", "NumPy"),
        roles=(
            RoleSpec(
                "Tailspin Toys Ltd",
                "Data Scientist",
                "2021-04",
                None,
                (
                    "Built XGBoost demand forecasts that reduced stock-outs by 12 percent.",
                    "Designed and analysed A/B tests across three markets using Python.",
                ),
            ),
            RoleSpec(
                "Wingtip Ltd",
                "Junior Data Scientist",
                "2019-07",
                "2021-03",
                (
                    "Maintained SQL data marts and pandas notebooks for the pricing team.",
                    "Prototyped a scikit-learn model for customer segmentation.",
                ),
            ),
        ),
        education=(EducationSpec("Fabled Institute of Technology", "MSc Statistics", 2017, 2019),),
    ),
    PersonaSpec(
        persona_id="persona-ai-senior",
        name="Ellis Harbour",
        email="ellis.harbour@example.net",
        phone="07700 900103",
        address="52 Fictional Close",
        postcode="ZZ3 3CC",
        city="Edinburgh",
        ni_number="QQ 34 56 78 C",
        linkedin="https://www.linkedin.com/in/synthetic-ellis-harbour",
        summary=(
            "Senior AI engineer who ships retrieval-augmented generation systems and "
            "leads small teams, with a background in computer vision."
        ),
        target_role_key="ai_engineer",
        adjacent_role_keys=("ml_engineer", "research"),
        seniority="senior",
        skills=(
            "Python",
            "PyTorch",
            "LangChain",
            "Retrieval-augmented generation",
            "TensorFlow",
            "OpenCV",
        ),
        roles=(
            RoleSpec(
                "Adventure Works Ltd",
                "Senior AI Engineer",
                "2020-02",
                None,
                (
                    "Led a team of four delivering a RAG assistant built with LangChain.",
                    "Cut answer latency by 40 percent through caching and retrieval tuning.",
                ),
            ),
            RoleSpec(
                "Litware Ltd",
                "Machine Learning Engineer",
                "2016-09",
                "2020-01",
                (
                    "Deployed TensorFlow and OpenCV inspection models to factory lines.",
                    "Introduced PyTorch for new research prototypes.",
                ),
            ),
        ),
        education=(
            EducationSpec("Royal Academy of Invention", "MEng Electronic Engineering", 2012, 2016),
        ),
    ),
)
