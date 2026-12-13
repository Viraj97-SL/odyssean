"""Personas for the fourth held-out CV split (EXP-009 round 3).

Nobody here is a real person. The names were chosen after the round-3 fixes to stress what the
earlier splits did not: names of non-Latin origin written in Latin script, an apostrophe, a
hyphenated surname, accented letters that the PDF base fonts can draw, and a single-word name
(a mononym). Two personas hold many short contracts, so a contractor layout has something to
list. Identifiers stay inside the fiction-reserved ranges of `metrics.personas.CANARY_RULES`
(apart from the shape of the names, which that rule checks only on the original sets).
"""

from __future__ import annotations

from typing import Final

from odyssean.metrics.personas import EducationSpec, PersonaSpec, RoleSpec

HELDOUT4_PERSONAS: Final[tuple[PersonaSpec, ...]] = (
    PersonaSpec(
        persona_id="ho4-oluwaseun-adeyemi",
        name="Oluwaseun Adeyemi",
        email="oluwaseun.adeyemi@example.org",
        phone="07700 900412",
        address="17 Placeholder Close",
        postcode="ZZ4 7QP",
        city="Leicester",
        ni_number="QQ 21 32 43 B",
        linkedin="https://www.linkedin.com/in/synthetic-oluwaseun-adeyemi",
        summary=(
            "Machine learning engineer who moves forecasting and ranking models from notebooks "
            "into monitored production services."
        ),
        target_role_key="ml_engineer",
        adjacent_role_keys=("data_scientist", "mlops"),
        seniority="mid",
        skills=("Python", "PyTorch", "Docker", "AWS", "SQL", "Git"),
        roles=(
            RoleSpec(
                "Halvorsen Retail Group",
                "Machine Learning Engineer",
                "2022-03",
                None,
                (
                    "Built a demand forecasting service with PyTorch and deployed it on AWS.",
                    "Added drift monitoring and an automatic rollback to the serving layer.",
                    "Mentored two graduates on code review and testing.",
                ),
            ),
            RoleSpec(
                "Tarnbrook Logistics",
                "Data Analyst",
                "2019-09",
                "2022-02",
                (
                    "Wrote SQL pipelines for route and delay reporting.",
                    "Moved ad hoc scripts into Docker images run by a scheduler.",
                    "Cut the weekly reporting effort from two days to two hours.",
                ),
            ),
            RoleSpec(
                "Coldharbour Council",
                "Graduate Analyst",
                "2018-07",
                "2019-08",
                (
                    "Cleaned and joined housing and transport data for the planning team.",
                    "Kept the analysis code in Git with a short review checklist.",
                ),
            ),
        ),
        education=(
            EducationSpec("Penrose Polytechnic", "MSc Data Science", 2016, 2018),
            EducationSpec("Marchmont Institute", "BSc Computer Science", 2012, 2016),
        ),
    ),
    PersonaSpec(
        persona_id="ho4-priya-raghunathan-iyer",
        name="Priya Raghunathan-Iyer",
        email="priya.raghunathan.iyer@example.net",
        phone="020 7946 0286",
        address="42 Fictional Row",
        postcode="ZZ9 2LN",
        city="London",
        ni_number="QQ 53 64 75 C",
        linkedin="https://www.linkedin.com/in/synthetic-priya-raghunathan-iyer",
        summary=(
            "Independent data engineer taking short contracts that build or rescue analytics "
            "platforms for retailers and public bodies."
        ),
        target_role_key="data_engineer",
        adjacent_role_keys=("mlops", "data_scientist"),
        seniority="senior",
        skills=("Python", "SQL", "Apache Spark", "Apache Airflow", "AWS", "Terraform"),
        roles=(
            RoleSpec(
                "Quillfeather Mutual",
                "Data Platform Engineer",
                "2024-02",
                None,
                (
                    "Rebuilt the nightly ingestion on Apache Airflow with tested tasks.",
                    "Introduced Terraform modules for the warehouse and its access roles.",
                ),
            ),
            RoleSpec(
                "Ashgrove Housing",
                "Data Engineer",
                "2023-06",
                "2023-12",
                (
                    "Moved tenancy data from spreadsheets into a governed warehouse.",
                    "Wrote Apache Spark jobs for rent arrears reporting.",
                ),
            ),
            RoleSpec(
                "Brightwater Foods",
                "Analytics Engineer",
                "2022-09",
                "2023-05",
                (
                    "Modelled sales and wastage data in SQL for the finance team.",
                    "Set up data quality checks that page the on-call analyst.",
                ),
            ),
            RoleSpec(
                "Larkfield Council",
                "ETL Developer",
                "2022-01",
                "2022-08",
                (
                    "Replaced a fragile nightly export with a monitored Python pipeline.",
                    "Documented every table and its owner.",
                ),
            ),
            RoleSpec(
                "Dunmore Biscuits",
                "Data Engineer",
                "2021-04",
                "2021-12",
                (
                    "Built an AWS data lake for factory sensor readings.",
                    "Trained the in-house team to operate it.",
                ),
            ),
            RoleSpec(
                "Fernhollow Audio",
                "Business Intelligence Developer",
                "2020-10",
                "2021-03",
                (
                    "Delivered sales dashboards from a new reporting layer.",
                    "Reconciled revenue figures between three systems.",
                ),
            ),
        ),
        education=(
            EducationSpec("Ravenscar College", "MSc Software Engineering", 2014, 2016),
            EducationSpec("Stonebridge University", "BEng Computer Engineering", 2010, 2014),
        ),
    ),
    PersonaSpec(
        persona_id="ho4-soren-kjaergaard",
        name="Søren Kjærgaard",
        email="soren.kjaergaard@example.com",
        phone="07700 900577",
        address="9 Specimen Lane",
        postcode="ZZ15 8RD",
        city="Edinburgh",
        ni_number="QQ 86 97 08 D",
        linkedin="https://www.linkedin.com/in/synthetic-soren-kjaergaard",
        summary=(
            "Research scientist in computer vision with a focus on small-data methods and "
            "careful evaluation."
        ),
        target_role_key="research",
        adjacent_role_keys=("ml_engineer", "ai_engineer"),
        seniority="senior",
        skills=("Python", "PyTorch", "NumPy", "scikit-learn", "pandas", "SQL"),
        roles=(
            RoleSpec(
                "Marchmont Vision Lab",
                "Senior Research Scientist",
                "2021-05",
                None,
                (
                    "Led a three-person team on few-shot image classification.",
                    "Wrote the evaluation protocol and the data cards the lab now uses.",
                    "Published two papers and released the code under an open licence.",
                ),
            ),
            RoleSpec(
                "Stonebridge University",
                "Research Associate",
                "2018-01",
                "2021-04",
                (
                    "Trained segmentation models with PyTorch on shared GPUs.",
                    "Supervised five master's projects.",
                    "Maintained the group's NumPy and pandas tooling.",
                ),
            ),
            RoleSpec(
                "Halvorsen Retail Group",
                "Data Scientist",
                "2015-09",
                "2017-12",
                (
                    "Built product recognition models for shelf images.",
                    "Reported results to non-technical buyers every month.",
                ),
            ),
        ),
        education=(
            EducationSpec("Marchmont Institute", "PhD Computer Vision", 2011, 2015),
            EducationSpec("Penrose Polytechnic", "MSc Applied Mathematics", 2009, 2011),
        ),
    ),
    PersonaSpec(
        persona_id="ho4-siobhan-osullivan",
        name="Siobhán O'Sullivan",
        email="siobhan.osullivan@example.org",
        phone="020 7946 0733",
        address="68 Placeholder Lane",
        postcode="ZZ3 5HG",
        city="Belfast",
        ni_number="QQ 19 20 31 A",
        linkedin="https://www.linkedin.com/in/synthetic-siobhan-osullivan",
        summary=(
            "Analytics consultant who joins short engagements to build forecasting and "
            "experimentation capability inside client teams."
        ),
        target_role_key="data_scientist",
        adjacent_role_keys=("data_engineer", "research"),
        seniority="senior",
        skills=("Python", "R", "SQL", "Tableau", "Snowflake", "Git"),
        roles=(
            RoleSpec(
                "Coldharbour Council",
                "Analytics Consultant",
                "2024-01",
                None,
                (
                    "Introduced a forecasting model for social care demand.",
                    "Taught analysts to read prediction intervals.",
                ),
            ),
            RoleSpec(
                "Tarnbrook Logistics",
                "Data Science Consultant",
                "2023-03",
                "2023-11",
                (
                    "Built a delivery time model in Python and R.",
                    "Handed the pipeline over with runbooks and tests.",
                ),
            ),
            RoleSpec(
                "Quillfeather Mutual",
                "Experimentation Lead",
                "2022-02",
                "2022-12",
                (
                    "Set up an A/B testing process with pre-registered metrics.",
                    "Presented results to the product board each quarter.",
                ),
            ),
            RoleSpec(
                "Fernhollow Audio",
                "Statistician",
                "2021-05",
                "2022-01",
                (
                    "Designed listening studies and analysed them with R.",
                    "Published tidy datasets in Snowflake for the team.",
                ),
            ),
            RoleSpec(
                "Grey Heron Analytics",
                "Data Analyst",
                "2020-09",
                "2021-04",
                (
                    "Automated client reports with SQL and Tableau.",
                    "Reviewed teammates' queries before release.",
                ),
            ),
        ),
        education=(EducationSpec("Ashgrove College", "MSc Statistics", 2018, 2020),),
    ),
    PersonaSpec(
        persona_id="ho4-wirastri",
        name="Wirastri",
        email="wirastri@example.net",
        phone="07700 900964",
        address="3 Fictional Close",
        postcode="ZZ21 6TY",
        city="Cardiff",
        ni_number="QQ 42 53 64 B",
        linkedin="https://www.linkedin.com/in/synthetic-wirastri",
        summary=(
            "Graduate data scientist with internships in retail analytics and a final-year "
            "project on demand forecasting."
        ),
        target_role_key="data_scientist",
        adjacent_role_keys=("ml_engineer", "data_engineer"),
        seniority="junior",
        skills=("Python", "SQL", "pandas", "scikit-learn", "XGBoost", "NumPy"),
        roles=(
            RoleSpec(
                "Halvorsen Retail Group",
                "Data Science Intern",
                "2023-06",
                "2023-09",
                (
                    "Built a gradient boosting model for weekly store demand.",
                    "Presented the results to the category team.",
                ),
            ),
            RoleSpec(
                "Dunmore Biscuits",
                "Analytics Placement Student",
                "2022-07",
                "2022-08",
                (
                    "Cleaned sales data with pandas and SQL.",
                    "Drew the first shared dashboard for the sales team.",
                ),
            ),
        ),
        education=(
            EducationSpec("Penrose Polytechnic", "BSc Mathematics and Statistics", 2020, 2024),
        ),
    ),
)
