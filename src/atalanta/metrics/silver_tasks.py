"""Labelling tasks (rubrics v1) and item builders for the v0 silver sets (T76, EXP-016).

One `LabelTask` is one single-label question; a stage set combines several. The rubric text and
the worked examples are the only instructions the labellers get, and their hash goes into the
manifest, so a changed rubric is a new set version. Rubric version: `RUBRIC_VERSION`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from atalanta.metrics.labelling import LabelItem
from atalanta.metrics.labelling_prompts import LabelTask
from atalanta.metrics.silver_inputs import SilverPosting

RUBRIC_VERSION: Final = "v1"
MAX_SALARY_K: Final = 300
NONE: Final = "none"

_POSTING = "The item is one job posting (title, company, location, description). "


def _task(name: str, key: str, rubric: str, labels: Sequence[str]) -> LabelTask:
    return LabelTask(name=name, rubric=_POSTING + rubric, labels=tuple(labels), label_key=key)


ROLE_FAMILY: Final = _task(
    "role family",
    "role_family",
    "Label the kind of job from the title first, then the description. ml_engineer: builds and "
    "ships machine-learning models; data_scientist: analysis and modelling; ai_engineer: builds "
    "LLM or generative-AI applications; data_engineer: pipelines and warehouses; research: "
    "research scientist or research engineer; mlops: ML infrastructure and deployment; "
    "analyst: reporting and BI; other: anything else. Examples: 'Senior Data Scientist' is "
    "data_scientist. 'AI Engineer' building chat assistants is ai_engineer. 'Office Manager' is "
    "other.",
    (
        "ml_engineer",
        "data_scientist",
        "ai_engineer",
        "data_engineer",
        "research",
        "mlops",
        "analyst",
        "other",
    ),
)
SENIORITY: Final = _task(
    "seniority",
    "seniority",
    "Label the level of the role. intern: internship or placement; junior: junior, graduate or "
    "entry level; mid: no level word, or 'II'; senior: senior; lead_plus: lead, principal, "
    "staff, head or director; unknown: the posting gives no clue. The title decides; use the "
    "description only when the title has no level. Examples: 'Junior Data Analyst' is junior. "
    "'Principal ML Engineer' is lead_plus. 'Data Scientist' with no other clue is mid.",
    ("intern", "junior", "mid", "senior", "lead_plus", "unknown"),
)
WORK_MODEL: Final = _task(
    "work model",
    "work_model",
    "Label where the work is done. remote: no regular office attendance; hybrid: a fixed or "
    "regular office share (for example three days a week); onsite: office-based; unknown: not "
    "stated or too vague. 'Flexible, with some office presence' is hybrid. 'Optional trip to the "
    "office each quarter' is remote. Examples: 'Hybrid working: three days in London' is hybrid. "
    "A posting that never mentions the place of work is unknown.",
    ("remote", "hybrid", "onsite", "unknown"),
)
SPONSORSHIP: Final = _task(
    "visa sponsorship",
    "offers_sponsorship",
    "Does the employer say it will sponsor a visa? yes: it says it can or will sponsor; no: it "
    "says it cannot, or that candidates must already have the right to work in the UK; "
    "unstated: nothing is said. Examples: 'We hold a sponsor licence' is yes. 'Sorry, we cannot "
    "sponsor visas' is no. A posting with no mention is unstated.",
    ("yes", "no", "unstated"),
)
_SALARY_LABELS: Final = (NONE, *(str(k) for k in range(1, MAX_SALARY_K + 1)))
_SALARY_RULES: Final = (
    "The answer is the {which} of the stated annual salary in GBP thousands, as a whole number "
    "between 1 and 300, or 'none' if the posting states no salary. A single figure is both the "
    "minimum and the maximum. Examples: 'Salary: £55,000 - £70,000 a year' gives min 55 and max "
    "70. 'Salary: £62,000 per annum' gives 62 for both. No salary text gives none."
)
SALARY_MIN: Final = _task(
    "salary minimum", "salary_min_k", _SALARY_RULES.format(which="minimum"), _SALARY_LABELS
)
SALARY_MAX: Final = _task(
    "salary maximum", "salary_max_k", _SALARY_RULES.format(which="maximum"), _SALARY_LABELS
)
SKILL: Final = _task(
    "skill required",
    "skill_required",
    "The item also names one candidate skill. yes: the posting asks for, or says the team uses, "
    "that skill or tool; no: it is not mentioned as a requirement, or the name only appears "
    "inside the employer's name. Examples: 'Our stack includes Python' and candidate Python is "
    "yes. A posting by 'Snowflake Analytics Ltd' that never lists Snowflake as a tool, with "
    "candidate Snowflake, is no.",
    ("yes", "no"),
)
RELATION: Final = LabelTask(
    name="posting pair relation",
    rubric=(
        "The item is a pair of postings, a and b. duplicate: the same employer, the same role "
        "and level, and the same city (a repost, a cross-board copy, a company-suffix change); "
        "same_role_other_location: same employer and role but a different city; "
        "same_company_other_role: same employer, a different role or level; unrelated: a "
        "different employer. Examples: the same ad posted twice with 'Apply now!' added is "
        "duplicate. 'Data Scientist, London' and 'Data Scientist, Bristol' at one employer is "
        "same_role_other_location."
    ),
    labels=("duplicate", "same_role_other_location", "same_company_other_role", "unrelated"),
    label_key="relation",
)
EMPLOYMENT: Final = _task(
    "employment type",
    "employment_type",
    "Label the contract type. full_time: permanent or full-time; part_time: part-time hours; "
    "contract: fixed-term, contract or freelance; internship: internship or placement; unknown: "
    "not stated. Examples: 'permanent, full-time position' is full_time. 'six-month fixed-term "
    "contract' is contract. No mention is unknown.",
    ("full_time", "part_time", "contract", "internship", "unknown"),
)
LOCATION: Final = LabelTask(
    name="location country",
    rubric=(
        "The item is a free-text job location and a title. GB: the place is in the United "
        "Kingdom (including 'Remote - UK'); other: it is in another country; unknown: it cannot "
        "be told (for example only 'Remote'). Examples: 'Leeds' is GB. 'Cambridge, MA' is other. "
        "'Remote' is unknown."
    ),
    labels=("GB", "other", "unknown"),
    label_key="location_country",
)


def posting_items(postings: Sequence[SilverPosting]) -> list[LabelItem]:
    return [LabelItem(item_id=p.item_id, fields=dict(p.fields)) for p in postings]


def skill_items(postings: Sequence[SilverPosting]) -> list[LabelItem]:
    """One yes/no item per (posting, candidate skill); the id is `<posting>::<skill>`."""
    return [
        LabelItem(item_id=f"{p.item_id}::{skill}", fields={**p.fields, "candidate_skill": skill})
        for p in postings
        for skill in p.candidate_skills
    ]


def pair_items(pairs: Sequence[tuple[str, dict[str, str], dict[str, str]]]) -> list[LabelItem]:
    return [
        LabelItem(
            item_id=item_id,
            fields={**{f"a_{k}": v for k, v in a.items()}, **{f"b_{k}": v for k, v in b.items()}},
        )
        for item_id, a, b in pairs
    ]
