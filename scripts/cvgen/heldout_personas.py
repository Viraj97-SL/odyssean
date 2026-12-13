"""Personas for the held-out CV splits (EXP-009 held-out evaluation).

Nobody here is a real person. These personas are separate from `odyssean.metrics.personas` and
`cvgen.variants`, so the text a parser fix was developed against never appears in a held-out CV.
Identifiers stay inside the fiction-reserved ranges of `metrics.personas.CANARY_RULES`.
"""

from __future__ import annotations

from typing import Final

from odyssean.metrics.personas import EducationSpec, PersonaSpec, RoleSpec

HELDOUT1_PERSONAS: Final[tuple[PersonaSpec, ...]] = (
    PersonaSpec(
        persona_id="ho-calla-brightwater",
        name="Calla Brightwater",
        email="calla.brightwater@example.com",
        phone="07700 900314",
        address="23 Placeholder Close",
        postcode="ZZ14 5QR",
        city="Leeds",
        ni_number="QQ 61 72 83 B",
        linkedin="https://www.linkedin.com/in/synthetic-calla-brightwater",
        summary=(
            "Machine learning engineer with four years of experience taking forecasting and "
            "ranking models from notebooks to production services."
        ),
        target_role_key="ml_engineer",
        adjacent_role_keys=("mlops", "data_scientist"),
        seniority="mid",
        skills=("Python", "Docker", "SQL", "MLflow", "Keras", "Git"),
        roles=(
            RoleSpec(
                "Harrowgate Analytics",
                "Machine Learning Engineer",
                "2022-05",
                None,
                (
                    "Shipped a ranking service that serves two million requests a day.",
                    "Moved model training onto containers, halving the time to retrain.",
                    "Mentored two graduates through their first production releases.",
                ),
            ),
            RoleSpec(
                "Tidewater Robotics",
                "Data Scientist",
                "2019-03",
                "2022-04",
                (
                    "Built demand forecasts for warehouse picking and tracked them in MLflow.",
                    "Cleaned sensor logs with pandas and wrote the SQL behind weekly reviews.",
                    "Presented findings to operations leads every month.",
                ),
            ),
            RoleSpec(
                "Quillon Press",
                "Junior Analyst",
                "2017-09",
                "2019-02",
                (
                    "Reported on subscription churn and automated the monthly figures.",
                    "Introduced version control for the analytics team's scripts.",
                    "Supported the migration of reports to a shared warehouse.",
                ),
            ),
        ),
        education=(EducationSpec("Marchmont University", "BSc Mathematics", 2013, 2017),),
    ),
    PersonaSpec(
        persona_id="ho-tobias-ferncombe",
        name="Tobias Ferncombe",
        email="tobias.ferncombe@example.org",
        phone="020 7946 0587",
        address="8 Specimen Row",
        postcode="ZZ9 3TW",
        city="Bristol",
        ni_number="QQ 74 85 96 C",
        linkedin="https://www.linkedin.com/in/synthetic-tobias-ferncombe",
        summary=(
            "Senior data engineer who builds batch and streaming pipelines and cares about "
            "data quality, cost and the people who depend on both."
        ),
        target_role_key="data_engineer",
        adjacent_role_keys=("mlops", "analyst"),
        seniority="senior",
        skills=("Python", "Apache Spark", "Apache Airflow", "PostgreSQL", "Kubernetes", "AWS"),
        roles=(
            RoleSpec(
                "Lumenfield Partners",
                "Senior Data Engineer",
                "2021-01",
                None,
                (
                    "Redesigned the nightly ingestion so late data no longer breaks reports.",
                    "Cut the monthly cloud bill for pipelines by a third.",
                    "Defined data contracts agreed with five product teams.",
                ),
            ),
            RoleSpec(
                "Glasshouse Studio",
                "Data Engineer",
                "2018-06",
                "2020-12",
                (
                    "Built the first event pipeline for a games analytics platform.",
                    "Wrote the Airflow schedules and the on-call guide for them.",
                    "Replaced a fragile cron setup with tested, monitored jobs.",
                ),
            ),
            RoleSpec(
                "Pennywhistle Foods",
                "BI Developer",
                "2015-10",
                "2018-05",
                (
                    "Maintained the sales warehouse and its reporting layer.",
                    "Trained store managers to read their own dashboards.",
                    "Reconciled supplier feeds that had drifted for years.",
                ),
            ),
        ),
        education=(
            EducationSpec(
                "Ashgrove College of Technology", "BEng Software Engineering", 2011, 2015
            ),
        ),
    ),
    PersonaSpec(
        persona_id="ho-anwen-larkspur",
        name="Anwen Larkspur",
        email="anwen.larkspur@example.net",
        phone="07700 900745",
        address="61 Fictional Lane",
        postcode="ZZ27 8HD",
        city="Glasgow",
        ni_number="QQ 38 49 50 D",
        linkedin="https://www.linkedin.com/in/synthetic-anwen-larkspur",
        summary=(
            "AI engineer who turns research prototypes into dependable language and vision "
            "features, with a first degree in physics and a master's in AI."
        ),
        target_role_key="ai_engineer",
        adjacent_role_keys=("ml_engineer", "research"),
        seniority="mid",
        skills=("Python", "PyTorch", "FastAPI", "Docker", "Streamlit", "Redis"),
        roles=(
            RoleSpec(
                "Osprey Cartography",
                "AI Engineer",
                "2023-02",
                None,
                (
                    "Built a map search assistant on a retrieval pipeline and a PyTorch ranker.",
                    "Set up evaluation sets so every release is compared with the last.",
                    "Wrote the FastAPI service that the mobile apps call.",
                ),
            ),
            RoleSpec(
                "Kestrel Mobility",
                "Machine Learning Engineer",
                "2020-08",
                "2023-01",
                (
                    "Trained a vision model that counts bicycles in street footage.",
                    "Reduced inference cost with batching and a Redis cache.",
                    "Ran weekly reading groups for the data team.",
                ),
            ),
            RoleSpec(
                "Ravenscar Council",
                "Research Assistant",
                "2018-09",
                "2020-07",
                (
                    "Analysed travel survey data for the transport planning group.",
                    "Produced the Streamlit tool planners use to explore it.",
                    "Documented the methods so colleagues could repeat them.",
                ),
            ),
        ),
        education=(
            EducationSpec("Stonebridge University", "MSc Artificial Intelligence", 2017, 2018),
            EducationSpec("Ferndale College", "BSc Physics", 2013, 2017),
        ),
    ),
)

HELDOUT2_PERSONAS: Final[tuple[PersonaSpec, ...]] = ()
