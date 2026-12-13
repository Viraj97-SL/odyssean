"""Personas for the third held-out CV split (EXP-009 round 2).

Nobody here is a real person. The names are chosen to stress what the first two splits did not:
an accented and hyphenated surname, a middle name, and a short name; the role titles include some
that carry no common job-title word. Identifiers stay inside the fiction-reserved ranges of
`metrics.personas.CANARY_RULES` (apart from the shape of the names, which the rule only checks on
the original sets).
"""

from __future__ import annotations

from typing import Final

from odyssean.metrics.personas import EducationSpec, PersonaSpec, RoleSpec

HELDOUT3_PERSONAS: Final[tuple[PersonaSpec, ...]] = (
    PersonaSpec(
        persona_id="ho3-iona-marchetti",
        name="Iona Marchetti",
        email="iona.marchetti@example.net",
        phone="07700 900721",
        address="8 Placeholder Row",
        postcode="ZZ12 3KD",
        city="Bristol",
        ni_number="QQ 14 25 36 C",
        linkedin="https://www.linkedin.com/in/synthetic-iona-marchetti",
        summary=(
            "Statistician turned data scientist, five years of experimentation and causal "
            "inference work for subscription and marketplace products."
        ),
        target_role_key="data_scientist",
        adjacent_role_keys=("ml_engineer", "research"),
        seniority="mid",
        skills=("Python", "R", "SQL", "Snowflake", "dbt", "Git"),
        roles=(
            RoleSpec(
                "Cathcart and Wynn LLP",
                "Senior Data Scientist",
                "2021-06",
                None,
                (
                    "Ran the experimentation programme for a subscription product.",
                    "Built uplift models in Python and published results in dbt models.",
                    "Coached analysts on power calculations and sequential testing.",
                ),
            ),
            RoleSpec(
                "Grey Heron Analytics",
                "Statistician",
                "2018-09",
                "2021-05",
                (
                    "Designed surveys and weighted the results for client reports.",
                    "Automated report production with R and SQL.",
                    "Trained two junior colleagues on regression diagnostics.",
                ),
            ),
            RoleSpec(
                "Larkfield Council",
                "Data Wrangler",
                "2016-10",
                "2018-08",
                (
                    "Cleaned housing and transport records for the planning team.",
                    "Published open datasets with documentation and a changelog.",
                    "Built a Git-based review process for data releases.",
                ),
            ),
        ),
        education=(
            EducationSpec("St Aldric's University", "MSc Statistics", 2014, 2016),
            EducationSpec("Penrose Polytechnic", "BSc Mathematics", 2011, 2014),
        ),
    ),
    PersonaSpec(
        persona_id="ho3-zoe-okonkwo-reyes",
        name="Zoë Okonkwo-Reyes",
        email="zoe.okonkwo.reyes@example.org",
        phone="020 7946 0417",
        address="61 Fictional Lane",
        postcode="ZZ6 8WT",
        city="Glasgow",
        ni_number="QQ 47 58 69 D",
        linkedin="https://www.linkedin.com/in/synthetic-zoe-okonkwo-reyes",
        summary=(
            "Machine learning researcher working on speech and audio models, with a record of "
            "moving prototypes into products and publishing the methods."
        ),
        target_role_key="research",
        adjacent_role_keys=("ml_engineer", "ai_engineer"),
        seniority="senior",
        skills=("Python", "PyTorch", "Hugging Face", "Docker", "AWS", "Git"),
        roles=(
            RoleSpec(
                "Dunmore Institute of Technology",
                "Postdoctoral Researcher",
                "2022-02",
                None,
                (
                    "Led a speech recognition project across three partner groups.",
                    "Trained models with PyTorch and Hugging Face on shared GPUs.",
                    "Supervised four master's theses.",
                ),
            ),
            RoleSpec(
                "Fernhollow Audio",
                "Machine Learning Practitioner",
                "2019-04",
                "2022-01",
                (
                    "Shipped a noise suppression model that runs on devices.",
                    "Packaged inference services with Docker and deployed them on AWS.",
                    "Wrote the evaluation protocol the team still uses.",
                ),
            ),
            RoleSpec(
                "Stonebridge Labs",
                "Research Assistant",
                "2017-09",
                "2019-03",
                (
                    "Collected and labelled a corpus of regional speech.",
                    "Ran ablations and kept the experiment log in Git.",
                    "Presented at two workshops.",
                ),
            ),
        ),
        education=(
            EducationSpec("Dunmore Institute of Technology", "PhD Speech Processing", 2017, 2021),
            EducationSpec("Ravenscar College", "MEng Electronic Engineering", 2013, 2017),
        ),
    ),
    PersonaSpec(
        persona_id="ho3-rhys-penhallow-ashdown",
        name="Rhys Penhallow Ashdown",
        email="rhys.ashdown@example.com",
        phone="07700 900835",
        address="140 Specimen Close",
        postcode="ZZ19 2MB",
        city="Newcastle",
        ni_number="QQ 70 81 92 A",
        linkedin="https://www.linkedin.com/in/synthetic-rhys-ashdown",
        summary=(
            "Platform engineer for machine learning infrastructure, focused on reliable "
            "training pipelines, serving and cost control."
        ),
        target_role_key="mlops",
        adjacent_role_keys=("ml_engineer", "data_engineer"),
        seniority="senior",
        skills=("Python", "Docker", "Azure", "Databricks", "Apache Spark", "SQL"),
        roles=(
            RoleSpec(
                "Brightwater Foods",
                "Staff Platform Reliability Engineer",
                "2020-11",
                None,
                (
                    "Owned the training and serving platform for forecasting models.",
                    "Cut cloud spend by a third with Databricks job clusters.",
                    "Introduced on-call rotations and blameless reviews.",
                ),
            ),
            RoleSpec(
                "Tolliver Systems Ltd",
                "Systems Developer",
                "2016-08",
                "2020-10",
                (
                    "Moved batch jobs from cron to a managed scheduler.",
                    "Processed event logs with Apache Spark and SQL.",
                    "Containerised services with Docker and deployed them on Azure.",
                ),
            ),
        ),
        education=(EducationSpec("Ravenscar College", "BEng Software Engineering", 2012, 2016),),
    ),
)
