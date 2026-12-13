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

# The second split was written after the parser fixes that followed the first (see EXP-009).
HELDOUT2_PERSONAS: Final[tuple[PersonaSpec, ...]] = (
    PersonaSpec(
        persona_id="ho2-soren-wickham",
        name="Soren Wickham",
        email="soren.wickham@example.org",
        phone="07700 900468",
        address="19 Specimen Close",
        postcode="ZZ31 4PL",
        city="Cardiff",
        ni_number="QQ 52 63 74 A",
        linkedin="https://www.linkedin.com/in/synthetic-soren-wickham",
        summary=(
            "Data scientist who moves between analytics and engineering, with six years of "
            "experimentation, forecasting and dashboard work."
        ),
        target_role_key="data_scientist",
        adjacent_role_keys=("analyst", "ml_engineer"),
        seniority="senior",
        skills=("Python", "SQL", "Snowflake", "dbt", "Docker", "Tableau"),
        roles=(
            RoleSpec(
                "Brackenridge Dynamics",
                "Senior Data Scientist",
                "2022-03",
                None,
                (
                    "Led the pricing experiments that now run on every quote.",
                    "Moved the feature tables into Snowflake and tested them with dbt.",
                    "Coached analysts on reading confidence intervals.",
                ),
            ),
            RoleSpec(
                "Foxglove Retail Group",
                "Data Scientist",
                "2019-01",
                "2022-02",
                (
                    "Forecast store demand for 400 shops and cut waste by a tenth.",
                    "Wrote the SQL and Python behind the weekly trading pack.",
                    "Built the Tableau views used by regional managers.",
                ),
            ),
            RoleSpec(
                "Saltmarsh Health Trust",
                "Performance Analyst",
                "2016-07",
                "2018-12",
                (
                    "Reported on waiting times for the board each month.",
                    "Automated the extract that took two days by hand.",
                    "Introduced peer review for the team's queries.",
                ),
            ),
        ),
        education=(EducationSpec("Penhallow University", "MSc Applied Statistics", 2014, 2016),),
    ),
    PersonaSpec(
        persona_id="ho2-linnea-pemberton",
        name="Linnea Pemberton",
        email="linnea.pemberton@example.net",
        phone="020 7946 0833",
        address="44 Placeholder Lane",
        postcode="ZZ18 6VX",
        city="Manchester",
        ni_number="QQ 29 30 41 B",
        linkedin="https://www.linkedin.com/in/synthetic-linnea-pemberton",
        summary=(
            "MLOps engineer who keeps training and serving pipelines boring: tested, "
            "monitored and cheap to run."
        ),
        target_role_key="mlops",
        adjacent_role_keys=("ml_engineer", "data_engineer"),
        seniority="mid",
        skills=("Python", "Kubernetes", "Terraform", "AWS", "MLflow", "Git"),
        roles=(
            RoleSpec(
                "Meridian Labs",
                "MLOps Engineer",
                "2021-09",
                None,
                (
                    "Built the deployment path that takes a model from review to production.",
                    "Added drift alerts that page the owning team, not the platform team.",
                    "Cut idle GPU spend by moving jobs to a shared queue.",
                ),
            ),
            RoleSpec(
                "Corvid Logistics",
                "Platform Engineer",
                "2018-04",
                "2021-08",
                (
                    "Ran the Kubernetes clusters behind routing and pricing services.",
                    "Wrote Terraform modules reused by six squads.",
                    "Took part in the on-call rota for three years.",
                ),
            ),
            RoleSpec(
                "Dunmore Biscuits",
                "Systems Administrator",
                "2015-06",
                "2018-03",
                (
                    "Looked after servers across two factories.",
                    "Moved nightly jobs to scripts kept in Git.",
                    "Wrote the first disaster recovery plan the site had.",
                ),
            ),
        ),
        education=(
            EducationSpec("Aldersey College", "BSc Computer Science", 2012, 2015),
            EducationSpec("Thornfield Academy", "Diploma Electronics", 2010, 2012),
        ),
    ),
    PersonaSpec(
        persona_id="ho2-matteo-hargreave",
        name="Matteo Hargreave",
        email="matteo.hargreave@example.com",
        phone="07700 900592",
        address="5 Fictional Row",
        postcode="ZZ22 7BN",
        city="Edinburgh",
        ni_number="QQ 83 94 05 C",
        linkedin="https://www.linkedin.com/in/synthetic-matteo-hargreave",
        summary=(
            "Research scientist in language technology, publishing and prototyping retrieval "
            "and evaluation methods for question answering."
        ),
        target_role_key="research",
        adjacent_role_keys=("ai_engineer", "data_scientist"),
        seniority="senior",
        skills=("Python", "PyTorch", "Hugging Face", "Scala", "Apache Spark", "Azure"),
        roles=(
            RoleSpec(
                "Whitlow Research Institute",
                "Research Scientist",
                "2020-10",
                None,
                (
                    "Designed an evaluation suite for retrieval and answer quality.",
                    "Fine-tuned models with PyTorch and Hugging Face on a small cluster.",
                    "Supervised two doctoral students and a placement.",
                ),
            ),
            RoleSpec(
                "Bellwether Media",
                "Applied Scientist",
                "2017-05",
                "2020-09",
                (
                    "Built topic models over a decade of archived articles.",
                    "Processed the archive with Scala and Apache Spark.",
                    "Presented results to the editorial board each quarter.",
                ),
            ),
            RoleSpec(
                "Elmcroft Software",
                "Software Developer",
                "2014-09",
                "2017-04",
                (
                    "Maintained the search backend of a publishing product.",
                    "Replaced a brittle regular-expression tagger with a trained one.",
                    "Wrote the documentation new starters still read.",
                ),
            ),
        ),
        education=(
            EducationSpec("Northgate University", "PhD Computational Linguistics", 2010, 2014),
        ),
    ),
)
